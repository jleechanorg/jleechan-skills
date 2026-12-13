use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    fs,
    io::Write,
    path::Path,
    process::{Child, Command, Stdio},
    thread,
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};

const BIN: &str = env!("CARGO_BIN_EXE_mairon");

fn queue(dir: &Path, input: Value) -> Value {
    let mut child = Command::new(BIN)
        .arg("queue")
        .arg(dir)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    child
        .stdin
        .take()
        .unwrap()
        .write_all(input.to_string().as_bytes())
        .unwrap();
    let out = child.wait_with_output().unwrap();
    assert!(out.status.success());
    serde_json::from_slice(&out.stdout).unwrap()
}
struct Worker(Child);
impl Worker {
    fn start(dir: &Path) -> Self {
        let child = Command::new(BIN)
            .arg("worker")
            .arg(dir)
            .arg("linux")
            .arg(dir)
            .spawn()
            .unwrap();
        println!("worker pid {}", child.id());
        Self(child)
    }
}
impl Drop for Worker {
    fn drop(&mut self) {
        let _ = self.0.kill();
        self.0.wait().unwrap();
    }
}
fn wait(mut done: impl FnMut() -> bool) {
    let end = Instant::now() + Duration::from_secs(30);
    while !done() {
        assert!(Instant::now() < end, "worker progress timed out");
        thread::sleep(Duration::from_millis(20));
    }
}

#[test]
fn queued_worker_loss_preserves_baseline_and_drains_next_job() {
    let dir = std::env::temp_dir().join(format!(
        "mairon-loss-{}-{}",
        std::process::id(),
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    fs::create_dir(&dir).unwrap();
    for id in ["first", "second"] {
        queue(
            &dir,
            json!({"op":"submit","host":"linux","kind":"recovery","payload":"offline restart","id":id}),
        );
    }
    let first = Worker::start(&dir);
    let checkpoint = dir
        .join(format!("{:x}", Sha256::digest(b"\"first\"")))
        .join("supervisor-state.json");
    let read = || serde_json::from_slice::<Value>(&fs::read(&checkpoint).unwrap()).unwrap();
    wait(|| checkpoint.exists() && read()["restart_used"] == true);
    drop(first);
    let before = read();
    assert_eq!(before["next"], 1);
    let jobs = || queue(&dir, json!({"op":"list"}))["jobs"].clone();
    let interrupted = jobs();
    assert_eq!(interrupted[0]["status"], "running");
    assert_eq!(interrupted[1]["status"], "queued");
    println!(
        "SIGKILL after baseline: running + queued, digest {}",
        before["receipts"][0]["output_sha256"]
    );
    let second = Worker::start(&dir);
    wait(|| jobs()[1]["status"] == "complete");
    let after = jobs();
    drop(second);
    println!(
        "after restart: {} + {}",
        after[0]["status"], after[1]["status"]
    );
    assert_eq!(after[0]["status"], "complete");
    assert_eq!(
        after[0]["evidence"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|r| r["value"]["output"].as_str().unwrap().contains("recover"))
            .count(),
        1
    );
    let final_state = read();
    assert_eq!(final_state["receipts"][0], before["receipts"][0]);
    assert_eq!(final_state["receipts"].as_array().unwrap().len(), 3);
    assert_eq!(final_state["status"], "complete");
    println!("original baseline unchanged, three stage receipts, one terminal report");
    fs::remove_dir_all(dir).unwrap();
}
