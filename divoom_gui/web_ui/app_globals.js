/* app_globals.js — Global state, utilities, connection actions, arranger render */
/* app.js — Main UI coordinator, free-form display wall arranger, and local configurations */

// ── 1. GLOBAL STATE INITIALIZATION ──
window.DivoomState = {
    appConnected: false,
    discoveredDevices: [],
    assignedSlots: {},
    selectedColor: "00FFCC",
    activeChannel: "clock",
    registeredLanDevices: [],
    loadedArtworks: [],
    selectedArtworkIndex: null,
    savedTickers: [],
    // R32 §C2: last image pushed to each device (address → image src).
    devicePreviews: {},
    // R46 #2: last-active element per device (address → {kind, src}).
    deviceActivity: {}
};

// R32 §C2: persist last-pushed previews across restarts via localStorage.
try {
    window.DivoomState.devicePreviews = JSON.parse(localStorage.getItem("divoomDevicePreviews") || "{}");
} catch (e) { window.DivoomState.devicePreviews = {}; }
try {
    window.DivoomState.deviceActivity = JSON.parse(localStorage.getItem("divoomDeviceActivity") || "{}");
} catch (e) { window.DivoomState.deviceActivity = {}; }

// ── 2. GLOBAL UTILITY FUNCTIONS ──
// The one way data becomes part of the page (DV.NAMEASTEXT): strangers name
// artworks and panels, so a name goes in as text or as an attribute's value and
// is never read as markup. `content` is a text, an element, or a list of them.
// tools/check_page_text.py refuses the other ways.
window.uiEl = function(tag, className, content, attrs) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    Object.entries(attrs || {}).forEach(([name, value]) => el.setAttribute(name, value));
    el.append(...[content ?? []].flat());
    return el;
};

window.showToast = function(message, type = "success", transport = null) {
    const toast = document.getElementById("toast");
    if (!toast) return;
    toast.className = `toast ${type} show`;
    toast.replaceChildren(message, ...(transport ? [window.uiEl("span", "toast-transport", transport)] : []));
    setTimeout(() => { toast.classList.remove("show"); }, 3000);
};

// Is THIS panel linked, as the daemon last told us? Per-panel truth
// (2026-09-12): `appConnected` is the selected panel's link, derived from the
// same flags by setConnectionState, never a second opinion.
window.panelIsLinked = function(mac) {
    if (!mac) return false;
    const d = (window.DivoomState.discoveredDevices || []).find(x => x.address === mac);
    return !!(d && d.daemonOwned && d.activityState !== "disconnected");
};

// Gate an action on a panel: the named one, else the selected one.
window.NO_DEVICE_HINT = "Connect a device first — scan and connect under Settings.";
window.requireDevice = function(mac) {
    const target = mac || (typeof window._activeDeviceMac === "function" ? window._activeDeviceMac() : null);
    const linked = mac ? window.panelIsLinked(mac)
        : (window.panelIsLinked(target) || !!window.DivoomState.appConnected);
    if (!linked) {
        window.showToast(window.NO_DEVICE_HINT, "error");
        return false;
    }
    return true;
};

window.deviceColor = function(key) {
    let h = 0, s = String(key || "");
    for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0;
    return `hsl(${h % 360}, 70%, 55%)`;
};

// ── R49: flat face-on screen preview ──────────────────────────────────
// The device can't report its framebuffer, so we mirror the last frame this
// app (or a daemon live job) pushed. R49: the product photos are 3/4
// perspective renders, so compositing a frame onto them landed it crooked.
// We now show the frame straight in a neutral bezel (#banner-device-screen) —
// a face-on screen, aligned for any model, with no per-model rect to tune.

window._setScreenOverlayFrame = function(src) {
    const screen = document.getElementById("banner-device-screen");
    if (!screen) return;
    if (src) {
        screen.style.backgroundImage = `url("${src}")`;
        screen.classList.add("has-frame");
    } else {
        screen.style.backgroundImage = "";
        screen.classList.remove("has-frame");
    }
};

// Empty-state hint below the screen. When a device IS active, its name is
// already shown (highlighted) in the chip directly below — repeating it here was
// redundant, so we only show this as the "nothing connected" placeholder.
window._updateDeviceLabel = function(name) {
    const label = document.getElementById("banner-device-label");
    if (!label) return;
    const n = (name || "").trim();
    if (!n || n === "None" || n === "No Connected Screen") {
        label.textContent = "No screen connected";
        label.hidden = false;
    } else {
        label.hidden = true;   // the active chip carries the name
    }
};

