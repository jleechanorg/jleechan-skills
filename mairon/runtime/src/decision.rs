//! Decision records share the supervisor's transaction and are never used to execute effects.
use serde_json::{json, Value};
use sha2::{Digest, Sha256};

fn id(v: &Value) -> Result<&str, String> {
    v.as_str()
        .filter(|s| {
            !s.is_empty()
                && s.len() <= 128
                && s.bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b"-_:.".contains(&b))
        })
        .ok_or_else(|| "invalid identifier".into())
}

fn text(v: &Value, max: usize) -> Result<&str, String> {
    v.as_str()
        .filter(|s| !s.trim().is_empty() && s.len() <= max && !s.chars().any(char::is_control))
        .ok_or_else(|| "invalid decision text".into())
}

fn shape(v: &Value, names: &[&str]) -> Result<(), String> {
    if v.as_object()
        .is_some_and(|o| o.keys().all(|k| names.contains(&k.as_str())))
    {
        Ok(())
    } else {
        Err("unexpected decision fields".into())
    }
}

/// Owner-only gates from the stall-fix design D1, plus a choice only the owner can make.
#[derive(Debug, serde::Deserialize)]
#[serde(rename_all = "snake_case")]
enum Gate {
    Merge,
    ForcePush,
    Delete,
    Credential,
    Spend,
    ProdDeploy,
    StoreDistribution,
    ExternalMessage,
    OwnerChoice,
}

fn digest(v: &Value) -> String {
    format!("{:x}", Sha256::digest(v.to_string().as_bytes()))
}

fn expired(card: &Value, now: u64) -> bool {
    card["deadline"]
        .as_u64()
        .is_some_and(|deadline| deadline <= now)
}

