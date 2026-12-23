//! The ONE place the daemon reads HOME (P5.15).
//!
//! Every state file the daemon keeps (`~/.config/divoom-control/...`), the
//! estate's secrets file and the notification database derive from HOME, and
//! each used to read it on its own. A test run therefore saw the developer's
//! home: the reply-code sweep drove `get_topology`, whose migration REWRITES
//! the owner's `topology.json`. Redirecting each file is a rule every new
//! state file would have to remember, so the one root is replaced instead.
//!
//! Inside a cargo test harness -- a unit- or integration-test binary, which
//! cargo writes as `<profile>/deps/<crate>-<16 hex>` or, under a build dir,
//! `<hash>/out/<crate>-<hash>` -- a HOME that is
//! not under the temp directory is the developer's, and is replaced by a
//! throwaway home for the process (HOME itself is moved there, so every
//! child the test spawns inherits it). A HOME a test points at a temp
//! directory of its own is honoured. A shipped or dev binary never sits in
//! either place under that name, so this never fires outside a test.
//! `home_isolation_tests.rs` holds this.

use std::path::{Path, PathBuf};
use std::sync::OnceLock;

/// The home directory every daemon path derives from.
#[must_use]
pub fn home() -> Option<PathBuf> {
    let home = PathBuf::from(std::env::var_os("HOME")?);
    if !under_test_harness() || home.starts_with(std::env::temp_dir()) {
        return Some(home);
    }
    let fake = throwaway_home().clone();
    std::env::set_var("HOME", &fake);
    Some(fake)
}

/// Whether this process is a cargo test binary.
pub(crate) fn under_test_harness() -> bool {
    static IS: OnceLock<bool> = OnceLock::new();
    *IS.get_or_init(|| std::env::current_exe().is_ok_and(|exe| is_cargo_test_binary(&exe)))
}

/// Whether `exe` sits where cargo writes a test binary.
///
/// `<anything>/deps/<name>-<16 lowercase hex>` (the classic target dir), or `<anything>/<hash>/out/<name>-<hash>` (the
/// `build.build-dir` layout, where the directory carries the binary's hash).
#[must_use]
pub fn is_cargo_test_binary(exe: &Path) -> bool {
    let Some(hash) = exe
        .file_name()
        .and_then(|n| n.to_str())
        .and_then(|n| n.rsplit_once('-'))
        .filter(|(stem, hash)| {
            !stem.is_empty()
                && hash.len() == 16
                && hash
                    .bytes()
                    .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
        })
        .map(|(_, hash)| hash)
    else {
        return false;
    };
    let parent = exe.parent();
    let dir = parent.and_then(Path::file_name);
    let in_deps = dir.is_some_and(|d| d == "deps");
    let in_out = dir.is_some_and(|d| d == "out")
        && parent
            .and_then(Path::parent)
            .and_then(Path::file_name)
            .is_some_and(|d| d == hash);
    in_deps || in_out
}

/// The throwaway home this process made, when it made one.
static THROWAWAY: OnceLock<PathBuf> = OnceLock::new();

fn throwaway_home() -> &'static PathBuf {
    THROWAWAY.get_or_init(|| {
        let dir = std::env::temp_dir().join(format!("divoomd-test-home-{}", std::process::id()));
        // A stale one from a recycled pid holds another run's state.
        std::fs::remove_dir_all(&dir).ok();
        std::fs::create_dir_all(&dir).ok();
        // A static is never dropped, so the process removes its home as it
        // exits; without this every test binary left one behind.
        // SAFETY: the handler is a plain `extern "C"` function that lives for
        // the whole program and does not unwind.
        unsafe { libc::atexit(remove_throwaway_home) };
        dir
    })
}

