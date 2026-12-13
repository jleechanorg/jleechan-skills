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

#[cfg(unix)]
fn spawn_job(command: &mut Command) -> std::io::Result<std::process::Child> {
    use std::os::unix::process::CommandExt;

    // Give every job its own process group so cancellation also reaches
    // Codex, Cargo, and any subprocesses they start.
    command.process_group(0).spawn()
}

#[cfg(unix)]
fn terminate_job(child: &mut std::process::Child) -> std::io::Result<()> {
    use std::{io, thread, time::Instant};

    use libc::kill;
    use libc::{SIGKILL, SIGTERM};

    let group = i32::try_from(child.id())
        .map_err(|_| io::Error::other("job process id exceeds signal range"))?;
    let signal_group = |signal| {
        // The child is started as a new process-group leader. A negative pid
        // targets only that job's group, never the supervisor's own group.
        let result = unsafe { kill(-group, signal) };
        if result == 0 {
            Ok(())
        } else {
            let error = io::Error::last_os_error();
            if error.raw_os_error() == Some(libc::ESRCH) {
                Ok(())
            } else {
                Err(error)
            }
        }
    };

    signal_group(SIGTERM)?;
    let deadline = Instant::now() + Duration::from_millis(500);
    while Instant::now() < deadline {
        // The group can outlive its leader. Keep checking the group instead
        // of treating an exited direct child as proof that every descendant
        // has stopped.
        let result = unsafe { kill(-group, 0) };
        if result != 0 && io::Error::last_os_error().raw_os_error() == Some(libc::ESRCH) {
            child.wait()?;
            return Ok(());
        }
        thread::sleep(Duration::from_millis(10));
    }
    // Send KILL even if the direct child exited after TERM. Descendants may
    // ignore TERM and remain in the process group.
    signal_group(SIGKILL)?;
    if child.try_wait()?.is_none() {
        child.wait()?;
    }
    Ok(())
}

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
                r#""$HOME/.local/share/mairon/bin/mairon" queue "$HOME/.local/state/mairon""#,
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

fn job_dir(state: &Path, job: &Value) -> std::path::PathBuf {
    state.join(format!(
        "{:x}",
        Sha256::digest(job["id"].to_string().as_bytes())
    ))
}

#[derive(Debug, PartialEq)]
enum ExecutionOutcome {
    Complete { exit: i32, output: String },
    Failed { exit: Option<i32>, output: String },
    Blocked { output: String },
    Cancelled,
}

impl ExecutionOutcome {
    fn evidence(&self) -> Value {
        match self {
            Self::Complete { exit, output } => {
                json!({"outcome":"complete","exit":exit,"output":output})
            }
            Self::Failed { exit, output } => {
                json!({"outcome":"failed","exit":exit,"output":output})
            }
            Self::Blocked { output } => json!({"outcome":"blocked","exit":null,"output":output}),
            Self::Cancelled => {
                json!({"outcome":"cancelled","exit":null,"output":"Job process group terminated after stop request"})
            }
        }
    }
}

fn report_status(outcome: &ExecutionOutcome) -> &'static str {
    match outcome {
        ExecutionOutcome::Cancelled => "stopped",
        ExecutionOutcome::Complete { .. } => "complete",
        ExecutionOutcome::Failed { .. } | ExecutionOutcome::Blocked { .. } => "failed",
    }
}