window.setDevicePreview = function(address, src) {
    if (!address || !src) return;
    window.DivoomState.devicePreviews[address] = src;
    if (window.DisplayPreviewRegistry) {
        window.DisplayPreviewRegistry.get(address).setFrame(src);
    }
    try {
        localStorage.setItem("divoomDevicePreviews", JSON.stringify(window.DivoomState.devicePreviews));
    } catch (e) { /* quota — non-fatal */ }
    const activeMac = (document.getElementById("banner-device-mac")?.textContent || "").trim();
    if (activeMac === address) {
        window._setScreenOverlayFrame(src);
    }
};

window.restoreDevicePreview = function(address, _fallbackSrc, opts) {
    // R49: no product photo anymore — just show this device's last frame in the
    // flat screen (or the empty state when nothing has been pushed yet).
    const regFrame = window.DisplayPreviewRegistry ? window.DisplayPreviewRegistry.get(address)?.frameSrc : null;
    window._setScreenOverlayFrame(regFrame || window.DivoomState.devicePreviews[address] || null);
    if (typeof window.syncChannelControlsToDisplay === "function") {
        window.syncChannelControlsToDisplay(address, opts);
    }
};

// ── R46 #2: per-device "last active element" preview ──────────────────────
// The channel-preview renderers (_clockFaceSVG / _channelPreviewSVG) live in
// channel_preview.js to keep this file under the 500-LOC cap.

// Set a device's "last active" preview: kind="image" uses opts.src (a real
// frame); any channel kind draws its glyph. Persists via setDevicePreview and
// records the kind (for the appbar tooltip / the menubar previews, #3).
window.setDeviceActivity = function(mac, kind, opts) {
    if (!mac || mac === "None" || mac === "-") {
        mac = (typeof window._activeDeviceMac === "function") ? window._activeDeviceMac() : null;
    }
    if (!mac || mac === "None" || mac === "-") return;
    opts = opts || {};
    const src = (opts.src) ? opts.src : window._channelPreviewSVG(kind, opts);
    window.DivoomState.deviceActivity = window.DivoomState.deviceActivity || {};
    window.DivoomState.deviceActivity[mac] = { kind: kind, src: src, at: Date.now(), opts: opts };
    if (window.DisplayPreviewRegistry) {
        const display = window.DisplayPreviewRegistry.get(mac);
        display.setActivity(kind, opts);
        if (src) display.setFrame(src);
    }
    try { localStorage.setItem("divoomDeviceActivity", JSON.stringify(window.DivoomState.deviceActivity)); } catch (e) {}
    if (typeof window.saveDeviceChannel === "function") window.saveDeviceChannel(mac, kind, opts);
    window.setDevicePreview(mac, src);
    try { window.dispatchEvent(new CustomEvent("divoom:activity-updated", { detail: { mac, kind, opts, src } })); } catch (_) {}
    // R46 #3 / R50: push the CHANNEL kind + a PNG thumbnail to the daemon so the
    // menubar can show a per-device tile with the actual face (not a generic
    // glyph). Live-widget image content is skipped here — the daemon sets that
    // kind itself (sysmon/stocks/weather/music) on live_job_start, so we'd only
    // clobber it with "image". Only for a panel the daemon reported (P5.9): it
    // refuses a record for anything else (P5.8), so MatrixWall, a scan result
    // or a stale restore would be a round trip to a refusal.
    if (kind !== "image" && window.daemonReportedPanel(mac) && window.pywebview?.api?.set_device_activity) {
        const dev = (window.DivoomState.discoveredDevices || []).find(d => d.address === mac);
        const name = (dev && dev.name) || (mac === window._activeDeviceMac()
            ? (document.getElementById("banner-device-name")?.textContent || "").trim() : "");
        // NSImage can't reliably decode SVG, so rasterize to a small PNG first.
        window._rasterizeToPng(src, 36, function(png) {
            try { window.pywebview.api.set_device_activity(mac, kind, name || "", png || ""); }
            catch (e) {}
        });
    }
};

// Rasterize an SVG/image data URL to a square PNG data URL (for the menubar
// tile thumbnail, which NSImage renders from PNG). Async via Image.onload;
// calls cb(null) on any failure so the caller falls back to the SF Symbol glyph.
window._rasterizeToPng = function(src, size, cb) {
    try {
        const img = new Image();
        img.onload = function() {
            try {
                const c = document.createElement("canvas");
                c.width = c.height = size;
                const ctx = c.getContext("2d");
                ctx.imageSmoothingEnabled = false;   // keep pixels crisp
                ctx.drawImage(img, 0, 0, size, size);
                cb(c.toDataURL("image/png"));
            } catch (e) { cb(null); }
        };
        img.onerror = function() { cb(null); };
        img.src = src;
    } catch (e) { cb(null); }
};

