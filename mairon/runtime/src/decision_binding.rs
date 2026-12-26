//! Explicit, local admission registry. A verified adapter passes only an alias
//! and provider event ID. The supervisor, not the request body, names the source.
use serde_json::{json, Value};
use std::{fs::File, io::Read, os::unix::fs::MetadataExt, path::Path};

pub(crate) fn resolve(dir: &Path, input: &mut Value) -> Result<(), String> {
    if !matches!(
        input["op"].as_str(),
        Some("decision-intake" | "decision-source-readback")
    ) {
        return Ok(());
    }
    let fields = input.as_object_mut().ok_or("invalid decision intake")?;
    let alias = fields
        .remove("source_alias")
        .and_then(|value| value.as_str().map(str::to_owned))
        .ok_or("decision source is not verified")?;
    if fields.contains_key("binding") {
        return Err("source binding is supplied by the supervisor".into());
    }
    // This owner-managed registry is not created by the app or an incoming message.
    // Missing/revoked entries leave intake disabled. Read it after taking queue.lock.
    let path = dir.join("decision-sources.json");
    let metadata = path
        .symlink_metadata()
        .map_err(|_| "decision intake is disabled")?;
    if !metadata.is_file()
        || metadata.mode() & 0o077 != 0
        || metadata.uid() != unsafe { libc::geteuid() }
    {
        return Err("decision source registry must be a private owner file".into());
    }
    let mut data = Vec::new();
    File::open(path)
        .and_then(|f| f.take(65537).read_to_end(&mut data))
        .map_err(|_| "decision source registry is unavailable")?;
    if data.len() > 65536 {
        return Err("invalid decision source registry".into());
    }
    let registry: Value =
        serde_json::from_slice(&data).map_err(|_| "invalid decision source registry")?;
    let source = registry
        .get(&alias)
        .ok_or("decision source is not verified")?;
    if source["intake_verified"] != true {
        return Err("decision source is not verified".into());
    }
    let readback = fields.get("op").and_then(Value::as_str) == Some("decision-source-readback");
    let mut binding = json!({"route":source["route"],"conversation":source["conversation"],"instance":source["instance"]});
    if !readback {
        if let Some(correlation) = fields.remove("correlation_id") {
            let key = correlation
                .as_str()
                .ok_or("unmapped decision correlation")?;
            let parent = source["correlations"]
                .get(key)
                .ok_or("unmapped decision correlation")?;
            binding["correlation_id"] = correlation;
            if !parent.is_null() {
                binding["work_id"] = parent.clone();
            }
        }
    }
    fields.insert("binding".into(), binding);
    Ok(())
}
