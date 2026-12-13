use serde_json::{json, Value};
use std::{
    fs,
    path::Path,
    process::Command,
    sync::atomic::{AtomicUsize, Ordering},
};

const BIN: &str = env!("CARGO_BIN_EXE_mairon");
static NEXT: AtomicUsize = AtomicUsize::new(0);

struct Repo(std::path::PathBuf);

impl Repo {
    fn new() -> Self {
        let path = std::env::temp_dir().join(format!(
            "mairon-registry-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        let mut directory = fs::DirBuilder::new();
        #[cfg(unix)]
        {
            use std::os::unix::fs::DirBuilderExt;
            directory.mode(0o700);
        }
        directory.create(&path).unwrap();
        fs::create_dir(path.join("mairon")).unwrap();
        run_git(&path, &["init", "--quiet"]);
        run_git(
            &path,
            &["config", "user.email", "registry-test@example.invalid"],
        );
        run_git(&path, &["config", "user.name", "Mairon Registry Test"]);
        Self(path)
    }

    fn catalog(&self, value: &Value) {
        fs::write(self.0.join("mairon/catalog.json"), value.to_string()).unwrap();
    }

    fn commit(&self) -> String {
        run_git(&self.0, &["add", "mairon/catalog.json"]);
        run_git(&self.0, &["commit", "--quiet", "-m", "catalog"]);
        String::from_utf8(
            fixture_git(&self.0)
                .args(["rev-parse", "HEAD"])
                .output()
                .unwrap()
                .stdout,
        )
        .unwrap()
        .trim()
        .to_owned()
    }
}

impl Drop for Repo {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn fixture_git(path: &Path) -> Command {
    let mut cmd = Command::new("git");
    for (key, _) in std::env::vars_os() {
        if key.to_string_lossy().starts_with("GIT_") {
            cmd.env_remove(key);
        }
    }
    cmd.env("GIT_CONFIG_NOSYSTEM", "1")
        .env(
            "GIT_CONFIG_GLOBAL",
            if cfg!(windows) { "NUL" } else { "/dev/null" },
        )
        .arg("-C")
        .arg(path);
    cmd
}

fn run_git(path: &Path, args: &[&str]) {
    let status = fixture_git(path).args(args).status().unwrap();
    assert!(status.success(), "git {args:?} failed");
}

fn catalog() -> Value {
    json!({
        "version": 1,
        "tools": [{
            "id": "example.reader",
            "version": "v1",
            "operations": ["read"]
        }],
        "assistants": [{
            "id": "example.agent",
            "account": "account-1",
            "adapter": "local-cli-v1",
            "preferred": true,
            "machines": ["example.machine"],
            "tools": ["example.reader"]
        }],
        "machines": [{
            "id": "example.machine",
            "class": "personal",
            "route": "local"
        }]
    })
}

fn invoke(repo: &Path, sha: &str, scenario: Option<&Path>) -> std::process::Output {
    let mut command = Command::new(BIN);
    command.arg("registry").arg(repo).arg(sha);
    if let Some(scenario) = scenario {
        command.arg(scenario);
    }
    command.output().unwrap()
}

#[test]
fn reads_custom_tool_from_the_pinned_git_snapshot() {
    let repo = Repo::new();
    repo.catalog(&catalog());
    let pinned = repo.commit();

    repo.catalog(&json!({"uncommitted": true}));
    let output = invoke(&repo.0, &pinned, None);
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let result: Value = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(result["catalog_sha"], pinned);
    assert_eq!(result["catalog"]["tools"][0]["id"], "example.reader");
}

#[test]
fn optional_local_scenario_produces_read_only_placement_preview() {
    let repo = Repo::new();
    repo.catalog(&catalog());
    let pinned = repo.commit();
    let scenario_path = repo.0.join("scenario.json");
    fs::write(
        &scenario_path,
        json!({
            "now": 100,
            "resource": "repo:example/project",
            "required_operations": ["example.reader.read"],
            "capability_receipts": [{
                "assistant": "example.agent",
                "account": "account-1",
                "machine": "example.machine",
                "tool": "example.reader",
                "operation": "read",
                "resource": "repo:example/project",
                "route": "local",
                "tool_version": "v1",
                "catalog_sha": pinned,
                "outcome": "pass",
                "receipt_verified": true,
                "identity_verified": true,
                "authorization_verified": true,
                "independent": true,
                "evidence_sha256": "a".repeat(64),
                "observed_at": 50,
                "expires_at": 150,
                "available": true,
                "cost": {
                    "assistant_micros": 0,
                    "tool_micros": 0,
                    "host_micros": 0
                }
            }]
        })
        .to_string(),
    )
    .unwrap();

    let output = invoke(&repo.0, &pinned.to_ascii_uppercase(), Some(&scenario_path));
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let result: Value = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(result["placement"]["dispatch"], false);
    let original = fs::read_to_string(&scenario_path).unwrap();
    let conflicting = original.replace(r#""host_micros":0"#, r#""host_micros":5,"host_micros":0"#);
    assert_ne!(original, conflicting);
    fs::write(&scenario_path, conflicting).unwrap();
    assert!(!invoke(&repo.0, &pinned, Some(&scenario_path))
        .status
        .success());
    assert_eq!(
        result["placement"]["selected"]["assistant"],
        "example.agent"
    );
}

#[test]
fn rejects_non_commit_or_abbreviated_revision() {
    let repo = Repo::new();
    repo.catalog(&catalog());
    let sha = repo.commit();

    for invalid in ["HEAD", "deadbeef", &sha[..12]] {
        let output = invoke(&repo.0, invalid, None);
        assert!(!output.status.success(), "accepted revision {invalid}");
    }
}

#[test]
fn rejects_invalid_catalog_and_symbolic_link() {
    let repo = Repo::new();
    let mut invalid = catalog();
    invalid["tools"][0]["id"] = json!("unqualified");
    repo.catalog(&invalid);
    let bad_sha = repo.commit();
    assert!(!invoke(&repo.0, &bad_sha, None).status.success());

    fs::remove_file(repo.0.join("mairon/catalog.json")).unwrap();
    fs::write(repo.0.join("catalog-target.json"), catalog().to_string()).unwrap();
    #[cfg(unix)]
    std::os::unix::fs::symlink("../catalog-target.json", repo.0.join("mairon/catalog.json"))
        .unwrap();
    #[cfg(not(unix))]
    return;
    let link_sha = repo.commit();
    assert!(!invoke(&repo.0, &link_sha, None).status.success());
}

#[test]
fn ignores_replacement_refs_and_rejects_dangling_references() {
    let repo = Repo::new();
    repo.catalog(&catalog());
    let pinned = repo.commit();

    let mut invalid = catalog();
    invalid["assistants"][0]["tools"] = json!(["example.missing"]);
    repo.catalog(&invalid);
    let replacement = repo.commit();
    assert!(!invoke(&repo.0, &replacement, None).status.success());
    run_git(&repo.0, &["replace", &pinned, &replacement]);

    let output = invoke(&repo.0, &pinned, None);
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let result: Value = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(
        result["catalog"]["assistants"][0]["tools"][0],
        "example.reader"
    );
}

#[test]
fn explicit_repository_wins_over_callers_git_directory() {
    let repo = Repo::new();
    repo.catalog(&catalog());
    let sha = repo.commit();
    let other = Repo::new();
    let output = Command::new(BIN)
        .env("GIT_DIR", other.0.join(".git"))
        .arg("registry")
        .arg(&repo.0)
        .arg(&sha)
        .output()
        .unwrap();
    assert!(output.status.success());
}
