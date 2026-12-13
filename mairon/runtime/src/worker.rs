use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    fs,
    io::Write,
    path::Path,
    process::{Command, Stdio},
    thread::sleep,
    time::Duration,
};

struct Link<'a> {
    state: &'a Path,
    ssh: Option<&'a str>,
}
impl Link<'_> {
    fn call(&self, request: Value) -> Result<Value, String> {
        let Some(remote) = self.ssh else {
            return crate::queue::request(self.state, request);
        };
        let mut child = Command::new("ssh")
            .args([
                "-o",
                "BatchMode=yes",
                "-o",
                "ConnectTimeout=8",
                "-o",
                "ServerAliveInterval=10",
                "-o",
                "ServerAliveCountMax=2",
                "--",
                remote,
                ".local/share/mairon/bin/mairon queue .local/state/mairon",
            ])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .map_err(|e| e.to_string())?;
        child
            .stdin
            .take()
            .unwrap()
            .write_all(request.to_string().as_bytes())
            .map_err(|e| e.to_string())?;
        let result = child.wait_with_output().map_err(|e| e.to_string())?;
        if !result.status.success() {
            return Err("queue unavailable".into());
        }
        serde_json::from_slice(&result.stdout).map_err(|e| e.to_string())
    }
}

fn execute(link: &Link, root: &Path, state: &Path, job: &Value) -> Result<Value, String> {
    let id = format!("{:x}", Sha256::digest(job["id"].to_string().as_bytes()));
    let dir = state.join(id);
    fs::create_dir(&dir).map_err(|e| e.to_string())?;
    let mut cmd = match job["kind"].as_str() {
        Some("recovery") => {
            let mut cmd = Command::new(std::env::current_exe().map_err(|e| e.to_string())?);
            cmd.arg("acceptance").arg(&dir);
            cmd
        }
        Some("check") => {
            let mut cmd = Command::new("cargo");
            cmd.args(["test", "--locked", "--offline", "--quiet"]);
            cmd
        }
        Some("agent") => {
            let schema = dir.join("schema.json");
            fs::write(&schema, json!({"type":"object","properties":{"outcome":{"type":"string","enum":["verified","blocked"]},"answer":{"type":"string"}},"required":["outcome","answer"],"additionalProperties":false}).to_string()).map_err(|e|e.to_string())?;
            let mut cmd = Command::new("codex");
            cmd.args([
                "exec",
                "--ephemeral",
                "--sandbox",
                "read-only",
                "--skip-git-repo-check",
                "-m",
                "gpt-6.3-astra",
                "-c",
                "model_reasoning_effort=\"low\"",
                "-o",
            ])
            .arg(dir.join("answer"))
            .arg("--output-schema").arg(schema).arg("--")
            .arg(format!("Read-only analysis of Mairon. No external actions. Mark outcome verified only when the requested answer is supported by evidence, otherwise blocked. Goal: {}\nHere is the installed src/engine.rs for offline inspection:\n{}",job["payload"].as_str().ok_or("missing goal")?,include_str!("engine.rs")));
            cmd
        }
        _ => return Err("unknown job".into()),
    };
    cmd.current_dir(root).stdin(Stdio::null());
    let mut run = || -> Result<_, String> {
        let log = dir.join("log");
        let file = fs::File::create(&log).map_err(|e| e.to_string())?;
        cmd.stdout(file.try_clone().map_err(|e| e.to_string())?)
            .stderr(file);
        let mut child = cmd.spawn().map_err(|e| e.to_string())?;
        loop {
            if let Some(status) = child.try_wait().map_err(|e| e.to_string())? {
                return Ok((status, fs::read_to_string(&log).unwrap_or_default()));
            }
            sleep(Duration::from_secs(1));
            if let Ok(response) = link.call(json!({"op":"list"})) {
                if response["jobs"].as_array().is_some_and(|jobs| {
                    jobs.iter()
                        .any(|j| j["id"] == job["id"] && j["status"] == "stop_requested")
                }) {
                    child.kill().map_err(|e| e.to_string())?;
                    child.wait().map_err(|e| e.to_string())?;
                    return Err("cancelled".into());
                }
            }
        }
    };
    let mut result = run()?;
    if job["kind"] == "recovery" && result.0.code() == Some(75) {
        result = run()?;
    }
    let output = if job["kind"] == "agent" {
        answer(&fs::read_to_string(dir.join("answer")).map_err(|_| "Missing agent answer")?)?
    } else {
        result.1
    };
    Ok(
        json!({"exit":result.0.code().unwrap_or(-1),"output":output.chars().take(8192).collect::<String>()}),
    )
}

