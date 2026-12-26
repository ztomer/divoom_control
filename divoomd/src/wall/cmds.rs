//! `wall_configure` socket-command handler. Split out of wall.rs (which had
//! split it from daemon.rs) to keep every file under the 500-LOC ground rule.

use super::{DivoomWall, WallConfig};
use crate::daemon::{Daemon, DeviceTransport};
use crate::panels::Panels;
use crate::panels_admitted::Admitted;
use crate::protocol::{err_code, err_with, ErrorCode, Request};
use crate::store_file;
use serde_json::{json, Value};
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::Arc;

/// Where the layout lives, and whether the operator NAMED the file
/// (`DIVOOM_TOPOLOGY_PATH`) rather than it being the owner's default.
fn topology_location() -> Option<(PathBuf, bool)> {
    if let Ok(p) = std::env::var("DIVOOM_TOPOLOGY_PATH") {
        return Some((PathBuf::from(p), true));
    }
    let mut dir = crate::cloud::config_dir()?;
    dir.push("topology.json");
    Some((dir, false))
}

/// The saved layout's shape: an object, its `devices` an object and its
/// `rooms` a list where it has them. The merge and the reads rely on it.
fn layout_shape(top: Value) -> Result<Value, String> {
    let whole = top.is_object()
        && top.get("devices").is_none_or(Value::is_object)
        && top.get("rooms").is_none_or(Value::is_array);
    if whole {
        Ok(top)
    } else {
        Err("not a layout: devices is an object and rooms a list".to_string())
    }
}

fn parse_layout(bytes: &[u8]) -> Result<Value, String> {
    store_file::json(bytes).and_then(layout_shape)
}

/// The layout of a daemon nothing was saved for.
fn default_layout() -> Value {
    json!({
        "devices": {},
        "wall_linked": true,
        "rooms": ["Desk", "Shelf", "Wall"]
    })
}

/// The panels a layout may place, or `None` for all of them: the owner's
/// default layout holds only what a real device reported (D.DV2), a NAMED
/// layout is a test's, and its doubles belong there.
///
/// Read before the layout's lock is taken: it reads stores of its own.
fn admitted_in(named: bool, panels: &Panels) -> Option<Admitted> {
    (!named).then(|| panels.admitted())
}

/// Drop every placement `admitted` does not let in; the dropped ids, for the
/// caller to say.
fn retain_admitted(top: &mut Value, admitted: Option<&Admitted>) -> Vec<String> {
    let devices = top.get_mut("devices").and_then(Value::as_object_mut);
    match (devices, admitted) {
        (Some(devices), Some(admitted)) => admitted.retain(devices),
        _ => Vec::new(),
    }
}

/// The saved layout. In the owner's default location a placement no real
/// device ever reported is dropped on the way in, and the file is rewritten
/// without it -- the migration that took the invented fleet out of the
/// owner's `topology.json` is this read.
fn load_topology(panels: &Panels) -> Value {
    topology_location().map_or_else(default_layout, |(path, named)| {
        load_topology_at(&path, admitted_in(named, panels).as_ref())
    })
}

/// The saved layout as it is on the disk: for the panel record, which is made
/// from it before it can say what is a panel.
pub(crate) fn layout() -> Value {
    topology_location().map_or_else(default_layout, |(path, _)| load_topology_at(&path, None))
}

/// `load_topology` from the location given: the seam its tests use, so no
/// test has to set the process-wide `DIVOOM_TOPOLOGY_PATH` another reads.
fn load_topology_at(path: &Path, admitted: Option<&Admitted>) -> Value {
    let mut top = store_file::load(path, parse_layout)
        .good()
        .unwrap_or_else(default_layout);
    let dropped = retain_admitted(&mut top, admitted);
    if !dropped.is_empty() {
        eprintln!(
            "divoomd: topology.json placed panels no device ever reported; dropped: {}",
            dropped.join(", ")
        );
        let without = store_file::change(path, parse_layout, |now| {
            now.map(|mut now| {
                retain_admitted(&mut now, admitted);
                now
            })
        });
        if let Err(e) = without {
            eprintln!("divoomd: could not rewrite topology.json: {e}");
        }
    }
    top
}

