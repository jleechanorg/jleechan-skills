//! Integration test: drives the real `mairon` queue binary (no mocks) through the
//! accepted, updated and completed states the iPhone tracked-work tile reads.
use serde_json::{json, Value};
use std::{
    fs,
    io::Write,
    path::Path,
    process::{Command, Stdio},
    time::{SystemTime, UNIX_EPOCH},
};

fn queue(dir: &Path, input: Value) -> Value {
    let mut child = Command::new(env!("CARGO_BIN_EXE_mairon"))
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

#[test]
fn tracked_work_shows_accepted_updated_and_completed() {
    let dir = std::env::temp_dir().join(format!(
        "mairon-tracked-{}-{}",
        std::process::id(),
        SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos()
    ));
    fs::create_dir(&dir).unwrap();
    let job = || queue(&dir, json!({"op":"list"}))["jobs"][0].clone();
    queue(&dir, json!({"op":"submit","id":"tile","kind":"check","host":"linux","payload":"tracked work"}));
    assert_eq!(job()["status"], "queued");
    queue(&dir, json!({"op":"claim","host":"linux","worker":"linux"}));
    queue(&dir, json!({"op":"report","id":"tile","worker":"linux","status":"running","evidence":{"accepted":true}}));
    let accepted = job();
    assert_eq!(accepted["status"], "running");
    queue(&dir, json!({"op":"report","id":"tile","worker":"linux","status":"running","evidence":{"progress":"half done"}}));
    let updated = job();
    assert_eq!(updated["status"], "running");
    assert_eq!(
        updated["evidence"].as_array().unwrap().len(),
        accepted["evidence"].as_array().unwrap().len() + 1
    );
    queue(&dir, json!({"op":"report","id":"tile","worker":"linux","status":"complete","evidence":{"exit":0,"output":"done"}}));
    let completed = job();
    assert_eq!(completed["status"], "complete");
    assert_eq!(completed["evidence"].as_array().unwrap().last().unwrap()["value"]["output"], "done");
    fs::remove_dir_all(dir).unwrap();
}
