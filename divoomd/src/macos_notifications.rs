//! macOS notification monitor.
//!
//! Polls the macOS Notification Center SQLite database for new app notifications,
//! parses binary plists using the `plist` crate, routes app bundle IDs to slots 1-14,
//! and forwards them to the connected Divoom device via ANCS `0x50` command.
//!
//! Exposes status events and counters to match Python parity.
//!
//! DB access lives in `notification_db.rs`, routing-rule load/save/match in
//! `notification_routing.rs` (both split out to stay under the 500-LOC house
//! limit) — this file keeps the monitor state/loop and device-forwarding.

use crate::wire::WireNarrow as _;
use serde_json::{json, Value};
use std::collections::HashSet;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use tokio::sync::Mutex;

use crate::daemon::Daemon;
use crate::notification_db::{
    fetch_new_records, newest_delivered, parse_notification_record, DbFault,
};
use crate::notification_routing::{load_routing_rules, route_app, save_routing_rules};
use crate::protocol::ErrorCode;

// ── state ─────────────────────────────────────────────────────────────────

pub(crate) struct MonitorState {
    running: bool,
    seen_ids: HashSet<String>,
    task: Option<tokio::task::JoinHandle<()>>,
    seen_count: usize,
    routed_count: usize,
    dropped_count: usize,
    last_seen_date: f64,
    db_error_streak: usize,
    last_db_error: Option<String>,
    /// The class of `last_db_error` (P3.2): what the Settings card branches
    /// on, so its Full Disk Access prompt never depends on wording again.
    last_db_error_code: Option<ErrorCode>,
    rules: Vec<(String, u8)>,
}

impl MonitorState {
    fn new() -> Self {
        Self {
            running: false,
            seen_ids: HashSet::new(),
            task: None,
            seen_count: 0,
            routed_count: 0,
            dropped_count: 0,
            last_seen_date: 0.0,
            db_error_streak: 0,
            last_db_error: None,
            last_db_error_code: None,
            rules: load_routing_rules(),
        }
    }

    fn record_fault(&mut self, fault: DbFault) {
        self.last_db_error = Some(fault.message);
        self.last_db_error_code = Some(fault.code);
    }
}

static MONITOR: std::sync::OnceLock<Arc<Mutex<MonitorState>>> = std::sync::OnceLock::new();

pub(crate) fn state() -> Arc<Mutex<MonitorState>> {
    MONITOR
        .get_or_init(|| Arc::new(Mutex::new(MonitorState::new())))
        .clone()
}

// ── public API ────────────────────────────────────────────────────────────

/// Start the background notification monitor on the database at `db_path`.
pub(crate) async fn start_monitor(
    daemon: &Arc<Daemon>,
    st: &Arc<Mutex<MonitorState>>,
    db_path: Option<PathBuf>,
) {
    let mut guard = st.lock().await;
    if guard.running {
        return;
    }

    let readable = db_path
        .ok_or_else(DbFault::missing)
        .and_then(|path| newest_delivered(&path).map(|newest| (path, newest)));
    let (db_path, newest) = match readable {
        Ok(found) => found,
        Err(fault) => {
            guard.record_fault(fault);
            guard.db_error_streak = 5;
            let _ = daemon.tx.send(notif_status_event(&guard));
            return;
        }
    };

    guard.running = true;
    guard.seen_ids.clear();
    guard.last_seen_date = newest;
    guard.db_error_streak = 0;
    guard.last_db_error = None;
    guard.last_db_error_code = None;

    let st_clone = st.clone();
    let daemon_clone = daemon.clone();
    let handle = tokio::spawn(async move {
        monitor_loop(daemon_clone, st_clone, db_path).await;
    });
    guard.task = Some(handle);
    // The status event only reads the guard: build it, release the lock,
    // then send. Nothing yields in between, so no task can interleave.
    let status_ev = notif_status_event(&guard);
    drop(guard);
    eprintln!("[macos_notifications] monitor started");

    let _ = daemon.tx.send(status_ev);
}

