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
    wait(|| jobs()[1]["status"] == "complete" && !dir.join("pending-report.json").exists());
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
            .filter(|r| r["value"]["outcome"] == "complete" && r["value"]["exit"] == 0)
            .count(),
        1
    );
    let final_state = read();
    assert_eq!(final_state["receipts"][0], before["receipts"][0]);
    assert_eq!(final_state["receipts"].as_array().unwrap().len(), 3);
    let stages: Vec<_> = final_state["receipts"]
        .as_array()
        .unwrap()
        .iter()
        .map(|receipt| {
            let output: Value = serde_json::from_str(receipt["stdout"].as_str().unwrap()).unwrap();
            output["stage"].as_str().unwrap().to_owned()
        })
        .collect();
    assert_eq!(stages, ["baseline", "diagnose", "recover"]);
    assert_eq!(final_state["status"], "complete");
    queue(
        &dir,
        json!({"op":"submit","id":"sentinel","kind":"recovery","host":"linux","payload":"restart witness"}),
    );
    let third = Worker::start(&dir);
    wait(|| jobs()[2]["status"] == "complete");
    drop(third);
    assert_eq!(
        &jobs().as_array().unwrap()[..2],
        after.as_array().unwrap().as_slice()
    );
    assert_eq!(read(), final_state);
    println!(
        "original baseline unchanged, three structured receipts, no replay after a second restart"
    );
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn interrupted_report_is_replayed_before_startup_reconciliation() {
    let dir = std::env::temp_dir().join(format!(
        "mairon-report-{}-{}",
        std::process::id(),
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    fs::create_dir(&dir).unwrap();
    queue(
        &dir,
        json!({"op":"submit","host":"linux","kind":"check","payload":"offline check","id":"report"}),
    );
    queue(&dir, json!({"op":"claim","host":"linux","worker":"linux"}));
    queue(
        &dir,
        json!({"op":"report","id":"report","worker":"linux","status":"running","evidence":{"accepted":true}}),
    );
    fs::write(
        dir.join("pending-report.json"),
        json!({"op":"report","id":"report","worker":"linux","status":"complete","evidence":{"exit":0,"output":"offline suite passed"}}).to_string(),
    )
    .unwrap();

    let worker = Worker::start(&dir);
    let jobs = || queue(&dir, json!({"op":"list"}))["jobs"].clone();
    wait(|| jobs()[0]["status"] == "complete" && !dir.join("pending-report.json").exists());
    let evidence = jobs()[0]["evidence"].as_array().unwrap().clone();
    drop(worker);
    assert_eq!(evidence.len(), 2);
    assert_eq!(evidence[1]["value"]["output"], "offline suite passed");
    assert!(!dir.join("pending-report.json").exists());
    println!("durable completion report replayed once before reconciliation");
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn malformed_checkpoint_is_reconciled_without_replaying_work() {
    let dir = std::env::temp_dir().join(format!(
        "mairon-malformed-{}-{}",
        std::process::id(),
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    fs::create_dir(&dir).unwrap();
    queue(
        &dir,
        json!({"op":"submit","host":"linux","kind":"recovery","payload":"offline restart","id":"malformed"}),
    );
    queue(&dir, json!({"op":"claim","host":"linux","worker":"linux"}));
    queue(
        &dir,
        json!({"op":"report","id":"malformed","worker":"linux","status":"running","evidence":{"accepted":true}}),
    );
    let checkpoint = dir
        .join(format!("{:x}", Sha256::digest(b"\"malformed\"")))
        .join("supervisor-state.json");
    fs::create_dir_all(checkpoint.parent().unwrap()).unwrap();
    fs::write(&checkpoint, b"not-json").unwrap();

    let worker = Worker::start(&dir);
    let jobs = || queue(&dir, json!({"op":"list"}))["jobs"].clone();
    wait(|| jobs()[0]["status"] == "reconcile");
    drop(worker);
    assert_eq!(jobs()[0]["status"], "reconcile");
    assert_eq!(jobs()[0]["evidence"].as_array().unwrap().len(), 1);
    println!("malformed checkpoint stayed in reconciliation; no work was replayed");
    fs::remove_dir_all(dir).unwrap();
}
