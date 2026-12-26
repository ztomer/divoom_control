//! The check before the mirror starts, on invented databases in a temp folder.

use super::*;
use std::fs::Permissions;
use std::os::unix::fs::PermissionsExt as _;

/// A database with the columns the monitor reads and these delivery dates.
fn database(dir: &Path, delivered: &[f64]) -> PathBuf {
    let path = dir.join("db");
    let conn = Connection::open(&path).unwrap();
    conn.execute_batch("CREATE TABLE record (data BLOB, delivered_date REAL)")
        .unwrap();
    for date in delivered {
        conn.execute("INSERT INTO record VALUES (x'00', ?)", [date])
            .unwrap();
    }
    path
}

fn code_of(path: &Path) -> ErrorCode {
    let checked = newest_delivered(path).unwrap_err().code;
    let polled = fetch_new_records(path, 0.0).unwrap_err().code;
    assert_eq!(checked, polled, "the check and the poll name one fault");
    checked
}

#[test]
fn a_readable_database_passes_and_says_its_newest_date() {
    let dir = tempfile::tempdir().unwrap();
    let path = database(dir.path(), &[7.5, 9.25, 8.0]);
    assert!((newest_delivered(&path).unwrap() - 9.25).abs() < f64::EPSILON);
    assert_eq!(fetch_new_records(&path, 7.5).unwrap().len(), 2);
}

#[test]
fn a_database_with_no_notification_yet_passes() {
    let dir = tempfile::tempdir().unwrap();
    let path = database(dir.path(), &[]);
    assert!(newest_delivered(&path).unwrap().abs() < f64::EPSILON);
}

#[test]
fn a_file_the_system_refuses_is_a_permission() {
    let dir = tempfile::tempdir().unwrap();
    let path = database(dir.path(), &[1.0]);
    std::fs::set_permissions(&path, Permissions::from_mode(0o000)).unwrap();
    assert_eq!(code_of(&path), ErrorCode::NotificationDbUnreadable);
    let said = newest_delivered(&path).unwrap_err().message;
    assert!(said.contains("Full Disk Access"), "{said}");
}

#[test]
fn a_folder_the_system_closes_is_a_permission_and_not_a_missing_file() {
    let dir = tempfile::tempdir().unwrap();
    let closed = dir.path().join("db2");
    std::fs::create_dir(&closed).unwrap();
    let path = database(&closed, &[1.0]);
    std::fs::set_permissions(&closed, Permissions::from_mode(0o000)).unwrap();
    let (found, code) = (may_exist(&path), code_of(&path));
    std::fs::set_permissions(&closed, Permissions::from_mode(0o700)).unwrap();
    assert!(found);
    assert_eq!(code, ErrorCode::NotificationDbUnreadable);
}

#[test]
fn a_file_that_is_no_notification_database_is_not_a_permission() {
    let dir = tempfile::tempdir().unwrap();
    let text = dir.path().join("text");
    std::fs::write(
        &text,
        "this is not a database, only a long line of text\n".repeat(20),
    )
    .unwrap();
    let other = dir.path().join("other");
    Connection::open(&other)
        .unwrap()
        .execute_batch("CREATE TABLE record (delivered_date REAL)")
        .unwrap();
    for path in [&text, &other] {
        assert_eq!(code_of(path), ErrorCode::NotificationDbUnusable);
        let said = newest_delivered(path).unwrap_err().message;
        assert!(!said.contains("Full Disk Access"), "{said}");
    }
}

#[test]
fn a_missing_file_says_so() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("db");
    assert!(!may_exist(&path));
    assert_eq!(code_of(&path), ErrorCode::NotificationDbMissing);
}

#[test]
fn the_database_is_looked_for_in_the_user_folder_and_then_in_the_home() {
    let dir = tempfile::tempdir().unwrap();
    let (user, home) = (dir.path().join("user"), dir.path().join("home"));
    assert_eq!(database_in(Some(&user), &home), None);
    let plant = |base: &Path, rel: &str| {
        let path = base.join(rel);
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        std::fs::write(&path, "").unwrap();
        Some(path)
    };
    let in_home = plant(
        &home,
        "Library/Group Containers/group.com.apple.usernoted/db2/db",
    );
    assert_eq!(database_in(None, &home), in_home);
    assert_eq!(database_in(Some(&user), &home), in_home);
    let in_user = plant(&user, "com.apple.usernotifications/db2/db");
    assert_eq!(database_in(Some(&user), &home), in_user);
}

/// Only looked for, never opened: a macOS before 15 keeps the real one in the
/// user folder, which no test can move.
#[test]
fn the_daemon_finds_the_database_of_its_own_home() {
    // Other tests move HOME, and one that is over may still be deleting its
    // own: under their lock, this one has its own too.
    let _guard = crate::cloud::TEST_MUTEX
        .get_or_init(|| tokio::sync::Mutex::new(()))
        .blocking_lock();
    let own = tempfile::tempdir().unwrap();
    std::env::set_var("HOME", own.path());
    let home = crate::home::home().unwrap();
    assert_eq!(home, own.path());
    let path = home.join("Library/Group Containers/group.com.apple.usernoted/db2/db");
    std::fs::create_dir_all(path.parent().unwrap()).unwrap();
    std::fs::write(&path, "").unwrap();
    let found = find_notification_db_path().unwrap();
    assert!(found == path || !found.starts_with(&home), "{found:?}");
}
