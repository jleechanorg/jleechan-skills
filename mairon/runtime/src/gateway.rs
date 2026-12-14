use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{io::Read, path::Path};
use tiny_http::{Header, Method, Response, Server};

fn authorized(input: &str, token: &str) -> bool {
    let actual = Sha256::digest(input.as_bytes());
    let expected = Sha256::digest(format!("Bearer {token}").as_bytes());
    actual
        .iter()
        .zip(expected.iter())
        .fold(0u8, |diff, (a, b)| diff | (a ^ b))
        == 0
}
fn redact_grants(response: &mut Value) {
    if let Some(job) = response.get_mut("job").and_then(Value::as_object_mut) {
        job.remove("grant");
    }
    if let Some(jobs) = response.get_mut("jobs").and_then(Value::as_array_mut) {
        for job in jobs.iter_mut().filter_map(Value::as_object_mut) {
            job.remove("grant");
        }
    }
}

fn handle(req: &mut tiny_http::Request, state: &Path, token: &str) -> (u16, Value) {
    if req.method() != &Method::Post || req.url() != "/v1/work" {
        return (404, json!({}));
    }
    if !req
        .headers()
        .iter()
        .any(|h| h.field.equiv("Authorization") && authorized(h.value.as_str(), token))
    {
        return (401, json!({"error":"unauthorized"}));
    }
    let mut body = Vec::new();
    if req.as_reader().take(65537).read_to_end(&mut body).is_err() || body.len() > 65536 {
        return (400, json!({}));
    }
    let Ok(input) = serde_json::from_slice::<Value>(&body) else {
        return (400, json!({}));
    };
    if !matches!(input["op"].as_str(), Some("list" | "submit" | "stop")) {
        return (403, json!({}));
    }
    match crate::queue::request(state, input) {
        Ok(mut v) => {
            redact_grants(&mut v);
            (200, v)
        }
        Err(e) => (409, json!({"error":e})),
    }
}
pub fn serve(state: &Path, port: &str, file: &Path) -> Result<i32, String> {
    let token = std::fs::read_to_string(file).map_err(|e| e.to_string())?;
    let token = token.trim();
    if token.len() < 32 {
        return Err("invalid bearer configuration".into());
    }
    let server = Server::http(("127.0.0.1", port.parse::<u16>().map_err(|e| e.to_string())?))
        .map_err(|e| e.to_string())?;
    for mut req in server.incoming_requests() {
        let (status, body) = handle(&mut req, state, token);
        let response = Response::from_string(body.to_string())
            .with_status_code(status)
            .with_header(Header::from_bytes("Content-Type", "application/json").unwrap());
        let _ = req.respond(response);
    }
    Ok(0)
}
#[test]
fn bearer_matches_only_exact_value() {
    assert!(authorized("Bearer secret", "secret"));
    assert!(!authorized("Bearer secret2", "secret"));
}

#[test]
fn loopback_auth_and_permissions() {
    use std::io::Write;
    use std::net::TcpStream;
    let server = Server::http("127.0.0.1:0").unwrap();
    let addr = server.server_addr().to_ip().unwrap();
    let state = std::env::temp_dir().join(format!("mairon-http-{}", std::process::id()));
    std::fs::create_dir(&state).unwrap();
    for (auth, op, expected) in [
        ("wrong", "list", 401),
        ("fixture", "claim", 403),
        ("fixture", "grant", 403),
        ("fixture", "handoff", 403),
        ("fixture", "verify", 403),
        ("fixture", "instinct-note", 403),
        ("fixture", "list", 200),
    ] {
        let mut socket = TcpStream::connect(addr).unwrap();
        let payload = json!({"op":op}).to_string();
        write!(socket,"POST /v1/work HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer {auth}\r\nContent-Length: {}\r\n\r\n{payload}",payload.len()).unwrap();
        let mut req = server.recv().unwrap();
        let (status, _) = handle(&mut req, &state, "fixture");
        assert_eq!(status, expected);
    }
    std::fs::remove_dir_all(state).unwrap();
}

#[test]
fn private_grant_source_stays_off_the_client() {
    let mut body = json!({"jobs":[{"id":"a","grant":{"local_patch":{"source":"private"}}}]});
    redact_grants(&mut body);
    assert_eq!(body, json!({"jobs":[{"id":"a"}]}));
    let mut single = json!({"job":{"id":"a","grant":{"remaining":1}}});
    redact_grants(&mut single);
    assert_eq!(single, json!({"job":{"id":"a"}}));
}
