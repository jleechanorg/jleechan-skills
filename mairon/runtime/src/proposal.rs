//! A local grant may supply the exact source excerpt for a proposed edit.
//! Generated output is a review artifact. It is never executed by the worker.
use crate::storage;
use serde_json::{json, Value};
use std::{path::Path, process::Command};

pub const OUTPUT_PREFIX: &str = "Proposed edit for review (local inference, no provider charge):\n";

pub fn is_local_proposal(job: &Value) -> bool {
    job["kind"] == "agent" && job["grant"]["local_patch"].is_object()
}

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
    Ok(format!("{OUTPUT_PREFIX}{replacement}"))
}

/// The trusted coordinator checks out the revision and runs the tests.
/// Bind its decision to the bytes the worker actually reported.
/// Authority: mairon/README.md:173-185 requires pinned-revision provenance and receipt digest binding.
pub fn check_receipt(job: &Value, receipt: &Value) -> Result<(), String> {
    use sha2::{Digest, Sha256};

    #[derive(serde::Deserialize)]
    #[serde(deny_unknown_fields)]
    struct Receipt<'a> {
        outcome: &'a str,
        evidence_sha256: &'a str,
        source_sha256: &'a str,
        candidate_sha256: &'a str,
        regression_sha256: &'a str,
        revision: &'a str,
        summary: &'a str,
    }
    let r = <Receipt as serde::Deserialize>::deserialize(receipt).map_err(|e| e.to_string())?;
    let hex = |s: &str, len| s.len() == len && s.bytes().all(|b| b.is_ascii_hexdigit());
    if !matches!(r.outcome, "verified" | "rejected")
        || r.summary.trim().is_empty()
        || !(hex(r.revision, 40) || hex(r.revision, 64))
        || !hex(r.regression_sha256, 64)
    {
        return Err("invalid verification receipt".into());
    }
    let report = job["evidence"]
        .as_array()
        .and_then(|items| items.last())
        .ok_or("proposal report missing")?;
    let source = job["grant"]["local_patch"]["source"]
        .as_str()
        .ok_or("missing source")?;
    let candidate = report["value"]["output"]
        .as_str()
        .filter(|s| s.chars().count() < 8192)
        .and_then(|s| s.strip_prefix(OUTPUT_PREFIX))
        .filter(|s| !s.trim().is_empty())
        .ok_or("truncated or missing proposal")?;
    let digest = |s: &str| format!("{:x}", Sha256::digest(s.as_bytes()));
    if report["sha256"] != r.evidence_sha256
        || digest(source) != r.source_sha256
        || digest(candidate) != r.candidate_sha256
    {
        return Err("verification does not match the reported proposal".into());
    }
    Ok(())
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
    assert_eq!(
        echoed.unwrap_err(),
        "proposal repeats a source line without context"
    );
    assert!(!dir.join("replacement.txt").exists());
    let changed = save(
        &dir,
        source,
        &reply("def config(args): return Path(args[-1])"),
    );
    std::fs::remove_dir_all(&dir).unwrap();
    assert!(changed.is_ok());
}
