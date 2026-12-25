//! No `cargo test` run reaches the developer's HOME (P5.15).
//!
//! The Python suite has run under a throwaway HOME since 2026-11-01
//! (`tests/conftest.py`), after a test daemon rewrote the owner's
//! `links.json`. `cargo test` never went through that: the reply-code sweep
//! drives `get_topology` on a `Daemon::new()`, and `load_topology` REWRITES
//! the owner's `topology.json` when it places a panel no device reported.
//!
//! This test plants an owner-like home -- outside the temp directory, where
//! a real one lives, with a `topology.json` that the migration rewrites --
//! points HOME at it, runs the reply-code sweep, and fails on any change
//! under it. It also watches the HOME the test process started with,
//! read-only, so a regression that reaches the real owner's directory is
//! reported against it by name. The same requests answer the sweep's own
//! question (every failure carries a `code`), so they are sent once and both
//! findings are reported together.

#[cfg(test)]
mod tests {
    use std::collections::{BTreeMap, BTreeSet};
    use std::path::{Path, PathBuf};
    use std::time::SystemTime;

    use serde_json::json;

    use crate::reply_code_sweep_tests::tests::sweep_every_command;

    type Snapshot = BTreeMap<PathBuf, (Option<SystemTime>, Vec<u8>)>;

    /// Every entry under `dir` with its mtime and (for files) its bytes.
    fn snapshot(dir: &Path) -> Snapshot {
        let mut out = Snapshot::new();
        let mut stack = vec![dir.to_path_buf()];
        while let Some(d) = stack.pop() {
            let Ok(meta) = std::fs::metadata(&d) else {
                continue;
            };
            let bytes = if meta.is_file() {
                std::fs::read(&d).unwrap_or_default()
            } else {
                Vec::new()
            };
            out.insert(d.clone(), (meta.modified().ok(), bytes));
            if meta.is_dir() {
                if let Ok(rd) = std::fs::read_dir(&d) {
                    stack.extend(rd.flatten().map(|e| e.path()));
                }
            }
        }
        out
    }

    /// A planted home, removed when the test ends, pass or fail.
    struct OwnerHome(PathBuf);

    impl Drop for OwnerHome {
        fn drop(&mut self) {
            std::fs::remove_dir_all(&self.0).ok();
        }
    }

    /// A home where a real one lives: NOT under the temp directory (the test
    /// binary's own build directory), holding a layout the topology
    /// migration rewrites on read.
    fn owner_like_home() -> OwnerHome {
        let exe = std::env::current_exe().expect("the test binary has a path");
        let home = exe
            .parent()
            .expect("the test binary sits in a directory")
            .join(format!("owner-like-home-{}", std::process::id()));
        let conf = home.join(".config").join("divoom-control");
        std::fs::create_dir_all(&conf).expect("plant the owner's config");
        let layout = json!({
            "devices": {"AA:BB:CC:DD:EE:01": {"x": 0, "y": 0, "room": "Desk"}},
            "wall_linked": true,
            "rooms": ["Desk"]
        });
        std::fs::write(conf.join("topology.json"), layout.to_string()).expect("plant topology");
        OwnerHome(home)
    }

    /// Every path whose entry differs between the two snapshots.
    fn changed(before: &Snapshot, after: &Snapshot) -> BTreeSet<PathBuf> {
        before
            .keys()
            .chain(after.keys())
            .filter(|p| before.get(*p) != after.get(*p))
            .cloned()
            .collect()
    }

    // Paused: each of the sweep's 15 `sysmon` requests waits 200 ms between two CPU
    // readings, the only wait among its requests.
    #[tokio::test(start_paused = true)]
    async fn every_command_codes_its_failures_and_leaves_the_owners_home_alone() {
        let _lock = crate::cloud::TEST_MUTEX
            .get_or_init(|| tokio::sync::Mutex::new(()))
            .lock()
            .await;
        let started = std::env::var_os("HOME").map(PathBuf::from);
        let real_conf = started
            .as_ref()
            .map(|h| h.join(".config").join("divoom-control"));
        let real_before = real_conf.as_deref().map(snapshot);

        let owner = owner_like_home();
        let before = snapshot(&owner.0);
        std::env::set_var("HOME", &owner.0);

        let replies = sweep_every_command().await;

        match &started {
            Some(h) => std::env::set_var("HOME", h),
            None => std::env::remove_var("HOME"),
        }

        let mut faults: Vec<String> = replies.fault(300).into_iter().collect();
        let written = changed(&before, &snapshot(&owner.0));
        if !written.is_empty() {
            faults.push(format!(
                "a cargo test wrote under the owner's HOME: {written:?}"
            ));
        }
        if let (Some(conf), Some(real_before)) = (&real_conf, &real_before) {
            let written = changed(real_before, &snapshot(conf));
            if !written.is_empty() {
                faults.push(format!("a cargo test changed the real {written:?}"));
            }
        }
        assert!(faults.is_empty(), "{}", faults.join("\n"));
    }
}
