//! The daemon's embedded `Info.plist` is linked from the build's own folder.
//!
//! `build.rs` once named the file in the checkout it ran in. Checkouts of this
//! repository share one build folder, a push builds in a copy that is gone
//! afterwards, and the release after it could not link the daemon (v0.50.0).
#![cfg(target_os = "macos")]

use std::path::Path;

#[test]
fn the_plist_the_linker_reads_is_in_the_builds_own_folder() {
    let linked = Path::new(env!("OUT_DIR")).join("daemon_info.plist");
    let kept = std::fs::read_to_string(&linked).unwrap_or_default();
    assert_eq!(
        kept,
        include_str!("../daemon_info.plist"),
        "{}",
        linked.display()
    );
}
