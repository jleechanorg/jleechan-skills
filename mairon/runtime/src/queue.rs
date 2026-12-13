//! Crash-safe, single-file Mairon queue. All transitions run under an OS lock.
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    fs::{self, File, OpenOptions},
    io::{Read, Write},
    path::Path,
    time::{SystemTime, UNIX_EPOCH},
};

fn now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}
fn err(s: impl Into<String>) -> String {
    s.into()
}
fn host(v: &Value) -> Result<&str, String> {
    match v.as_str() {
        Some("mac") => Ok("mac"),
        Some("linux") => Ok("linux"),
        _ => Err(err("host must be mac or linux")),
    }
}
fn record<'a>(db: &'a mut Value, id: &str) -> Result<&'a mut Value, String> {
    db["jobs"]
        .as_array_mut()
        .and_then(|jobs| jobs.iter_mut().find(|j| j["id"] == id))
        .ok_or_else(|| err("unknown job id"))
}
fn persist(dir: &Path, db: &Value) -> Result<(), String> {
    let tmp = dir.join(format!("queue.{}.tmp", std::process::id()));
    let bytes = serde_json::to_vec(db).map_err(|e| e.to_string())?;
    let mut f = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&tmp)
        .map_err(|e| e.to_string())?;
    f.write_all(&bytes)
        .and_then(|_| f.sync_all())
        .map_err(|e| e.to_string())?;
    fs::rename(&tmp, dir.join("queue.json")).map_err(|e| e.to_string())?;
    File::open(dir)
        .and_then(|f| f.sync_all())
        .map_err(|e| e.to_string())?;
    Ok(())
}

