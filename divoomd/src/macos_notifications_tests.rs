//! The notification monitor on invented databases: this Mac's own is never opened.

use super::*;

/// P3.2: the Settings card decides whether to offer the Full Disk Access
/// prompt from `error_code`, never from the prose beside it.
#[test]
fn a_reported_db_failure_carries_its_code() {
    let mut g = MonitorState::new();
    g.last_db_error = Some("Database open failed: unable to open database file".into());
    g.last_db_error_code = Some(ErrorCode::NotificationDbUnreadable);
    g.db_error_streak = 5;
    let ev = status_event_payload(&g);
    assert_eq!(ev["error_code"], "notification_db_unreadable", "{ev}");
    assert!(ev["error"].is_string());

    g.db_error_streak = 1; // below the reporting threshold: nothing yet
    assert!(status_event_payload(&g).get("error_code").is_none());
}

fn database(dir: &Path) -> (PathBuf, rusqlite::Connection) {
    let path = dir.join("db");
    let conn = rusqlite::Connection::open(&path).unwrap();
    conn.execute_batch(
        "CREATE TABLE record (data BLOB, delivered_date REAL);
         INSERT INTO record VALUES (x'00', 5.0);",
    )
    .unwrap();
    (path, conn)
}

fn monitor() -> (Arc<Daemon>, Arc<Mutex<MonitorState>>) {
    (
        Arc::new(Daemon::new()),
        Arc::new(Mutex::new(MonitorState::new())),
    )
}

/// DV.NOTIFMIRROR: the check before the start failed on every database.
#[tokio::test(start_paused = true)]
async fn the_mirror_runs_on_a_readable_database_and_reads_what_comes_next() {
    let dir = tempfile::tempdir().unwrap();
    let (path, conn) = database(dir.path());
    let (daemon, st) = monitor();
    start_monitor(&daemon, &st, Some(path)).await;
    let ev = status_event_payload(&*st.lock().await);
    assert_eq!(ev["state"], "active", "{ev}");
    assert!(ev.get("error").is_none(), "{ev}");

    conn.execute("INSERT INTO record VALUES (x'00', 6.0)", [])
        .unwrap();
    let interval = tokio::time::Duration::from_millis(POLL_INTERVAL_MS);
    tokio::time::sleep(interval * 3).await;
    let ev = status_event_payload(&*st.lock().await);
    assert_eq!(ev["counters"]["seen"], 1, "only the new one: {ev}");
}

#[tokio::test(start_paused = true)]
async fn a_database_that_breaks_while_the_mirror_runs_is_reported() {
    let dir = tempfile::tempdir().unwrap();
    let (path, conn) = database(dir.path());
    let (daemon, st) = monitor();
    start_monitor(&daemon, &st, Some(path)).await;
    assert!(st.lock().await.running);
    let mut events = daemon.tx.subscribe();
    conn.execute_batch("DROP TABLE record").unwrap();
    let ev = events.recv().await.unwrap();
    assert_eq!(ev["type"], "notif_status", "{ev}");
    assert_eq!(ev["state"], "error", "{ev}");
    assert_eq!(ev["error_code"], "notification_db_unusable", "{ev}");
    assert!(ev.get("full_disk_access_for").is_none(), "{ev}");
}

#[tokio::test]
async fn a_refused_database_names_the_permission_and_the_program_it_is_for() {
    use std::os::unix::fs::PermissionsExt as _;
    let dir = tempfile::tempdir().unwrap();
    let (path, _conn) = database(dir.path());
    std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o000)).unwrap();
    let (daemon, st) = monitor();
    start_monitor(&daemon, &st, Some(path)).await;
    let ev = status_event_payload(&*st.lock().await);
    assert_eq!(ev["state"], "idle", "{ev}");
    assert_eq!(ev["error_code"], "notification_db_unreadable", "{ev}");
    let this = std::env::current_exe().unwrap().canonicalize().unwrap();
    assert_eq!(ev["full_disk_access_for"], json!(this), "{ev}");
}

#[tokio::test]
async fn no_database_is_reported_as_missing() {
    let (daemon, st) = monitor();
    start_monitor(&daemon, &st, None).await;
    let ev = status_event_payload(&*st.lock().await);
    assert_eq!(ev["error_code"], "notification_db_missing", "{ev}");
}

#[test]
fn full_disk_access_goes_to_the_helper_app_and_not_to_the_app_around_it() {
    for (exe, target) in [
        (
            "/Applications/Divoom.app/Contents/Helpers/divoomd.app/Contents/MacOS/divoomd",
            "/Applications/Divoom.app/Contents/Helpers/divoomd.app",
        ),
        (
            "/Applications/Divoom.app/Contents/Resources/bin/divoomd",
            "/Applications/Divoom.app/Contents/Resources/bin/divoomd",
        ),
        ("/src/target/debug/divoomd", "/src/target/debug/divoomd"),
    ] {
        assert_eq!(full_disk_access_target(Path::new(exe)), Path::new(target));
    }
}
