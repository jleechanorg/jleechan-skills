use std::{fs, process::Command};
#[test]
fn restart_resumes_only_once() {
    let dir = std::env::temp_dir().join(format!(
        "mairon-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    fs::create_dir(&dir).unwrap();
    let run = || {
        Command::new(env!("CARGO_BIN_EXE_mairon"))
            .arg("acceptance")
            .arg(&dir)
            .output()
            .unwrap()
            .status
            .code()
            .unwrap()
    };
    assert_eq!(run(), 75);
    assert_eq!(run(), 0);
    let path = dir.join("supervisor-state.json");
    let before = fs::read(&path).unwrap();
    let state: serde_json::Value = serde_json::from_slice(&before).unwrap();
    assert_eq!(state["status"], "complete");
    assert_eq!(state["receipts"].as_array().unwrap().len(), 3);
    assert_eq!(run(), 0);
    assert_eq!(fs::read(path).unwrap(), before);
    fs::remove_dir_all(dir).unwrap();
}