// Private Roadmap decision-queue design: the supervisor's local adapter boundary
// injects verified source attribution. Never expose these operations on the shared work bearer.
pub(super) fn apply(db: &mut Value, input: &Value, now: u64) -> Result<(Value, bool), String> {
    let op = input["op"].as_str().unwrap_or_default();
    if db.get("decision_queue").is_none() {
        db["decision_queue"] = json!({"cards":{}, "events":{}});
    }
    let state = &mut db["decision_queue"];
    if !state["cards"].is_object() || !state["events"].is_object() {
        return Err("invalid decision queue".into());
    }
    match op {
        "decision-intake" => {
            shape(input, &["op", "binding", "event_id", "key", "entry"])?;
            let binding = &input["binding"];
            shape(
                binding,
                &[
                    "route",
                    "conversation",
                    "instance",
                    "correlation_id",
                    "work_id",
                ],
            )?;
            let route = id(&binding["route"])?;
            let conversation = id(&binding["conversation"])?;
            let instance = id(&binding["instance"])?;
            for name in ["correlation_id", "work_id"] {
                if let Some(v) = binding.get(name) {
                    id(v)?;
                }
            }
            let event = digest(&json!([route, conversation, id(&input["event_id"])?]));
            let fingerprint = digest(input);
            if let Some(previous) = state["events"].get(&event) {
                if previous["fingerprint"] != fingerprint {
                    return Err("event payload mismatch".into());
                }
                return Ok((
                    json!({"decision_id":previous["decision_id"], "duplicate":true}),
                    false,
                ));
            }
            let key = id(&input["key"])?;
            let entry = &input["entry"];
            shape(
                entry,
                &[
                    "kind",
                    "summary",
                    "question",
                    "no_response",
                    "options",
                    "recommendation",
                    "target_ref",
                    "basis_ref",
                    "deadline",
                    "gate",
                ],
            )?;
            match entry["kind"].as_str() {
                Some("blocker") => {
                    if entry.get("gate").is_some() {
                        return Err("blocker entries must not carry gate".into());
                    }
                }
                Some("ask" | "human_decision") => {
                    serde_json::from_value::<Gate>(entry["gate"].clone())
                        .map_err(|e| format!("invalid gate: {e}"))?;
                }
                _ => return Err("invalid decision kind".into()),
            }
            for name in ["summary", "question", "no_response"] {
                text(&entry[name], 300)?;
            }
            for name in ["target_ref", "basis_ref"] {
                id(&entry[name])?;
            }
            if entry.get("deadline").is_some()
                && !entry["deadline"].as_u64().is_some_and(|t| t > now)
            {
                return Err("invalid or past deadline".into());
            }
            let options = entry["options"]
                .as_array()
                .filter(|a| a.len() <= 8)
                .ok_or("invalid options")?;
            let mut choice_ids = std::collections::HashSet::new();
            for option in options {
                shape(option, &["id", "label", "consequence"])?;
                if !choice_ids.insert(id(&option["id"])?) {
                    return Err("duplicate choice".into());
                }
                text(&option["label"], 100)?;
                text(&option["consequence"], 300)?;
            }
            if let Some(recommendation) = entry.get("recommendation") {
                if !choice_ids.contains(id(recommendation)?) {
                    return Err("unknown recommendation".into());
                }
            }
            let anchor = binding.get("correlation_id").map_or_else(
                || json!(["event", event]),
                |value| json!(["correlation", value]),
            );
            // Only identities from the supplied verified binding can link records across transports.
            let decision_id = digest(&json!([instance, binding["work_id"], anchor, key]));
            if let Some(current) = state["cards"].get(&decision_id) {
                if current["entry"] != *entry {
                    return Err("changed decision requires reconciliation".into());
                }
            } else {
                state["cards"][&decision_id] = json!({"id":decision_id,"revision":1,"state":"open",
                    "source":instance,"work_id":binding["work_id"],"entry":entry,"deadline":entry["deadline"],"created_at":now});
            }
            state["events"][&event] = json!({"decision_id":decision_id,"fingerprint":fingerprint});
            Ok((json!({"decision_id":decision_id,"duplicate":false}), true))
        }
        "decision-source-readback" => {
            shape(input, &["op", "binding", "event_id"])?;
            let binding = &input["binding"];
            let event = digest(&json!([
                id(&binding["route"])?,
                id(&binding["conversation"])?,
                id(&input["event_id"])?
            ]));
            let decision_id = state["events"].get(&event).ok_or("no decision receipt")?
                ["decision_id"]
                .as_str()
                .ok_or("invalid receipt")?;
            let card = state["cards"]
                .get(decision_id)
                .filter(|card| card["source"] == binding["instance"])
                .ok_or("no decision receipt")?;
            let current = if card["state"] == "open" && expired(card, now) {
                json!("expired")
            } else {
                card["state"].clone()
            };
            Ok((
                json!({"decision_id":decision_id, "revision":card["revision"], "state":current, "answer_receipt":card["answer_receipt"]}),
                false,
            ))
        }
        "decision-list" => {
            shape(input, &["op"])?;
            let cards = state["cards"].as_object().unwrap();
            let mut result = cards.values().cloned().collect::<Vec<_>>();
            for card in &mut result {
                if card["state"] == "open" && expired(card, now) {
                    card["state"] = json!("expired");
                }
            }
            result.sort_by_key(|card| {
                (
                    card["state"] != "open",
                    card["deadline"].as_u64().unwrap_or(u64::MAX),
                    card["created_at"].as_u64().unwrap_or(0),
                )
            });
            Ok((json!({"decisions":result,"as_of":now}), false))
        }
        "decision-answer" => {
            shape(
                input,
                &[
                    "op",
                    "decision_id",
                    "revision",
                    "basis_ref",
                    "choice_id",
                    "answer",
                ],
            )?;
            let decision_id = id(&input["decision_id"])?;
            let card = state["cards"]
                .get_mut(decision_id)
                .ok_or("unknown decision")?;
            if card["revision"] != input["revision"]
                || card["entry"]["basis_ref"] != input["basis_ref"]
            {
                return Err("stale decision".into());
            }
            let options = card["entry"]["options"]
                .as_array()
                .ok_or("invalid stored options")?;
            let answer = if options.is_empty() && input.get("choice_id").is_none() {
                json!({"answer":text(&input["answer"], 300)?})
            } else if input.get("answer").is_none()
                && options.iter().any(|o| o["id"] == input["choice_id"])
            {
                json!({"choice_id":input["choice_id"]})
            } else {
                return Err("unknown or ambiguous answer".into());
            };
            if card["state"] == "answered" && card["answer_receipt"]["value"] == answer {
                return Ok((json!({"decision":card}), false));
            }
            if card["state"] != "open" || expired(card, now) {
                return Err("decision is no longer actionable".into());
            }
            card["state"] = json!("answered");
            card["answer_receipt"] = json!({"value":answer,"at":now});
            Ok((json!({"decision":card}), true))
        }
        _ => Err("unsupported decision operation".into()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn intake(event: &str, key: &str) -> Value {
        json!({"op":"decision-intake","binding":{"route":"test-route","conversation":"example","instance":"example-assistant","correlation_id":"fixture-correlation"},"event_id":event,"key":key,"entry":{"kind":"ask","summary":"Example decision","question":"Use the fallback checkout?","no_response":"Wait","basis_ref":"revision-one","target_ref":"example-target","gate":"merge","options":[{"id":"wait","label":"Wait","consequence":"No change"}]}})
    }

    #[test]
    fn deduplicates_events_and_keeps_distinct_decisions_for_one_correlation() {
        let mut db = json!({"jobs":[]});
        let (first, _) = apply(&mut db, &intake("event-1", "checkout"), 20).unwrap();
        let (replay, changed) = apply(&mut db, &intake("event-1", "checkout"), 25).unwrap();
        assert!(!changed);
        assert_eq!(replay["decision_id"], first["decision_id"]);
        assert!(apply(&mut db, &intake("event-1", "another"), 26).is_err());
        let (second, _) = apply(&mut db, &intake("event-2", "another"), 27).unwrap();
        assert_ne!(first["decision_id"], second["decision_id"]);
    }

    #[test]
    fn answer_checks_basis_deadline_and_retry_does_not_replace_receipt() {
        let mut db = json!({"jobs":[]});
        let mut event = intake("event-1", "checkout");
        event["entry"]["deadline"] = json!(30);
        let (receipt, _) = apply(&mut db, &event, 20).unwrap();
        let mut answer = json!({"op":"decision-answer","decision_id":receipt["decision_id"],"revision":1,"basis_ref":"different","choice_id":"wait"});
        assert!(apply(&mut db, &answer, 22).is_err());
        answer["basis_ref"] = json!("revision-one");
        assert!(apply(&mut db, &answer, 30).is_err());
        let (first, _) = apply(&mut db, &answer, 23).unwrap();
        let (replay, changed) = apply(&mut db, &answer, 24).unwrap();
        assert!(!changed);
        assert_eq!(first, replay);
    }

    #[test]
    fn rejects_raw_fields_and_cross_conversation_event_id_collision() {
        let mut db = json!({"jobs":[]});
        let mut event = intake("event-1", "checkout");
        event["entry"]["raw_payload"] = json!("not retained");
        assert!(apply(&mut db, &event, 20).is_err());
        event["entry"]
            .as_object_mut()
            .unwrap()
            .remove("raw_payload");
        event["binding"]
            .as_object_mut()
            .unwrap()
            .remove("correlation_id");
        let (first, _) = apply(&mut db, &event, 20).unwrap();
        event["binding"]["conversation"] = json!("different-conversation");
        let (second, _) = apply(&mut db, &event, 20).unwrap();
        assert_ne!(first["decision_id"], second["decision_id"]);
    }
}