// The bench jewel is the panel's LINK as the daemon last reported it (it was
// a hardcoded 'online'): amber while degraded, standby when the daemon does
// not hold the panel, online otherwise.
window.jewelClassFor = function(dev) {
    if (!dev) return "standby";
    if (dev.activityState === "degraded") return "amber";
    if (!dev.daemonOwned || dev.activityState === "disconnected") return "standby";
    return "online";
};

// What the jewel's colour means, in words (DV.DEVICECOUNT): the bench draws
// every panel in the arrangement, the daemon owns only the ones it LINKED, and
// a grey dot was the one channel that told the two apart. The label is the
// jewel's title and accessible name; a panel the daemon does not own gets a
// hollow ring (spatial_stage.css [data-linked="false"]), shape as well as colour.
window.jewelLabelFor = function(dev) {
    if (!dev || !dev.daemonOwned) return "Not linked: the daemon has not connected this panel";
    if (dev.activityState === "degraded") return "Linked, degraded: writes are failing";
    if (dev.activityState === "disconnected") return "Linked, disconnected: the panel stopped answering";
    return "Linked";
};

// The jewel, the one way a bench node or ribbon chip draws it.
window.jewelEl = function(dev) {
    const label = window.jewelLabelFor(dev);
    return window.uiEl("span", `spatial-jewel ${window.jewelClassFor(dev)}`, null,
        { "data-linked": !!(dev && dev.daemonOwned), role: "img", "aria-label": label, title: label });
};

// A panel the daemon reported as its own (an `owned_devices` row or a live
// status for it): the only ids it keeps per-panel state for. The wall surface
// (`MatrixWall`) is not one -- the daemon draws it through its slots -- and
// neither is a scan result it never linked.
window.daemonReportedPanel = function(mac) {
    if (!mac) return false;
    return (window.DivoomState.discoveredDevices || []).some(d => d.address === mac && d.daemonOwned);
};

// A target the daemon has told us about: a panel it reported, a LAN panel
// registered with it, or the wall when slots are placed.
window.isKnownTarget = function(mac) {
    if (!mac) return false;
    const st = window.DivoomState || {};
    if (mac === "MatrixWall") return Object.keys(st.assignedSlots || {}).length > 0;
    if (mac.startsWith("LAN:")) return (st.registeredLanDevices || []).some(d => `LAN:${d.ip}` === mac);
    return (st.discoveredDevices || []).some(d => d.address === mac);
};

// The selected panel's mac, or null when there is none (P5.5). It never
// answers with a mac the daemon did not report: it fell back to an invented
// 11:22:33:44:55:01, and every caller then acted on a panel that does not
// exist. Callers handle null as "no panel".
window._activeDeviceMac = function() {
    const banner = (document.getElementById("banner-device-mac")?.textContent || "").trim();
    if (window.isKnownTarget(banner)) return banner;
    const sel = window.SpatialStage?.getSelectedMac?.();
    if (window.isKnownTarget(sel)) return sel;
    const first = ((window.DivoomState && window.DivoomState.discoveredDevices) || [])[0];
    return (first && first.address) || null;
};

// The selected panel as ONE state (CLS.DEVICESETTINGSSTATE): its mac from
// _activeDeviceMac() and its name from the fleet record of THAT mac. A pane
// that shows "the selected device" renders from current() and re-renders on
// `divoom:selection-changed`; it used to read its name from whichever panel a
// read last answered for, so Device Settings showed another device
// (DV.DEVNAMEMISMATCH). Every selection writer (bench click, daemon
// broadcast, connect) lands in #banner-device-mac, so watching that one node
// sees them all without each writer having to remember to announce.
window.SelectedDevice = (function() {
    let last;
    function current() {
        const mac = window._activeDeviceMac();
        if (!mac) return null;
        const st = window.DivoomState || {};
        const dev = (st.discoveredDevices || []).find(d => d.address === mac);
        return { mac, name: (dev && dev.name) || "" };
    }
    function check() {
        const now = window._activeDeviceMac();
        if (now === last) return;
        last = now;
        window.dispatchEvent(new CustomEvent("divoom:selection-changed", { detail: { mac: now } }));
    }
    document.addEventListener("DOMContentLoaded", () => {
        const node = document.getElementById("banner-device-mac");
        if (node) new MutationObserver(check).observe(node, { childList: true, characterData: true, subtree: true });
        last = window._activeDeviceMac();
    });
    return { current, check };
})();