extern "C" fn remove_throwaway_home() {
    let _ = THROWAWAY.get().map(std::fs::remove_dir_all);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cargo_test_binaries_are_recognised_and_shipped_ones_are_not() {
        let yes = Path::new("/x/debug/deps/divoomd-0123456789abcdef");
        assert!(is_cargo_test_binary(yes));
        assert!(is_cargo_test_binary(Path::new(
            "/x/debug/deps/mcp_stdio-fedcba9876543210"
        )));
        // Cargo's build-dir layout (shared `build.build-dir`): the binary sits
        // in `build/<pkg>/<hash>/out/` and carries the same hash.
        assert!(is_cargo_test_binary(Path::new(
            "/c/debug/build/divoomd/f013f275ce832e84/out/divoomd-f013f275ce832e84"
        )));
        for no in [
            "/x/debug/divoomd",
            "/Applications/Divoom Control.app/Contents/MacOS/divoomd",
            "/x/debug/deps/divoomd",
            "/x/debug/deps/divoomd-0123456789ABCDEF",
            "/x/debug/deps/divoomd-0123",
            "/x/debug/bin/divoomd-0123456789abcdef",
            "/c/debug/build/divoomd/0000000000000000/out/divoomd-f013f275ce832e84",
            "/c/debug/build/divoomd/f013f275ce832e84/bin/divoomd-f013f275ce832e84",
            "/x/out/divoomd-f013f275ce832e84",
        ] {
            assert!(!is_cargo_test_binary(Path::new(no)), "{no}");
        }
    }

    /// The integration tests that spawn the daemon binary hand it the
    /// isolated home: the child is not a test binary, so it would otherwise
    /// inherit the developer's HOME if no `home()` call had moved it yet.
    #[test]
    fn every_spawned_daemon_is_handed_the_isolated_home() {
        let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests");
        let mut bare = Vec::new();
        let mut spawns = 0;
        for entry in std::fs::read_dir(&dir).expect("divoomd/tests").flatten() {
            let path = entry.path();
            if path.extension().is_none_or(|e| e != "rs") {
                continue;
            }
            let src = std::fs::read_to_string(&path).expect("read a test file");
            for (at, _) in src.match_indices("Command::new(env!(\"CARGO_BIN_EXE_") {
                spawns += 1;
                let chain = &src[at..];
                let chain = &chain[..chain.find(".spawn()").unwrap_or(chain.len())];
                // Whitespace-blind: rustfmt breaks a long `.env(` across lines.
                let flat: String = chain.split_whitespace().collect();
                if !flat.contains(".env(\"HOME\",") {
                    bare.push(path.display().to_string());
                }
            }
        }
        assert!(spawns > 0, "the scan found no daemon spawn to check");
        assert!(bare.is_empty(), "a spawned daemon inherits HOME: {bare:?}");
    }

    /// This test binary, asked for the one test that makes the throwaway
    /// home, leaves its temp directory as it found it.
    #[test]
    fn a_finished_test_process_leaves_no_home_behind() {
        let tmp = tempfile::tempdir().expect("a temp dir");
        let out = std::process::Command::new(std::env::current_exe().expect("this binary"))
            .args([
                "--exact",
                "home::tests::a_foreign_home_is_replaced",
                "--nocapture",
            ])
            .env("TMPDIR", tmp.path())
            .env("HOME", env!("CARGO_MANIFEST_DIR"))
            .output()
            .expect("run this test binary");
        let said = String::from_utf8_lossy(&out.stdout);
        assert!(out.status.success(), "{said}");
        let made = format!("made {}", tmp.path().join("divoomd-test-home-").display());
        assert!(said.contains(&made), "no throwaway home was made: {said}");
        let left: Vec<_> = std::fs::read_dir(tmp.path())
            .expect("read the temp dir")
            .flatten()
            .collect();
        assert!(left.is_empty(), "left behind: {left:?}");
    }

    #[test]
    fn a_foreign_home_is_replaced() {
        let home = home().expect("HOME is set");
        assert!(home.starts_with(std::env::temp_dir()), "{}", home.display());
        println!("made {}", home.display());
    }

    #[test]
    fn this_process_is_a_test_harness() {
        assert!(under_test_harness());
    }
}