/// Merge `new` into the layout saved at `path`; the ids that were not stored,
/// because no real device reported them.
fn save_topology_at(
    path: &Path,
    new: &Value,
    admitted: Option<&Admitted>,
) -> Result<Vec<String>, String> {
    let mut dropped = Vec::new();
    store_file::change(path, parse_layout, |now| {
        let mut merged = merge_topology(now.unwrap_or_else(default_layout), new);
        dropped = retain_admitted(&mut merged, admitted);
        Some(merged)
    })?;
    Ok(dropped)
}

pub async fn cmd_get_topology(daemon: &Daemon, _req: &Request) -> Value {
    let wall_guard = daemon.wall.lock().await;
    let wall_active = wall_guard.is_some();
    drop(wall_guard);
    let slots = daemon.wall_slots.lock().await.clone();
    let top = load_topology(&daemon.panels);
    // The single linked panel, or null: there is no "current" any more.
    let cur_dev = daemon
        .fleet
        .resolve_target(None)
        .await
        .ok()
        .map(|d| d.id.clone());
    let screens = screens(daemon, &top).await;
    json!({
        "success": true,
        "wall_active": wall_active,
        "slots": slots,
        "current_device": cur_dev,
        "screens": screens,
        "topology": top
    })
}

/// Every panel the daemon knows or the saved layout places, one entry each
/// (P4.2): the device entry `device_status` uses (link state, model, pixels,
/// features) plus its saved `x`/`y`/`room`. A placed panel that is off is
/// listed too, `connected: false`, as the panel record knows it; one nothing
/// ever heard has the size `null` -- unknown, not assumed 16.
async fn screens(daemon: &Daemon, top: &Value) -> Vec<Value> {
    let placed = top.get("devices").and_then(Value::as_object);
    let place = |entry: &mut Value, id: &str| {
        let spot = placed.and_then(|m| {
            m.iter()
                .find(|(addr, _)| addr.eq_ignore_ascii_case(id))
                .map(|(_, v)| v)
        });
        if let (Some(obj), Some(spot)) = (entry.as_object_mut(), spot) {
            for k in ["x", "y", "room"] {
                obj.insert(k.into(), spot.get(k).cloned().unwrap_or(Value::Null));
            }
        }
    };
    let mut out = Vec::new();
    for d in daemon.fleet.all().await {
        let mut e = daemon.device_entry(&d).await;
        place(&mut e, &d.id);
        out.push(e);
    }
    for addr in placed.into_iter().flat_map(serde_json::Map::keys) {
        if out.iter().any(|e| {
            e["mac"]
                .as_str()
                .is_some_and(|m| m.eq_ignore_ascii_case(addr))
        }) {
            continue;
        }
        let mut e = json!({"mac": addr, "connected": false, "selected": false});
        crate::daemon_status::merge(&mut e, &daemon.panels.facts(addr, None).fields());
        place(&mut e, addr);
        out.push(e);
    }
    out
}

/// The room names in `v`, each once (case-insensitively), in order.
fn room_names(v: Option<&Value>) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    for r in v.and_then(Value::as_array).into_iter().flatten() {
        if let Some(r) = r.as_str().map(str::trim).filter(|r| !r.is_empty()) {
            if !out.iter().any(|o| o.eq_ignore_ascii_case(r)) {
                out.push(r.to_string());
            }
        }
    }
    out
}

