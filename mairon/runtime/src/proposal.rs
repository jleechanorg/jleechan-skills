//! A local grant may supply the exact source excerpt for a proposed edit.
//! Generated output is a review artifact. It is never executed by the worker.
use crate::storage;
use serde_json::{json, Value};
use std::{path::Path, process::Command};

pub fn request(dir: &Path, job: &Value) -> Result<Command, String> {
    let spec = &job["grant"]["local_patch"];
    let model = spec["model"].as_str().ok_or("missing local model")?;
    let source = spec["source"].as_str().ok_or("missing source")?;
    let port = spec["port"].as_u64().ok_or("missing local port")?;
    let endpoint = format!("http://127.0.0.1:{port}");
    // A remote model would violate the operator's zero-spend requirement.
    let info = Command::new("curl")
        .args(["-q", "--noproxy", "*", "-fsS", "--max-time", "5", "-d"])
        .arg(json!({"model":model}).to_string())
        .arg(format!("{endpoint}/api/show"))
        .output()
        .map_err(|e| e.to_string())?;
    let metadata: Value =
        serde_json::from_slice(&info.stdout).map_err(|_| "local model unavailable")?;
    if !info.status.success()
        || !metadata["remote_model"].is_null()
        || !metadata["remote_host"].is_null()
        || !metadata["model_info"].is_object()
    {
        return Err("local inference required".into());
    }
    let prompt = format!("Propose a minimal source edit for the following task. Return only the replacement for the supplied excerpt, no markdown. Preserve all unaffected code.\nTask: {}\nSource:\n{}",job["payload"].as_str().ok_or("missing task")?,source);
    let body = json!({"model":model,"stream":false,"options":{"temperature":0,"num_predict":2048},"prompt":prompt});
    let path = dir.join("request.json");
    storage::write(&path, body.to_string().as_bytes())?;
    let mut cmd = Command::new("curl");
    cmd.args([
        "-q",
        "--noproxy",
        "*",
        "-fsS",
        "--max-time",
        "180",
        "--data-binary",
    ])
    .arg(format!("@{}", path.display()))
    .arg(format!("{endpoint}/api/generate"));
    Ok(cmd)
}

pub fn save(dir: &Path, source: &str, data: &str) -> Result<String, String> {
    let reply: Value = serde_json::from_str(data).map_err(|_| "invalid local response")?;
    let replacement = reply["response"].as_str().ok_or("missing replacement")?;
    if reply["done"] != true
        || reply["done_reason"] != "stop"
        || replacement.trim().is_empty()
        || replacement.trim() == source.trim()
    {
        return Err("no complete change proposed".into());
    }
    // A model may echo just the faulty line instead of replacing the excerpt.
    let edit = replacement.trim();
    if !edit.contains('\n') && source.lines().any(|line| line.trim() == edit) {
        return Err("proposal repeats a source line without context".into());
    }
    storage::write(&dir.join("replacement.txt"), replacement.as_bytes())?;
    Ok(format!(
        "Proposed edit for review (local inference, no provider charge):\n{replacement}"
    ))
}

#[test]
fn reject_incomplete_and_unchanged_edits() {
    let d = Path::new(".");
    for reply in [
        json!({"done":true,"done_reason":"length","response":"partial"}),
        json!({"done":true,"done_reason":"stop","response":"source"}),
    ] {
        assert!(save(d, "source", &reply.to_string()).is_err());
    }
}

#[test]
fn reject_single_line_echo_from_multiline_excerpt() {
    let dir = std::env::temp_dir().join(format!("mairon-echo-{}", std::process::id()));
    std::fs::create_dir(&dir).unwrap();
    let source = "def config(args):\n    return Path(args[1])";
    let reply = |text: &str| json!({"done":true,"done_reason":"stop","response":text}).to_string();
    let echoed = save(&dir, source, &reply("return Path(args[1])\n"));
    let changed = save(
        &dir,
        source,
        &reply("def config(args): return Path(args[-1])"),
    );
    std::fs::remove_dir_all(&dir).unwrap();
    assert!(echoed.is_err());
    assert!(changed.is_ok());
}
