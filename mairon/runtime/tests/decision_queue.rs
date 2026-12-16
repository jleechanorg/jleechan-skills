//! Exercise the deployed supervisor binary's existing cross-process queue lock.
use serde_json::{json, Value};
use std::{
    fs,
    io::Write,
    os::unix::fs::PermissionsExt,
    path::Path,
    process::{Child, Command, Stdio},
    time::{SystemTime, UNIX_EPOCH},
};

fn start_queue(dir: &Path, input: &Value) -> Child {
    let mut child = Command::new(env!("CARGO_BIN_EXE_mairon"))
        .arg("queue")
        .arg(dir)
        .env_clear()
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
    child
}

fn queue(dir: &Path, input: &Value) -> std::process::Output {
    start_queue(dir, input).wait_with_output().unwrap()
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


#[cfg(target_os = "linux")]
#[test]
fn killed_before_commit_and_resent_intake_preserves_durable_receipts() {
    use std::{
        fs::OpenOptions,
        os::unix::{fs::OpenOptionsExt, process::ExitStatusExt},
        thread,
        time::{Duration, Instant},
    };

    let dir = std::env::temp_dir().join(format!(
        "mairon-intake-boundary-{}-{}",
        std::process::id(),
        SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos()
    ));
    fs::create_dir(&dir).unwrap();
    struct RemoveOnDrop(std::path::PathBuf);
    impl Drop for RemoveOnDrop {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }
    let _temp = RemoveOnDrop(dir.clone());

    let registry = dir.join("decision-sources.json");
    let mut registry_file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(registry)
        .unwrap();
    registry_file.write_all(br#"{"fixture":{"route":"fixture","conversation":"fixture-thread","instance":"fixture-assistant","intake_verified":true,"correlations":{"fixture-correlation":null}}}"#).unwrap();

    let original = json!({
        "op":"decision-intake","source_alias":"fixture",
        "correlation_id":"fixture-correlation","event_id":"committed","key":"committed",
        "entry":{"kind":"ask","summary":"Fixture","question":"Which fixture?",
                 "no_response":"Wait","target_ref":"fixture-target","basis_ref":"fixture-version",
                 "options":[]}
    });
    let readback = |event_id| json!({"op":"decision-source-readback","source_alias":"fixture","event_id":event_id});
    let first = ok(&dir, &original);
    assert_eq!(first["duplicate"], false);
    let first_receipt = ok(&dir, &readback("committed"));
    assert_eq!(first_receipt["decision_id"], first["decision_id"]);
    let ledger = dir.join("queue.json");
    let before = fs::read(&ledger).unwrap();

    let mut interrupted = original.clone();
    interrupted["event_id"] = json!("interrupted");
    interrupted["key"] = json!("interrupted");
    let lock_path = dir.join("queue.lock").canonicalize().unwrap();
    let lock = OpenOptions::new().read(true).write(true).open(&lock_path).unwrap();
    lock.lock().unwrap();
    let mut child = start_queue(&dir, &interrupted);
    let fds = format!("/proc/{}/fd", child.id());
    let deadline = Instant::now() + Duration::from_secs(3);
    // The child must reach the actual queue lock file. We hold the lock until
    // it has exited, so the transaction cannot have crossed the write boundary.
    let entered = loop {
        if fs::read_dir(&fds).into_iter().flatten().flatten()
            .any(|fd| fs::read_link(fd.path()).is_ok_and(|target| target == lock_path))
        {
            break true;
        }
        if Instant::now() >= deadline {
            break false;
        }
        thread::sleep(Duration::from_millis(5));
    };
    child.kill().unwrap();
    let status = child.wait().unwrap();
    drop(lock);
    assert!(entered, "child never reached the supervisor queue lock");
    assert_eq!(status.signal(), Some(libc::SIGKILL));
    assert_eq!(fs::read(&ledger).unwrap(), before);
    let missing = queue(&dir, &readback("interrupted"));
    assert!(!missing.status.success());
    assert!(String::from_utf8_lossy(&missing.stderr).contains("no decision receipt"));

    // Every invocation opens the real ledger in a fresh supervisor process.
    // Re-sending a never-committed intake records it once; re-sending committed
    // intakes returns their original decision IDs without rewriting the ledger.
    let second = ok(&dir, &interrupted);
    assert_eq!(second["duplicate"], false);
    assert_ne!(second["decision_id"], first["decision_id"]);
    let after = fs::read(&ledger).unwrap();
    for (event, initial) in [(&original, &first), (&interrupted, &second)] {
        assert_eq!(ok(&dir, event), json!({"decision_id":initial["decision_id"],"duplicate":true}));
    }
    assert_eq!(ok(&dir, &readback("committed")), first_receipt);
    assert_eq!(ok(&dir, &readback("interrupted"))["decision_id"], second["decision_id"]);
    assert_eq!(fs::read(&ledger).unwrap(), after);
    let saved: Value = serde_json::from_slice(&after).unwrap();
    assert_eq!(saved["decision_queue"]["events"].as_object().unwrap().len(), 2);
    assert_eq!(saved["decision_queue"]["cards"].as_object().unwrap().len(), 2);
    assert!(saved["jobs"].as_array().unwrap().is_empty());
}