// R46 #2: mirror the active widget's pushed frame to its device's last-active
// preview (used by the sysmon/music/stocks pollers). Supports routing to all
// displays bound to this streamer job.
window.markActiveDeviceFrame = function(src, specificMac, kind) {
    if (specificMac && window.setDeviceActivity) {
        window.setDeviceActivity(specificMac, "image", { src: src });
        return;
    }
    if (kind) {
        if (window.DisplayPreviewRegistry) {
            const bound = window.DisplayPreviewRegistry.getDisplaysBoundTo(kind);
            if (bound.length > 0) {
                bound.forEach(d => {
                    window.setDeviceActivity(d.mac, "image", { src: src });
                });
            }
        }
        return;
    }
    const mac = window._activeDeviceMac();
    if (mac && mac !== "None" && src && window.setDeviceActivity)
        window.setDeviceActivity(mac, "image", { src: src });
};

window.getFleetStatus = function() {
    const devices = (window.DivoomState && window.DivoomState.discoveredDevices) || [];
    const connectedMac = window.DivoomState.connectedAddress || window._activeDeviceMac();
    const linked = devices.filter(d => window.panelIsLinked(d.address));
    return {
        total: devices.length,
        connectedCount: linked.length,
        activeMac: connectedMac,
        isConnected: !!window.DivoomState.appConnected,
        devices: devices.map(d => ({
            mac: d.address,
            name: d.name,
            connected: window.panelIsLinked(d.address)
        }))
    };
};

// R47: device-dots / selector logic (mergeDiscoveredDevices, refreshOwnedDevices,
// renderDeviceDots, setScanning) lives in device_selector.js to keep this file
// under the 500-LOC cap.

// Panel size is the daemon's, per mac: window.panelPixels / panelEnclosure in
// panel_facts.js (P5.1). The name-based guesser that lived here is gone.

// ── 3. CONNECTION ACTIONS ──
// Moved to connection_events.js (loaded after this file): connectDevice,
// refreshConnectionState and the live window.Divoom.onDaemonEvent forwarder.
// Extracted to honour the 500-LOC gate.


// ── R53: daemon-down detection + reconnect ────────────────────────────────
// The background service (daemon) owns the device over the socket and is killed
// on quit (keep-alive off), so it MUST respawn on the next launch. If it's ever
// unreachable, NOTHING works — unlike the device dot, this is app-wide. Unlike
// refreshConnectionState it is NOT gated behind appConnected, so a down daemon
// is caught even with no device connected. Policy: auto-reconnect silently once,
// then surface a persistent banner with a manual Reconnect only if that fails.
window._daemonReconnecting = false;

window.setDaemonBanner = function(show, detail) {
    const banner = document.getElementById("daemon-banner");
    if (!banner) return;
    banner.hidden = !show;
    // R67: show WHY when the daemon told us. The generic line is true but
    // unactionable -- a stale socket, a file in the way and a permission
    // problem all produced the same sentence, and none are fixed the same way.
    const msg = banner.querySelector(".daemon-banner-msg");
    if (!msg) return;
    if (!msg.dataset.defaultText) msg.dataset.defaultText = msg.textContent;
    msg.textContent = (show && detail) ? detail : msg.dataset.defaultText;
};

window.refreshDaemonHealth = async function() {
    const api = window.pywebview && window.pywebview.api;
    if (!api || !api.daemon_health) return;
    let health;
    try { health = JSON.parse(await api.daemon_health()); }
    catch (e) { return; }  // pywebview not ready / transient — try next tick
    if (health && health.daemon) { window.setDaemonBanner(false); return; }
    const detail = health && health.reason
        ? (health.remedy ? health.reason + ". " + health.remedy : health.reason)
        : null;
    // Daemon is down. Attempt one silent auto-reconnect before nagging the user.
    if (!window._daemonReconnecting && api.reconnect_daemon) {
        window._daemonReconnecting = true;
        try {
            const r = JSON.parse(await api.reconnect_daemon());
            if (r && r.daemon) {
                window.setDaemonBanner(false);
                window.showToast("Reconnected to the background service.", "success");
                return;
            }
        } catch (e) { /* fall through to the banner */ }
        finally { window._daemonReconnecting = false; }
    }
    window.setDaemonBanner(true, detail);
};

