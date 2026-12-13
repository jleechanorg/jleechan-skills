use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::fs;
use std::path::Path;
use std::time::{SystemTime, UNIX_EPOCH};

#[derive(Clone, Debug, Serialize, Deserialize)]
struct Receipt {
    stage: String,
    input_digest: Option<String>,
    proof: serde_json::Value,
    proof_sha256: String,
}

fn digest(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}

fn read_receipts(path: &Path) -> Result<Vec<Receipt>, String> {
    match fs::read(path) {
        Ok(bytes) => serde_json::from_slice(&bytes).map_err(|e| format!("invalid receipts: {e}")),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(Vec::new()),
        Err(e) => Err(format!("read receipts: {e}")),
    }
}

fn atomic_write(path: &Path, bytes: &[u8]) -> Result<(), String> {
    let parent = path.parent().ok_or("state path has no parent")?;
    let name = path
        .file_name()
        .ok_or("state path has no filename")?
        .to_string_lossy();
    let temp = parent.join(format!(".{name}.{}.tmp", std::process::id()));
    fs::write(&temp, bytes).map_err(|e| format!("write temporary state: {e}"))?;
    fs::rename(&temp, path).map_err(|e| format!("publish state: {e}"))
}

fn emit(
    path: &Path,
    receipts: &mut Vec<Receipt>,
    stage: &str,
    input: Option<String>,
    proof: serde_json::Value,
) -> Result<(), String> {
    let proof_bytes = serde_json::to_vec(&proof).map_err(|e| e.to_string())?;
    let receipt = Receipt {
        stage: stage.into(),
        input_digest: input,
        proof,
        proof_sha256: digest(&proof_bytes),
    };
    let output = serde_json::to_string(&receipt).map_err(|e| e.to_string())?;
    receipts.push(receipt);
    let bytes = serde_json::to_vec_pretty(receipts).map_err(|e| e.to_string())?;
    atomic_write(path, &bytes)?;
    println!("{output}");
    Ok(())
}

fn valid_receipt(r: &Receipt) -> bool {
    serde_json::to_vec(&r.proof)
        .map(|b| digest(&b) == r.proof_sha256)
        .unwrap_or(false)
}

pub fn run(state: &Path, stage: &str) -> Result<i32, String> {
    fs::create_dir_all(state).map_err(|e| format!("create state directory: {e}"))?;
    let receipts_path = state.join("exercise-receipts.json");
    let mut receipts = read_receipts(&receipts_path)?;
    if receipts.iter().any(|r| !valid_receipt(r)) {
        return Err("receipt digest mismatch".into());
    }
    match stage {
        "baseline" => {
            if !receipts.is_empty() {
                return Err("baseline already exists".into());
            }
            let seed = SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .map_err(|e| e.to_string())?
                .as_nanos() as u64
                ^ (std::process::id() as u64).rotate_left(13);
            let input = seed % 1_000_000 + 100;
            let defect = (seed.rotate_left(17) % 97) + 1;
            let expected = input.wrapping_mul(2);
            let observed = expected.wrapping_add(defect);
            let proof = serde_json::json!({"input":input,"expected":expected,"observed":observed,"exit_code":1});
            emit(&receipts_path, &mut receipts, stage, None, proof)?;
            Ok(1)
        }
        "diagnose" => {
            if receipts.len() != 1 || receipts[0].stage != "baseline" {
                return Err("diagnosis requires one baseline".into());
            }
            let baseline = &receipts[0];
            if !valid_receipt(baseline) {
                return Err("invalid baseline".into());
            }
            let input = baseline.proof["input"]
                .as_u64()
                .ok_or("missing baseline input")?;
            let expected = baseline.proof["expected"]
                .as_u64()
                .ok_or("missing expected")?;
            let observed = baseline.proof["observed"]
                .as_u64()
                .ok_or("missing observed")?;
            if observed <= expected || expected != input.wrapping_mul(2) {
                return Err("baseline mismatch is not diagnosable".into());
            }
            let baseline_digest = digest(&serde_json::to_vec(baseline).map_err(|e| e.to_string())?);
            let correction = observed - expected;
            let input_digest = baseline.proof_sha256.clone();
            let proof = serde_json::json!({"baseline_receipt_sha256":baseline_digest,"correction":correction,"input":input,"expected":expected,"observed":observed});
            emit(
                &receipts_path,
                &mut receipts,
                stage,
                Some(input_digest),
                proof,
            )?;
            Ok(0)
        }
        "recover" => {
            if receipts.len() != 2
                || receipts[0].stage != "baseline"
                || receipts[1].stage != "diagnose"
            {
                return Err("recovery requires baseline and diagnosis".into());
            }
            let base = receipts[0].clone();
            let diagnosis = receipts[1].clone();
            let base_hash = digest(&serde_json::to_vec(&base).map_err(|e| e.to_string())?);
            if diagnosis.proof["baseline_receipt_sha256"].as_str() != Some(&base_hash) {
                return Err("diagnosis not bound to baseline".into());
            }
            let input = diagnosis.proof["input"].as_u64().ok_or("missing input")?;
            let expected = diagnosis.proof["expected"]
                .as_u64()
                .ok_or("missing expected")?;
            let observed = diagnosis.proof["observed"]
                .as_u64()
                .ok_or("missing observed")?;
            let correction = diagnosis.proof["correction"]
                .as_u64()
                .ok_or("missing correction")?;
            if observed.checked_sub(expected) != Some(correction) {
                return Err("invalid diagnosis correction".into());
            }
            let recovered = observed - correction;
            if recovered != expected || expected != input.wrapping_mul(2) {
                return Err("recovery verification failed".into());
            }
            let proof = serde_json::json!({"diagnosis_receipt_sha256":digest(&serde_json::to_vec(&diagnosis).map_err(|e| e.to_string())?),"input":input,"expected":expected,"observed":recovered,"exit_code":0});
            emit(
                &receipts_path,
                &mut receipts,
                stage,
                Some(diagnosis.proof_sha256.clone()),
                proof,
            )?;
            Ok(0)
        }
        _ => Err(format!("unknown exercise stage {stage}")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn temp() -> std::path::PathBuf {
        let p = std::env::temp_dir().join(format!(
            "mairon-rust-exercise-{}-{}-{}",
            std::thread::current().name().unwrap(),
            std::process::id(),
            SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        fs::create_dir_all(&p).unwrap();
        p
    }
    #[test]
    fn derives_and_verifies_three_stage_receipt_chain() {
        let p = temp();
        assert_eq!(run(&p, "baseline").unwrap(), 1);
        assert_eq!(run(&p, "diagnose").unwrap(), 0);
        assert_eq!(run(&p, "recover").unwrap(), 0);
        let rs = read_receipts(&p.join("exercise-receipts.json")).unwrap();
        assert_eq!(rs.len(), 3);
        assert!(rs.iter().all(valid_receipt));
        assert!(rs[1].input_digest.is_some() && rs[2].input_digest.is_some());
        fs::remove_dir_all(p).unwrap();
    }
    #[test]
    fn refuses_stage_out_of_order_and_tampered_receipt() {
        let p = temp();
        assert!(run(&p, "diagnose").is_err());
        run(&p, "baseline").unwrap();
        let path = p.join("exercise-receipts.json");
        let mut r = read_receipts(&path).unwrap();
        r[0].proof["observed"] = serde_json::json!(0);
        fs::write(&path, serde_json::to_vec(&r).unwrap()).unwrap();
        assert!(run(&p, "diagnose").is_err());
        fs::remove_dir_all(p).unwrap();
    }
}
