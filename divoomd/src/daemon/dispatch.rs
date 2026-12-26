//! The daemon's NDJSON command dispatcher. Split from daemon.rs to stay
//! under the 500-LOC ground rule.

use crate::command_args::missing;
use crate::daemon::{notifications, Daemon};
use crate::protocol::{err_code, ErrorCode, Request};
use serde_json::{json, Value};

pub(super) async fn dispatch(daemon: &Daemon, req: Request) -> Value {
    // What the command cannot run without is checked before it runs, so a
    // request missing it is `bad_request` and has no effect (P5.9).
    if let Err(refused) = crate::command_args::check(&req.command, &req.args) {
        return refused;
    }
    match req.command.as_str() {
        "ping" => json!({"success": true, "pong": true}),

        "get_status" => get_status(daemon).await,

        "device_status" => device_status(daemon, req).await,

        // exclusive mode is fully real (uses the ported queue's acquire_now /
        // release). The token lives in args (the request-level token is auth).
        // Exclusive mode owns the CURRENT device's queue -- the same queue
        // its device_calls ride, so the token actually gates them.
        "exclusive_start" => exclusive_start(daemon, req).await,
        "exclusive_end" => exclusive_end(daemon, req).await,

        // Screen leases (P4.6): exclusive mode with a mandatory TTL, and the
        // screen handed back to the live job when it ends.
        "lease_acquire" => daemon.cmd_lease_acquire(&req).await,
        "lease_renew" => daemon.cmd_lease_renew(&req).await,
        "lease_release" => daemon.cmd_lease_release(&req).await,

        // Graceful stop (Python-daemon parity): signal the main loop, which
        // unlinks the socket and exits after letting this reply flush.
        "shutdown" => shutdown(daemon),

        "probe_lan" => probe_lan(daemon, req).await,

        "sync_artwork" => crate::sync_artwork::sync_artwork(daemon, &req.args).await,

        "get_animated_preview" => crate::sync_artwork::get_animated_preview(&req.args).await,

        #[cfg(feature = "ble")]
        "scan" => daemon.cmd_scan(&req).await,
        "panel_models" => crate::panel_set::cmd_panel_models(),
        "panel_set" => crate::panel_set::cmd_panel_set(daemon, &req.args).await,
        "connect" => daemon.cmd_connect(&req).await,
        "select_device" => crate::daemon_connect::cmd_select_device(daemon, &req).await,
        "disconnect" => disconnect(daemon, req).await,
        "mock_simulate_drop" => crate::daemon_mock::cmd_mock_simulate_drop(daemon, &req).await,
        "mock_sent" => crate::daemon_mock::cmd_mock_sent(daemon, &req).await,
        "device_call" => daemon.cmd_device_call(&req).await,

        "live_job_start" => live_job_start(daemon, req).await,

        "live_job_stop" => live_job_stop(daemon, req).await,

        "live_job_list" => live_job_list(daemon, req).await,

        "live_jobs_stop_for" => live_jobs_stop_for(daemon, req).await,

        "set_device_activity" => set_device_activity(daemon, req).await,

        "get_device_activity" => daemon.live_jobs.get_device_activity().await,
        // The same payload the daemon broadcasts, on request: a client whose
        // event stream went quiet rebuilds the fleet from ONE shape instead
        // of stitching device_status and get_device_activity (the menubar
        // did that and read "No active devices" with two panels linked).
        "owned_devices" => owned_devices(daemon).await,
        // WG.5a: what each panel shows, as the daemon put it there. Read-only.
        "screen_previews" => crate::screen_previews::cmd_screen_previews(daemon, &req).await,

        // --- art / hot-channel commands ---
        "custom_art_push" => custom_art_push(daemon, req).await,

        "hot_update" => hot_update(daemon, &req).await,

        "hot_update_progress" => crate::art::cmd_hot_update_progress(&daemon.hot_progress),

        "hot_manifest" => crate::art_hot::cmd_hot_manifest(&req.args).await,

        // R67/C2: the ONE place "what is playing?" is answered. The GUI used to
        // answer it a second time in Python, which is why the GUI was the
        // process asking for Apple Music access.
        "now_playing" => crate::now_playing::cmd_now_playing(&req.args).await,

        // Registration is not playback: a paused player keeps the session, so
        // "who is out there" and "who is playing" are separate questions.
        "players" => crate::now_playing::cmd_players(&req.args).await,

        // One weather reading, shared by the preview card and the device push.
        "weather" => crate::now_playing::cmd_weather(&req.args).await,

        // Host metrics AND the exact frame the device would be shown. The GUI
        // used to sample and render this itself in Python, which is the same
        // second-implementation shape R67/C2 removed from now-playing.
        "render_widget" => crate::render_widget::cmd_render_widget(&req.args).await,

        "sysmon" => crate::live_jobs::sysmon::cmd_sysmon(&req.args).await,

        // --- wall & topology commands ---
        "wall_configure" => daemon.cmd_wall_configure(&req).await,
        "get_topology" => daemon.cmd_get_topology(&req).await,
        "set_topology" => daemon.cmd_set_topology(&req).await,

        // --- notification service stubs (macOS only, but wired for parity) ---
        "start_notifications" => notifications::start(daemon).await,

        "stop_notifications" => notifications::stop().await,

        "notification_status" => notifications::status().await,

        "set_routing" => notifications::set_routing(req).await,

        "fetch_gallery" => crate::cloud_cmds::fetch_gallery(daemon, &req).await,

        "save_credentials"
        | "get_credentials"
        | "get_cached_credentials"
        | "get_category_file_list"
        | "get_dial_types"
        | "store_clock_faces"
        | "get_dial_list"
        | "list_clock_faces"
        | "search_weather_city"
        | "get_aid_sleep_list"
        | "get_my_aid_sleep_list"
        | "get_my_playlists"
        | "get_playlist_images"
        | "get_photo_albums" => crate::cloud_cmds::handle(&req.command, &req).await,

        other => err_code(
            ErrorCode::UnknownCommand,
            &format!("command not implemented in the native daemon yet: {other}"),
        ),
    }
}
async fn get_status(daemon: &Daemon) -> Value {
    let status = notifications::status_event().await;

    let mut res = json!({
        "success": true,
        "uptime_s": daemon.started.elapsed().as_secs(),
        // R67: a client can now ASK what this daemon speaks instead of
        // discovering it by calling a command and parsing an error
        // string. Error text is not an API.
        "protocol_version": crate::protocol::PROTOCOL_VERSION,
        "daemon_version": env!("CARGO_PKG_VERSION"),
        "capabilities": crate::protocol::protocol_capabilities(),
        // P2.2: who holds the daemon, by kind, with ages and peer pids --
        // readable from a daemon that is filling up, without killing it.
        "connections": daemon.connections.snapshot(),
        "panel_record": daemon.panels.status(),
    });
    if let Some(obj) = res.as_object_mut() {
        if let Some(st_obj) = status.as_object() {
            for (k, v) in st_obj {
                obj.insert(k.clone(), v.clone());
            }
        }
    }
    res
}

