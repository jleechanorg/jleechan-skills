use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::fs::File;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::Path;
use std::process::Command;
use std::time::{SystemTime, UNIX_EPOCH};

const STAGES: [&str; 3] = ["baseline", "diagnose", "recover"];

#[derive(Debug, Serialize, Deserialize)]
struct Receipt {
    stage: String,
    started_ms: u128,
    finished_ms: u128,
    exit_code: i32,
    stdout: String,
    stderr: String,
    output_sha256: String,
}
#[derive(Debug, Serialize, Deserialize)]
struct State {
    status: String,
    next: usize,
    restart_used: bool,
    pending: Option<(String, u128)>,
    receipts: Vec<Receipt>,
}
impl Default for State {
    fn default() -> Self {
        Self {
            status: "ready".into(),
            next: 0,
            restart_used: false,
            pending: None,
            receipts: vec![],
        }
    }
}
fn now() -> Result<u128, String> {
    Ok(SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|e| e.to_string())?
        .as_millis())
}
fn hash(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}
fn persist(path: &Path, state: &State) -> Result<(), String> {
    let bytes = serde_json::to_vec_pretty(state).map_err(|e| e.to_string())?;
    let tmp = path.with_extension("json.tmp");
    let mut f = OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(true)
        .open(&tmp)
        .map_err(|e| e.to_string())?;
    f.write_all(&bytes)
        .and_then(|_| f.sync_all())
        .map_err(|e| e.to_string())?;
    fs::rename(tmp, path).map_err(|e| e.to_string())?;
    std::fs::File::open(path.parent().ok_or("state path has no parent")?)
        .and_then(|d| d.sync_all())
        .map_err(|e| e.to_string())
}

fn lock(path: &Path) -> Result<File, String> {
    let p = path.join("supervisor.lock");
    let f = OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .open(&p)
        .map_err(|e| e.to_string())?;
    f.try_lock()
        .map_err(|e| format!("supervisor already active or lock unavailable: {e}"))?;
    Ok(f)
}
pub fn run(dir: &Path) -> Result<i32, String> {
    fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    let _guard = lock(dir)?;
    let file = dir.join("supervisor-state.json");
    let mut state: State = if file.exists() {
        serde_json::from_slice(&fs::read(&file).map_err(|e| e.to_string())?)
            .map_err(|e| format!("invalid state: {e}"))?
    } else {
        State::default()
    };
    if state.next != state.receipts.len() || state.next > STAGES.len() {
        return Err("state stage cursor does not match its receipts".into());
    }
    for (index, receipt) in state.receipts.iter().enumerate() {
        if receipt.stage != STAGES[index]
            || hash(receipt.stdout.as_bytes()) != receipt.output_sha256
        {
            return Err("persisted receipt failed integrity validation".into());
        }
    }
    loop {
        if state.pending.is_some() {
            return Err("ambiguous prior intent; reconcile before retry".into());
        }
        if state.status == "complete" {
            println!(
                "{}",
                serde_json::to_string(&state).map_err(|e| e.to_string())?
            );
            return Ok(0);
        }
        if state.status == "failed" {
            return Ok(1);
        }
        if state.next >= STAGES.len() {
            state.status = "complete".into();
            persist(&file, &state)?;
            continue;
        }
        let stage = STAGES[state.next];
        let started = now()?;
        state.pending = Some((stage.into(), started));
        state.status = "running".into();
        persist(&file, &state)?;
        let exe = std::env::current_exe().map_err(|e| e.to_string())?;
        let out = Command::new(exe)
            .arg("exercise")
            .arg(dir)
            .arg(stage)
            .output()
            .map_err(|e| format!("ambiguous stage result: {e}"))?;
        let code = out.status.code().ok_or("ambiguous signal termination")?;
        let stdout = String::from_utf8_lossy(&out.stdout).into_owned();
        let stderr = String::from_utf8_lossy(&out.stderr).into_owned();
        let rec = Receipt {
            stage: stage.into(),
            started_ms: started,
            finished_ms: now()?,
            exit_code: code,
            output_sha256: hash(&out.stdout),
            stdout,
            stderr,
        };
        let expected = if stage == "baseline" { 1 } else { 0 };
        state.pending = None;
        state.next += 1;
        if code != expected
            || serde_json::from_str::<serde_json::Value>(&rec.stdout)
                .map_or(true, |v| v["stage"] != stage)
        {
            state.status = "failed".into();
            println!("{}", rec.stdout.trim());
            state.receipts.push(rec);
            persist(&file, &state)?;
            return Ok(1);
        }
        println!("{}", rec.stdout.trim());
        state.receipts.push(rec);
        state.status = "ready".into();
        if stage == "baseline" && !state.restart_used {
            state.restart_used = true;
            persist(&file, &state)?;
            return Ok(75);
        }
        persist(&file, &state)?;
        if stage == "recover" {
            state.status = "complete".into();
            persist(&file, &state)?;
            continue;
        }
    }
}
