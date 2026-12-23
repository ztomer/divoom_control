//! Connect / disconnect / scan command handlers for the native daemon.
//! Split from daemon.rs to keep that file under the 500-LOC ground rule.

use serde_json::{json, Value};
use std::sync::Arc;
#[cfg(feature = "ble")]
use std::time::{Duration, Instant};

/// Minimum gap between BLE scans; a scan arriving sooner reuses the last result
/// instead of hitting the radio, so nothing (a retry, a script, a test) can
/// hammer the adapter into `CoreBluetooth`'s scan-frequency throttle.
#[cfg(feature = "ble")]
const MIN_RESCAN_INTERVAL: Duration = Duration::from_secs(3);

#[cfg(feature = "ble")]
use crate::ble::{self, BleTransport, Discovered};
#[cfg(feature = "ble")]
use crate::ble_fault::{BleError, BleFault};
use crate::daemon::{Daemon, DeviceTransport};
use crate::protocol::{err_code, ErrorCode, Request};

/// Build a full status event so subscribers (the GUI/web UI) can update
/// connection state directly from the push — `connected`, `mac`/`lan_ip`, and the
/// device id. Earlier the connect/disconnect events carried only `state`/`counters`,
/// which forced the UI to poll `device_status()` to learn *which* device (if any)
/// was connected; that poll lag is the "UI doesn't get the update" reliability gap.
/// `state` overrides the derived active/idle (used to push "degraded" on a failed
/// mid-session op — R59/event-driven link health).
pub(crate) fn status_payload(
    connected: bool,
    device_id: Option<&str>,
    state: Option<&str>,
) -> Value {
    let state = state.map_or_else(
        || if connected { "active" } else { "idle" }.to_string(),
        std::string::ToString::to_string,
    );
    let mut m = serde_json::Map::new();
    m.insert("type".into(), json!("status"));
    m.insert("state".into(), json!(state));
    m.insert("connected".into(), json!(connected));
    if let Some(id) = device_id {
        if let Some(ip) = id.strip_prefix("LAN:") {
            m.insert("lan_ip".into(), json!(ip));
        } else {
            m.insert("mac".into(), json!(id));
        }
    }
    m.insert("counters".into(), json!({}));
    Value::Object(m)
}

/// Owned-device list event (R59/event-driven). The daemon is the source of
/// truth for which devices it owns (connected, often non-advertising), so it
/// pushes the set on connect/disconnect instead of the UI polling
/// `get_device_activity` every 4s. `devices` mirrors `get_device_activity`'s
/// per-mac shape (`address`/`name`/`kind`/`state`) so the UI can reuse its merge.
///
/// 2026-09-12: built from the WHOLE fleet. It used to carry only the device
/// that had just connected, so with four panels linked the event said the
/// daemon owned one -- and the GUI, which re-marks ownership from this list,
/// un-owned the other three on every connect.
pub(crate) async fn owned_devices_payload(daemon: &Daemon) -> Value {
    let mut devices = Vec::new();
    for d in daemon.fleet.linked().await {
        let act = d.activity().await;
        devices.push(json!({
            "address": d.id,
            "name": d.display_name().await,
            "kind": act.as_ref().map_or("idle", |a| a.kind.as_str()),
            "state": "active",
            "preview": act.as_ref().and_then(|a| a.preview.clone()),
            "selected": daemon.fleet.is_selected(&d.id),
        }));
    }
    json!({ "type": "owned_devices", "devices": devices, "selected": daemon.fleet.selected_id() })
}

/// `select_device {mac}`: make a panel the ACTIVE one for every client at
/// once -- the bench highlights it, the menubar marks it, mac-less commands
/// go to it while it is linked. Broadcast so the other clients follow.
pub(crate) async fn cmd_select_device(daemon: &Daemon, req: &Request) -> Value {
    let Some(mac) = req.args.get("mac").and_then(|v| v.as_str()) else {
        return crate::command_args::missing("select_device", "'mac'");
    };
    if daemon.fleet.select(mac) {
        let _ = daemon.tx.send(json!({ "type": "selection", "mac": mac }));
        let _ = daemon.tx.send(owned_devices_payload(daemon).await);
    }
    json!({ "success": true, "selected": mac })
}

/// Is this failure worth dropping the cached central and trying once more?
///
/// The decision is a match on [`BleFault`] — an enum this crate owns — because
/// every BLE error is classified at the boundary that produces it, while
/// `btleplug::Error` is still typed (`ble_fault::BleError::from_btle`). It used
/// to be four `contains` probes against a dependency's `Display` output, which
/// meant a reword upstream silently stopped the self-heal with nothing to notice:
/// `ble_fault`'s module docs carry the reasoning, its `Other` arm carries the one
/// place the type is already gone, and `central.rs` pins both directions of the
/// decision (`prompt_runtime_errors_are_not_central_faults`,
/// `a_genuinely_dead_central_still_heals`).
#[cfg(feature = "ble")]
pub(crate) const fn is_dead_central(err: &BleError) -> bool {
    matches!(err.fault(), BleFault::DeadCentral)
}

