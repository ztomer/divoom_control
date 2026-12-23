//! `interval_s` of a `live_job_start` is honoured or refused, never dropped.
//! The clock is tokio's paused one: ten seconds pass in no time.

use std::sync::Arc;
use std::time::Duration;

use serde_json::{json, Value};

use crate::daemon::{Daemon, DeviceTransport};
use crate::protocol::make_request;
use crate::socket_server::Handler as _;

const PANEL: &str = "INTERVAL_PANEL";

async fn daemon_with_panel() -> Arc<Daemon> {
    let d = Arc::new(Daemon::new());
    d.initialize_self_weak(Arc::downgrade(&d));
    let r = ask(&d, "connect", json!({ "mock": true, "mac": PANEL })).await;
    assert_eq!(r["success"], json!(true), "{r}");
    d
}

async fn ask(d: &Daemon, command: &str, args: Value) -> Value {
    d.handle(make_request(command, Some(args), None)).await
}

/// Frames the panel was sent in the first ten seconds of a job.
async fn frames_in_ten_seconds(start: Value) -> usize {
    let d = daemon_with_panel().await;
    let r = ask(&d, "live_job_start", start).await;
    assert_eq!(r["success"], json!(true), "{r}");
    tokio::time::sleep(Duration::from_secs(10)).await;
    let link = d.fleet.get(PANEL).await.expect("known").transport().await;
    let DeviceTransport::Mock(mock) = &*link.expect("linked") else {
        panic!("expected the mock transport");
    };
    // Each frame opens with one 0x45 (show the design slot).
    let sent = mock.sent_commands.lock().expect("record");
    sent.iter().filter(|(command, _)| *command == 0x45).count()
}

#[tokio::test(start_paused = true)]
async fn the_system_monitor_draws_as_often_as_it_was_asked_to() {
    let job = |extra: Value| {
        let mut args = json!({ "mac": PANEL, "kind": "sysmon", "params": { "size": 16 } });
        for (key, value) in extra.as_object().expect("an object") {
            args[key] = value.clone();
        }
        args
    };
    let unasked = frames_in_ten_seconds(job(json!({}))).await;
    let beside = frames_in_ten_seconds(job(json!({ "interval_s": 1.0 }))).await;
    let inside =
        frames_in_ten_seconds(job(json!({ "params": { "size": 16, "interval_s": 1 } }))).await;
    let slow = frames_in_ten_seconds(job(json!({ "interval_s": 60 }))).await;
    assert_eq!((unasked, beside, inside, slow), (2, 10, 10, 1));
}

#[tokio::test]
async fn an_interval_that_cannot_be_honoured_is_refused_with_its_reason() {
    let d = daemon_with_panel().await;
    for (kind, args, reason) in [
        ("sysmon", json!({ "interval_s": 0 }), "from 1 to 3600"),
        ("sysmon", json!({ "interval_s": 3601 }), "from 1 to 3600"),
        ("sysmon", json!({ "interval_s": "2" }), "from 1 to 3600"),
        (
            "sysmon",
            json!({ "interval_s": 2, "params": { "interval_s": 3 } }),
            "given twice",
        ),
        (
            "sysmon",
            json!({ "interval_s": 2, "params": 7 }),
            "params must be an object",
        ),
        (
            "stocks",
            json!({ "interval_s": 2, "params": { "symbol": "X" } }),
            "only sysmon",
        ),
        (
            "weather",
            json!({ "params": { "interval_s": 2 } }),
            "only sysmon",
        ),
        ("music", json!({ "interval_s": 2 }), "only sysmon"),
        ("clock", json!({ "interval_s": 2 }), "unknown live job kind"),
    ] {
        let mut args = args;
        args["mac"] = json!(PANEL);
        args["kind"] = json!(kind);
        let r = ask(&d, "live_job_start", args.clone()).await;
        assert_eq!(r["code"], json!("bad_request"), "{args}: {r}");
        let error = r["error"].as_str().unwrap_or_default();
        assert!(error.contains(reason), "{args}: {r}");
        assert_eq!(d.live_jobs.list(Some(PANEL)).await, Vec::<Value>::new());
        ask(&d, "live_jobs_stop_for", json!({ "mac": PANEL })).await;
    }
}