async fn device_status(daemon: &Daemon, req: Request) -> Value {
    daemon
        .device_status(req.args.get("mac").and_then(|v| v.as_str()))
        .await
}

async fn exclusive_start(daemon: &Daemon, req: Request) -> Value {
    match req.args.get("token").and_then(|v| v.as_str()) {
        Some(t) => match daemon.resolve_target_link(None).await {
            Ok(link) => match link.queue.acquire_now(t) {
                Ok(()) => json!({"success": true, "token": t}),
                Err(e) => e.reply(),
            },
            Err(e) => e,
        },
        None => missing("exclusive_start", "'token'"),
    }
}

async fn exclusive_end(daemon: &Daemon, req: Request) -> Value {
    match req.args.get("token").and_then(|v| v.as_str()) {
        Some(t) => {
            if let Ok(link) = daemon.resolve_target_link(None).await {
                link.queue.release(t);
            }
            json!({"success": true})
        }
        None => missing("exclusive_end", "'token'"),
    }
}

fn shutdown(daemon: &Daemon) -> Value {
    daemon.shutdown.notify_one();
    json!({"success": true, "shutting_down": true})
}

async fn probe_lan(daemon: &Daemon, req: Request) -> Value {
    crate::daemon_connect::probe_lan(daemon, req.args.get("mac").and_then(|v| v.as_str())).await
}

async fn disconnect(daemon: &Daemon, req: Request) -> Value {
    match req.args.get("mac").and_then(|v| v.as_str()) {
        Some(mac) => crate::daemon_connect::cmd_disconnect_one(daemon, mac).await,
        None => daemon.cmd_disconnect().await,
    }
}