/// Stop the background notification monitor.
pub async fn stop_monitor() {
    let st = state();
    let mut guard = st.lock().await;
    guard.running = false;
    if let Some(h) = guard.task.take() {
        drop(guard);
        h.abort();
    }
    eprintln!("[macos_notifications] monitor stopped");
}

/// What a person adds to the Full Disk Access list for `exe`: the app it is the
/// program of (`scripts/make_helper_apps.sh`), or, in a dev tree, `exe` itself.
fn full_disk_access_target(exe: &Path) -> &Path {
    exe.parent()
        .filter(|dir| dir.ends_with("Contents/MacOS"))
        .and_then(|dir| dir.ancestors().nth(2))
        .filter(|app| app.extension().is_some_and(|ext| ext == "app"))
        .unwrap_or(exe)
}

fn status_event_payload(guard: &MonitorState) -> Value {
    let state_str = if guard.running {
        if guard.db_error_streak >= 5 {
            "error"
        } else {
            "active"
        }
    } else {
        "idle"
    };
    let mut ev = json!({
        "type": "status",
        "state": state_str,
        "counters": {
            "seen": guard.seen_count,
            "routed": guard.routed_count,
            "dropped": guard.dropped_count,
        }
    });
    if let Some(ref err) = guard.last_db_error {
        if guard.db_error_streak >= 5 {
            ev["error"] = json!(err);
            ev["error_code"] = json!(guard.last_db_error_code.map(ErrorCode::as_str));
            if guard.last_db_error_code == Some(ErrorCode::NotificationDbUnreadable) {
                ev["full_disk_access_for"] = json!(std::env::current_exe()
                    .and_then(|exe| exe.canonicalize())
                    .map(|exe| full_disk_access_target(&exe).to_path_buf())
                    .ok());
            }
        }
    }
    ev
}

/// Broadcast flavour of the monitor status (R59): a distinct event type so the
/// GUI doesn't confuse it with the device *connection* `status` event. The
/// request/response `notification_status` command keeps `type:"status"` (the
/// web UI's `refreshMacNotifStatus` parses that reply); the push stream uses
/// `notif_status` so `window.Divoom.onNotifStatus` can update live.
fn notif_status_event(guard: &MonitorState) -> Value {
    let mut ev = status_event_payload(guard);
    ev["type"] = json!("notif_status");
    ev
}

pub async fn status_event() -> Value {
    let st = state();
    let guard = st.lock().await;
    status_event_payload(&guard)
}

pub async fn notification_status() -> Value {
    let st = state();
    // Scoped to reading the payload out; the `success` field does not need it.
    let mut res = {
        let guard = st.lock().await;
        status_event_payload(&guard)
    };
    res["success"] = json!(true);
    res
}

pub async fn set_routing(args: &Value) -> Value {
    let Some(rules_val) = args.get("rules") else {
        return crate::command_args::missing("set_routing", "'rules'");
    };
    let mut new_rules = Vec::new();
    if let Some(arr) = rules_val.as_array() {
        for entry in arr {
            if let Some(pair) = entry.as_array() {
                if pair.len() == 2 {
                    if let (Some(s), Some(t)) = (pair[0].as_str(), pair[1].as_u64()) {
                        new_rules.push((s.to_lowercase(), t.byte()));
                    }
                }
            }
        }
    }

    if let Err(e) = save_routing_rules(&new_rules) {
        return crate::protocol::err_code(
            crate::protocol::ErrorCode::Internal,
            &format!("failed to save routing: {e}"),
        );
    }

    let st = state();
    st.lock().await.rules = new_rules;

    json!({"success": true})
}

// ── monitor loop ──────────────────────────────────────────────────────────

const POLL_INTERVAL_MS: u64 = 1000;