/// `new` merged over `current`: top-level keys replace, and each device entry
/// in `new` replaces the stored one for that panel WHOLE -- so an entry sent
/// without a `room` is how the GUI takes a panel out of every room (U.4). A
/// panel is one key whatever its letter case (`screens` matches without
/// regard to case): a stored entry spelled differently is replaced, not
/// kept beside the new one, where a lookup could find the stale one first.
///
/// The room list is the exception to "replace": it MERGES (2026-11-01, the
/// owner's "Ethan" erased by a GUI that sent its defaults before it had read
/// this copy). A room leaves the list only when `remove_rooms` names it, which
/// also takes every panel out of it; the operation itself is not stored.
fn merge_topology(mut current: Value, new: &Value) -> Value {
    let (Some(cur_obj), Some(new_obj)) = (current.as_object_mut(), new.as_object()) else {
        return new.clone();
    };
    for (k, v) in new_obj {
        if k == "remove_rooms" {
            continue;
        }
        if k == "rooms" {
            let mut rooms = room_names(cur_obj.get("rooms"));
            for r in room_names(Some(v)) {
                if !rooms.iter().any(|o| o.eq_ignore_ascii_case(&r)) {
                    rooms.push(r);
                }
            }
            cur_obj.insert(k.clone(), json!(rooms));
            continue;
        }
        if k == "devices" {
            if let (Some(cur_devs), Some(new_devs)) = (
                cur_obj.get_mut("devices").and_then(Value::as_object_mut),
                v.as_object(),
            ) {
                for (dev_k, dev_v) in new_devs {
                    cur_devs.retain(|stored, _| !stored.eq_ignore_ascii_case(dev_k));
                    cur_devs.insert(dev_k.clone(), dev_v.clone());
                }
                continue;
            }
        }
        cur_obj.insert(k.clone(), v.clone());
    }
    let removed = room_names(new_obj.get("remove_rooms"));
    if !removed.is_empty() {
        let gone = |r: &str| removed.iter().any(|x| x.eq_ignore_ascii_case(r));
        let kept: Vec<String> = room_names(cur_obj.get("rooms"))
            .into_iter()
            .filter(|r| !gone(r))
            .collect();
        cur_obj.insert("rooms".into(), json!(kept));
        if let Some(devs) = cur_obj.get_mut("devices").and_then(Value::as_object_mut) {
            for entry in devs.values_mut().filter_map(Value::as_object_mut) {
                if entry.get("room").and_then(Value::as_str).is_some_and(gone) {
                    entry.remove("room");
                }
            }
        }
    }
    current
}

pub async fn cmd_set_topology(daemon: &Daemon, req: &Request) -> Value {
    let top = req
        .args
        .get("topology")
        .cloned()
        .unwrap_or_else(|| req.args.clone());
    let top = match layout_shape(top) {
        Ok(top) => top,
        Err(e) => return err_code(ErrorCode::BadRequest, &e),
    };
    let saved = topology_location()
        .ok_or("cannot find config directory".to_string())
        .and_then(|(path, named)| {
            save_topology_at(&path, &top, admitted_in(named, &daemon.panels).as_ref())
        });
    // A placement for a panel no real device reported is not stored (D.DV2):
    // the reply names it, so the writer learns it was refused.
    match saved {
        Ok(dropped) if dropped.is_empty() => json!({"success": true}),
        Ok(dropped) => json!({"success": true, "dropped": dropped}),
        Err(e) => err_code(
            ErrorCode::Internal,
            &format!("failed to save topology: {e}"),
        ),
    }
}

async fn teardown_wall(daemon: &Daemon) -> Value {
    let mut wall_guard = daemon.wall.lock().await;
    if let Some(old_wall) = wall_guard.take() {
        let preserved: Vec<String> = daemon.fleet.ids().await;
        old_wall.disconnect(&preserved).await;
    }
    drop(wall_guard);
    *daemon.wall_slots.lock().await = serde_json::Map::new();
    // The wall is gone: it must not come back on the next start.
    daemon.links.forget_wall().await;
    json!({"success": true, "wall": false})
}

fn parse_wall_configs(slots: &serde_json::Map<String, Value>, cell_size: i32) -> Vec<WallConfig> {
    // Wall geometry arrives as JSON integers and lives in `i32` fields.
    // Saturate on the way in: a caller asking for a trillion-pixel wall gets
    // the largest representable one, not a wrapped reinterpretation of it.
    fn narrow(v: i64) -> i32 {
        i32::try_from(v.clamp(i64::from(i32::MIN), i64::from(i32::MAX)))
            .expect("clamped to i32 range")
    }
    slots
        .iter()
        .map(|(mac, s)| WallConfig {
            mac: mac.clone(),
            x: narrow(s.get("x").and_then(serde_json::Value::as_i64).unwrap_or(0)),
            y: narrow(s.get("y").and_then(serde_json::Value::as_i64).unwrap_or(0)),
            size: narrow(
                s.get("size")
                    .and_then(serde_json::Value::as_i64)
                    .unwrap_or_else(|| i64::from(cell_size)),
            ),
            width: s
                .get("width")
                .and_then(serde_json::Value::as_i64)
                .map(narrow),
            height: s
                .get("height")
                .and_then(serde_json::Value::as_i64)
                .map(narrow),
        })
        .collect()
}

