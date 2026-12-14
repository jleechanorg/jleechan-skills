use serde::{Deserialize, Serialize};
use serde_json::json;
use std::{
    collections::HashSet,
    fs,
    io::{self, Write},
    path::{Path, PathBuf},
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

/// Read one regular, non-executable blob from a pinned commit. `None` means
/// the path does not exist at that commit.
fn pinned_blob(repo: &Path, sha: &str, path: &str) -> Result<Option<Vec<u8>>, String> {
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

    let tree_entry = git_stdout(repo, &["ls-tree", "-z", "--full-tree", sha, "--", path])?;
    let Some(entry) = tree_entry.strip_suffix(&[0]) else {
        return Ok(None);
    };
    let tab = entry
        .iter()
        .position(|byte| *byte == b'\t')
        .ok_or_else(|| format!("invalid Git tree entry for {path}"))?;
    let (metadata, entry_path) = (&entry[..tab], &entry[tab + 1..]);
    if entry_path != path.as_bytes() {
        return Err(format!("unexpected Git tree path for {path}"));
    }
    let fields: Vec<_> = metadata.split(|byte| *byte == b' ').collect();
    if fields.len() != 3 || fields[0] != b"100644" || fields[1] != b"blob" {
        return Err(format!(
            "{path} must be a regular, non-executable Git blob; symlinks are rejected"
        ));
    }
    git_stdout(repo, &["cat-file", "blob", &format!("{sha}:{path}")]).map(Some)
}

fn pinned_catalog(repo: &Path, sha: &str) -> Result<Catalog, String> {
    let bytes = pinned_blob(repo, sha, "mairon/catalog.json")?
        .ok_or_else(|| "catalog file is missing from the pinned commit".to_owned())?;
    let catalog: Catalog =
        serde_json::from_slice(&bytes).map_err(|error| format!("invalid catalog JSON: {error}"))?;
    catalog.validate()?;
    Ok(catalog)
}

/// Tool guidance and per-repo workflow rules kept in the operator's own Git
/// repository at `mairon/handbook.json`. Read-only text; never executed.
#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Handbook {
    version: u32,
    #[serde(default)]
    tools: Vec<ToolGuide>,
    #[serde(default)]
    repos: Vec<RepoRules>,
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct ToolGuide {
    tool: String,
    guidance: String,
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct RepoRules {
    repo: String,
    rules: Vec<String>,
}

impl Handbook {
    fn validate(&self, catalog: &Catalog) -> Result<(), String> {
        if self.version != 1 {
            return Err(format!("unsupported handbook version: {}", self.version));
        }
        let mut seen = HashSet::new();
        for guide in &self.tools {
            if !catalog.tools.iter().any(|t| t.id == guide.tool)
                || !seen.insert(guide.tool.as_str())
                || !nonempty(&guide.guidance)
            {
                return Err(format!("invalid handbook entry for tool {}", guide.tool));
            }
        }
        let mut repos = HashSet::new();
        for entry in &self.repos {
            if !nonempty(&entry.repo)
                || !repos.insert(entry.repo.as_str())
                || entry.rules.is_empty()
                || !entry.rules.iter().all(|rule| nonempty(rule))
            {
                return Err(format!("invalid handbook rules for repo {}", entry.repo));
            }
        }
        Ok(())
    }
}

/// Load the handbook pinned at the catalog commit. A commit without a handbook
/// file yields `None`; a present but invalid file is an error.
fn pinned_handbook(repo: &Path, sha: &str, catalog: &Catalog) -> Result<Option<Handbook>, String> {
    let Some(bytes) = pinned_blob(repo, sha, "mairon/handbook.json")? else {
        return Ok(None);
    };
    let handbook: Handbook = serde_json::from_slice(&bytes)
        .map_err(|error| format!("invalid handbook JSON: {error}"))?;
    handbook.validate(catalog)?;
    Ok(Some(handbook))
}

pub(crate) fn run(repo: &Path, sha: &str, scenario_path: Option<&Path>) -> Result<(), String> {
    let sha = sha.to_ascii_lowercase();
    let catalog = pinned_catalog(repo, &sha)?;
    let handbook = pinned_handbook(repo, &sha, &catalog)?;
    emit(catalog, handbook, &sha, scenario_path)
}

/// Place the scenario and enqueue exactly one worker job for the selected
/// route. Refuses, enqueuing nothing, when no route qualifies.
pub(crate) fn dispatch(
    repo: &Path,
    sha: &str,
    scenario_path: &Path,
    queue_dir: &Path,
) -> Result<(), String> {
    let sha = sha.to_ascii_lowercase();
    let catalog = pinned_catalog(repo, &sha)?;
    let bytes =
        fs::read(scenario_path).map_err(|error| format!("could not read scenario: {error}"))?;
    let scenario = serde_json::from_slice(&bytes)
        .map_err(|error| format!("invalid scenario JSON: {error}"))?;
    let result = crate::placement::dispatch(&catalog, scenario, &sha, queue_dir)?;
    println!(
        "{}",
        serde_json::to_string(&result).map_err(|error| error.to_string())?
    );
    Ok(())
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Registration {
    version: u32,
    repository: PathBuf,
    catalog_sha: String,
    assistants: Vec<String>,
    tools: Vec<String>,
}

impl Registration {
    fn selected(&self, mut catalog: Catalog) -> Result<Catalog, String> {
        // Operator selection applies to both the tool list and each assistant's bindings.
        let assistants = unique_ids(
            "assistant",
            self.assistants.iter().map(String::as_str),
            false,
        )?;
        let tools = unique_ids("tool", self.tools.iter().map(String::as_str), true)?;
        catalog
            .assistants
            .retain(|a| assistants.contains(a.id.as_str()));
        catalog.tools.retain(|t| tools.contains(t.id.as_str()));
        if assistants.is_empty() || tools.is_empty() {
            return Err("select at least one assistant and one tool".into());
        }
        if assistants.len() != catalog.assistants.len() || tools.len() != catalog.tools.len() {
            return Err("unknown assistant or tool in selection".into());
        }
        let mut machines = HashSet::new();
        for assistant in &mut catalog.assistants {
            assistant.tools.retain(|id| tools.contains(id.as_str()));
            machines.extend(&assistant.machines);
        }
        catalog.machines.retain(|m| machines.contains(&m.id));
        Ok(catalog)
    }
}

pub(crate) fn registered(path: &Path, scenario: Option<&Path>) -> Result<(), String> {
    let data = fs::read(path).map_err(|e| format!("read registration: {e}"))?;
    let config: Registration = serde_json::from_slice(&data).map_err(|e| e.to_string())?;
    if config.version != 1 || !config.repository.is_absolute() {
        return Err("expected a version 1 registration with an absolute repository path".into());
    }
    let catalog = pinned_catalog(&config.repository, &config.catalog_sha)?;
    let handbook = pinned_handbook(&config.repository, &config.catalog_sha, &catalog)?;
    emit(
        config.selected(catalog)?,
        handbook,
        &config.catalog_sha,
        scenario,
    )
}

fn ask(prompt: &str) -> Result<String, String> {
    print!("{prompt} ");
    io::stdout().flush().map_err(|e| e.to_string())?;
    let mut line = String::new();
    if io::stdin()
        .read_line(&mut line)
        .map_err(|e| e.to_string())?
        == 0
    {
        return Err("setup cancelled before confirmation".into());
    }
    Ok(line.trim().to_owned())
}

fn choose(label: &str, wanted: &str, available: Vec<String>) -> Result<Vec<String>, String> {
    if available.is_empty() {
        return Err(format!("no {label} in this catalog"));
    }
    loop {
        let answer = ask(&format!("{label} [{wanted}]?"))?;
        let choice = if answer.is_empty() { wanted } else { &answer };
        if choice == "*" {
            return Ok(available);
        }
        let ids: Vec<_> = choice
            .split([',', ' ', '\t'])
            .filter(|s| !s.is_empty())
            .map(str::to_owned)
            .collect();
        let mut seen = HashSet::new();
        if !ids.is_empty()
            && ids
                .iter()
                .all(|id| available.contains(id) && seen.insert(id))
        {
            return Ok(ids);
        }
        println!("Choose each listed ID once or * for all.");
    }
}

pub(crate) fn setup(repo: &Path, path: &Path) -> Result<(), String> {
    println!("Enter IDs separated by commas or spaces. Leave blank to browse.");
    let assistants = ask("Which assistants do you want?")?;
    let tools = ask("Which tools do you want?")?;
    let repository = repo
        .canonicalize()
        .map_err(|e| format!("catalog path: {e}"))?;
    let head = git_stdout(&repository, &["rev-parse", "--verify", "HEAD"])?;
    let catalog_sha = String::from_utf8_lossy(&head).trim().to_owned();
    let catalog = pinned_catalog(&repository, &catalog_sha)?;
    println!("Discovered in {} at {catalog_sha}", repository.display());
    for a in &catalog.assistants {
        println!("  {} -> {}", a.id, a.tools.join(", "));
    }
    for t in &catalog.tools {
        println!("  {} ({})", t.id, t.operations.join(", "));
    }
    println!("Enter keeps your picks. Enter a revised list to change them or * for all.");
    let config = Registration {
        version: 1,
        repository,
        catalog_sha,
        assistants: choose(
            "Assistants",
            &assistants,
            catalog.assistants.iter().map(|a| a.id.clone()).collect(),
        )?,
        tools: choose(
            "Tools",
            &tools,
            catalog.tools.iter().map(|t| t.id.clone()).collect(),
        )?,
    };
    let selected = config.selected(catalog)?;
    println!("Selected tools: {}", config.tools.join(", "));
    for a in selected.assistants {
        println!(
            "  {} -> {} (live access unverified)",
            a.id,
            a.tools.join(", ")
        );
    }
    let action = if path.exists() {
        "Replace registration at"
    } else {
        "Save registration to"
    };
    if !matches!(
        ask(&format!("{action} {}? [y/N]", path.display()))?
            .to_ascii_lowercase()
            .as_str(),
        "y" | "yes"
    ) {
        println!("Cancelled. No changes saved.");
        return Ok(());
    }
    let path = std::path::absolute(path).map_err(|e| e.to_string())?;
    fs::create_dir_all(path.parent().ok_or("missing config directory")?)
        .map_err(|e| e.to_string())?;
    crate::storage::write(
        &path,
        &serde_json::to_vec_pretty(&config).map_err(|e| e.to_string())?,
    )?;
    println!("Saved. No assistants contacted or jobs started.");
    Ok(())
}

fn emit(
    catalog: Catalog,
    handbook: Option<Handbook>,
    sha: &str,
    scenario_path: Option<&Path>,
) -> Result<(), String> {
    let placement = if let Some(path) = scenario_path {
        let bytes = fs::read(path).map_err(|error| format!("could not read scenario: {error}"))?;
        let scenario = serde_json::from_slice(&bytes)
            .map_err(|error| format!("invalid scenario JSON: {error}"))?;
        Some(crate::placement::preview(&catalog, scenario, sha)?)
    } else {
        None
    };
    let mut result = json!({"catalog_sha": sha, "catalog": catalog});
    if let Some(placement) = placement {
        result["placement"] = placement;
    }
    if let Some(handbook) = handbook {
        result["handbook"] = json!(handbook);
    }
    println!(
        "{}",
        serde_json::to_string(&result).map_err(|error| error.to_string())?
    );
    Ok(())
}