/// Get the (cached) central and run one scan, keeping the classified fault for
/// the retry decision below.
#[cfg(feature = "ble")]
async fn run_scan(daemon: &Daemon, dur: Duration) -> Result<Vec<Discovered>, BleError> {
    let central = daemon.central().await?;
    ble::scan(&central, dur).await
}

/// Get the (cached) central and run one connect, keeping the classified fault.
#[cfg(feature = "ble")]
async fn run_connect(daemon: &Daemon, id: &str) -> Result<BleTransport, BleError> {
    let central = daemon.central().await?;
    BleTransport::connect(&central, id).await
}

/// Handle `probe_lan` — check whether the connected device is reachable over its
/// LAN HTTP API (Python-daemon parity). BLE/SPP devices report "no LAN configured".
pub(crate) async fn probe_lan(daemon: &Daemon, mac: Option<&str>) -> Value {
    let dev = match daemon.fleet.resolve_target(mac).await {
        Ok(d) => match d.transport().await {
            Some(t) => t,
            None => {
                return json!({"success": true, "reachable": false, "detail": "no device connected"})
            }
        },
        Err(e) => {
            return json!({"success": true, "reachable": false, "detail": e.message, "code": e.code.as_str()})
        }
    };
    match dev.lan() {
        Some(lan) => {
            let reachable = lan.probe().await;
            json!({"success": true, "reachable": reachable, "device_ip": lan.device_ip})
        }
        None => json!({"success": true, "reachable": false, "detail": "no LAN configured"}),
    }
}

/// Resets the daemon's `scanning` flag on drop, so a scan that returns via ANY
/// path (incl. an early error) can't wedge the guard.
#[cfg(feature = "ble")]
struct ScanGuard<'a>(&'a std::sync::atomic::AtomicBool);
#[cfg(feature = "ble")]
impl Drop for ScanGuard<'_> {
    fn drop(&mut self) {
        self.0.store(false, std::sync::atomic::Ordering::SeqCst);
    }
}

/// Resets the daemon's `connecting` flag on drop, so a connect that returns via
/// ANY path (incl. an early error or a timeout) can't wedge the guard.
#[cfg(feature = "ble")]
pub(crate) struct ConnectGuard<'a>(&'a std::sync::atomic::AtomicBool);

#[cfg(feature = "ble")]
impl Drop for ConnectGuard<'_> {
    fn drop(&mut self) {
        self.0.store(false, std::sync::atomic::Ordering::SeqCst);
    }
}

/// Handle `scan` command (BLE only).
#[cfg(feature = "ble")]
pub(crate) async fn cmd_scan(daemon: &Daemon, req: &Request) -> Value {
    use std::sync::atomic::Ordering;
    // Reject a concurrent scan: two scans share the one adapter and would corrupt
    // each other (one's stop_scan cuts the other short → a truncated device list,
    // which is exactly how an overlapping probe made the GUI miss a device).
    if daemon
        .scanning
        .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
        .is_err()
    {
        return err_code(ErrorCode::Busy, "scan already in progress");
    }
    let _guard = ScanGuard(&daemon.scanning);

    // Rapid re-scan short-circuit: a scan within MIN_RESCAN_INTERVAL of the last
    // returns the cached result instead of hitting the radio. Back-to-back scans
    // trip CoreBluetooth's scan-frequency throttle (which then returns 0 devices
    // until Bluetooth is toggled) — the failure mode that dogged this feature.
    {
        let last = daemon.last_scan.lock().await;
        if let Some((at, devices)) = last.as_ref() {
            if at.elapsed() < MIN_RESCAN_INTERVAL {
                return json!({"success": true, "devices": devices.clone(), "cached": true});
            }
        }
    }

    let timeout = req
        .args
        .get("timeout")
        .and_then(serde_json::Value::as_f64)
        .unwrap_or(8.0);
    // `limit` is accepted but intentionally NOT used to truncate results: capping
    // could hide a real device (the "found 2 of 3" class of bug). ble::scan caps
    // an over-long timeout internally so a stray large value can't wedge things.
    let dur = Duration::from_secs_f64(timeout);
    let mut result = run_scan(daemon, dur).await;
    if matches!(&result, Err(e) if is_dead_central(e)) {
        daemon.reset_central().await; // stale CoreBluetooth session — rebuild + retry
        result = run_scan(daemon, dur).await;
    }
    match result {
        Ok(devs) => {
            let devices: Vec<Value> = devs
                .iter()
                .map(|d| {
                    json!({
                        "name": d.name,
                        "address": d.id,
                        "manufacturer_data": d.manufacturer_data,
                        "service_uuids": d.service_uuids,
                    })
                })
                .collect();
            daemon.panels.scanned(&devices);
            *daemon.last_scan.lock().await = Some((Instant::now(), devices.clone()));
            json!({"success": true, "devices": devices})
        }
        Err(e) => err_code(ErrorCode::DeviceFailed, &format!("scan failed: {e}")),
    }
}