pub fn serve(state: &Path, host: &str, root: &Path, ssh: Option<&str>) -> Result<i32, String> {
    fs::create_dir_all(state).map_err(|e| e.to_string())?;
    let lock = fs::File::create(state.join("worker.lock")).map_err(|e| e.to_string())?;
    lock.try_lock().map_err(|e| e.to_string())?;
    let link = Link { state, ssh };
    let receipt = state.join("pending-report.json");
    if receipt.exists() {
        let pending: Value =
            serde_json::from_slice(&fs::read(&receipt).map_err(|e| e.to_string())?)
                .map_err(|e| e.to_string())?;
        link.call(pending)?;
        fs::remove_file(&receipt).map_err(|e| e.to_string())?;
    }
    link.call(json!({"op":"reconcile","host":host}))?;
    loop {
        let response = link.call(json!({"op":"claim","host":host,"worker":host}))?;
        let job = &response["job"];
        if job.is_null() {
            sleep(Duration::from_secs(if ssh.is_some() { 15 } else { 2 }));
            continue;
        }
        let report = |status: &str, evidence: Value| {
            link.call(json!({"op":"report","worker":host,"id":job["id"],"status":status,"evidence":evidence}))
        };
        let running = report(
            "running",
            json!({"exit":0,"output":"Accepted by supervisor"}),
        )?;
        if running["job"]["status"] != "running" {
            report(
                "stopped",
                json!({"exit":0,"output":"Cancelled before dispatch"}),
            )?;
            continue;
        }
        let proof =
            execute(&link, root, state, job).unwrap_or_else(|e| json!({"exit":-1,"output":e}));
        let status = if proof["output"] == "cancelled" && proof["exit"] == -1 {
            "stopped"
        } else if proof["exit"] == 0 {
            "complete"
        } else {
            "failed"
        };
        let tmp = state.join("pending.tmp");
        fs::write(
            &tmp,
            json!({"op":"report","worker":host,"id":job["id"],"status":status,"evidence":proof})
                .to_string(),
        )
        .map_err(|e| e.to_string())?;
        fs::rename(tmp, &receipt).map_err(|e| e.to_string())?;
        loop {
            match report(status, proof.clone()) {
                Ok(_) => break,
                Err(e) => {
                    eprintln!("Report pending: {e}");
                    sleep(Duration::from_secs(10));
                }
            }
        }
        fs::remove_file(&receipt).map_err(|e| e.to_string())?;
    }
}

fn answer(data: &str) -> Result<String, String> {
    let response: Value = serde_json::from_str(data).map_err(|_| "Invalid agent response")?;
    let text = response["answer"]
        .as_str()
        .filter(|s| !s.trim().is_empty())
        .ok_or("Empty agent response")?
        .to_owned();
    if response["outcome"] == "verified" {
        Ok(text)
    } else {
        Err(text)
    }
}

#[test]
fn successful_process_can_still_be_blocked() {
    assert!(answer(r#"{"outcome":"blocked","answer":"cannot inspect"}"#).is_err());
    assert!(answer("{}").is_err());
    assert_eq!(
        answer(r#"{"outcome":"verified","answer":"observed"}"#).unwrap(),
        "observed"
    );
}