/// Handle `wall_configure` socket command.
/// Ports `owner_wall.py:wall_configure` including G7 delta reconfiguration:
/// when the new layout overlaps the current wall, reuse the shared panels.
pub async fn cmd_wall_configure(daemon: &Daemon, req: &Request) -> Value {
    let Some(raw_slots) = req.args.get("slots").and_then(Value::as_object) else {
        return teardown_wall(daemon).await;
    };
    let mut slots: serde_json::Map<String, Value> = serde_json::Map::new();
    for (k, v) in raw_slots {
        slots.insert(k.to_uppercase(), v.clone());
    }
    if slots.is_empty() {
        return teardown_wall(daemon).await;
    }
    let cell_size = req
        .args
        .get("cell_size")
        .and_then(serde_json::Value::as_i64)
        .unwrap_or(16)
        .clamp(i64::from(i32::MIN), i64::from(i32::MAX));
    let cell_size = i32::try_from(cell_size).expect("clamped to i32 range");
    let configs = parse_wall_configs(&slots, cell_size);
    // G7: delta reconfiguration.
    let old_wall_guard = daemon.wall.lock().await;
    let mut existing_by_mac: HashMap<String, Arc<DeviceTransport>> = HashMap::new();
    for d in daemon.fleet.linked().await {
        if let Some(t) = d.transport().await {
            existing_by_mac.insert(d.id.to_uppercase(), t);
        }
    }
    if let Some(ref old_wall) = *old_wall_guard {
        for slot in &old_wall.devices {
            if let Some(ref d) = slot.device {
                existing_by_mac
                    .entry(slot.mac.to_uppercase())
                    .or_insert_with(|| d.clone());
            }
        }
        let fleet_ids: Vec<String> = daemon
            .fleet
            .ids()
            .await
            .into_iter()
            .map(|i| i.to_uppercase())
            .collect();
        for slot in &old_wall.devices {
            let upper = slot.mac.to_uppercase();
            if !slots.contains_key(&upper) && !fleet_ids.contains(&upper) {
                #[cfg(feature = "ble")]
                if let Some(ref d) = slot.device {
                    if let DeviceTransport::Ble(ref b) = **d {
                        let _ = b.disconnect().await;
                    }
                }
            }
        }
    }
    drop(old_wall_guard);
    match DivoomWall::connect(daemon, &configs, &existing_by_mac).await {
        Ok(new_wall) => {
            let degraded = new_wall.degraded_slots();
            let refused: serde_json::Map<String, Value> = new_wall
                .refused
                .iter()
                .map(|mac| (mac.clone(), json!(super::LAN_SLOT_REFUSAL)))
                .collect();
            *daemon.wall.lock().await = Some(new_wall);
            *daemon.wall_slots.lock().await = slots.clone();
            // Remember the slots: a wall is not a link, so nothing else would
            // bring it back after the daemon restarts (P2.7's remainder).
            daemon
                .links
                .remember_wall(slots, i64::from(cell_size), &daemon.panels)
                .await;
            let mut reply = json!({"success": true, "wall": true});
            if !degraded.is_empty() {
                reply["degraded"] = json!(degraded);
            }
            if !refused.is_empty() {
                reply["refused"] = Value::Object(refused);
            }
            reply
        }
        Err(e) => {
            *daemon.wall.lock().await = None;
            err_with(ErrorCode::DeviceFailed, &e, json!({"wall": false}))
        }
    }
}

#[cfg(test)]
#[path = "cmds_tests.rs"]
mod tests;
