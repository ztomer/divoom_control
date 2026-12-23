//! `private_file.rs`'s tests. The mode under a wide umask is in
//! `tests/private_write_umask.rs`: a umask belongs to the whole process.

use super::*;
use std::io::Read;

fn names_in(dir: &Path) -> Vec<String> {
    std::fs::read_dir(dir)
        .expect("list")
        .map(|e| e.expect("entry").file_name().to_string_lossy().into_owned())
        .collect()
}

fn mode_of(path: &Path) -> u32 {
    std::fs::metadata(path).expect("stat").permissions().mode() & 0o777
}

/// The old writer reused a fixed temporary name, so whoever had that file open
/// already read the secret through it, whatever its mode became.
#[test]
fn a_temporary_file_someone_already_holds_open_never_gets_the_secret() {
    let dir = tempfile::tempdir().expect("dir");
    let path = dir.path().join("auth_token.json");
    let planted = dir.path().join("auth_token.json.tmp");
    std::fs::write(&planted, "").expect("plant");
    let mut held = std::fs::File::open(&planted).expect("another account's handle");

    write_private(&path, "the secret").expect("written");

    let mut seen = String::new();
    held.read_to_string(&mut seen).expect("read the handle");
    assert_eq!(seen, "");
    assert_eq!(std::fs::read_to_string(&path).expect("read"), "the secret");
    assert_eq!(mode_of(&path), 0o600);
}

#[test]
fn a_file_that_was_open_to_all_is_private_once_it_is_replaced() {
    let dir = tempfile::tempdir().expect("dir");
    let path = dir.path().join("links.json");
    std::fs::write(&path, "old").expect("plant");
    std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o644)).expect("chmod");
    write_private(&path, "new").expect("written");
    assert_eq!(mode_of(&path), 0o600);
    assert_eq!(
        names_in(dir.path()),
        ["links.json"],
        "nothing left beside it"
    );
}

#[test]
fn a_write_that_cannot_be_private_ends_with_its_reason() {
    let path = Path::new("/somewhere/config.ini");
    assert_eq!(only_ours(0o100_600, path), Ok(()));
    let why = only_ours(0o100_644, path).expect_err("open to all");
    assert!(why.contains("/somewhere/config.ini"), "{why}");
    assert!(why.contains("644"), "{why}");
}

/// The rename is refused (a directory stands at the name): the reason names
/// the file and the temporary copy of the secret is gone.
#[test]
fn a_refused_write_says_why_and_leaves_no_copy() {
    let dir = tempfile::tempdir().expect("dir");
    let path = dir.path().join("config.ini");
    std::fs::create_dir(&path).expect("in the way");
    let why = write_private(&path, "the secret").expect_err("a directory is not replaced");
    assert!(why.contains("config.ini"), "{why}");
    assert_eq!(names_in(dir.path()), ["config.ini"]);
}

/// Each step that comes before the write names the file or the folder.
#[test]
fn a_place_nothing_can_be_created_in_is_named() {
    let dir = tempfile::tempdir().expect("dir");
    let why = |path: &Path| write_private(path, "the secret").expect_err("refused");
    assert_eq!(why(Path::new("/")), "/ names no directory");

    let file = dir.path().join("a-file");
    std::fs::write(&file, "").expect("plant");
    let below = why(&file.join("config.ini"));
    assert!(below.starts_with("cannot make the directory"), "{below}");

    let closed = dir.path().join("closed");
    std::fs::create_dir(&closed).expect("plant");
    let allow = |mode| std::fs::set_permissions(&closed, std::fs::Permissions::from_mode(mode));
    allow(0o500).expect("close it");
    let refused = why(&closed.join("config.ini"));
    allow(0o700).expect("open it");
    assert!(refused.contains("closed/config.ini"), "{refused}");
    assert!(refused.contains("Permission denied"), "{refused}");
}