async fn monitor_loop(daemon: Arc<Daemon>, st: Arc<Mutex<MonitorState>>, db_path: PathBuf) {
    loop {
        {
            let guard = st.lock().await;
            if !guard.running {
                return;
            }
        }
        tokio::time::sleep(tokio::time::Duration::from_millis(POLL_INTERVAL_MS)).await;

        let (last_seen, rules) = {
            let guard = st.lock().await;
            (guard.last_seen_date, guard.rules.clone())
        };

        match fetch_new_records(&db_path, last_seen) {
            Ok(records) => {
                let mut guard = st.lock().await;
                guard.db_error_streak = 0;
                guard.last_db_error = None;
                guard.last_db_error_code = None;

                for (raw, delivered) in records {
                    if delivered > guard.last_seen_date {
                        guard.last_seen_date = delivered;
                    }
                    guard.seen_count += 1;

                    let Some(parsed) = parse_notification_record(&raw) else {
                        guard.dropped_count += 1;
                        continue;
                    };

                    let (app, title, body) = parsed;
                    let Some(app_type) = route_app(&app, &rules) else {
                        guard.dropped_count += 1;
                        continue;
                    };

                    let dup_key = format!("{delivered}:{app}:{title}");
                    if guard.seen_ids.contains(&dup_key) {
                        guard.dropped_count += 1;
                        continue;
                    }
                    guard.seen_ids.insert(dup_key);

                    let text = if !title.is_empty() {
                        title.split('\n').next().unwrap_or("").trim().to_string()
                    } else if !body.is_empty() {
                        body.split('\n').next().unwrap_or("").trim().to_string()
                    } else {
                        String::new()
                    };

                    let routed = forward_notification(&daemon, app_type, &text).await;
                    if routed {
                        guard.routed_count += 1;
                    } else {
                        guard.dropped_count += 1;
                    }

                    let notif_ev = json!({
                        "type": "notification",
                        "app_type": u64::from(app_type),
                        "title": title,
                        "body": body,
                        "routed": routed
                    });
                    let _ = daemon.tx.send(notif_ev);

                    let _ = daemon.tx.send(notif_status_event(&guard));
                }
                // The guard accumulated per-record state across iterations;
                // release it where the loop ends. Nothing yields after this.
                drop(guard);
            }
            Err(fault) => {
                let mut guard = st.lock().await;
                guard.db_error_streak += 1;
                if guard.db_error_streak == 1 {
                    eprintln!(
                        "[macos_notifications] query error (streak 1): {}",
                        fault.message
                    );
                }
                guard.record_fault(fault);
                if guard.db_error_streak >= 5 {
                    let _ = daemon.tx.send(notif_status_event(&guard));
                }
            }
        }
    }
}

// ── forward one notification to the device ────────────────────────────────

/// A notification goes to EVERY linked panel that can take one. There is no
/// "current" panel to pick (2026-09-12); a per-panel routing choice belongs
/// in the routing rules if it is ever wanted. Returns whether any took it.
#[cfg(feature = "ble")]
async fn forward_notification(daemon: &Daemon, app_type: u8, text: &str) -> bool {
    // A routing rule naming type 255 has no wire value: nothing to send.
    let Some(payload) = crate::ancs::payload(app_type, text) else {
        return false;
    };
    let mut delivered = false;
    for d in daemon.fleet.linked().await {
        let Some(dev) = d.transport().await else {
            continue;
        };
        let ok = match &*dev {
            crate::daemon::DeviceTransport::Ble(ref ble) => {
                ble.send_command(0x50, &payload, true).await.is_ok()
            }
            crate::daemon::DeviceTransport::Spp(ref spp) => {
                spp.send_command(0x50, &payload, true).await.is_ok()
            }
            crate::daemon::DeviceTransport::Lan(_) => false,
            crate::daemon::DeviceTransport::Mock(ref mock) => {
                mock.send_command(0x50, &payload, true).await.is_ok()
            }
        };
        delivered |= ok;
    }
    delivered
}

/// Without `ble` there is no panel to reach: the stub keeps the watcher
/// loop's shape (a future) and answers at once. The payload is still built,
/// so a malformed notification fails the same way in both builds.
#[cfg(not(feature = "ble"))]
fn forward_notification(
    _daemon: &Daemon,
    app_type: u8,
    text: &str,
) -> impl std::future::Future<Output = bool> + Send {
    let _ = crate::ancs::payload(app_type, text);
    std::future::ready(false)
}

#[cfg(test)]
#[path = "macos_notifications_tests.rs"]
mod tests;
