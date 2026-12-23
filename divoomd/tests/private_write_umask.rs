//! DV.PRIVATEWRITEMODE: a credentials file is private before its first byte is
//! written, whatever umask the daemon was started under.
//!
//! In a test binary of its own, with one test: a umask belongs to the process,
//! and a second test's files would be made under the planted one.

use std::os::unix::fs::PermissionsExt;

#[test]
fn a_private_file_is_private_before_its_first_byte_under_a_wide_umask() {
    let dir = tempfile::tempdir().expect("dir");
    // SAFETY: umask takes a number, has no failure and touches no memory.
    unsafe { libc::umask(0) };

    // The planted umask is in force: an ordinary file is open to everyone.
    let ordinary = dir.path().join("ordinary");
    std::fs::write(&ordinary, "").expect("write");
    let mode = |f: &std::fs::File| f.metadata().expect("stat").permissions().mode() & 0o777;
    assert_eq!(mode(&std::fs::File::open(&ordinary).expect("open")), 0o666);

    let temp =
        divoomd::private_file::create_beside(&dir.path().join("auth_token.json")).expect("created");
    assert_eq!(temp.as_file().metadata().expect("stat").len(), 0);
    assert_eq!(mode(temp.as_file()), 0o600);
}