/// Request one atomic queue operation. Supported operations are submit, list, stop, claim and report.
pub fn request(dir: &Path, input: Value) -> Result<Value, String> {
    fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    let lock_path = dir.join("queue.lock");
    let lock = OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .open(lock_path)
        .map_err(|e| e.to_string())?;
    lock.lock().map_err(|e| e.to_string())?;
    let path = dir.join("queue.json");
    let mut db = if path.exists() {
        let mut b = Vec::new();
        File::open(&path)
            .and_then(|mut f| f.read_to_end(&mut b))
            .map_err(|e| e.to_string())?;
        serde_json::from_slice(&b).map_err(|e| e.to_string())?
    } else {
        json!({"version":1,"jobs":[]})
    };
    let mut changed = false;
    let op = input["op"].as_str().ok_or_else(|| err("op required"))?;
    let result = match op {
        "submit" => {
            let id = input["id"]
                .as_str()
                .filter(|s| !s.is_empty())
                .ok_or_else(|| err("id required"))?;
            let kind = input["kind"]
                .as_str()
                .filter(|s| matches!(*s, "check" | "recovery" | "agent"))
                .ok_or_else(|| err("unsupported kind"))?;
            let h = host(&input["host"])?;
            let payload = input["payload"]
                .as_str()
                .filter(|s| !s.trim().is_empty())
                .ok_or_else(|| err("payload required"))?;
            let jobs = db["jobs"]
                .as_array_mut()
                .ok_or_else(|| err("invalid queue"))?;
            if let Some(existing) = jobs.iter().find(|j| j["id"] == id) {
                if existing["kind"] != kind
                    || existing["host"] != h
                    || existing["payload"] != payload
                {
                    return Err(err("job id already used with different request"));
                }
                json!({"job":existing})
            } else {
                let job = json!({"id":id,"kind":kind,"host":h,"payload":payload,"status":"queued","worker":null,"evidence":[],"updated_at":now()});
                jobs.push(job.clone());
                changed = true;
                json!({"job":job})
            }
        }
        "list" => json!({"jobs":db["jobs"].as_array().ok_or_else(||err("invalid queue"))?}),
        "reconcile" => {
            let h = host(&input["host"])?;
            let mut ids = Vec::new();
            if let Some(jobs) = db["jobs"].as_array_mut() {
                for j in jobs {
                    if j["host"] == h
                        && matches!(
                            j["status"].as_str(),
                            Some("claimed" | "running" | "stop_requested")
                        )
                    {
                        // A claim precedes dispatch. A running exercise additionally
                        // needs the owning worker's verified checkpoint (F2147).
                        let owner = input["worker"] == h && j["worker"] == h;
                        let resume = j["status"] == "running"
                            && j["kind"] == "recovery"
                            && input["resume"]
                                .as_array()
                                .is_some_and(|ids| ids.contains(&j["id"]));
                        if owner && (j["status"] == "claimed" || resume) {
                            j["status"] = json!("queued");
                            j["worker"] = Value::Null;
                        } else {
                            j["status"] = json!("reconcile");
                            ids.push(j["id"].clone());
                        }

                        j["updated_at"] = json!(now());
                        changed = true;
                    }
                }
            }
            json!({"reconciled":ids})
        }
        "stop" => {
            let id = input["id"].as_str().ok_or_else(|| err("id required"))?;
            let j = record(&mut db, id)?;
            match j["status"].as_str() {
                Some("queued" | "reconcile") => j["status"] = "stopped".into(),
                Some("claimed" | "running") => j["status"] = "stop_requested".into(),
                Some("complete" | "failed" | "stopped" | "stop_requested") => {}
                _ => return Err(err("invalid status")),
            }
            j["updated_at"] = json!(now());
            changed = true;
            json!({"job":j})
        }
        "claim" => {
            let h = host(&input["host"])?;
            let worker = input["worker"]
                .as_str()
                .filter(|s| !s.is_empty())
                .ok_or_else(|| err("worker required"))?;
            let jobs = db["jobs"]
                .as_array_mut()
                .ok_or_else(|| err("invalid queue"))?;
            if let Some(j) = jobs
                .iter_mut()
                .find(|j| j["host"] == h && j["status"] == "queued")
            {
                j["status"] = json!("claimed");
                j["worker"] = json!(worker);
                j["updated_at"] = json!(now());
                changed = true;
                json!({"job":j})
            } else {
                json!({"job":null})
            }
        }
        "report" => {
            let id = input["id"].as_str().ok_or_else(|| err("id required"))?;
            let worker = input["worker"]
                .as_str()
                .ok_or_else(|| err("worker required"))?;
            let status = input["status"]
                .as_str()
                .filter(|s| matches!(*s, "running" | "complete" | "failed" | "stopped"))
                .ok_or_else(|| err("unsupported report status"))?;
            let evidence = input.get("evidence").cloned().unwrap_or(Value::Null);
            let digest = format!(
                "{:x}",
                Sha256::digest(serde_json::to_vec(&evidence).map_err(|e| e.to_string())?)
            );
            let j = record(&mut db, id)?;
            if j["worker"] != worker {
                return Err(err("worker does not own job"));
            }
            if j["status"] == status
                && j["evidence"]
                    .as_array()
                    .and_then(|items| items.last())
                    .is_some_and(|last| last["sha256"] == digest)
            {
                return Ok(json!({"job":j}));
            }
            if j["status"] == "stop_requested" {
                if status == "stopped" {
                    j["status"] = json!("stopped");
                } else if status == "running" {
                    j["status"] = json!("stop_requested");
                } else {
                    j["status"] = json!(status);
                }
            } else if j["status"] != "claimed" && j["status"] != "running" {
                return Err(err("job requires reconciliation before report"));
            } else {
                j["status"] = json!(status);
            }
            j["evidence"]
                .as_array_mut()
                .ok_or_else(|| err("invalid evidence"))?
                .push(json!({"sha256":digest,"value":evidence,"at":now()}));
            j["updated_at"] = json!(now());
            changed = true;
            json!({"job":j})
        }
        _ => return Err(err("unsupported operation")),
    };
    if changed {
        persist(dir, &db)?;
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    fn dir() -> std::path::PathBuf {
        let p = std::env::temp_dir().join(format!(
            "mairon-queue-{}-{}",
            std::process::id(),
            std::thread::current().name().unwrap()
        ));
        fs::create_dir(&p).unwrap();
        p
    }
    fn submit(id: &str) -> Value {
        json!({"op":"submit","id":id,"kind":"recovery","host":"linux","payload":"repair test"})
    }
    #[test]
    fn dedup_claim_report_and_evidence_are_durable() {
        let d = dir();
        let a = request(&d, submit("a")).unwrap();
        assert_eq!(a["job"]["status"], "queued");
        assert_eq!(request(&d, submit("a")).unwrap()["job"]["id"], "a");
        let c = request(&d, json!({"op":"claim","host":"linux","worker":"ubuntu"})).unwrap();
        assert_eq!(c["job"]["status"], "claimed");
        assert!(request(
            &d,
            json!({"op":"report","id":"a","worker":"other","status":"complete"})
        )
        .is_err());
        let r=request(&d,json!({"op":"report","id":"a","worker":"ubuntu","status":"complete","evidence":{"exit":0}})).unwrap();
        assert_eq!(r["job"]["status"], "complete");
        assert_eq!(
            r["job"]["evidence"][0]["sha256"].as_str().unwrap().len(),
            64
        );
        assert_eq!(
            request(&d, json!({"op":"list"})).unwrap()["jobs"][0]["status"],
            "complete"
        );
    }
    #[test]
    fn stop_and_startup_reconcile_never_requeue_uncertain_work() {
        let d = dir();
        request(&d, submit("a")).unwrap();
        request(&d, json!({"op":"claim","host":"linux","worker":"ubuntu"})).unwrap();
        assert_eq!(
            request(&d, json!({"op":"stop","id":"a"})).unwrap()["job"]["status"],
            "stop_requested"
        );
        assert_eq!(
            request(&d, json!({"op":"reconcile","host":"linux"})).unwrap()["reconciled"][0],
            "a"
        );
        assert_eq!(
            request(&d, json!({"op":"claim","host":"linux","worker":"ubuntu"})).unwrap()["job"],
            Value::Null
        );
    }
    #[test]
    fn restart_only_resumes_unstarted_claims_or_verified_exercises() {
        let d = dir();
        for id in ["agent", "damaged", "stopping", "claimed"] {
            let mut job = submit(id);
            if id == "agent" {
                job["kind"] = json!("agent");
            }
            request(&d, job).unwrap();
            request(&d, json!({"op":"claim","host":"linux","worker":"linux"})).unwrap();
            if id != "claimed" {
                request(
                    &d,
                    json!({"op":"report","id":id,"worker":"linux","status":"running"}),
                )
                .unwrap();
            }
        }
        for _ in 0..2 {
            request(&d, json!({"op":"stop","id":"stopping"})).unwrap();
        }
        let result = request(
            &d,
            json!({"op":"reconcile","host":"linux","worker":"linux","resume":["agent","stopping"]}),
        )
        .unwrap();
        assert_eq!(
            result["reconciled"],
            json!(["agent", "damaged", "stopping"])
        );
        let claim = json!({"op":"claim","host":"linux","worker":"linux"});
        assert_eq!(request(&d, claim.clone()).unwrap()["job"]["id"], "claimed");
        assert_eq!(request(&d, claim).unwrap()["job"], Value::Null);
        fs::remove_dir_all(d).unwrap();
    }
    #[test]
    fn rejects_unsupported_host_and_kind() {
        let d = dir();
        let mut x = submit("x");
        x["host"] = json!("mars");
        assert!(request(&d, x).is_err());
        let mut x = submit("y");
        x["kind"] = json!("merge");
        assert!(request(&d, x).is_err());
    }
}
