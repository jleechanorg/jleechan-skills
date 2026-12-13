use serde::{Deserialize, Serialize};
use serde_json::json;
use std::{
    collections::HashSet,
    fs,
    path::Path,
    process::{Command, Output},
};

#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Catalog {
    pub(crate) version: u32,
    pub(crate) tools: Vec<Tool>,
    pub(crate) assistants: Vec<Assistant>,
    pub(crate) machines: Vec<Machine>,
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Tool {
    pub(crate) id: String,
    pub(crate) version: String,
    pub(crate) operations: Vec<String>,
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Assistant {
    pub(crate) id: String,
    pub(crate) account: String,
    pub(crate) adapter: String,
    pub(crate) preferred: bool,
    pub(crate) machines: Vec<String>,
    pub(crate) tools: Vec<String>,
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Machine {
    pub(crate) id: String,
    pub(crate) class: String,
    pub(crate) route: String,
}

fn valid_id(value: &str) -> bool {
    let mut parts = value.split('.');
    parts.clone().count() >= 2
        && parts.all(|part| {
            !part.is_empty()
                && part.as_bytes()[0].is_ascii_lowercase()
                && part
                    .bytes()
                    .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
        })
}

fn valid_stable_id(value: &str) -> bool {
    !value.is_empty()
        && value.as_bytes()[0].is_ascii_lowercase()
        && value.bytes().all(|b| {
            b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-' || b == b'_' || b == b'.'
        })
}

fn valid_operation(value: &str) -> bool {
    !value.is_empty()
        && value.as_bytes()[0].is_ascii_lowercase()
        && value
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_' || b == b'-')
}

fn nonempty(value: &str) -> bool {
    !value.trim().is_empty() && !value.contains(['\n', '\r', '\0'])
}

fn unique_ids<'a>(
    label: &str,
    values: impl Iterator<Item = &'a str>,
    namespaced: bool,
) -> Result<HashSet<&'a str>, String> {
    let mut seen = HashSet::new();
    for value in values {
        if !(if namespaced {
            valid_id(value)
        } else {
            valid_stable_id(value)
        }) {
            return Err(format!("invalid {label} ID: {value:?}"));
        }
        if !seen.insert(value) {
            return Err(format!("duplicate {label} ID: {value}"));
        }
    }
    Ok(seen)
}

impl Catalog {
    fn validate(&self) -> Result<(), String> {
        if self.version != 1 {
            return Err(format!("unsupported catalog version: {}", self.version));
        }

        let tools = unique_ids("tool", self.tools.iter().map(|item| item.id.as_str()), true)?;
        let machines = unique_ids(
            "machine",
            self.machines.iter().map(|item| item.id.as_str()),
            false,
        )?;
        unique_ids(
            "assistant",
            self.assistants.iter().map(|item| item.id.as_str()),
            false,
        )?;

        for tool in &self.tools {
            if !nonempty(&tool.version) || tool.operations.is_empty() {
                return Err(format!(
                    "tool {} needs a version and at least one operation",
                    tool.id
                ));
            }
            let mut operations = HashSet::new();
            for operation in &tool.operations {
                if !valid_operation(operation) || !operations.insert(operation) {
                    return Err(format!(
                        "invalid or duplicate operation on {}: {operation:?}",
                        tool.id
                    ));
                }
            }
        }

        for machine in &self.machines {
            if !matches!(
                machine.class.as_str(),
                "assistant_cloud" | "personal" | "cmux_cloud"
            ) {
                return Err(format!(
                    "unsupported machine class on {}: {}",
                    machine.id, machine.class
                ));
            }
            if !nonempty(&machine.route) {
                return Err(format!("machine {} needs a route", machine.id));
            }
        }

        for assistant in &self.assistants {
            if !nonempty(&assistant.account) || !nonempty(&assistant.adapter) {
                return Err(format!(
                    "assistant {} needs account and adapter references",
                    assistant.id
                ));
            }
            let mut assistant_machines = HashSet::new();
            for machine in &assistant.machines {
                if !machines.contains(machine.as_str()) || !assistant_machines.insert(machine) {
                    return Err(format!(
                        "unknown or duplicate machine reference on {}: {machine}",
                        assistant.id
                    ));
                }
            }
            let mut assistant_tools = HashSet::new();
            for tool in &assistant.tools {
                if !tools.contains(tool.as_str()) || !assistant_tools.insert(tool) {
                    return Err(format!(
                        "unknown or duplicate tool reference on {}: {tool}",
                        assistant.id
                    ));
                }
            }
        }
        Ok(())
    }
}

