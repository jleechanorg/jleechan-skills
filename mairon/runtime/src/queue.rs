//! Crash-safe, single-file Mairon queue. All transitions run under an OS lock.
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    fs::{self, File, OpenOptions},
    io::Read,
    path::Path,
    time::{SystemTime, UNIX_EPOCH},
};

fn now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}
fn submitted_host(job: &Value) -> Option<&str> {
    if let Some(original) = job["submitted_host"].as_str() {
        return Some(original);
    }
    // Legacy handoffs always switched between the two hosts once per generation.
    let current = job["host"].as_str()?;
    match (current, job["generation"].as_u64().unwrap_or(0) % 2) {
        ("mac", 1) => Some("linux"),
        ("linux", 1) => Some("mac"),
        _ => Some(current),
    }
}

fn authorized(job: &Value) -> bool {
    job["grant"]["remaining"] == 1
        && job["grant"]["expires"]
            .as_u64()
            .is_some_and(|expiry| expiry > now())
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

fn project_proposal(job: &mut Value) {
    if crate::proposal::is_local_proposal(job) {
        job["proposal"] = json!(true);
    } else if let Some(fields) = job.as_object_mut() {
        fields.remove("proposal");
    }
}

fn project_proposals(response: &mut Value) {
    if let Some(job) = response.get_mut("job") {
        project_proposal(job);
    }
    if let Some(jobs) = response.get_mut("jobs").and_then(Value::as_array_mut) {
        for job in jobs {
            project_proposal(job);
        }
    }
}

/// Queue operations run under one lock. The gateway exposes only a subset.
pub fn request(dir: &Path, input: Value) -> Result<Value, String> {
    let mut result = transact(dir, input)?;
    project_proposals(&mut result);
    Ok(result)
}

fn transact(dir: &Path, mut input: Value) -> Result<Value, String> {
    fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    let lock_path = dir.join("queue.lock");
    let lock = OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .open(lock_path)
        .map_err(|e| e.to_string())?;
    lock.lock().map_err(|e| e.to_string())?;
    crate::decision_binding::resolve(dir, &mut input)?;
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
        "decision-intake" | "decision-list" | "decision-answer" | "decision-source-readback" => {
            let (result, mutated) = crate::decision::apply(&mut db, &input, now())?;
            changed = mutated;
            result
        }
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
                    || submitted_host(existing) != Some(h)
                    || existing["payload"] != payload
                {
                    return Err(err("job id already used with different request"));
                }
                json!({"job":existing})
            } else {
                let job = json!({"id":id,"kind":kind,"host":h,"generation":0,"payload":payload,"status":"queued","worker":null,"evidence":[],"updated_at":now()});
                jobs.push(job.clone());
                changed = true;
                json!({"job":job})
            }
        }
        "list" => json!({"jobs":db["jobs"].as_array().ok_or_else(||err("invalid queue"))?}),
        // F2147 cleanup: local queue owner alone grants agent calls and transfers
        // unstarted work. Neither operation is exposed by the bearer gateway.
        "grant" | "handoff" => {
            let id = input["id"].as_str().ok_or("id required")?;
            let j = record(&mut db, id)?;
            let generation = j["generation"].as_u64().unwrap_or(0);
            if input["generation"].as_u64() != Some(generation)
                || input["host"] != j["host"]
                || j["status"] != "queued"
                || j["evidence"].as_array().is_none_or(|a| !a.is_empty())
            {
                return Err(err("expected current owner and unstarted job"));
            }
            if op == "handoff" {
                let target = host(&input["target"])?;
                if target == j["host"] {
                    return Err(err("already assigned"));
                }
                j["submitted_host"] = json!(submitted_host(j));
                j["host"] = json!(target);
                j["generation"] = json!(generation.checked_add(1).ok_or("generation overflow")?);
                j["grant"] = Value::Null;
            } else {
                let expires = input["expires"]
                    .as_u64()
                    .filter(|t| *t > now())
                    .ok_or("future expiry required")?;
                if j["kind"] != "agent"
                    || input["payload"] != j["payload"]
                    || input["calls"].as_u64() != Some(1)
                {
                    return Err(err("grant requires exact agent goal and one invocation"));
                }
                j["grant"] = json!({"expires":expires,"remaining":1});
                if let Some(spec) = input.get("local_patch") {
                    if !spec["port"]
                        .as_u64()
                        .is_some_and(|p| (1..=65535).contains(&p))
                        || !spec["model"].is_string()
                        || !spec["source"].is_string()
                    {
                        return Err(err("invalid local patch scope"));
                    }
                    j["grant"]["local_patch"] = spec.clone();
                }
            }
            changed = true;
            j["updated_at"] = json!(now());
            json!({"job":j})
        }
        "verify" => {
            let id = input["id"].as_str().ok_or("id required")?;
            let verification = input.get("verification").ok_or("verification required")?;
            let job = record(&mut db, id)?;
            if job["kind"] != "agent"
                || !crate::proposal::is_local_proposal(job)
                || job["grant"]["remaining"] != 0
                || job["status"] != "complete"
            {
                return Err(err(
                    "verification requires a completed, consumed local proposal",
                ));
            }
            crate::proposal::check_receipt(job, verification)?;
            if let Some(existing) = job.get("verification") {
                if existing == verification {
                    json!({"job":job})
                } else {
                    return Err(err("verification receipt is immutable"));
                }
            } else {
                job["verification"] = verification.clone();
                job["updated_at"] = json!(now());
                changed = true;
                json!({"job":job})
            }
        }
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
        // Operator-imported status is display only. It cannot supply work or execution evidence.
        "instinct-note" => {
            let line = input["line"].as_str().ok_or("missing status line")?;
            let (id, text) = line
                .strip_prefix("MAIRON ")
                .and_then(|rest| rest.split_once(" | "))
                .ok_or("expected MAIRON work-id | message")?;
            if text.trim().is_empty() || line.contains(['\n', '\r']) {
                return Err(err("expected one nonempty status line"));
            }
            let job = record(&mut db, id)?;
            if job["instinct_note"] != text {
                job["instinct_note"] = json!(text);
                changed = true;
            }
            json!({"id":id,"changed":changed})
        }
        "stop" => {
            let id = input["id"].as_str().ok_or_else(|| err("id required"))?;
            let j = record(&mut db, id)?;
            match j["status"].as_str() {
                Some("queued") => j["status"] = "stopped".into(),
                Some("claimed" | "running") => j["status"] = "stop_requested".into(),
                Some("complete" | "failed" | "stopped" | "stop_requested" | "reconcile") => {
                    return Ok(json!({"job":j}));
                }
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
            if let Some(j) = jobs.iter_mut().find(|j| {
                j["host"] == h && j["status"] == "queued" && (j["kind"] != "agent" || authorized(j))
            }) {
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
            if j["generation"].as_u64().unwrap_or(0) != input["generation"].as_u64().unwrap_or(0) {
                return Err(err("stale worker generation"));
            }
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
            if j["kind"] == "agent" && j["status"] == "claimed" && status == "running" {
                if !authorized(j) {
                    j["status"] = json!("queued");
                    j["worker"] = Value::Null;
                    let result = json!({"job":j});
                    crate::storage::write(
                        &path,
                        &serde_json::to_vec(&db).map_err(|e| e.to_string())?,
                    )?;
                    return Ok(result);
                }
                j["grant"]["remaining"] = json!(0);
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
        crate::storage::write(&path, &serde_json::to_vec(&db).map_err(|e| e.to_string())?)?;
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
            request(&d, json!({"op":"stop","id":"a"})).unwrap()["job"]["status"],
            "reconcile"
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
            if id == "agent" {
                request(&d,json!({"op":"grant","id":id,"host":"linux","payload":"repair test","generation":0,"calls":1,"expires":now()+60})).unwrap();
            }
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
    fn retry_after_handoff_returns_current_job_without_changing_owner() {
        let d = dir();
        let job = submit("retry");
        request(&d, job.clone()).unwrap();
        let moved = request(
            &d,
            json!({"op":"handoff","id":"retry","generation":0,"host":"linux","target":"mac"}),
        )
        .unwrap();
        assert_eq!(request(&d, job.clone()).unwrap(), moved);
        let mut conflict = job.clone();
        conflict["host"] = json!("mac");
        assert!(request(&d, conflict).is_err());
        let jobs = request(&d, json!({"op":"list"})).unwrap();
        assert_eq!(jobs["jobs"].as_array().unwrap().len(), 1);
        assert_eq!(jobs["jobs"][0]["host"], "mac");
        fs::remove_dir_all(d).unwrap();
    }
    #[test]
    fn repeated_stop_preserves_the_last_real_transition() {
        let d = dir();
        request(&d, submit("retry-stop")).unwrap();
        let stop = json!({"op":"stop","id":"retry-stop"});
        let first = request(&d, stop.clone()).unwrap();
        assert_eq!(first["job"]["status"], "stopped");
        let path = d.join("queue.json");
        let mut db: Value = serde_json::from_slice(&fs::read(&path).unwrap()).unwrap();
        db["jobs"][0]["updated_at"] = json!(1);
        let previous = serde_json::to_vec(&db).unwrap();
        fs::write(&path, &previous).unwrap();
        assert_eq!(request(&d, stop).unwrap()["job"], db["jobs"][0]);
        assert_eq!(fs::read(path).unwrap(), previous);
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

    #[test]
    fn verification_is_bound_immutable_and_idempotent() {
        let d = dir();
        request(
            &d,
            json!({"op":"submit","id":"verified","kind":"agent","host":"mac","payload":"fix"}),
        )
        .unwrap();
        let source = "def f():\n    return 1\n";
        request(&d, json!({"op":"grant","id":"verified","host":"mac","generation":0,"payload":"fix","calls":1,"expires":now()+60,"local_patch":{"port":11434,"model":"local","source":source}})).unwrap();
        assert_eq!(
            request(&d, json!({"op":"list"})).unwrap()["jobs"][0]["proposal"],
            true
        );
        request(&d, json!({"op":"claim","host":"mac","worker":"mac"})).unwrap();
        request(
            &d,
            json!({"op":"report","id":"verified","worker":"mac","status":"running","generation":0}),
        )
        .unwrap();
        let replacement = "def f():\n    return 2\n";
        let report = request(&d, json!({"op":"report","id":"verified","worker":"mac","status":"complete","generation":0,"evidence":{"exit":0,"output":format!("{}{replacement}", crate::proposal::OUTPUT_PREFIX)}})).unwrap();
        let evidence = report["job"]["evidence"][1]["sha256"].as_str().unwrap();
        let hash = |bytes: &[u8]| format!("{:x}", Sha256::digest(bytes));
        let revision = "a".repeat(40);
        let receipt = json!({"outcome":"verified","evidence_sha256":evidence,"source_sha256":hash(source.as_bytes()),"candidate_sha256":hash(replacement.as_bytes()),"regression_sha256":hash(b"regression"),"revision":revision,"summary":"candidate passes regression"});
        let mut sha256_revision = receipt.clone();
        sha256_revision["revision"] = json!("b".repeat(64));
        assert!(crate::proposal::check_receipt(&report["job"], &sha256_revision).is_ok());
        let queue_path = d.join("queue.json");
        let mut stored: Value = serde_json::from_slice(&fs::read(&queue_path).unwrap()).unwrap();
        stored["jobs"][0]
            .as_object_mut()
            .unwrap()
            .remove("proposal");
        fs::write(&queue_path, serde_json::to_vec(&stored).unwrap()).unwrap();
        for (key, value) in [
            ("candidate_sha256", json!(hash(b"forged"))),
            ("source_sha256", json!(hash(b"wrong source"))),
            ("evidence_sha256", json!(hash(b"other report"))),
            ("revision", json!("not-a-commit")),
            ("revision", json!("c".repeat(39))),
            ("revision", json!("c".repeat(41))),
            ("revision", json!("c".repeat(63))),
            ("trusted", json!(true)),
            ("outcome", json!("complete")),
        ] {
            let mut forged = receipt.clone();
            forged[key] = value;
            assert!(request(
                &d,
                json!({"op":"verify","id":"verified","verification":forged})
            )
            .is_err());
        }
        let first = request(
            &d,
            json!({"op":"verify","id":"verified","verification":receipt}),
        )
        .unwrap();
        assert_eq!(first["job"]["verification"]["outcome"], "verified");
        let before = fs::read(d.join("queue.json")).unwrap();
        let duplicate = request(
            &d,
            json!({"op":"verify","id":"verified","verification":first["job"]["verification"]}),
        )
        .unwrap();
        assert_eq!(
            duplicate["job"]["verification"],
            first["job"]["verification"]
        );
        assert_eq!(fs::read(d.join("queue.json")).unwrap(), before);
        let mut conflicting = first["job"]["verification"].clone();
        conflicting["outcome"] = json!("rejected");
        assert!(request(
            &d,
            json!({"op":"verify","id":"verified","verification":conflicting})
        )
        .is_err());
        assert_eq!(
            request(&d, json!({"op":"list"})).unwrap()["jobs"][0]["evidence"],
            first["job"]["evidence"]
        );
        fs::remove_dir_all(d).unwrap();
    }

    #[test]
    fn legacy_local_patch_jobs_project_as_proposals_on_list_and_single_responses() {
        let d = dir();
        let local =
            json!({"op":"submit","id":"legacy","kind":"agent","host":"mac","payload":"fix"});
        request(&d, local.clone()).unwrap();
        request(&d, json!({"op":"grant","id":"legacy","host":"mac","generation":0,"payload":"fix","calls":1,"expires":now()+60,"local_patch":{"port":11434,"model":"local","source":"source"}})).unwrap();
        request(
            &d,
            json!({"op":"submit","id":"ordinary","kind":"agent","host":"mac","payload":"review"}),
        )
        .unwrap();
        let path = d.join("queue.json");
        let mut stored: Value = serde_json::from_slice(&fs::read(&path).unwrap()).unwrap();
        stored["jobs"][0]
            .as_object_mut()
            .unwrap()
            .remove("proposal");
        fs::write(&path, serde_json::to_vec(&stored).unwrap()).unwrap();

        assert_eq!(
            request(&d, json!({"op":"list"})).unwrap()["jobs"][0]["proposal"],
            true
        );
        assert!(request(&d, json!({"op":"list"})).unwrap()["jobs"][1]["proposal"].is_null());
        assert_eq!(request(&d, local).unwrap()["job"]["proposal"], true);
        fs::remove_dir_all(d).unwrap();
    }

    #[test]
    fn proposal_marker_clears_when_work_changes_route_or_mode() {
        let d = dir();
        for id in ["handoff", "downgrade"] {
            request(
                &d,
                json!({"op":"submit","id":id,"kind":"agent","host":"mac","payload":"fix"}),
            )
            .unwrap();
            request(&d, json!({"op":"grant","id":id,"host":"mac","generation":0,"payload":"fix","calls":1,"expires":now()+60,"local_patch":{"port":11434,"model":"local","source":"source"}})).unwrap();
        }
        request(
            &d,
            json!({"op":"handoff","id":"handoff","host":"mac","generation":0,"target":"linux"}),
        )
        .unwrap();
        request(
            &d,
            json!({"op":"grant","id":"downgrade","host":"mac","generation":0,"payload":"fix","calls":1,"expires":now()+60}),
        )
        .unwrap();
        let jobs = request(&d, json!({"op":"list"})).unwrap();
        assert!(jobs["jobs"]
            .as_array()
            .unwrap()
            .iter()
            .all(|job| job["proposal"].is_null()));
        fs::remove_dir_all(d).unwrap();
    }
}

#[test]
fn grant_is_owner_bound_and_charged_once() {
    let d = std::env::temp_dir().join(format!("mairon-grant-{}-{}", std::process::id(), now()));
    request(
        &d,
        json!({"op":"submit","kind":"agent","payload":"review","host":"linux","id":"a"}),
    )
    .unwrap();
    let mut grant = json!({"op":"grant","id":"a","host":"linux","generation":0,"calls":1,"expires":now()+60,"payload":"review"});
    let claim = json!({"op":"claim","host":"mac","worker":"mac"});
    request(&d, grant.clone()).unwrap();
    assert!(request(&d, json!({"op":"list"})).unwrap()["jobs"][0]["proposal"].is_null());
    let transfer = json!({"op":"handoff","id":"a","host":"linux","generation":0,"target":"mac"});
    request(&d, transfer.clone()).unwrap();
    assert!(request(&d, transfer).is_err());
    assert!(request(&d, grant.clone()).is_err());
    assert!(request(&d, claim.clone()).unwrap()["job"].is_null());
    grant["generation"] = json!(1);
    grant["host"] = json!("mac");
    request(&d, grant.clone()).unwrap();
    request(&d, claim).unwrap();
    assert!(request(&d, grant).is_err());
    let mut report =
        json!({"op":"report","id":"a","worker":"mac","status":"running","generation":0});
    assert!(request(&d, report.clone()).is_err());
    report["generation"] = json!(1);
    for _ in 0..2 {
        let result = request(&d, report.clone()).unwrap();
        assert_eq!(result["job"]["grant"]["remaining"], 0);
        assert_eq!(result["job"]["evidence"].as_array().unwrap().len(), 1);
    }
    fs::remove_dir_all(d).unwrap();
}

#[test]
fn imported_message_never_changes_execution_state() {
    let d = std::env::temp_dir().join(format!("mairon-note-{}-{}", std::process::id(), now()));
    let initial = request(
        &d,
        json!({"op":"submit","id":"test","kind":"check","host":"linux","payload":"check"}),
    )
    .unwrap();
    let note = json!({"op":"instinct-note","line":"MAIRON test | complete"});
    assert_eq!(request(&d, note.clone()).unwrap()["changed"], true);
    assert_eq!(request(&d, note).unwrap()["changed"], false);
    let mut jobs = request(&d, json!({"op":"list"})).unwrap();
    assert_eq!(
        jobs["jobs"][0]
            .as_object_mut()
            .unwrap()
            .remove("instinct_note"),
        Some(json!("complete"))
    );
    assert_eq!(jobs["jobs"][0], initial["job"]);
    assert!(request(
        &d,
        json!({"op":"instinct-note","line":"MAIRON missing | stop"})
    )
    .is_err());
    fs::remove_dir_all(d).unwrap();
}
