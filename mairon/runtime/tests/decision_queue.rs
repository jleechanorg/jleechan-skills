//! Exercise the deployed supervisor binary's existing cross-process queue lock.
use serde_json::{json, Value};
use std::{
    fs,
    io::Write,
    os::unix::fs::PermissionsExt,
    path::Path,
    process::{Command, Stdio},
    time::{SystemTime, UNIX_EPOCH},
};

fn queue(dir: &Path, input: &Value) -> std::process::Output {
    let mut child = Command::new(env!("CARGO_BIN_EXE_mairon"))
        .arg("queue")
        .arg(dir)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    child
        .stdin
        .take()
        .unwrap()
        .write_all(input.to_string().as_bytes())
        .unwrap();
    child.wait_with_output().unwrap()
}

fn ok(dir: &Path, input: &Value) -> Value {
    let output = queue(dir, input);
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    serde_json::from_slice(&output.stdout).unwrap()
}

#[test]
fn restart_and_concurrent_answers_keep_one_decision_without_executing_work() {
    let dir = std::env::temp_dir().join(format!(
        "mairon-decisions-{}-{}",
        std::process::id(),
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    let event = json!({"op":"decision-intake","source_alias":"fixture","correlation_id":"fixture-correlation","event_id":"fixture-event","key":"check","entry":{"kind":"ask","summary":"Confirm fixture","question":"Which fixture?","no_response":"Wait","target_ref":"fixture-target","basis_ref":"fixture-version","options":[]}});
    assert!(!queue(&dir, &event).status.success());
    let registry = dir.join("decision-sources.json");
    fs::write(&registry, json!({"fixture":{"route":"fixture","conversation":"fixture-thread","instance":"fixture-assistant","intake_verified":true,"correlations":{"fixture-correlation":null}}}).to_string()).unwrap();
    fs::set_permissions(&registry, fs::Permissions::from_mode(0o600)).unwrap();
    let mut wrong = event.clone();
    wrong["correlation_id"] = json!("unmapped");
    assert!(!queue(&dir, &wrong).status.success());
    wrong = event.clone();
    wrong["binding"] = json!({"route":"spoofed"});
    assert!(!queue(&dir, &wrong).status.success());
    let first = ok(&dir, &event);
    assert_eq!(ok(&dir, &event)["decision_id"], first["decision_id"]);
    let answer = |value| json!({"op":"decision-answer","decision_id":first["decision_id"],"revision":1,"basis_ref":"fixture-version","answer":value});
    let left = answer("First");
    let right = answer("Second");
    let replies = std::thread::scope(|scope| {
        let first = scope.spawn(|| queue(&dir, &left));
        let second = scope.spawn(|| queue(&dir, &right));
        [first.join().unwrap(), second.join().unwrap()]
    });
    assert_eq!(replies.iter().filter(|out| out.status.success()).count(), 1);
    let result = ok(&dir, &json!({"op":"decision-list"}));
    let decisions = result["decisions"].as_array().unwrap();
    assert_eq!(decisions.len(), 1);
    assert_eq!(decisions[0]["state"], "answered");
    assert!(ok(&dir, &json!({"op":"list"}))["jobs"]
        .as_array()
        .unwrap()
        .is_empty());
    let readback = json!({"op":"decision-source-readback","source_alias":"fixture","event_id":"fixture-event"});
    let receipt = ok(&dir, &readback);
    assert_eq!(receipt["decision_id"], first["decision_id"]);
    assert_eq!(receipt["state"], "answered");
    assert!(receipt.get("entry").is_none());
    let mut unknown = readback.clone();
    unknown["event_id"] = json!("unknown");
    assert!(!queue(&dir, &unknown).status.success());
    fs::remove_file(registry).unwrap();
    assert!(!queue(&dir, &readback).status.success());
    assert!(!queue(&dir, &event).status.success());
    fs::remove_dir_all(dir).unwrap();
}
