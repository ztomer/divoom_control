//! `store_file.rs`'s tests. What a store does with these states is in
//! `tests/damaged_stores.rs`.

use super::*;
use serde_json::json;

/// Run the cases the app's side runs too (`tests/test_store_file.py`).
pub fn the_shared_shapes<T>(name: &str, parse: Parse<T>) {
    let shared = json(include_bytes!("../../tests/fixtures/store_shapes.json")).expect("JSON");
    let cases = shared[name].as_array().expect("cases");
    assert!(cases.len() > 5, "the shared cases are read");
    for case in cases {
        let text = case[0].as_str().expect("text");
        assert_eq!(json!(parse(text.as_bytes()).is_ok()), case[1], "{text}");
    }
}

fn dir() -> tempfile::TempDir {
    tempfile::tempdir().expect("dir")
}

fn names(dir: &Path) -> Vec<String> {
    let mut all: Vec<String> = std::fs::read_dir(dir)
        .expect("dir")
        .map(|e| e.expect("entry").file_name().into_string().expect("text"))
        .filter(|n| n != LOCK_NAME)
        .collect();
    all.sort();
    all
}

#[test]
fn a_missing_file_is_not_damaged() {
    let dir = dir();
    let path = dir.path().join("a.json");
    assert_eq!(load(&path, json), Held::Missing);
    assert!(!was_damaged(&path));
    assert_eq!(names(dir.path()), Vec::<String>::new());
}

#[test]
fn three_damaged_files_in_one_second_have_three_names() {
    let dir = dir();
    let path = dir.path().join("a.json");
    let noon = 1_798_027_200;
    for text in ["one", "two", "three"] {
        std::fs::write(&path, text).expect("plant");
        put_aside(&path, noon).expect("aside");
    }
    let kept = [
        ("a.damaged-20261223T120000Z.json", "one"),
        ("a.damaged-20261223T120000Z-2.json", "two"),
        ("a.damaged-20261223T120000Z-3.json", "three"),
    ];
    assert_eq!(names(dir.path()).len(), 3);
    for (name, text) in kept {
        let at = dir.path().join(name);
        assert_eq!(std::fs::read_to_string(&at).expect("read"), text);
        let mode = at.metadata().expect("stat").permissions().mode() & 0o777;
        assert_eq!(mode, 0o600, "it may hold a token");
    }
    assert!(was_damaged(&path));
    assert!(!was_damaged(&dir.path().join("b.json")));
}

#[test]
fn an_empty_file_and_one_that_is_not_text_are_damaged() {
    let dir = dir();
    let path = dir.path().join("a.json");
    for bytes in [&b""[..], &b"\"\xff\xfe\""[..]] {
        std::fs::write(&path, bytes).expect("plant");
        let Held::PutAside(kept) = load(&path, json) else {
            panic!("{bytes:?} is damaged");
        };
        assert_eq!(std::fs::read(kept).expect("read"), bytes);
        assert!(!path.exists());
    }
}

/// A token could stand where the fault is.
#[test]
fn the_reason_never_quotes_the_file() {
    let why = json(b"{\"token\": 918273645x}").expect_err("damaged");
    assert_eq!(why, "not JSON at line 1, column 20");
}

#[test]
fn a_change_that_has_nothing_to_write_writes_nothing() {
    let dir = dir();
    let path = dir.path().join("a.json");
    assert_eq!(change(&path, json, |_| None), Ok(None));
    assert_eq!(names(dir.path()), Vec::<String>::new());
    assert_eq!(
        change(&path, json, |now| now.or(Some(json!(1)))),
        Ok(Some(json!(1)))
    );
    assert_eq!(names(dir.path()), ["a.json"]);
}

/// A damaged file in a folder nothing can be renamed in stays, and is not
/// written over; a path that is a directory is not a damaged file.
#[test]
fn what_cannot_be_put_aside_is_blocked() {
    let dir = dir();
    let path = dir.path().join("a.json");
    std::fs::write(&path, "damaged").expect("plant");
    drop(lock(&path, Duration::ZERO).expect("the lock file is there already"));
    let allow = |mode| std::fs::set_permissions(dir.path(), std::fs::Permissions::from_mode(mode));
    allow(0o500).expect("close it");
    let held = load(&path, json);
    let refused = change(&path, json, |_| Some(json!(1)));
    allow(0o700).expect("open it");
    let Held::Blocked(why) = held else {
        panic!("it cannot be put aside: {held:?}");
    };
    assert!(why.contains("cannot be put aside"), "{why}");
    assert_eq!(refused, Err(why));
    assert_eq!(std::fs::read_to_string(&path).expect("read"), "damaged");

    let folder = dir.path().join("b.json");
    std::fs::create_dir(&folder).expect("plant");
    assert!(matches!(load(&folder, json), Held::Blocked(_)));
    assert!(change(&folder, json, |_| Some(json!(1))).is_err());
}

#[test]
fn a_lock_another_program_holds_ends_the_wait_with_its_name() {
    let dir = dir();
    let path = dir.path().join("a.json");
    let held = lock(&path, Duration::ZERO).expect("free");
    let why = lock(&path, Duration::ZERO).expect_err("held");
    assert!(why.contains(LOCK_NAME), "{why}");
    drop(held);
    assert!(lock(&path, Duration::ZERO).is_ok());
}

/// Without the lock a damaged file is not moved: another program may be
/// writing a good one.
#[test]
fn a_damaged_file_stays_when_the_folder_cannot_be_locked() {
    let dir = dir();
    let path = dir.path().join("a.json");
    std::fs::write(&path, "damaged").expect("plant");
    std::fs::create_dir(dir.path().join(LOCK_NAME)).expect("in the way");
    let Held::Blocked(why) = load(&path, json) else {
        panic!("it stays");
    };
    assert!(why.contains("a.json is damaged"), "{why}");
    assert!(why.contains("cannot be locked"), "{why}");
    assert_eq!(std::fs::read_to_string(&path).expect("read"), "damaged");
}

/// JSON has no key that is a pair.
type Pairs = std::collections::BTreeMap<(u8, u8), u8>;

#[test]
fn a_path_or_a_value_that_is_no_store_is_refused() {
    let root = Path::new("/");
    assert!(!was_damaged(root));
    assert_eq!(
        change(root, json, |_| None),
        Err("/ names no directory".to_string())
    );

    let dir = dir();
    let path = dir.path().join("a.json");
    let parse: Parse<Pairs> = |_| Ok(Pairs::new());
    let why = change(&path, parse, |_| Some(Pairs::from([((1, 2), 3)]))).expect_err("refused");
    assert!(why.contains("a.json"), "{why}");
    assert!(!path.exists());
}

/// From the read to the write nobody else has the lock.
#[test]
fn a_text_is_changed_under_the_lock_as_it_is_on_the_disk() {
    let dir = dir();
    let path = dir.path().join("a.ini");
    let add = |line: &'static str| {
        change_text(&path, |now| {
            assert!(lock(&path, Duration::ZERO).is_err(), "it is held");
            format!("{now}{line}\n")
        })
    };
    assert_eq!((add("one"), add("two")), (Ok(()), Ok(())));
    assert_eq!(std::fs::read_to_string(&path).expect("read"), "one\ntwo\n");
    let mode = path.metadata().expect("stat").permissions().mode() & 0o777;
    assert_eq!(mode, 0o600, "it may hold a password");
    assert!(lock(&path, Duration::ZERO).is_ok(), "it is free again");
}
