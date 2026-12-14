//! Atomic durable writes for supervisor state and exercise receipts.
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::Path;
use std::sync::atomic::{AtomicU64, Ordering};

static TEMP_SEQUENCE: AtomicU64 = AtomicU64::new(0);

/// Publish complete file contents and sync both the file and its directory.
pub fn write(path: &Path, bytes: &[u8]) -> Result<(), String> {
    let parent = path.parent().ok_or("state path has no parent")?;
    let name = path.file_name().ok_or("state path has no filename")?;
    let temp = loop {
        let sequence = TEMP_SEQUENCE.fetch_add(1, Ordering::Relaxed);
        let temp = parent.join(format!(
            ".{}.{}.{}.tmp",
            name.to_string_lossy(),
            std::process::id(),
            sequence
        ));
        match OpenOptions::new().write(true).create_new(true).open(&temp) {
            Ok(mut file) => {
                if let Err(error) = file.write_all(bytes).and_then(|_| file.sync_all()) {
                    let _ = fs::remove_file(&temp);
                    return Err(format!("write temporary state: {error}"));
                }
                break temp;
            }
            Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => continue,
            Err(error) => return Err(format!("create temporary state: {error}")),
        }
    };
    if let Err(error) = fs::rename(&temp, path) {
        let _ = fs::remove_file(&temp);
        return Err(format!("publish state: {error}"));
    }
    fs::File::open(parent)
        .and_then(|directory| directory.sync_all())
        .map_err(|error| format!("sync state directory: {error}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn replaces_only_the_target_and_leaves_complete_contents() {
        let dir = std::env::temp_dir().join(format!(
            "mairon-storage-{}-{}",
            std::process::id(),
            TEMP_SEQUENCE.fetch_add(1, Ordering::Relaxed)
        ));
        fs::create_dir(&dir).unwrap();
        let target = dir.join("state.json");
        let neighbor = dir.join("neighbor.json");
        fs::write(&neighbor, b"unchanged").unwrap();

        write(&target, b"first complete value").unwrap();
        write(&target, b"second complete value").unwrap();

        assert_eq!(fs::read(&target).unwrap(), b"second complete value");
        assert_eq!(fs::read(&neighbor).unwrap(), b"unchanged");
        assert_eq!(fs::read_dir(&dir).unwrap().count(), 2);
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn rejects_a_missing_parent_without_publishing_a_partial_file() {
        let dir = std::env::temp_dir().join(format!(
            "mairon-storage-missing-{}-{}",
            std::process::id(),
            TEMP_SEQUENCE.fetch_add(1, Ordering::Relaxed)
        ));
        let error = write(&dir.join("state.json"), b"state").unwrap_err();
        assert!(error.contains("create temporary state"));
        assert!(!dir.exists());
    }
}