// Manual reconnect (the banner button). Gives immediate feedback and re-probes.
window.reconnectDaemonManual = async function() {
    const api = window.pywebview && window.pywebview.api;
    if (!api || !api.reconnect_daemon) return;
    const btn = document.getElementById("daemon-reconnect-btn");
    if (btn) { btn.disabled = true; btn.textContent = "Reconnecting..."; }
    let ok = false;
    try { ok = !!(JSON.parse(await api.reconnect_daemon()) || {}).daemon; }
    catch (e) { ok = false; }
    if (btn) { btn.disabled = false; btn.textContent = "Reconnect"; }
    if (ok) {
        window.setDaemonBanner(false);
        window.showToast("Reconnected to the background service.", "success");
    } else {
        window.showToast("Still can't reach the background service.", "error");
    }
};

// R59/event-driven: the GUI's daemon subscription ends (socket closed) when
// the daemon goes down — that replaces the old 4s health poll. Trigger the same
// silent auto-reconnect + banner logic. The follower thread self-heals (it
// resubscribes when the daemon returns), so events resume without a poll.
window.Divoom = window.Divoom || {};
window.Divoom.onDaemonDown = function() {
    if (window.refreshDaemonHealth) window.refreshDaemonHealth();
};

window.startDaemonHeartbeat = function() {
    // No polling: daemon health is event-driven (window.Divoom.onDaemonDown).
    if (window._daemonHeartbeat) return;
    window._daemonHeartbeat = true;  // sentinel so this is idempotent
};

window.updateDeviceSelectorDropdown = function() {
    const sel = document.getElementById("sidebar-device-select");
    if (!sel) return;
    sel.innerHTML = '<option value="">Select Screen...</option>';
    const curr = document.getElementById("banner-device-mac")?.textContent || "";
    
    const addOpt = (val, txt) => {
        const opt = document.createElement("option");
        opt.value = val; opt.textContent = txt;
        if (curr === val) opt.selected = true;
        sel.appendChild(opt);
    };
    
    // R32 §C1: user-facing names are clean — no "BLE:" transport prefix.
    // The transport is already conveyed by the connectivity dots; the name
    // alone (e.g. "Pixoo64") reads better in the selector.
    window.DivoomState.discoveredDevices.forEach(d => addOpt(d.address, d.name));
    window.DivoomState.registeredLanDevices.forEach(d => addOpt(`LAN:${d.ip}`, d.ip));
    if (Object.keys(window.DivoomState.assignedSlots || {}).length > 0) addOpt("MatrixWall", " Virtual Wall");
    // R32 §C3: the dots mirror the (now hidden) select's options.
    if (window.renderDeviceDots) window.renderDeviceDots();
};

// ── 4. DISPLAY WALL SLOTS SYNCHRONIZATION ──
window.syncArrangerToPython = function() {
    // No slots are made from an arrangement that has not been read: the
    // daemon's copy is the wall's source (spatial_rooms.js).
    if (window.SpatialRooms && !window.SpatialRooms.isLoaded()) return;
    const slots = window.SpatialRooms ? window.SpatialRooms.getWallSlots() : (window.DivoomState.assignedSlots || {});
    window.DivoomState.assignedSlots = slots;
    if (window.pywebview && window.pywebview.api) {
        window.pywebview.api.update_wall_slots(JSON.stringify(slots));
    }
    if (window.updateSyncTargetList) window.updateSyncTargetList();
    if (window.renderDeviceDots) window.renderDeviceDots();
};

window.renderArrangerCanvas = function() {
    // Redundant arranger canvas retired in favor of Spatial Stage Bench (#spatial-bench)
    if (window.SpatialStage?.refresh) window.SpatialStage.refresh();
};

// ── 5. PER-DEVICE CHANNEL PERSISTENCE ──
window.saveDeviceChannel = function(mac, channel, opts) {
    if (!mac || mac === "default" || mac === "-") mac = window._activeDeviceMac();
    if (!mac || mac === "-") return;
    try {
        const channels = JSON.parse(localStorage.getItem("divoom_device_channels") || "{}");
        channels[mac] = { channel: channel, opts: opts || {}, at: Date.now() };
        localStorage.setItem("divoom_device_channels", JSON.stringify(channels));
    } catch (_) {}
};

window.getDeviceChannel = function(mac) {
    if (!mac || mac === "default" || mac === "-") mac = window._activeDeviceMac();
    if (!mac || mac === "-") return null;
    try {
        const channels = JSON.parse(localStorage.getItem("divoom_device_channels") || "{}");
        return channels[mac] || channels[mac.toLowerCase()] || channels[mac.toUpperCase()] || null;
    } catch (_) {
        return null;
    }
};
