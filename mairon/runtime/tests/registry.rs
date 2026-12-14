use serde_json::{json, Value};
use std::{
    fs,
    io::Write,
    path::Path,
    process::{Command, Stdio},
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

fn registered_config(repo: &Path, sha: &str, assistants: &[&str], tools: &[&str]) -> Value {
    json!({
        "version": 1,
        "repository": repo,
        "catalog_sha": sha,
        "assistants": assistants,
        "tools": tools
    })
}

fn invoke_registered(repo: &Path, config: &Value, scenario: Option<&Path>) -> std::process::Output {
    let config_path = repo.join("registered-config.json");
    fs::write(&config_path, config.to_string()).unwrap();
    let mut command = Command::new(BIN);
    command.arg("registered").arg(&config_path);
    if let Some(scenario) = scenario {
        command.arg(scenario);
    }
    command.output().unwrap()
}

fn invoke_setup(repo: &Path, config: &Path, answers: &str) -> std::process::Output {
    let mut child = Command::new(BIN)
        .arg("setup")
        .arg(repo)
        .arg(config)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    child
        .stdin
        .take()
        .unwrap()
        .write_all(answers.as_bytes())
        .unwrap();
    child.wait_with_output().unwrap()
}

fn multi_catalog() -> Value {
    let mut catalog = catalog();
    catalog["tools"].as_array_mut().unwrap().push(json!({
        "id": "example.writer", "version": "v1", "operations": ["write"]
    }));
    catalog["assistants"][0]["tools"] = json!(["example.reader", "example.writer"]);
    catalog["assistants"].as_array_mut().unwrap().push(json!({
        "id": "example.other-agent", "account": "account-2", "adapter": "local-cli-v1",
        "preferred": false, "machines": ["example.other-machine"], "tools": ["example.writer"]
    }));
    catalog["machines"].as_array_mut().unwrap().push(json!({
        "id": "example.other-machine", "class": "personal", "route": "local"
    }));
    catalog
}

#[test]
fn registered_projects_selected_ids_and_referenced_machines_from_pinned_catalog() {
    let repo = Repo::new();
    repo.catalog(&multi_catalog());
    let pinned = repo.commit();
    let config = registered_config(&repo.0, &pinned, &["example.agent"], &["example.reader"]);

    let output = invoke_registered(&repo.0, &config, None);
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let result: Value = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(result["catalog_sha"], pinned);
    assert_eq!(result["catalog"]["assistants"].as_array().unwrap().len(), 1);
    assert_eq!(result["catalog"]["assistants"][0]["id"], "example.agent");
    assert_eq!(
        result["catalog"]["assistants"][0]["tools"],
        json!(["example.reader"])
    );
    assert_eq!(
        result["catalog"]["tools"],
        json!([multi_catalog()["tools"][0].clone()])
    );
    assert_eq!(result["catalog"]["machines"].as_array().unwrap().len(), 1);
}

#[test]
fn registered_optional_scenario_cannot_use_unselected_operation() {
    let repo = Repo::new();
    repo.catalog(&multi_catalog());
    let pinned = repo.commit();
    let config = registered_config(&repo.0, &pinned, &["example.agent"], &["example.reader"]);
    let scenario_path = repo.0.join("scenario.json");
    fs::write(
        &scenario_path,
        json!({
            "now": 100,
            "resource": "repo:example/project",
            "required_operations": ["example.writer.write"],
            "capability_receipts": []
        })
        .to_string(),
    )
    .unwrap();

    let output = invoke_registered(&repo.0, &config, Some(&scenario_path));
    assert!(!output.status.success());
    assert!(String::from_utf8_lossy(&output.stderr).contains("not registered"));
}

#[test]
fn registered_rejects_unknown_assistant_or_tool_ids() {
    let repo = Repo::new();
    repo.catalog(&multi_catalog());
    let pinned = repo.commit();

    for (assistants, tools) in [
        (&["example.missing-agent"][..], &["example.reader"][..]),
        (&["example.agent"][..], &["example.missing-tool"][..]),
    ] {
        let output = invoke_registered(
            &repo.0,
            &registered_config(&repo.0, &pinned, assistants, tools),
            None,
        );
        assert!(!output.status.success());
        assert!(String::from_utf8_lossy(&output.stderr).contains("unknown"));
    }
}

#[test]
fn registered_selection_is_stable_when_head_advances() {
    let repo = Repo::new();
    repo.catalog(&multi_catalog());
    let pinned = repo.commit();
    let config = registered_config(&repo.0, &pinned, &["example.agent"], &["example.reader"]);
    let mut changed = multi_catalog();
    changed["tools"][0]["version"] = json!("v2");
    repo.catalog(&changed);
    let current = repo.commit();
    assert_ne!(pinned, current);

    let output = invoke_registered(&repo.0, &config, None);
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let result: Value = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(result["catalog_sha"], pinned);
    assert_eq!(result["catalog"]["tools"][0]["version"], "v1");
}

#[test]
fn setup_keeps_revises_or_expands_picks_only_on_confirmation() {
    let repo = Repo::new();
    repo.catalog(&multi_catalog());
    let pin = repo.commit();
    let path = repo.0.join("settings/registration.json");
    let subset = registered_config(
        &repo.0.canonicalize().unwrap(),
        &pin,
        &["example.agent"],
        &["example.reader"],
    );
    let all = registered_config(
        &repo.0.canonicalize().unwrap(),
        &pin,
        &["example.agent", "example.other-agent"],
        &["example.reader", "example.writer"],
    );
    for (answers, expected) in [
        ("example.agent\nexample.reader\n\n\ny\n", &subset),
        ("\n\n*\n*\nn\n", &subset),
        ("\n\n*\n*\ny\n", &all),
        ("*\n*\nexample.agent\nexample.reader\ny\n", &subset),
        ("example.agent\nexample.reader\nexample.agent, example.other-agent\nexample.reader example.writer\ny\n", &all),
    ] {
        let output = invoke_setup(&repo.0, &path, answers);
        assert!(output.status.success(), "{}", String::from_utf8_lossy(&output.stderr));
        let saved: Value = serde_json::from_slice(&fs::read(&path).unwrap()).unwrap();
        assert_eq!(&saved, expected);
    }
    let original = fs::read(&path).unwrap();
    assert!(
        !invoke_setup(&repo.0, &path, "example.agent\nexample.reader\n\n\n")
            .status
            .success()
    );
    assert_eq!(fs::read(&path).unwrap(), original);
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

fn fallback_catalog() -> Value {
    json!({
        "version": 1,
        "tools": [{"id":"example.reader","version":"v1","operations":["read"]}],
        "assistants": [
            {"id":"example.mac","account":"mac-account","adapter":"cli-v1","preferred":true,"machines":["machine.mac"],"tools":["example.reader"]},
            {"id":"example.linux","account":"linux-account","adapter":"cli-v1","preferred":true,"machines":["machine.linux"],"tools":["example.reader"]},
            {"id":"example.cmux","account":"cmux-account","adapter":"cli-v1","preferred":true,"machines":["machine.cmux"],"tools":["example.reader"]}
        ],
        "machines": [
            {"id":"machine.mac","class":"personal","route":"mac-https"},
            {"id":"machine.linux","class":"personal","route":"linux-https"},
            {"id":"machine.cmux","class":"cmux_cloud","route":"cmux-rpc"}
        ]
    })
}

type FallbackRoute<'a> = (&'a str, &'a str, &'a str, &'a str, u64, u32, u16, u16);

fn fallback_receipts(pin: &str, routes: &[FallbackRoute<'_>]) -> (Vec<Value>, Vec<Value>) {
    let mut capabilities = Vec::new();
    let mut rankings = Vec::new();
    for (assistant, account, machine, route, cost, capacity, fit, reliability) in routes {
        let digest = "a".repeat(64);
        capabilities.push(json!({
            "assistant":assistant,"account":account,"machine":machine,
            "tool":"example.reader","operation":"read","resource":"repo:demo",
            "route":route,"tool_version":"v1","catalog_sha":pin,
            "outcome":"pass","receipt_verified":true,"identity_verified":true,
            "authorization_verified":true,"independent":true,"evidence_sha256":digest,
            "observed_at":90,"expires_at":200,"available":true,
            "cost":{"assistant_micros":cost,"tool_micros":0,"host_micros":0}
        }));
        rankings.push(json!({
            "assistant":assistant,"account":account,"machine":machine,"route":route,
            "resource":"repo:demo","required_operations":["example.reader.read"],
            "catalog_sha":pin,"task_fit_bps":fit,"available_capacity":capacity,
            "reliability_bps":reliability,"available":*capacity > 0,
            "receipt_verified":true,"identity_verified":true,"authorization_verified":true,
            "evidence_sha256":digest,"observed_at":90,"expires_at":120
        }));
    }
    (capabilities, rankings)
}

fn fallback_preview(routes: &[FallbackRoute<'_>], budget: Option<u64>) -> Value {
    let repo = Repo::new();
    repo.catalog(&fallback_catalog());
    let pin = repo.commit();
    let (capability_receipts, route_receipts) = fallback_receipts(&pin, routes);
    let mut scenario = json!({
        "now":100,"resource":"repo:demo","required_operations":["example.reader.read"],
        "capability_receipts":capability_receipts,"route_receipts":route_receipts,
        "required_capacity":1,"incumbent_route":"mac-https"
    });
    if let Some(value) = budget {
        scenario["budget_micros"] = json!(value);
    }
    let scenario_path = repo.0.join("scenario.json");
    fs::write(&scenario_path, scenario.to_string()).unwrap();
    let output = invoke(&repo.0, &pin, Some(&scenario_path));
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    serde_json::from_slice(&output.stdout).unwrap()
}

#[test]
fn receipt_ranked_free_fallback_avoids_saturated_personal_and_cmux_routes_and_supports_mac_only() {
    // The Mac is saturated. cmux has the highest fit, but its paid price is
    // over budget. The eligible free Linux route wins.
    let personal_saturated = fallback_preview(
        &[
            (
                "example.mac",
                "mac-account",
                "machine.mac",
                "mac-https",
                0,
                0,
                10_000,
                10_000,
            ),
            (
                "example.linux",
                "linux-account",
                "machine.linux",
                "linux-https",
                0,
                6,
                8_000,
                8_500,
            ),
            (
                "example.cmux",
                "cmux-account",
                "machine.cmux",
                "cmux-rpc",
                1,
                9,
                9_500,
                9_500,
            ),
        ],
        Some(0),
    );
    assert_eq!(personal_saturated["placement"]["dispatch"], false);
    assert_eq!(
        personal_saturated["placement"]["selected"]["machine"],
        "machine.linux"
    );
    assert!(personal_saturated["placement"]["excluded"]
        .to_string()
        .contains("insufficient verified route capacity"));
    assert!(personal_saturated["placement"]["excluded"]
        .to_string()
        .contains("route exceeds budget"));

    // The cmux machine is saturated. Between equal-fit free personal routes,
    // the Mac's larger verified capacity wins.
    let cmux_saturated = fallback_preview(
        &[
            (
                "example.mac",
                "mac-account",
                "machine.mac",
                "mac-https",
                0,
                5,
                9_000,
                9_000,
            ),
            (
                "example.linux",
                "linux-account",
                "machine.linux",
                "linux-https",
                0,
                3,
                9_000,
                9_000,
            ),
            (
                "example.cmux",
                "cmux-account",
                "machine.cmux",
                "cmux-rpc",
                0,
                0,
                10_000,
                10_000,
            ),
        ],
        Some(0),
    );
    assert_eq!(
        cmux_saturated["placement"]["selected"]["machine"],
        "machine.mac"
    );

    // An iOS-only task that can run only on the Mac keeps that Mac selected.
    let mac_only = fallback_preview(
        &[(
            "example.mac",
            "mac-account",
            "machine.mac",
            "mac-https",
            0,
            2,
            8_000,
            8_000,
        )],
        None,
    );
    assert_eq!(mac_only["placement"]["selected"]["machine"], "machine.mac");
    assert_eq!(mac_only["placement"]["considered_candidates"], 1);
}

#[test]
fn route_ranking_orders_fit_capacity_reliability_then_incumbent() {
    let by_fit = fallback_preview(
        &[
            (
                "example.mac",
                "mac-account",
                "machine.mac",
                "mac-https",
                0,
                8,
                8_000,
                9_000,
            ),
            (
                "example.linux",
                "linux-account",
                "machine.linux",
                "linux-https",
                0,
                1,
                9_000,
                1_000,
            ),
        ],
        Some(0),
    );
    assert_eq!(by_fit["placement"]["selected"]["machine"], "machine.linux");

    // At equal fit, more capacity wins before a higher reliability score.
    let by_capacity = fallback_preview(
        &[
            (
                "example.mac",
                "mac-account",
                "machine.mac",
                "mac-https",
                0,
                5,
                9_000,
                8_000,
            ),
            (
                "example.linux",
                "linux-account",
                "machine.linux",
                "linux-https",
                0,
                4,
                9_000,
                10_000,
            ),
        ],
        Some(0),
    );
    assert_eq!(
        by_capacity["placement"]["selected"]["machine"],
        "machine.mac"
    );

    // At equal fit and capacity, recent reliability wins before incumbent.
    let by_reliability = fallback_preview(
        &[
            (
                "example.mac",
                "mac-account",
                "machine.mac",
                "mac-https",
                0,
                5,
                9_000,
                8_000,
            ),
            (
                "example.linux",
                "linux-account",
                "machine.linux",
                "linux-https",
                0,
                5,
                9_000,
                9_000,
            ),
        ],
        Some(0),
    );
    assert_eq!(
        by_reliability["placement"]["selected"]["machine"],
        "machine.linux"
    );

    // When all measured dimensions tie, the incumbent wins before stable IDs.
    let repo = Repo::new();
    repo.catalog(&fallback_catalog());
    let pin = repo.commit();
    let tied = [
        (
            "example.mac",
            "mac-account",
            "machine.mac",
            "mac-https",
            0,
            5,
            9_000,
            9_000,
        ),
        (
            "example.linux",
            "linux-account",
            "machine.linux",
            "linux-https",
            0,
            5,
            9_000,
            9_000,
        ),
    ];
    let (capability_receipts, route_receipts) = fallback_receipts(&pin, &tied);
    let scenario_path = repo.0.join("scenario.json");
    fs::write(
        &scenario_path,
        json!({
            "now":100,"resource":"repo:demo","required_operations":["example.reader.read"],
            "capability_receipts":capability_receipts,"route_receipts":route_receipts,
            "incumbent_route":"linux-https"
        })
        .to_string(),
    )
    .unwrap();
    let output = invoke(&repo.0, &pin, Some(&scenario_path));
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let result: Value = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(result["placement"]["selected"]["machine"], "machine.linux");
    assert_eq!(
        result["placement"]["selected"]["route_ranking"]["incumbent"],
        true
    );
}

#[test]
fn stale_route_ranking_receipt_does_not_fall_back_to_legacy_machine_order() {
    let repo = Repo::new();
    repo.catalog(&fallback_catalog());
    let pin = repo.commit();
    let routes = [
        (
            "example.mac",
            "mac-account",
            "machine.mac",
            "mac-https",
            0,
            3,
            8_000,
            8_000,
        ),
        (
            "example.linux",
            "linux-account",
            "machine.linux",
            "linux-https",
            0,
            6,
            9_000,
            9_000,
        ),
    ];
    let (capability_receipts, mut route_receipts) = fallback_receipts(&pin, &routes);
    for receipt in &mut route_receipts {
        receipt["expires_at"] = json!(500);
    }
    let mut capability_receipts = capability_receipts;
    for receipt in &mut capability_receipts {
        receipt["expires_at"] = json!(500);
    }
    let scenario_path = repo.0.join("scenario.json");
    fs::write(
        &scenario_path,
        json!({
            "now":400,"resource":"repo:demo","required_operations":["example.reader.read"],
            "capability_receipts":capability_receipts,"route_receipts":route_receipts
        })
        .to_string(),
    )
    .unwrap();
    let output = invoke(&repo.0, &pin, Some(&scenario_path));
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let result: Value = serde_json::from_slice(&output.stdout).unwrap();
    assert!(result["placement"]["selected"].is_null());
    assert_eq!(result["placement"]["dispatch"], false);
    assert!(result["placement"]["excluded"]
        .to_string()
        .contains("no fresh exact route-ranking receipt"));
    assert!(result["placement"]["excluded"]
        .to_string()
        .contains("older than five minutes"));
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

#[test]
fn handbook_is_loaded_from_the_pinned_commit_and_validated() {
    let repo = Repo::new();
    repo.catalog(&catalog());
    let handbook = repo.0.join("mairon/handbook.json");
    fs::write(
        &handbook,
        json!({"version":1,
            "tools":[{"tool":"example.reader","guidance":"Read only."}],
            "repos":[{"repo":"example/project","rules":["Open draft PRs first."]}]})
        .to_string(),
    )
    .unwrap();
    run_git(&repo.0, &["add", "mairon/handbook.json"]);
    let pinned = repo.commit();
    fs::write(&handbook, "not json").unwrap();

    let output = invoke(&repo.0, &pinned, None);
    assert!(output.status.success());
    let result: Value = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(result["handbook"]["tools"][0]["tool"], "example.reader");
    assert_eq!(
        result["handbook"]["repos"][0]["rules"][0],
        "Open draft PRs first."
    );

    fs::write(
        &handbook,
        json!({"version":1,"tools":[{"tool":"unknown.tool","guidance":"x"}]}).to_string(),
    )
    .unwrap();
    run_git(&repo.0, &["add", "mairon/handbook.json"]);
    let bad = repo.commit();
    assert!(!invoke(&repo.0, &bad, None).status.success());
}

#[test]
fn dispatch_command_enqueues_one_job_and_retry_adds_none() {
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
            "dispatch": {"request_id": "r1", "host": "linux", "payload": "inspect the project"},
            "capability_receipts": [{
                "assistant": "example.agent", "account": "account-1",
                "machine": "example.machine", "tool": "example.reader",
                "operation": "read", "resource": "repo:example/project",
                "route": "local", "tool_version": "v1", "catalog_sha": pinned,
                "outcome": "pass", "receipt_verified": true, "identity_verified": true,
                "authorization_verified": true, "independent": true,
                "evidence_sha256": "a".repeat(64), "observed_at": 50, "expires_at": 150,
                "available": true,
                "cost": {"assistant_micros": 0, "tool_micros": 0, "host_micros": 0}
            }]
        })
        .to_string(),
    )
    .unwrap();
    let queue = repo.0.join("queue");
    let run = || {
        Command::new(BIN)
            .arg("dispatch")
            .arg(&repo.0)
            .arg(&pinned)
            .arg(&scenario_path)
            .arg(&queue)
            .output()
            .unwrap()
    };
    let first = run();
    assert!(
        first.status.success(),
        "{}",
        String::from_utf8_lossy(&first.stderr)
    );
    let first: Value = serde_json::from_slice(&first.stdout).unwrap();
    assert_eq!(first["dispatch"], true);
    assert_eq!(first["selected"]["assistant"], "example.agent");

    let retry: Value = serde_json::from_slice(&run().stdout).unwrap();
    assert_eq!(retry["already_enqueued"], true);
    let listed = Command::new(BIN)
        .arg("queue")
        .arg(&queue)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    listed
        .stdin
        .as_ref()
        .unwrap()
        .write_all(br#"{"op":"list"}"#)
        .unwrap();
    let listed = listed.wait_with_output().unwrap();
    let listed: Value = serde_json::from_slice(&listed.stdout).unwrap();
    assert_eq!(listed["jobs"].as_array().unwrap().len(), 1);
}