/// Adopt a connected transport into the fleet under `id`, announce it on the
/// bus (status, then the owned-device list), REMEMBER it (so the link comes
/// back if this daemon restarts -- P2.7's remainder), and build the success
/// reply; `id_key` names the reply field that carries `id` (`mac`, or
/// `lan_ip` for a LAN device, whose caller then overwrites it with the bare
/// address).
///
/// `args` is the connect request that produced this link, kept verbatim: the
/// restore replays it, so a LAN link comes back as a LAN link and a mock
/// link comes back as a mock.
async fn adopt(
    daemon: &Daemon,
    id: &str,
    id_key: &str,
    transport: DeviceTransport,
    args: &Value,
) -> Value {
    daemon.panels.linked(id, args, transport.device_name());
    daemon.fleet.adopt(id, Arc::new(transport)).await;
    daemon.links.remember_link(id, args.clone()).await;
    let _ = daemon.tx.send(status_payload(true, Some(id), None));
    let _ = daemon.tx.send(owned_devices_payload(daemon).await);
    json!({"success":true,"connected":true,"connection_state":"connected", id_key: id})
}

/// Link a mock panel (no radio): `mac` (default `MOCK_MAC`) and the `name`
/// it advertises -- what a real panel's BLE name tells the daemon about its
/// model (P3.1), settable so a test can stand in for each model class.
/// `failing: true` links one whose every write fails, so a test through the
/// socket can drive a write down its device-failure path (P6.4).
async fn connect_mock(daemon: &Daemon, req: &Request) -> Value {
    let mock_transport = crate::mock_transport::MockTransport::new();
    if let Some(name) = req.args.get("name").and_then(serde_json::Value::as_str) {
        mock_transport.set_cached_device_name(name.to_string());
    }
    if req.args.get("failing").and_then(Value::as_bool) == Some(true) {
        mock_transport.set_failing(true);
    }
    let mock_mac = req
        .args
        .get("mac")
        .and_then(serde_json::Value::as_str)
        .unwrap_or("MOCK_MAC");
    adopt(
        daemon,
        mock_mac,
        "mac",
        DeviceTransport::Mock(mock_transport),
        &req.args,
    )
    .await
}

mod radio;
use radio::{already_linked, requested_id};
#[cfg(feature = "ble")]
use radio::{take_radio, CONNECT_WAIT};

/// Handle `connect_device` command (BLE or LAN).
pub(crate) async fn cmd_connect(daemon: &Daemon, req: &Request) -> Value {
    connect_waiting(daemon, req, {
        #[cfg(feature = "ble")]
        {
            CONNECT_WAIT
        }
        #[cfg(not(feature = "ble"))]
        {
            std::time::Duration::ZERO
        }
    })
    .await
}