async fn live_job_start(daemon: &Daemon, req: Request) -> Value {
    let self_weak = match daemon.self_weak.get() {
        Some(w) => w.clone(),
        None => return err_code(ErrorCode::Internal, "Daemon self_weak not initialized"),
    };
    let mac = match req.args.get("mac").and_then(|v| v.as_str()) {
        Some(m) => m.to_string(),
        None => return missing("live_job_start", "'mac'"),
    };
    let kind = match req.args.get("kind").and_then(|v| v.as_str()) {
        Some(k) => k.to_string(),
        None => return missing("live_job_start", "'kind'"),
    };
    let params = req.args.get("params").cloned().unwrap_or_else(|| json!({}));
    let params = match crate::live_jobs::interval::into_params(&req.args, params) {
        Ok(params) => params,
        Err(e) => return e.reply(),
    };
    match self_weak.upgrade() {
        Some(d) => match daemon.live_jobs.start(d, mac, kind, params).await {
            Ok(()) => json!({"success": true}),
            Err(e) => e.reply(),
        },
        None => err_code(ErrorCode::Internal, "Daemon was dropped"),
    }
}

async fn live_job_stop(daemon: &Daemon, req: Request) -> Value {
    let Some(mac) = req.args.get("mac").and_then(|v| v.as_str()) else {
        return missing("live_job_stop", "'mac'");
    };
    let Some(kind) = req.args.get("kind").and_then(|v| v.as_str()) else {
        return missing("live_job_stop", "'kind'");
    };
    let stopped = daemon.live_jobs.stop(daemon, mac, kind).await;
    json!({"success": true, "stopped": stopped})
}

async fn live_job_list(daemon: &Daemon, req: Request) -> Value {
    let mac = req.args.get("mac").and_then(|v| v.as_str());
    let list = daemon.live_jobs.list(mac).await;
    json!({"success": true, "jobs": list})
}

async fn live_jobs_stop_for(daemon: &Daemon, req: Request) -> Value {
    let mac_str = req.args.get("mac").and_then(|v| v.as_str());
    let target = match daemon.fleet.resolve_target(mac_str).await {
        Ok(d) => d.id.clone(),
        Err(e) => return err_code(e.code, &format!("live_jobs_stop_for: {e}")),
    };
    let count = daemon.live_jobs.stop_all_for_device(daemon, &target).await;
    json!({"success": true, "count": count})
}

async fn set_device_activity(daemon: &Daemon, req: Request) -> Value {
    let mac = match req.args.get("mac").and_then(|v| v.as_str()) {
        Some(m) => m.to_string(),
        None => return missing("set_device_activity", "'mac'"),
    };
    let kind = match req.args.get("kind").and_then(|v| v.as_str()) {
        Some(k) => k.to_string(),
        None => return missing("set_device_activity", "'kind'"),
    };
    let name = req
        .args
        .get("name")
        .and_then(|v| v.as_str())
        .map(std::string::ToString::to_string);
    let preview = req
        .args
        .get("preview")
        .and_then(|v| v.as_str())
        .map(std::string::ToString::to_string);
    // A refused record is not broadcast: the menubar would grow a tile for
    // a panel that does not exist (P5.8).
    if let Err(e) = daemon
        .live_jobs
        .set_device_activity(&mac, &kind, name.clone(), preview.clone())
        .await
    {
        return e.reply();
    }
    let mut ev = json!({
        "type": "activity",
        "mac": mac,
        "kind": kind,
    });
    if let Some(ref n) = name {
        ev["name"] = json!(n);
    }
    if let Some(ref p) = preview {
        ev["preview"] = json!(p);
        // A client's menubar tile, not the panel's frame (DV.CLOCKTHUMB): a
        // live job's `activity` carries the frame in the same field, and a
        // preview that draws its own render must not draw this instead.
        ev["preview_is"] = json!("thumbnail");
    }
    let _ = daemon.tx.send(ev);
    json!({"success": true})
}

async fn owned_devices(daemon: &Daemon) -> Value {
    let mut v = crate::daemon_connect::owned_devices_payload(daemon).await;
    v["success"] = json!(true);
    v
}

async fn custom_art_push(daemon: &Daemon, req: Request) -> Value {
    let self_weak = match daemon.self_weak.get() {
        Some(w) => w.clone(),
        None => return err_code(ErrorCode::Internal, "Daemon self_weak not initialized"),
    };
    let Some(daemon_arc) = self_weak.upgrade() else {
        return err_code(ErrorCode::Internal, "Daemon was dropped");
    };
    crate::art::cmd_custom_art_push(daemon_arc, &req.args).await
}

async fn hot_update(daemon: &Daemon, req: &Request) -> Value {
    let self_weak = match daemon.self_weak.get() {
        Some(w) => w.clone(),
        None => return err_code(ErrorCode::Internal, "Daemon self_weak not initialized"),
    };
    let Some(daemon_arc) = self_weak.upgrade() else {
        return err_code(ErrorCode::Internal, "Daemon was dropped");
    };
    let progress = daemon.hot_progress.clone();
    crate::art::cmd_hot_update(daemon_arc, &req.args, progress).await
}