fn git(repo: &Path, args: &[&str]) -> Result<Output, String> {
    Command::new("git")
        .arg("--no-replace-objects")
        .env_remove("GIT_DIR")
        .env_remove("GIT_WORK_TREE")
        .env_remove("GIT_COMMON_DIR")
        .env_remove("GIT_OBJECT_DIRECTORY")
        .env_remove("GIT_ALTERNATE_OBJECT_DIRECTORIES")
        .env_remove("GIT_NAMESPACE")
        .arg("-C")
        .arg(repo)
        .args(args)
        .env("GIT_NO_REPLACE_OBJECTS", "1")
        .env("GIT_NO_LAZY_FETCH", "1")
        .env("GIT_ALLOW_PROTOCOL", "")
        .env("GIT_OPTIONAL_LOCKS", "0")
        .env("GIT_TERMINAL_PROMPT", "0")
        .output()
        .map_err(|error| format!("could not run git: {error}"))
}

fn git_stdout(repo: &Path, args: &[&str]) -> Result<Vec<u8>, String> {
    let output = git(repo, args)?;
    if output.status.success() {
        Ok(output.stdout)
    } else {
        Err(format!(
            "git {} failed: {}",
            args.first().copied().unwrap_or("command"),
            String::from_utf8_lossy(&output.stderr).trim()
        ))
    }
}

fn pinned_catalog(repo: &Path, sha: &str) -> Result<Catalog, String> {
    if !matches!(sha.len(), 40 | 64) || !sha.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err("catalog revision must be a full commit SHA".into());
    }

    let resolved = git_stdout(repo, &["rev-parse", "--verify", sha])?;
    if resolved.strip_suffix(b"\n") != Some(sha.as_bytes()) {
        return Err("abbreviated or ambiguous catalog revision".into());
    }
    let object = git_stdout(repo, &["cat-file", "-t", sha])?;
    if object != b"commit\n" {
        return Err("catalog revision must identify a commit".into());
    }

    let tree_entry = git_stdout(
        repo,
        &[
            "ls-tree",
            "-z",
            "--full-tree",
            sha,
            "--",
            "mairon/catalog.json",
        ],
    )?;
    let entry = tree_entry
        .strip_suffix(&[0])
        .ok_or_else(|| "catalog file is missing from the pinned commit".to_owned())?;
    let tab = entry
        .iter()
        .position(|byte| *byte == b'\t')
        .ok_or_else(|| "invalid Git tree entry for catalog".to_owned())?;
    let (metadata, path) = (&entry[..tab], &entry[tab + 1..]);
    if path != b"mairon/catalog.json" {
        return Err("unexpected Git tree path for catalog".into());
    }
    let fields: Vec<_> = metadata.split(|byte| *byte == b' ').collect();
    if fields.len() != 3 || fields[0] != b"100644" || fields[1] != b"blob" {
        return Err(
            "catalog must be a regular, non-executable Git blob; symlinks are rejected".into(),
        );
    }

    let bytes = git_stdout(
        repo,
        &["cat-file", "blob", &format!("{sha}:mairon/catalog.json")],
    )?;
    let catalog: Catalog =
        serde_json::from_slice(&bytes).map_err(|error| format!("invalid catalog JSON: {error}"))?;
    catalog.validate()?;
    Ok(catalog)
}

pub(crate) fn run(repo: &Path, sha: &str, scenario_path: Option<&Path>) -> Result<(), String> {
    let sha = sha.to_ascii_lowercase();
    let catalog = pinned_catalog(repo, &sha)?;
    let placement = if let Some(path) = scenario_path {
        let bytes = fs::read(path).map_err(|error| format!("could not read scenario: {error}"))?;
        let scenario = serde_json::from_slice(&bytes)
            .map_err(|error| format!("invalid scenario JSON: {error}"))?;
        Some(crate::placement::preview(&catalog, scenario, &sha)?)
    } else {
        None
    };
    let mut result = json!({"catalog_sha": sha, "catalog": catalog});
    if let Some(placement) = placement {
        result["placement"] = placement;
    }
    println!(
        "{}",
        serde_json::to_string(&result).map_err(|error| error.to_string())?
    );
    Ok(())
}
