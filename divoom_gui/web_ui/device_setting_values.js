/* device_setting_values.js -- the values the Device Settings pane shows
   (DV.DEVICESETTINGSVALUES).

   One rule: a control shows a value only after the PANEL reported it or
   acknowledged a set of it. Until then nothing is lit and the row says so in
   words. The pane used to light 12-hour, Celsius, Normal, 0 min, 0 degrees and
   "not mirrored" from its own template for every panel, and to light a click
   before the panel had answered, so a set that failed read as done too. */
(function() {
    const UNREAD = "Not read from this panel";
    const bool = v => typeof v === "boolean";

    // One entry per row. `get` is absent where the protocol has no question to
    // ask (orientation 0xBD/0x23 and mirror 0xBD/0x24 are write-only).
    // `valid` decides what counts as an answer: anything else is unread.
    const ROWS = {
        clock:  { el: "hour24-seg", get: "get_hour_type", set: "set_hour_type", valid: bool },
        temp:   { el: "tempf-seg", get: "get_temp_unit", set: "set_temp_unit", valid: bool },
        power:  { el: "lowpower-seg", get: "get_low_power", set: "set_low_power", valid: bool },
        off:    { el: "auto-off-min", get: "get_auto_power_off", set: "set_auto_power_off", valid: Number.isInteger },
        dir:    { el: "screen-dir-tabs", set: "set_screen_dir" },
        mirror: { el: "screen-mirror-toggle", set: "set_screen_mirror" },
    };

    // Per panel and row: {value, n, from: "panel" | "set", stale}. `n` is the
    // number of the read or set it came from, so an answer that arrives after
    // a newer one never replaces it.
    const known = {};
    const id = (mac, row) => `${mac} ${row}`;
    let count = 0;
    let shown = null;           // the panel the pane shows
    let round = 0;              // the last show(): an older one stops reading
    const reading = new Set();  // rows of `shown` whose read has not ended
    const saving = {};          // id -> n of the last set still unanswered
    let typing = false;         // minutes typed and not saved yet

    const api = () => window.pywebview && window.pywebview.api;
    const el = (row) => document.getElementById(ROWS[row].el);

    function words(row, k) {
        if (!shown) return "Select one panel";
        if (saving[id(shown, row)]) return "Saving\u2026";
        if (reading.has(row)) return "Reading\u2026";
        if (!k) return UNREAD;
        return k.stale ? "Last set here, not read back" : "";
    }

    function paint(row) {
        const node = el(row);
        if (!node) return;
        const k = shown ? known[id(shown, row)] : undefined;
        if (row === "off") {
            if (!typing && !(shown && saving[id(shown, row)])) node.value = k ? k.value : "";
        } else if (row === "mirror") {
            node.checked = !!k && k.value;
            node.indeterminate = !k;
        } else {
            node.querySelectorAll(".tab-btn").forEach(b => {
                const on = !!k && Number(b.dataset.val ?? b.dataset.dir) === Number(k.value);
                b.classList.toggle("active", on);
                b.setAttribute("aria-pressed", String(on));
            });
        }
        const note = node.closest(".ds-row").querySelector(".ds-note");
        if (note) note.textContent = words(row, k);
    }
    const paintAll = () => Object.keys(ROWS).forEach(paint);

    async function read(mac, row) {
        const n = ++count;
        const spec = ROWS[row];
        let value;
        try { value = await api()?.[spec.get]?.(mac); } catch (_) { /* no answer: unread */ }
        const k = known[id(mac, row)];
        if (k && k.n > n) return;  // set while this read was under way
        if (spec.valid(value)) known[id(mac, row)] = { value, n, from: "panel", stale: false };
        else if (k && k.from === "set") k.stale = true;
        else delete known[id(mac, row)];
    }

    // Show `mac` (null for none, or the wall) and read it, one value at a
    // time: a panel that answers nothing holds a click back for one read's
    // wait, not for all of them.
    async function show(mac) {
        const mine = ++round;
        shown = mac;
        typing = false;
        reading.clear();
        for (const [row, spec] of Object.entries(ROWS)) {
            if (!mac) continue;
            const k = known[id(mac, row)];
            if (spec.get) reading.add(row);
            else if (k) k.stale = true;
        }
        paintAll();
        for (const row of [...reading]) {
            await read(mac, row);
            if (round !== mine) return;
            reading.delete(row);
            paint(row);
        }
    }

    function set(row, value, done) {
        const mac = window.ChannelSettings.mac(true);
        if (!mac) { paint(row); return; }
        const at = id(mac, row);
        const n = saving[at] = ++count;
        if (row === "off") typing = false;
        if (mac === shown) paint(row);
        window.DisplayWrite.reportWhenDone(api()?.[ROWS[row].set]?.(mac, value),
                                           { mac, done, failed: "The setting was not saved" }).then(ok => {
            const k = known[at];
            if (ok && !(k && k.n > n)) known[at] = { value, n, from: "set", stale: false };
            if (saving[at] === n) delete saving[at];
            if (mac === shown) paint(row);
        });
    }

    // A factory reset wiped what this panel had been read or set to.
    function forget(mac) {
        Object.keys(ROWS).forEach(row => { delete known[id(mac, row)]; });
        if (mac === shown) show(mac);
    }

    document.addEventListener("click", (e) => {
        const btn = e.target.closest(".ds-row .tab-btn");
        if (btn) {
            const row = Object.keys(ROWS).find(r => ROWS[r].el === btn.parentElement.id);
            if (row === "dir") set(row, Number(btn.dataset.dir), "Orientation set");
            else if (row) set(row, btn.dataset.val === "1", "Saved");
        } else if (e.target.closest("#auto-off-save")) {
            // An empty field is an unread value, not "0 = off".
            const input = el("off");
            const minutes = input.value.trim() === "" ? NaN : Number(input.value);
            if (!Number.isInteger(minutes) || !input.checkValidity()) {
                window.showToast(`Enter ${input.min} to ${input.max} minutes (0 = off)`, "error");
                return;
            }
            set("off", minutes, minutes ? `Auto-off ${minutes}min` : "Auto-off disabled");
        }
    });
    document.addEventListener("change", (e) => {
        if (e.target.id === ROWS.mirror.el) set("mirror", e.target.checked, "Saved");
    });
    document.addEventListener("input", (e) => {
        if (e.target.id === ROWS.off.el) typing = true;
    });

    window.DeviceSettingValues = { show, forget };
})();
