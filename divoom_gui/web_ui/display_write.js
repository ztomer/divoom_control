/* display_write.js — what a display write did, said once (P6.4).

   Every write that changes what a display shows (channel, clock, VJ,
   visualizer, ambient light, text, scoreboard, brightness, volume, a wall
   image) answers with one shape, made by `write_outcome` in
   `divoom_gui/api/__init__.py`:

       {success: true}
       {success: false, error, code, cause, failed: {mac: reason}, degraded: [mac]}

   A LAN-only action (album, playlist, overlay) answers `{ok, error, cause}`;
   it is reported here too, so its failure names the panel like the rest.

   On a wall, `failed` names each panel whose write failed and why, and
   `degraded` each slot with no panel (P6.3, `divoomd/src/wall/outcome.rs`).
   Each of these writes used to answer a bare true/false, so on the wall the
   toast said "Failed to switch channel" and the daemon's reason, naming the
   panel, reached only the log. This is the one place that turns the reply
   into the toast, so no write can drop the panel's name again. */
(function () {
    "use strict";

    /* The name the bench shows for `mac`: its wall slot's, else the panel's
       own, else the mac. */
    function benchName(mac, slots) {
        const key = String(mac).toLowerCase();
        const pick = (obj) => {
            const k = Object.keys(obj || {}).find(x => x.toLowerCase() === key);
            return k && obj[k] && obj[k].name;
        };
        const st = window.DivoomState || {};
        const dev = (st.discoveredDevices || []).find(d => String(d.address).toLowerCase() === key);
        return pick(slots) || pick(st.assignedSlots) || (dev && dev.name) || mac;
    }

    function succeeded(res) {
        return !!(res && typeof res === "object" && (res.success === true || res.ok === true));
    }

    /* Each panel the reply names, by its bench name, and why; "" when it
       names none. `what` is what the panel did not take ("it", "the image"). */
    function panelsText(res, what, slots) {
        if (!res || typeof res !== "object") return "";
        const failed = res.failed || {};
        const parts = Object.keys(failed)
            .map(mac => `${benchName(mac, slots)} did not take ${what} (${failed[mac]}).`)
            .concat((res.degraded || []).map(mac => `${benchName(mac, slots)} is not connected.`));
        return parts.join(" ");
    }

    /* What to do about it, by the reply's `code` (`divoomd/src/error_code.rs`): every code a panel
       write can come back with has its line (tests/test_e2e_page_faults.py). A `cause` says more
       than a code and goes first (`cloud_result.js`). */
    const NEXT = {
        bad_request: "Restart Divoom Control, then try again.",
        unknown_command: "Restart Divoom Control, then try again.",
        device_disconnected: "Connect it under Settings, then try again.",
        no_device: "Connect a panel under Settings, then try again.",
        unknown_device: "Connect it under Settings, then try again.",
        ambiguous_target: "Select one panel, then try again.",
        deadline_exceeded: "Check that the panel is on and near, then try again.",
        resource_exhausted: "Try again in a moment.",
        unsupported: "Trying again will not help here.",
        screen_leased: "Try again when its screen is free.",
        lease_expired: "Try again.",
        device_failed: "Check that the panel is on and near, then try again.",
        busy: "Try again when that is done.",
        unauthorized: "Restart Divoom Control, then try again.",
        upstream_failed: "Try again in a moment.",
        art_not_native: "Choose art drawn for this panel.",
        internal: "Restart Divoom Control, then try again.",
    };
    function nextStep(res, why) {
        const r = (res && typeof res === "object") ? res : {};
        return window.DivoomCloud.hint(r.cause, why) || NEXT[r.code] || "Try again.";
    }

    /* The words for a write that did not happen: the panel, what was asked, why, the next step.
       A LAN call's error (`{ok, error, cause}`) already says what was asked. */
    function failureText(res, o) {
        const r = (res && typeof res === "object") ? res : {};
        const named = panelsText(r, o.what || "it", o.slots);
        const why = named || r.error || "no reason was given";
        const said = "ok" in r && r.error ? r.error : `${o.failed}: ${why}`;
        const who = !o.mac || named ? "" : `${o.mac === "MatrixWall" ? "The wall" : benchName(o.mac, o.slots)}: `;
        return `${who}${said.replace(/[.\s]+$/, "")}. ${nextStep(r, why)}`;
    }

    /* Toast what the write did; returns whether it succeeded. `opts.done` (none:
       a success is not said) and `opts.failed` are the two messages, `opts.mac`
       the panel it was for, `opts.what` what a panel took (default "it"),
       `opts.slots` the wall slots the write used. */
    function report(res, opts) {
        const o = opts || {};
        if (succeeded(res)) {
            if (o.done) window.showToast(o.done, "success", o.transport === undefined ? " BLE" : o.transport);
            return true;
        }
        // A transport is named when it is the point: "no LAN API" on a Bluetooth panel.
        window.showToast(failureText(res, o), "error", o.transport || null);
        return false;
    }

    /* The same for a call whose reply is still coming. A bridge that threw is a
       failure with its reason, never a click with no answer. */
    function reportWhenDone(reply, opts) {
        return Promise.resolve(reply)
            .catch(e => ({ success: false, error: (e && e.message) || String(e) }))
            .then(res => report(res, opts));
    }

    window.DisplayWrite = { report, reportWhenDone, succeeded, failureText, panelsText, benchName };
})();
