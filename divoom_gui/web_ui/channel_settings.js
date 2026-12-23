/* channel_settings.js — each display's value for every channel control (P5.2).
 *
 * The READ side was per display (syncChannelControlsToDisplay) while the WRITE
 * side read app-wide globals: a clock style on DivoomState, a module-level
 * ambient mode, the colour inputs' DOM values, and _activeDeviceMac()
 * asked again when the panel's reply came back. A colour input therefore kept
 * the previous panel's value when the new panel was on another channel, and
 * the next clock write sent it; a slow reply was recorded on whichever panel
 * was selected by then.
 *
 * This module is the write side's one funnel:
 *   compose(channel, patch) resolves the selected display NOW, at the gesture,
 *     through DisplayPreviewRegistry.getActive(), and returns its mac and that
 *     display's settings for the channel with the patch applied -- the mac is
 *     the first argument of every bridge write (P5.6);
 *   send(w, reply, said) says what the write did and settles it: taken, it is
 *     THAT display's state; refused, the controls go back to what it has.
 *
 * A write is composed on the one before it even when that one has no answer
 * yet: two scores typed quickly are both in the second write (DV.SCOREFAST).
 *
 * Settings are kept per channel, so a display showing Ambient still has its
 * own clock colour, and a channel switch never carries one channel's colour
 * into another. Loaded BEFORE preview_controller.js: a DisplayPreview reads
 * its saved settings when it is built.
 */
(function () {
    "use strict";

    const KEY = "divoom_channel_settings";

    // Every key a channel's controls write, with the value a display that has
    // never been set shows. A key not listed here is not a setting.
    const DEFAULTS = {
        clock: { style: 0, color: "#ffffff", humidity: false, weather: false, date: false, twentyfour: true },
        ambient: { mode: 0, color: "#00ffcc" },
        vj: { vj: null },
        visualizer: { eq: null },
        scoreboard: { red: 0, blue: 0 },
    };

    function readAll() {
        try {
            const all = JSON.parse(localStorage.getItem(KEY) || "{}");
            return (all && typeof all === "object") ? all : {};
        } catch (_) { return {}; }
    }

    // The writes each display has not answered, oldest first. Each carries every
    // key of its channel, so the last one is what the controls show.
    const unanswered = new WeakMap();
    const waiting = (display) => unanswered.get(display) || [];

    // The panel took it: it is that display's state now, wherever the
    // selection has moved since. A write that changed no setting (a tab press)
    // records the channel with what the display has by now.
    function commit(w) {
        const settings = w.patched ? w.settings : window.ChannelSettings.of(w.display, w.channel);
        if (window.setDeviceActivity) window.setDeviceActivity(w.mac, w.channel, settings);
    }

    // It did not: the controls show what the display has, if it is still
    // the one shown. The values only -- the tab stays where the user is.
    function revert(w) {
        if (window.ChannelSettings.selected() === w.display && typeof window.paintChannelControls === "function") {
            window.paintChannelControls(w.mac);
        }
    }

    function settle(w, taken) {
        if (w.patched) {
            const all = waiting(w.display);
            // A later write to this channel was taken: the panel is on that one.
            if (!all.includes(w)) return;
            const done = taken ? all.filter(o => o.channel === w.channel && o.nr <= w.nr) : [w];
            unanswered.set(w.display, all.filter(o => !done.includes(o)));
        }
        if (taken) commit(w); else revert(w);
    }

    let sent = 0;

    window.ChannelSettings = {
        DEFAULTS,

        // What was saved for `mac`, by channel.
        stored(mac) {
            const s = readAll()[mac];
            return (s && typeof s === "object") ? s : {};
        },

        // `display`'s settings for one channel, defaults filled in: what the
        // panel took, never a write it has not answered.
        of(display, channel) {
            const own = (display && display.settings && display.settings[channel]) || {};
            return Object.assign({}, DEFAULTS[channel] || {}, own);
        },

        // What the controls show for one channel: the last write still
        // unanswered, else what the panel has.
        shown(display, channel) {
            const last = waiting(display).filter(w => w.channel === channel).at(-1);
            return last ? Object.assign({}, last.settings) : this.of(display, channel);
        },

        // Fold what a display now shows into its settings -- only the keys the
        // channel defines. DisplayPreview.setActivity calls this, so a daemon
        // or menubar change lands here exactly like one made in this window.
        fold(display, channel, opts) {
            const keys = Object.keys(DEFAULTS[channel] || {});
            if (!display || !opts || keys.length === 0) return;
            const picked = {};
            keys.forEach(k => { if (opts[k] !== undefined) picked[k] = opts[k]; });
            if (Object.keys(picked).length === 0) return;
            display.settings = display.settings || {};
            display.settings[channel] = Object.assign({}, display.settings[channel] || {}, picked);
            if (!display.mac || display.mac === "default") return;
            try {
                const all = readAll();
                all[display.mac] = display.settings;
                localStorage.setItem(KEY, JSON.stringify(all));
            } catch (_) { /* quota -- the in-memory settings still hold */ }
        },

        // The selected display: the ONE place a channel write asks "which panel".
        selected() {
            return window.DisplayPreviewRegistry ? window.DisplayPreviewRegistry.getActive() : null;
        },

        // The selected display and its mac, resolved NOW, at the gesture. Every
        // write passes this mac to the bridge (P5.6): the backend used to send
        // a mac-less call to whichever panel was selected when the call RAN,
        // so a selection change between the click and the write sent it to
        // the other panel. null when there is no panel to write to (said once,
        // here), and the controls go back to what the display has.
        target() {
            const display = this.selected();
            if (!display) {
                window.showToast(window.NO_DEVICE_HINT, "error");
                return null;
            }
            if (!window.requireDevice()) {
                revert({ display, mac: display.mac });
                return null;
            }
            return { display, mac: display.mac };
        },

        // The mac every OTHER device action names (P5.7): the Tools tab,
        // the live widgets, the gallery and custom-art pushes, resolved at
        // the gesture through target(). They sent no mac and the backend
        // acted on the panel the bench selected when the call RAN. `one`
        // is for an action that means a single panel (an alarm, a timer, a
        // rename, a live widget): the wall is refused here, with why.
        mac(one) {
            const t = this.target();
            if (!t) return null;
            if (one && t.mac === "MatrixWall") {
                window.showToast("That acts on one panel. Select a panel, not the wall.", "error");
                return null;
            }
            return t.mac;
        },

        // A channel write for the selected display: target() plus what its
        // controls show for the channel, with the patch applied.
        compose(channel, patch) {
            const t = this.target();
            if (!t) return null;
            return { display: t.display, mac: t.mac, channel, patched: !!patch,
                     settings: Object.assign(this.shown(t.display, channel), patch || {}) };
        },

        // `w` is on its way and `reply` is the bridge's promise. `said` is what
        // DisplayWrite.report toasts. Resolves to whether the panel took it; a
        // bridge that throws is a write that failed.
        send(w, reply, said) {
            w.nr = ++sent;
            if (w.patched) unanswered.set(w.display, [...waiting(w.display), w]);
            return Promise.resolve(reply)
                .catch(e => ({ success: false, error: (e && e.message) || String(e) }))
                .then(res => {
                    const taken = window.DisplayWrite.report(res, said);
                    settle(w, taken);
                    return taken;
                });
        },

        isShown(w) { return !!w && this.selected() === w.display; },
    };
})();
