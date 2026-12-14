//! Capability placement. `preview` is read-only and contacts nothing;
//! `dispatch` places the same scenario and enqueues one worker job.
use crate::registry::Catalog;
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, BTreeSet},
    path::Path,
};

const ROUTE_RANKING_MAX_AGE_SECS: u64 = 300;

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Scenario {
    now: u64,
    resource: String,
    required_operations: Vec<String>,
    #[serde(default)]
    requester: Option<Requester>,
    #[serde(default)]
    budget_micros: Option<u64>,
    capability_receipts: Vec<Receipt>,
    /// Optional, pinned measurements used only after capability and cost
    /// eligibility has been established. An empty list preserves the legacy
    /// deterministic ordering for older scenario files.
    #[serde(default)]
    route_receipts: Vec<RouteReceipt>,
    #[serde(default)]
    incumbent_route: Option<String>,
    #[serde(default = "default_required_capacity")]
    required_capacity: u32,
    #[serde(default)]
    busy_machines: Vec<String>,
    /// Only read by `dispatch`; `preview` ignores it.
    #[serde(default)]
    dispatch: Option<DispatchRequest>,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct DispatchRequest {
    request_id: String,
    host: String,
    payload: String,
}

fn default_required_capacity() -> u32 {
    1
}

#[derive(Clone, Debug, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
struct RouteReceipt {
    assistant: String,
    account: String,
    machine: String,
    route: String,
    resource: String,
    required_operations: Vec<String>,
    catalog_sha: String,
    task_fit_bps: u16,
    available_capacity: u32,
    reliability_bps: u16,
    available: bool,
    receipt_verified: bool,
    identity_verified: bool,
    authorization_verified: bool,
    evidence_sha256: String,
    observed_at: u64,
    expires_at: u64,
}

#[derive(Clone, Debug, Eq, Ord, PartialEq, PartialOrd)]
struct RouteReceiptKey {
    assistant: String,
    account: String,
    machine: String,
    route: String,
    resource: String,
    required_operations: Vec<String>,
    catalog_sha: String,
}

impl RouteReceipt {
    fn key(&self) -> RouteReceiptKey {
        let mut required_operations = self.required_operations.clone();
        required_operations.sort();
        required_operations.dedup();
        RouteReceiptKey {
            assistant: self.assistant.clone(),
            account: self.account.clone(),
            machine: self.machine.clone(),
            route: self.route.clone(),
            resource: self.resource.clone(),
            required_operations,
            catalog_sha: self.catalog_sha.clone(),
        }
    }
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct Requester {
    distinct_from: String,
}

#[derive(Clone, Debug, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
struct Cost {
    assistant_micros: Option<u64>,
    tool_micros: Option<u64>,
    host_micros: Option<u64>,
}

impl Cost {
    fn total(&self) -> Option<u64> {
        self.assistant_micros?
            .checked_add(self.tool_micros?)?
            .checked_add(self.host_micros?)
    }
}

#[derive(Clone, Debug, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
struct Receipt {
    assistant: String,
    account: String,
    machine: String,
    tool: String,
    operation: String,
    resource: String,
    route: String,
    tool_version: String,
    catalog_sha: String,
    outcome: String,
    receipt_verified: bool,
    identity_verified: bool,
    authorization_verified: bool,
    independent: bool,
    evidence_sha256: String,
    observed_at: u64,
    expires_at: u64,
    available: bool,
    cost: Option<Cost>,
}

#[derive(Clone, Debug, Eq, Ord, PartialEq, PartialOrd)]
struct ReceiptKey {
    assistant: String,
    account: String,
    machine: String,
    tool: String,
    operation: String,
    resource: String,
    route: String,
    tool_version: String,
    catalog_sha: String,
}

impl Receipt {
    fn key(&self) -> ReceiptKey {
        ReceiptKey {
            assistant: self.assistant.clone(),
            account: self.account.clone(),
            machine: self.machine.clone(),
            tool: self.tool.clone(),
            operation: self.operation.clone(),
            resource: self.resource.clone(),
            route: self.route.clone(),
            tool_version: self.tool_version.clone(),
            catalog_sha: self.catalog_sha.clone(),
        }
    }
}

#[derive(Clone)]
struct Candidate {
    assistant: String,
    account: String,
    machine: String,
    class: String,
    route: String,
    cost_micros: u64,
    preferred: bool,
    proofs: Vec<String>,
    ranking: Option<RouteRanking>,
    incumbent: bool,
}

#[derive(Clone, Debug, Eq, PartialEq)]
struct RouteRanking {
    task_fit_bps: u16,
    available_capacity: u32,
    reliability_bps: u16,
    observed_at: u64,
    evidence_sha256: String,
}

fn valid_sha(value: &str) -> bool {
    matches!(value.len(), 40 | 64) && value.bytes().all(|b| b.is_ascii_hexdigit())
}

fn valid_digest(value: &str) -> bool {
    value.len() == 64 && value.bytes().all(|b| b.is_ascii_hexdigit())
}

fn parse_operation(value: &str) -> Option<(&str, &str)> {
    let (tool, operation) = value.rsplit_once('.')?;
    if tool.is_empty() || operation.is_empty() {
        return None;
    }
    Some((tool, operation))
}

fn machine_rank(class: &str) -> u8 {
    match class {
        "assistant_cloud" => 0,
        "personal" => 1,
        "cmux_cloud" => 2,
        _ => u8::MAX,
    }
}

/// Select a capability-qualified route for inspection. The result is advisory
/// only: `dispatch` is always false and no machine or assistant is contacted.
/// Candidates need an exact passing capability proof, then rank by complete
/// verified cost so a zero-cost route precedes any paid one within budget.
pub(crate) fn preview(
    catalog: &Catalog,
    input: Scenario,
    catalog_sha: &str,
) -> Result<Value, String> {
    if catalog.version != 1 {
        return Err("placement requires catalog version 1".into());
    }
    if !valid_sha(catalog_sha) {
        return Err("catalog SHA must be a full Git commit".into());
    }

    if input.resource.trim().is_empty() {
        return Err("resource must be non-empty".into());
    }
    if input.required_operations.is_empty() {
        return Err("required_operations must not be empty".into());
    }
    if input.required_capacity == 0 {
        return Err("required_capacity must be greater than zero".into());
    }
    if input
        .incumbent_route
        .as_ref()
        .is_some_and(|route| route.trim().is_empty() || route.len() > 128 || route.trim() != route)
    {
        return Err("incumbent_route must be a non-empty route id".into());
    }

    let mut requirements = BTreeSet::new();
    for requested in &input.required_operations {
        let (tool, operation) = parse_operation(requested)
            .ok_or_else(|| format!("operation must be tool.operation: {requested}"))?;
        if !catalog
            .tools
            .iter()
            .any(|entry| entry.id == tool && entry.operations.iter().any(|op| op == operation))
        {
            return Err(format!("operation is not registered: {requested}"));
        }
        requirements.insert((tool.to_owned(), operation.to_owned()));
    }
    let mut normalized_operations: Vec<String> = requirements
        .iter()
        .map(|(tool, operation)| format!("{tool}.{operation}"))
        .collect();
    normalized_operations.sort();

    let route_ranking_requested = !input.route_receipts.is_empty();
    let mut route_latest: BTreeMap<RouteReceiptKey, RouteReceipt> = BTreeMap::new();
    let mut route_ambiguous = BTreeSet::new();
    let mut invalid_routes = Vec::new();
    for mut receipt in input.route_receipts {
        receipt.catalog_sha.make_ascii_lowercase();
        receipt.evidence_sha256.make_ascii_lowercase();
        let key = receipt.key();
        if receipt.task_fit_bps > 10_000
            || receipt.reliability_bps > 10_000
            || receipt.available_capacity > 1_000_000
            || receipt.expires_at <= receipt.observed_at
            || !valid_sha(&receipt.catalog_sha)
            || !valid_digest(&receipt.evidence_sha256)
        {
            return Err("malformed route-ranking receipt".into());
        }
        let mut reasons = Vec::new();
        if receipt.catalog_sha != catalog_sha {
            reasons.push("catalog pin mismatch");
        }
        if receipt.resource != input.resource
            || receipt.required_operations != normalized_operations
        {
            reasons.push("task scope mismatch");
        }
        if !receipt.receipt_verified
            || !receipt.identity_verified
            || !receipt.authorization_verified
        {
            reasons.push("receipt, identity, or authorization is unverified");
        }
        if receipt.observed_at > input.now {
            reasons.push("future observation");
        }
        if receipt.expires_at <= input.now {
            reasons.push("ranking receipt expired");
        }
        if receipt
            .observed_at
            .saturating_add(ROUTE_RANKING_MAX_AGE_SECS)
            <= input.now
        {
            reasons.push("ranking receipt is older than five minutes");
        }
        if !reasons.is_empty() {
            invalid_routes.push(json!({
                "assistant":receipt.assistant,
                "machine":receipt.machine,
                "route":receipt.route,
                "reasons":reasons,
            }));
            continue;
        }
        match route_latest.get(&key) {
            Some(prior) if prior.observed_at > receipt.observed_at => {}
            Some(prior) if prior.observed_at == receipt.observed_at => {
                if prior != &receipt {
                    route_ambiguous.insert(key);
                }
            }
            _ => {
                route_ambiguous.remove(&key);
                route_latest.insert(key, receipt);
            }
        }
    }

    let mut latest: BTreeMap<ReceiptKey, Receipt> = BTreeMap::new();
    let mut ambiguous = BTreeSet::new();
    let mut invalid = Vec::new();
    for mut receipt in input.capability_receipts {
        receipt.catalog_sha.make_ascii_lowercase();
        receipt.evidence_sha256.make_ascii_lowercase();
        let key = receipt.key();
        let mut reasons = Vec::new();
        if receipt.catalog_sha != catalog_sha {
            reasons.push("catalog pin mismatch");
        }
        if !receipt.receipt_verified {
            reasons.push("receipt authenticity unverified");
        }
        // A malformed scenario cannot establish that a paid alternative is necessary.
        if !valid_sha(&receipt.catalog_sha)
            || !valid_digest(&receipt.evidence_sha256)
            || receipt.expires_at <= receipt.observed_at
            || !matches!(receipt.outcome.as_str(), "pass" | "fail")
        {
            return Err("malformed capability receipt".into());
        }
        if receipt.observed_at > input.now {
            reasons.push("future observation");
        }
        if !reasons.is_empty() {
            invalid.push(json!({"assistant":receipt.assistant,"machine":receipt.machine,"tool":receipt.tool,"operation":receipt.operation,"reasons":reasons}));
            continue;
        }
        match latest.get(&key) {
            Some(prior) if prior.observed_at > receipt.observed_at => {}
            Some(prior) if prior.observed_at == receipt.observed_at => {
                if prior != &receipt {
                    ambiguous.insert(key);
                }
            }
            _ => {
                ambiguous.remove(&key);
                latest.insert(key, receipt);
            }
        }
    }

    let distinct_from_account = match input.requester.as_ref() {
        Some(requester) => Some(
            catalog
                .assistants
                .iter()
                .find(|assistant| assistant.id == requester.distinct_from)
                .ok_or_else(|| "distinct_from assistant is not registered".to_owned())?
                .account
                .as_str(),
        ),
        None => None,
    };

    let mut candidates = Vec::new();
    let mut excluded = invalid;
    excluded.extend(invalid_routes);
    for assistant in &catalog.assistants {
        if input.requester.as_ref().is_some_and(|r| {
            assistant.id == r.distinct_from
                || distinct_from_account.is_some_and(|account| assistant.account == account)
        }) {
            excluded.push(json!({"assistant":assistant.id,"reason":"reviewer must use a distinct assistant account"}));
            continue;
        }
        if assistant.machines.is_empty() {
            excluded.push(json!({"assistant":assistant.id,"reason":"no registered machine"}));
        }
        for machine_id in &assistant.machines {
            let Some(machine) = catalog.machines.iter().find(|m| &m.id == machine_id) else {
                excluded.push(json!({"assistant":assistant.id,"machine":machine_id,"reason":"machine is not registered"}));
                continue;
            };
            if input.busy_machines.iter().any(|busy| busy == machine_id) {
                excluded.push(json!({"assistant":assistant.id,"machine":machine_id,"reason":"machine is busy"}));
                continue;
            }
            let mut chosen_proofs = Vec::new();
            let mut total_cost = 0_u64;
            let mut failure = None;
            for (tool_id, operation) in &requirements {
                if !assistant.tools.iter().any(|t| t == tool_id) {
                    failure = Some(format!("assistant lacks tool {tool_id}"));
                    break;
                }
                let Some(tool) = catalog.tools.iter().find(|t| &t.id == tool_id) else {
                    failure = Some(format!("tool {tool_id} is not registered"));
                    break;
                };
                let key = ReceiptKey {
                    assistant: assistant.id.clone(),
                    account: assistant.account.clone(),
                    machine: machine.id.clone(),
                    tool: tool_id.clone(),
                    operation: operation.clone(),
                    resource: input.resource.clone(),
                    route: machine.route.clone(),
                    tool_version: tool.version.clone(),
                    catalog_sha: catalog_sha.to_owned(),
                };
                if ambiguous.contains(&key) {
                    failure = Some(format!("ambiguous receipts for {tool_id}.{operation}"));
                    break;
                }
                let Some(receipt) = latest.get(&key) else {
                    failure = Some(format!(
                        "no exact capability proof for {tool_id}.{operation}"
                    ));
                    break;
                };
                if receipt.outcome != "pass"
                    || !receipt.identity_verified
                    || !receipt.authorization_verified
                    || !receipt.available
                {
                    failure = Some(format!(
                        "latest proof is unavailable for {tool_id}.{operation}"
                    ));
                    break;
                }
                if receipt.expires_at <= input.now {
                    failure = Some(format!("proof expired for {tool_id}.{operation}"));
                    break;
                }
                if input.requester.is_some() && !receipt.independent {
                    failure = Some(format!(
                        "reviewer independence unverified for {tool_id}.{operation}"
                    ));
                    break;
                }
                let Some(cost) = receipt.cost.as_ref().and_then(Cost::total) else {
                    failure = Some(format!(
                        "complete cost is unknown for {tool_id}.{operation}"
                    ));
                    break;
                };
                let Some(checked_total) = total_cost.checked_add(cost) else {
                    failure = Some("cost total overflow".into());
                    break;
                };
                total_cost = checked_total;
                chosen_proofs.push(receipt.evidence_sha256.clone());
            }
            if let Some(reason) = failure {
                excluded
                    .push(json!({"assistant":assistant.id,"machine":machine.id,"reason":reason}));
                continue;
            }
            if total_cost > 0 && input.budget_micros.is_none() {
                excluded.push(json!({"assistant":assistant.id,"machine":machine.id,"reason":"explicit budget required for priced route"}));
                continue;
            }
            if input
                .budget_micros
                .is_some_and(|budget| total_cost > budget)
            {
                excluded.push(json!({"assistant":assistant.id,"machine":machine.id,"reason":"route exceeds budget"}));
                continue;
            }
            let ranking = if !route_ranking_requested {
                None
            } else {
                let key = RouteReceiptKey {
                    assistant: assistant.id.clone(),
                    account: assistant.account.clone(),
                    machine: machine.id.clone(),
                    route: machine.route.clone(),
                    resource: input.resource.clone(),
                    required_operations: normalized_operations.clone(),
                    catalog_sha: catalog_sha.to_owned(),
                };
                if route_ambiguous.contains(&key) {
                    excluded.push(json!({"assistant":assistant.id,"machine":machine.id,"reason":"ambiguous route-ranking receipts"}));
                    continue;
                }
                let Some(receipt) = route_latest.get(&key) else {
                    excluded.push(json!({"assistant":assistant.id,"machine":machine.id,"reason":"no fresh exact route-ranking receipt"}));
                    continue;
                };
                if !receipt.available || receipt.available_capacity < input.required_capacity {
                    excluded.push(json!({
                        "assistant":assistant.id,
                        "machine":machine.id,
                        "reason":"insufficient verified route capacity",
                        "required_capacity":input.required_capacity,
                        "available_capacity":receipt.available_capacity,
                    }));
                    continue;
                }
                Some(RouteRanking {
                    task_fit_bps: receipt.task_fit_bps,
                    available_capacity: receipt.available_capacity,
                    reliability_bps: receipt.reliability_bps,
                    observed_at: receipt.observed_at,
                    evidence_sha256: receipt.evidence_sha256.clone(),
                })
            };
            candidates.push(Candidate {
                assistant: assistant.id.clone(),
                account: assistant.account.clone(),
                machine: machine.id.clone(),
                class: machine.class.clone(),
                route: machine.route.clone(),
                cost_micros: total_cost,
                preferred: assistant.preferred,
                proofs: chosen_proofs,
                ranking,
                incumbent: input
                    .incumbent_route
                    .as_deref()
                    .is_some_and(|route| route == machine.route),
            });
        }
    }

    candidates.sort_by(|a, b| {
        a.cost_micros
            .cmp(&b.cost_micros)
            .then_with(|| match (&a.ranking, &b.ranking) {
                (Some(a_rank), Some(b_rank)) => b_rank
                    .task_fit_bps
                    .cmp(&a_rank.task_fit_bps)
                    .then_with(|| b_rank.available_capacity.cmp(&a_rank.available_capacity))
                    .then_with(|| b_rank.reliability_bps.cmp(&a_rank.reliability_bps))
                    .then_with(|| b.incumbent.cmp(&a.incumbent)),
                _ => b
                    .preferred
                    .cmp(&a.preferred)
                    .then_with(|| machine_rank(&a.class).cmp(&machine_rank(&b.class))),
            })
            .then_with(|| a.assistant.cmp(&b.assistant))
            .then_with(|| a.machine.cmp(&b.machine))
    });
    let selected = candidates.first().map(|candidate| {
        json!({
            "assistant": candidate.assistant,
            "account": candidate.account,
            "machine": candidate.machine,
            "machine_class": candidate.class,
            "route": candidate.route,
            "cost_micros": candidate.cost_micros,
            "evidence_sha256": candidate.proofs,
            "route_ranking":candidate.ranking.as_ref().map(|rank| json!({
                "task_fit_bps":rank.task_fit_bps,
                "available_capacity":rank.available_capacity,
                "reliability_bps":rank.reliability_bps,
                "observed_at":rank.observed_at,
                "evidence_sha256":rank.evidence_sha256,
                "incumbent":candidate.incumbent,
            })),
        })
    });
    Ok(json!({
        "mode":"advisory_preview",
        "catalog_sha":catalog_sha,
        "dispatch":false,
        "selected":selected,
        "selection_order":if !route_ranking_requested {
            vec!["verified total cost ascending","assistant preference","assistant cloud","personal host","cmux cloud","stable IDs"]
        } else {
            vec!["verified total cost ascending","current task fit descending","available capacity descending","recent reliability descending","incumbent route","stable IDs"]
        },
        "considered_candidates":candidates.len(),
        "excluded":excluded,
    }))
}

/// Place the scenario and enqueue exactly one `agent` job on the worker queue.
/// The job id derives from the caller's `request_id`, so a retry returns the
/// already queued job instead of placing or enqueuing again. When no route
/// qualifies (no proof, unavailable, or over budget) nothing is enqueued and the
/// error lists every exclusion reason. The worker still needs a local grant
/// before it runs an agent job; dispatch never grants.
pub(crate) fn dispatch(
    catalog: &Catalog,
    input: Scenario,
    catalog_sha: &str,
    queue_dir: &Path,
) -> Result<Value, String> {
    let request = input
        .dispatch
        .clone()
        .ok_or_else(|| "scenario needs a dispatch request".to_owned())?;
    if request.request_id.is_empty()
        || request.request_id.len() > 64
        || !request
            .request_id
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
    {
        return Err("request_id must be 1-64 letters, digits, - or _".into());
    }
    let job_id = format!("place-{}", request.request_id);
    let submit = json!({"op":"submit","id":job_id,"kind":"agent","host":request.host,"payload":request.payload});

    let queued = crate::queue::request(queue_dir, json!({"op":"list"}))?;
    if queued["jobs"]
        .as_array()
        .is_some_and(|jobs| jobs.iter().any(|job| job["id"] == job_id))
    {
        let existing = crate::queue::request(queue_dir, submit)?;
        return Ok(
            json!({"mode":"dispatch","dispatch":true,"already_enqueued":true,"job":existing["job"]}),
        );
    }

    let mut placed = preview(catalog, input, catalog_sha)?;
    if placed["selected"].is_null() {
        let reasons: Vec<&str> = placed["excluded"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|entry| entry["reason"].as_str())
            .collect();
        return Err(format!(
            "placement refused, nothing enqueued: {}",
            if reasons.is_empty() {
                "no assistant is registered".to_owned()
            } else {
                reasons.join("; ")
            }
        ));
    }
    let queued = crate::queue::request(queue_dir, submit)?;
    placed["mode"] = json!("dispatch");
    placed["dispatch"] = json!(true);
    placed["already_enqueued"] = json!(false);
    placed["job"] = queued["job"].clone();
    Ok(placed)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::registry::{Assistant, Machine, Tool};

    const SHA: &str = "0123456789abcdef0123456789abcdef01234567";

    fn preview(catalog: &Catalog, scenario: &Value, sha: &str) -> Result<Value, String> {
        super::preview(
            catalog,
            serde_json::from_value(scenario.clone()).map_err(|e| e.to_string())?,
            sha,
        )
    }

    fn catalog() -> Catalog {
        Catalog {
            version: 1,
            tools: vec![Tool {
                id: "repo.reader".into(),
                version: "v1".into(),
                operations: vec!["read".into(), "write".into()],
            }],
            assistants: vec![
                Assistant {
                    id: "assistant.dot".into(),
                    account: "dot-account".into(),
                    adapter: "dot-v1".into(),
                    preferred: true,
                    machines: vec!["machine.dot-cloud".into(), "machine.dot-personal".into()],
                    tools: vec!["repo.reader".into()],
                },
                Assistant {
                    id: "assistant.instinct".into(),
                    account: "instinct-account".into(),
                    adapter: "imessage-v1".into(),
                    preferred: true,
                    machines: vec!["machine.instinct-cloud".into()],
                    tools: vec!["repo.reader".into()],
                },
                Assistant {
                    id: "assistant.other".into(),
                    account: "other-account".into(),
                    adapter: "cli-v1".into(),
                    preferred: false,
                    machines: vec!["machine.other".into()],
                    tools: vec!["repo.reader".into()],
                },
            ],
            machines: vec![
                Machine {
                    id: "machine.dot-cloud".into(),
                    class: "assistant_cloud".into(),
                    route: "dot-https".into(),
                },
                Machine {
                    id: "machine.dot-personal".into(),
                    class: "personal".into(),
                    route: "ssh".into(),
                },
                Machine {
                    id: "machine.instinct-cloud".into(),
                    class: "assistant_cloud".into(),
                    route: "imessage".into(),
                },
                Machine {
                    id: "machine.other".into(),
                    class: "cmux_cloud".into(),
                    route: "cmux".into(),
                },
            ],
        }
    }

    fn receipt(assistant: &str, account: &str, machine: &str, cost: u64) -> Value {
        let route = match machine {
            "machine.dot-cloud" => "dot-https",
            "machine.dot-personal" => "ssh",
            "machine.instinct-cloud" => "imessage",
            _ => "cmux",
        };
        json!({
            "assistant":assistant,"account":account,"machine":machine,
            "tool":"repo.reader","operation":"read","resource":"repo:demo",
            "route":route,"tool_version":"v1","catalog_sha":SHA,
            "outcome":"pass","receipt_verified":true,"identity_verified":true,"authorization_verified":true,
            "independent":true,"evidence_sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "observed_at":90,"expires_at":200,"available":true,
            "cost":{"assistant_micros":cost,"tool_micros":0,"host_micros":0}
        })
    }

    fn scenario(receipts: Vec<Value>) -> Value {
        json!({"now":100,"resource":"repo:demo","required_operations":["repo.reader.read"],
            "capability_receipts":receipts,"busy_machines":[]})
    }

    fn selected(value: &Value) -> &Value {
        &value["selected"]
    }

    #[test]
    fn zero_cost_route_beats_preferred_paid_assistant() {
        let mut options = catalog();
        options.assistants[1].preferred = false;
        let mut input = scenario(vec![
            receipt("assistant.dot", "dot-account", "machine.dot-cloud", 8),
            receipt(
                "assistant.instinct",
                "instinct-account",
                "machine.instinct-cloud",
                0,
            ),
        ]);
        input["budget_micros"] = json!(10);
        let result = preview(&options, &input, SHA).unwrap();
        assert_eq!(result["considered_candidates"], 2);
        assert_eq!(selected(&result)["assistant"], "assistant.instinct");
        assert_eq!(selected(&result)["cost_micros"], 0);
        assert_eq!(result["dispatch"], false);
    }

    #[test]
    fn assistant_cloud_beats_personal_host_at_equal_cost() {
        let result = preview(
            &catalog(),
            &scenario(vec![
                receipt("assistant.dot", "dot-account", "machine.dot-cloud", 0),
                receipt("assistant.dot", "dot-account", "machine.dot-personal", 0),
            ]),
            SHA,
        )
        .unwrap();
        assert_eq!(selected(&result)["machine"], "machine.dot-cloud");
    }

    #[test]
    fn priced_route_requires_explicit_budget_and_fits_budget() {
        let mut input = scenario(vec![receipt(
            "assistant.dot",
            "dot-account",
            "machine.dot-cloud",
            7,
        )]);
        let result = preview(&catalog(), &input, SHA).unwrap();
        assert!(selected(&result).is_null());
        assert!(result["excluded"].to_string().contains("explicit budget"));

        input["budget_micros"] = json!(7);
        assert_eq!(
            selected(&preview(&catalog(), &input, SHA).unwrap())["cost_micros"],
            7
        );
        input["budget_micros"] = json!(6);
        assert!(selected(&preview(&catalog(), &input, SHA).unwrap()).is_null());
    }

    #[test]
    fn incomplete_or_mismatched_operation_proof_cannot_qualify() {
        let mut proof = receipt("assistant.dot", "dot-account", "machine.dot-cloud", 0);
        proof["resource"] = json!("repo:other");
        let mut input = scenario(vec![proof]);
        assert!(selected(&preview(&catalog(), &input, SHA).unwrap()).is_null());
        input["capability_receipts"][0]["resource"] = json!("repo:demo");
        input["required_operations"] = json!(["repo.reader.read", "repo.reader.write"]);
        assert!(selected(&preview(&catalog(), &input, SHA).unwrap()).is_null());
    }

    #[test]
    fn malformed_free_receipt_cannot_promote_a_paid_alternative() {
        let mut input = scenario(vec![
            receipt("assistant.dot", "dot-account", "machine.dot-cloud", 5),
            receipt(
                "assistant.instinct",
                "instinct-account",
                "machine.instinct-cloud",
                0,
            ),
        ]);
        input["budget_micros"] = json!(5);
        for (field, value) in [
            ("evidence_sha256", json!("invalid")),
            ("expires_at", json!(89)),
            ("outcome", json!("typo")),
            ("catalog_sha", json!("partial")),
        ] {
            let mut malformed = input.clone();
            malformed["capability_receipts"][1][field] = value;
            assert!(preview(&catalog(), &malformed, SHA).is_err(), "{field}");
        }
    }

    #[test]
    fn newer_failure_supersedes_pass_and_equal_time_conflict_fails_closed() {
        let passed = receipt("assistant.dot", "dot-account", "machine.dot-cloud", 0);
        let mut failed = passed.clone();
        failed["outcome"] = json!("fail");
        failed["observed_at"] = json!(95);
        assert!(selected(
            &preview(
                &catalog(),
                &scenario(vec![passed.clone(), failed.clone()]),
                SHA
            )
            .unwrap()
        )
        .is_null());

        failed["observed_at"] = json!(90);
        assert!(selected(
            &preview(&catalog(), &scenario(vec![passed.clone(), failed]), SHA).unwrap()
        )
        .is_null());

        let mut renewed = passed.clone();
        renewed["observed_at"] = json!(95);
        assert_eq!(
            selected(&preview(&catalog(), &scenario(vec![passed.clone(), renewed]), SHA).unwrap())
                ["assistant"],
            "assistant.dot"
        );

        let mut failed_auth = passed.clone();
        failed_auth["outcome"] = json!("fail");
        failed_auth["identity_verified"] = json!(false);
        failed_auth["observed_at"] = json!(96);
        assert!(
            selected(&preview(&catalog(), &scenario(vec![passed, failed_auth]), SHA).unwrap())
                .is_null()
        );
    }

    #[test]
    fn expired_future_unverified_busy_and_wrong_pin_proofs_are_rejected() {
        let base = receipt("assistant.dot", "dot-account", "machine.dot-cloud", 0);
        for mutate in 0..5 {
            let mut proof = base.clone();
            match mutate {
                0 => proof["expires_at"] = json!(100),
                1 => proof["observed_at"] = json!(101),
                2 => proof["identity_verified"] = json!(false),
                3 => proof["catalog_sha"] = json!("1111111111111111111111111111111111111111"),
                _ => {}
            }
            let mut input = scenario(vec![proof]);
            if mutate == 4 {
                input["busy_machines"] = json!(["machine.dot-cloud"]);
            }
            assert!(selected(&preview(&catalog(), &input, SHA).unwrap()).is_null());
        }
    }

    #[test]
    fn reviewer_constraint_excludes_writer_and_requires_independent_receipts() {
        let mut input = scenario(vec![
            receipt("assistant.dot", "dot-account", "machine.dot-cloud", 0),
            receipt(
                "assistant.instinct",
                "instinct-account",
                "machine.instinct-cloud",
                0,
            ),
        ]);
        input["requester"] = json!({"distinct_from":"assistant.dot"});
        assert_eq!(
            selected(&preview(&catalog(), &input, SHA).unwrap())["assistant"],
            "assistant.instinct"
        );
        input["capability_receipts"][1]["independent"] = json!(false);
        assert!(selected(&preview(&catalog(), &input, SHA).unwrap()).is_null());

        input["requester"] = json!({"distinct_from":"assistant.unknown"});
        assert!(preview(&catalog(), &input, SHA).is_err());

        let mut catalog = catalog();
        catalog.assistants[1].account = "dot-account".into();
        input["capability_receipts"][1]["account"] = json!("dot-account");
        input["requester"] = json!({"distinct_from":"assistant.dot"});
        input["capability_receipts"][1]["independent"] = json!(true);
        assert!(selected(&preview(&catalog, &input, SHA).unwrap()).is_null());
    }

    #[test]
    fn repeated_requirements_are_charged_once_and_overflow_is_excluded() {
        let proof = receipt("assistant.dot", "dot-account", "machine.dot-cloud", 4);
        let mut input = scenario(vec![proof.clone()]);
        input["required_operations"] = json!(["repo.reader.read", "repo.reader.read"]);
        input["budget_micros"] = json!(4);
        assert_eq!(
            selected(&preview(&catalog(), &input, SHA).unwrap())["cost_micros"],
            4
        );

        input["budget_micros"] = json!(u64::MAX);
        input["capability_receipts"][0]["cost"]["assistant_micros"] = json!(u64::MAX);
        input["capability_receipts"][0]["cost"]["tool_micros"] = json!(1);
        assert!(selected(&preview(&catalog(), &input, SHA).unwrap()).is_null());
    }

    #[test]
    fn per_operation_assistant_tool_and_host_costs_are_all_summed() {
        let mut read = receipt("assistant.dot", "dot-account", "machine.dot-cloud", 1);
        read["cost"]["tool_micros"] = json!(2);
        read["cost"]["host_micros"] = json!(3);
        let mut write = read.clone();
        write["operation"] = json!("write");
        write["cost"]["assistant_micros"] = json!(7);
        write["cost"]["tool_micros"] = json!(8);
        write["cost"]["host_micros"] = json!(9);

        let mut input = scenario(vec![read, write]);
        input["required_operations"] = json!(["repo.reader.read", "repo.reader.write"]);
        input["budget_micros"] = json!(30);
        assert_eq!(
            selected(&preview(&catalog(), &input, SHA).unwrap())["cost_micros"],
            30
        );

        input["capability_receipts"][1]["cost"]["host_micros"] = Value::Null;
        assert!(selected(&preview(&catalog(), &input, SHA).unwrap()).is_null());
    }

    fn queue_dir() -> std::path::PathBuf {
        static NEXT: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);
        std::env::temp_dir().join(format!(
            "mairon-placement-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, std::sync::atomic::Ordering::Relaxed)
        ))
    }

    fn dispatch_input(receipts: Vec<Value>) -> Value {
        let mut input = scenario(receipts);
        input["dispatch"] =
            json!({"request_id":"req-1","host":"linux","payload":"review the repo"});
        input
    }

    fn run_dispatch(input: &Value, dir: &Path) -> Result<Value, String> {
        super::dispatch(
            &catalog(),
            serde_json::from_value(input.clone()).map_err(|e| e.to_string())?,
            SHA,
            dir,
        )
    }

    fn queued_jobs(dir: &Path) -> Vec<Value> {
        let listed = crate::queue::request(dir, json!({"op":"list"})).unwrap();
        listed["jobs"].as_array().unwrap().clone()
    }

    #[test]
    fn dispatch_picks_zero_cost_assistant_and_enqueues_one_job() {
        let dir = queue_dir();
        let mut options = catalog();
        options.assistants[1].preferred = false;
        let mut input = dispatch_input(vec![
            receipt("assistant.dot", "dot-account", "machine.dot-cloud", 8),
            receipt(
                "assistant.instinct",
                "instinct-account",
                "machine.instinct-cloud",
                0,
            ),
        ]);
        input["budget_micros"] = json!(10);
        let result =
            super::dispatch(&options, serde_json::from_value(input).unwrap(), SHA, &dir).unwrap();
        assert_eq!(result["selected"]["assistant"], "assistant.instinct");
        assert_eq!(result["dispatch"], true);
        let jobs = queued_jobs(&dir);
        assert_eq!(jobs.len(), 1);
        assert_eq!(jobs[0]["id"], "place-req-1");
        assert_eq!(jobs[0]["host"], "linux");
        assert_eq!(jobs[0]["status"], "queued");
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn dispatch_never_places_an_assistant_without_capability_proof() {
        let dir = queue_dir();
        let err = run_dispatch(&dispatch_input(vec![]), &dir).unwrap_err();
        assert!(err.contains("no exact capability proof"), "{err}");

        let mut unverified = receipt("assistant.dot", "dot-account", "machine.dot-cloud", 0);
        unverified["identity_verified"] = json!(false);
        assert!(run_dispatch(&dispatch_input(vec![unverified]), &dir).is_err());

        // Only the proven assistant is placed even though a free unproven one exists.
        let proven = receipt("assistant.dot", "dot-account", "machine.dot-cloud", 3);
        let mut input = dispatch_input(vec![proven]);
        input["budget_micros"] = json!(3);
        let result = run_dispatch(&input, &dir).unwrap();
        assert_eq!(result["selected"]["assistant"], "assistant.dot");
        assert_eq!(queued_jobs(&dir).len(), 1);
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn dispatch_retry_is_idempotent_and_conflicting_reuse_is_rejected() {
        let dir = queue_dir();
        let input = dispatch_input(vec![receipt(
            "assistant.dot",
            "dot-account",
            "machine.dot-cloud",
            0,
        )]);
        let first = run_dispatch(&input, &dir).unwrap();
        assert_eq!(first["already_enqueued"], false);

        // The retry succeeds even after the proof has expired and enqueues nothing new.
        let mut later = input.clone();
        later["now"] = json!(500);
        let retry = run_dispatch(&later, &dir).unwrap();
        assert_eq!(retry["already_enqueued"], true);
        assert_eq!(retry["job"]["id"], first["job"]["id"]);
        assert_eq!(queued_jobs(&dir).len(), 1);

        later["dispatch"]["payload"] = json!("different goal");
        assert!(run_dispatch(&later, &dir).is_err());
        assert_eq!(queued_jobs(&dir).len(), 1);
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn dispatch_refuses_over_budget_placement_with_reason() {
        let dir = queue_dir();
        let mut input = dispatch_input(vec![receipt(
            "assistant.dot",
            "dot-account",
            "machine.dot-cloud",
            7,
        )]);
        input["budget_micros"] = json!(6);
        let err = run_dispatch(&input, &dir).unwrap_err();
        assert!(err.contains("route exceeds budget"), "{err}");
        assert!(queued_jobs(&dir).is_empty());

        input["budget_micros"] = Value::Null;
        let err = run_dispatch(&input, &dir).unwrap_err();
        assert!(err.contains("explicit budget required"), "{err}");
        assert!(queued_jobs(&dir).is_empty());
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