fn execute(
    link: &Link,
    root: &Path,
    state: &Path,
    job: &Value,
) -> Result<ExecutionOutcome, String> {
    let dir = job_dir(state, job);
    if job["kind"] == "recovery" && dir.exists() {
        if !crate::recovery::resumable(&dir) {
            return Err("uncertain recovery checkpoint".into());
        }
    } else {
        fs::create_dir(&dir).map_err(|e| e.to_string())?;
    }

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
        Some("agent") if job["grant"]["local_patch"].is_object() => {
            crate::proposal::request(&dir, job)?
        }
        Some("agent") => {
            let schema = dir.join("schema.json");
            crate::storage::write(&schema, json!({"type":"object","properties":{"outcome":{"type":"string","enum":["verified","blocked"]},"answer":{"type":"string"}},"required":["outcome","answer"],"additionalProperties":false}).to_string().as_bytes())?;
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
            .arg(format!("Read-only analysis of Mairon. No external actions. Mark outcome verified only when the requested answer is supported by evidence, otherwise blocked. Goal: {}\nHere is the installed src/recovery/mod.rs for offline inspection:\n{}",job["payload"].as_str().ok_or("missing goal")?,include_str!("recovery/mod.rs")));
            cmd
        }
        _ => return Err("unknown job".into()),
    };
    cmd.current_dir(root).stdin(Stdio::null());
    let mut run = || -> Result<(Option<std::process::ExitStatus>, String, bool), String> {
        let log = dir.join("log");
        let file = fs::File::create(&log).map_err(|e| e.to_string())?;
        cmd.stdout(file.try_clone().map_err(|e| e.to_string())?)
            .stderr(file);
        let mut child = spawn_job(&mut cmd).map_err(|e| e.to_string())?;
        loop {
            if let Some(status) = child.try_wait().map_err(|e| e.to_string())? {
                return Ok((
                    Some(status),
                    fs::read_to_string(&log).unwrap_or_default(),
                    false,
                ));
            }
            sleep(Duration::from_secs(1));
            if let Ok(response) = link.call(json!({"op":"list"})) {
                if response["jobs"].as_array().is_some_and(|jobs| {
                    jobs.iter()
                        .any(|j| j["id"] == job["id"] && j["status"] == "stop_requested")
                }) {
                    terminate_job(&mut child).map_err(|e| e.to_string())?;
                    return Ok((None, String::new(), true));
                }
            }
        }
    };
    let mut result = run()?;
    if job["kind"] == "recovery" && result.0.as_ref().and_then(|status| status.code()) == Some(75) {
        result = run()?;
    }
    if result.2 {
        return Ok(ExecutionOutcome::Cancelled);
    }
    let output = if let Some(source) = job["grant"]["local_patch"]["source"].as_str() {
        crate::proposal::save(&dir, source, &result.1)?
    } else if job["kind"] == "agent" {
        match answer(&fs::read_to_string(dir.join("answer")).map_err(|_| "Missing agent answer")?)?
        {
            ExecutionOutcome::Complete { output, .. } => output,
            ExecutionOutcome::Blocked { output } => {
                return Ok(ExecutionOutcome::Blocked { output })
            }
            other => return Ok(other),
        }
    } else {
        result.1
    };
    let output: String = output.chars().take(8192).collect();
    match result.0.and_then(|status| status.code()) {
        Some(0) => Ok(ExecutionOutcome::Complete { exit: 0, output }),
        Some(exit) => Ok(ExecutionOutcome::Failed {
            exit: Some(exit),
            output,
        }),
        None => Ok(ExecutionOutcome::Failed { exit: None, output }),
    }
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
    let inventory = link.call(json!({"op":"list"}))?;
    let resume: Vec<_> = inventory["jobs"]
        .as_array()
        .ok_or("invalid queue")?
        .iter()
        .filter(|job| {
            job["host"] == host
                && job["worker"] == host
                && job["status"] == "running"
                && job["kind"] == "recovery"
                && crate::recovery::resumable(&job_dir(state, job))
        })
        .map(|job| &job["id"])
        .collect();
    link.call(json!({"op":"reconcile","host":host,"worker":host,"resume":resume}))?;

    loop {
        let response = link.call(json!({"op":"claim","host":host,"worker":host}))?;
        let job = &response["job"];
        if job.is_null() {
            sleep(Duration::from_secs(if ssh.is_some() { 15 } else { 2 }));
            continue;
        }
        let report = |status: &str, evidence: Value| {
            link.call(json!({"op":"report","worker":host,"id":job["id"],"generation":job["generation"].as_u64().unwrap_or(0),"status":status,"evidence":evidence}))
        };
        let running = report(
            "running",
            json!({"exit":0,"output":"Accepted by supervisor"}),
        )?;
        if running["job"]["status"] == "queued" {
            continue;
        }
        if running["job"]["status"] == "stop_requested" {
            report(
                "stopped",
                json!({"outcome":"cancelled","exit":null,"output":"Stop arrived before process dispatch"}),
            )?;
            continue;
        }
        if running["job"]["status"] != "running" {
            continue;
        }
        let outcome =
            execute(&link, root, state, job).unwrap_or_else(|e| ExecutionOutcome::Failed {
                exit: None,
                output: e,
            });
        let status = report_status(&outcome);
        let proof = outcome.evidence();
        let report_bytes = json!({"op":"report","worker":host,"id":job["id"],"generation":job["generation"].as_u64().unwrap_or(0),"status":status,"evidence":proof}).to_string();
        crate::storage::write(&receipt, report_bytes.as_bytes())?;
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

fn answer(data: &str) -> Result<ExecutionOutcome, String> {
    let response: Value = serde_json::from_str(data).map_err(|_| "Invalid agent response")?;
    let text = response["answer"]
        .as_str()
        .filter(|s| !s.trim().is_empty())
        .ok_or("Empty agent response")?
        .to_owned();
    if response["outcome"] == "verified" {
        Ok(ExecutionOutcome::Complete {
            exit: 0,
            output: text,
        })
    } else {
        Ok(ExecutionOutcome::Blocked { output: text })
    }
}

#[test]
fn successful_process_can_still_be_blocked() {
    assert_eq!(
        answer(r#"{"outcome":"blocked","answer":"cancelled by policy"}"#).unwrap(),
        ExecutionOutcome::Blocked {
            output: "cancelled by policy".into()
        }
    );
    let blocked = answer(r#"{"outcome":"blocked","answer":"cancelled by policy"}"#).unwrap();
    assert_eq!(report_status(&blocked), "failed");
    assert!(answer("{}").is_err());
    let complete = answer(r#"{"outcome":"verified","answer":"observed"}"#).unwrap();
    assert_eq!(report_status(&complete), "complete");
    assert_eq!(report_status(&ExecutionOutcome::Cancelled), "stopped");
    assert_eq!(
        report_status(&ExecutionOutcome::Failed {
            exit: Some(1),
            output: "cancelled".into()
        }),
        "failed"
    );
}

#[cfg(unix)]
#[test]
fn cancellation_stops_the_entire_job_process_group() {
    use std::{
        fs,
        process::Command,
        thread,
        time::{Duration, Instant},
    };

    use libc::kill;

    let directory = std::env::temp_dir().join(format!(
        "mairon-worker-cancel-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    fs::create_dir(&directory).unwrap();
    let pid_path = directory.join("descendant.pid");
    let mut command = Command::new("sh");
    command
        .arg("-c")
        .arg(r#"sh -c 'trap "" TERM; echo $$ > "$1"; while :; do sleep 1; done' mairon-child "$1" & wait"#)
        .arg("mairon-test")
        .arg(&pid_path);
    let mut child = spawn_job(&mut command).unwrap();

    let deadline = Instant::now() + Duration::from_secs(3);
    let descendant = loop {
        if let Ok(pid) = fs::read_to_string(&pid_path) {
            if let Ok(pid) = pid.trim().parse::<i32>() {
                break pid;
            }
        }
        assert!(
            Instant::now() < deadline,
            "job did not start its descendant"
        );
        thread::sleep(Duration::from_millis(10));
    };

    terminate_job(&mut child).unwrap();
    let deadline = Instant::now() + Duration::from_secs(3);
    loop {
        let alive = unsafe { kill(descendant, 0) } == 0;
        if !alive {
            break;
        }
        assert!(
            Instant::now() < deadline,
            "job descendant survived cancellation"
        );
        thread::sleep(Duration::from_millis(10));
    }
    fs::remove_dir_all(directory).unwrap();
}