/// `cmd_connect` with the radio wait as a parameter (tests shorten it).
pub(crate) async fn connect_waiting(
    daemon: &Daemon,
    req: &Request,
    wait: std::time::Duration,
) -> Value {
    // Without `ble` there is no radio to wait for.
    #[cfg(not(feature = "ble"))]
    let _ = wait;
    let mock = req
        .args
        .get("mock")
        .and_then(serde_json::Value::as_bool)
        .unwrap_or(false);
    // A mock is a test double with no radio: it neither waits for the radio
    // nor is answered from the fleet (a test relinks one to change its model).
    if mock {
        return connect_mock(daemon, req).await;
    }
    let id = requested_id(req);
    if let Some(id) = id.as_deref() {
        if let Some(reply) = already_linked(daemon, id).await {
            return reply;
        }
    }
    // Two connects at once would clobber the one shared central; the second
    // waits. Held for the whole command via Drop-on-return.
    #[cfg(feature = "ble")]
    let _guard = match take_radio(daemon, id.as_deref(), wait).await {
        Ok(g) => g,
        Err(reply) => return reply,
    };
    // Whoever held the radio may have linked this very panel.
    if let Some(id) = id.as_deref() {
        if let Some(reply) = already_linked(daemon, id).await {
            return reply;
        }
    }

    let lan_ip = req.args.get("lan_ip").and_then(|v| v.as_str());
    if let Some(ip) = lan_ip {
        let token = req
            .args
            .get("lan_token")
            .and_then(serde_json::Value::as_i64)
            .unwrap_or(0);
        let lan = crate::lan::LanTransport::new(ip, token);
        if !lan.probe().await {
            return err_code(
                ErrorCode::DeviceFailed,
                &format!("LAN device at {ip} unreachable"),
            );
        }
        let mut reply = adopt(
            daemon,
            &format!("LAN:{ip}"),
            "lan_ip",
            DeviceTransport::Lan(lan),
            &req.args,
        )
        .await;
        reply["lan_ip"] = json!(ip);
        return reply;
    }
    let id = req
        .args
        .get("mac")
        .or_else(|| req.args.get("id"))
        .and_then(|v| v.as_str());
    let id = match id {
        Some(i) => i.to_string(),
        None => return crate::command_args::missing("connect", "'mac', 'id' or 'lan_ip'"),
    };
    let use_ios_le = req
        .args
        .get("use_ios_le_protocol")
        .and_then(serde_json::Value::as_bool)
        .unwrap_or(true);
    if !use_ios_le {
        match crate::spp::SppTransport::connect(&id, None, None).await {
            Ok(t) => return adopt(daemon, &id, "mac", DeviceTransport::Spp(t), &req.args).await,
            Err(e) => {
                return err_code(ErrorCode::DeviceFailed, &format!("connect SPP failed: {e}"))
            }
        }
    }

    #[cfg(feature = "ble")]
    {
        let mut result = run_connect(daemon, &id).await;
        if matches!(&result, Err(e) if is_dead_central(e)) {
            daemon.reset_central().await; // stale CoreBluetooth session — rebuild + retry
            result = run_connect(daemon, &id).await;
        }
        match result {
            Ok(t) => adopt(daemon, &id, "mac", DeviceTransport::Ble(t), &req.args).await,
            Err(e) => err_code(ErrorCode::DeviceFailed, &format!("connect failed: {e}")),
        }
    }
    #[cfg(not(feature = "ble"))]
    crate::protocol::err_code(
        crate::protocol::ErrorCode::Unsupported,
        "BLE support is disabled in this build; connect requires 'lan_ip'",
    )
}

async fn hang_up(t: &DeviceTransport) {
    match t {
        #[cfg(feature = "ble")]
        DeviceTransport::Ble(b) => {
            let _ = b.disconnect().await;
        }
        DeviceTransport::Spp(s) => {
            let _ = s.disconnect().await;
        }
        DeviceTransport::Lan(_) | DeviceTransport::Mock(_) => {}
    }
}

/// `disconnect {mac}`: one panel leaves the fleet; the others keep their
/// links and jobs. Its own job is stopped and its link retired BEFORE the
/// radio hangs up, so nothing queued can land on the way out.
pub(crate) async fn cmd_disconnect_one(daemon: &Daemon, mac: &str) -> Value {
    let Some(dev) = daemon.fleet.get(mac).await else {
        return crate::protocol::err_code(
            crate::protocol::ErrorCode::DeviceDisconnected,
            &format!("device '{mac}' not connected"),
        );
    };
    daemon.live_jobs.stop_all_for_device(daemon, &dev.id).await;
    let link = daemon.fleet.remove(&dev.id).await;
    if let Some(l) = link {
        hang_up(&l.transport).await;
    }
    // The user dropped this panel: it must not come back on the next start.
    daemon.links.forget_link(&dev.id).await;
    let _ = daemon
        .tx
        .send(status_payload(false, Some(&dev.id), Some("disconnected")));
    let _ = daemon.tx.send(owned_devices_payload(daemon).await);
    json!({"success": true, "mac": dev.id})
}

/// Handle `disconnect` command.
pub(crate) async fn cmd_disconnect(daemon: &Daemon) -> Value {
    // The fleet stops every live job and retires every link BEFORE the
    // transports are torn down, so nothing queued can land on the way out
    // -- or on whatever connects next under the same id.
    let links = daemon.fleet.drain().await;
    for l in links {
        hang_up(&l.transport).await;
    }
    // Every panel was dropped: none of them comes back on the next start.
    daemon.links.forget_all_links().await;
    let _ = daemon.tx.send(status_payload(false, None, None));
    let _ = daemon.tx.send(owned_devices_payload(daemon).await);
    json!({"success": true})
}

#[cfg(all(test, feature = "ble"))]
mod scan_guard_tests;
