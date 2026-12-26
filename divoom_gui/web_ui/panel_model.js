/* panel_model.js — "Which model is it?", asked where the owner can answer it
   (DV.PANELREGISTRY).

   The daemon matches pixel art to a panel's size and reads the size from its
   model, so it refuses art for a panel whose name tells no model. The question
   stands on the panel's own deck, and over the Pixel Art tab while the selected
   panel has no model. One choice saves it. On the deck an answer the owner gave
   stays, says it is theirs, and can be changed or taken back; a panel whose
   name told its model is not asked about.

   The models are the daemon's list (`panel_models`): there is none here. */
(function () {
    "use strict";

    const record = (mac) => (window.DivoomState.discoveredDevices || []).find(d => d.address === mac) || null;
    const sourceOf = (mac) => record(mac)?.modelSource || null;
    const isUnknown = (mac) => sourceOf(mac) === "unknown";
    const sized = (m) => `${m.name} · ${m.width}×${m.height}`;

    let shown = null;      // the panel the page is on
    let said = "";         // what the last "panel-model" event told
    let models = null;     // the daemon's list, once it is read
    let whyNone = "";      // why it could not be read
    let isReading = false;
    let saving = Promise.resolve();
    let newest = 0;

    async function answer(ask) {
        try {
            const raw = await ask();
            return typeof raw === "string" ? JSON.parse(raw) : raw || {};
        } catch (e) {
            return { ok: false, error: e?.message || "the app's bridge did not answer" };
        }
    }

    async function readModels() {
        if (models || isReading) return;
        isReading = true;
        const r = await answer(() => window.pywebview.api.get_panel_models());
        isReading = false;
        if (r.ok && Array.isArray(r.models) && r.models.length) models = r.models;
        whyNone = models ? "" : r.error || "the background service named none";
        draw();
    }

    function options(dev) {
        const option = (value, text) => window.uiEl("option", "", text, { value });
        if (!models) return [option("", whyNone ? "No list of models" : "Loading…")];
        const all = models.map(m => option(m.model, sized(m)));
        if (dev.modelSource === "owner") return [...all, option("", "Not sure: go by its name")];
        const first = option("", "Choose…");
        first.disabled = true;
        return [first, ...all];
    }

    // Built again only when what it says changes: the page redraws the deck
    // often, and a new select closes the list the owner is reading.
    function fill(host, dev, ask) {
        const what = dev ? JSON.stringify([dev.address, dev.modelSource, dev.model, ask, !!models, whyNone]) : "";
        host.hidden = !dev;
        if (host.dataset.what === what) return;
        host.dataset.what = what;
        if (!dev) { host.replaceChildren(); return; }
        const select = window.uiEl("select", "deck-select", options(dev));
        select.value = dev.modelSource === "owner" ? dev.model : "";
        select.disabled = !models;
        select.addEventListener("change", () => save(dev.address, select.value));
        const label = window.uiEl("label", "", [window.uiEl("span", "panel-model-ask", ask), select]);
        host.replaceChildren(label, ...(whyNone
            ? [window.uiEl("p", "deck-note", `The models could not be listed: ${whyNone}.`)] : []));
    }

    function draw() {
        const dev = record(shown);
        const isAsked = !!dev && isUnknown(shown);
        const isOwners = !!dev && dev.modelSource === "owner";
        const deck = document.getElementById("deck-panel-model");
        const art = document.getElementById("art-panel-model");
        if (deck) fill(deck, isAsked || isOwners ? dev : null, isOwners ? "Model, as you said" : "Which model is it?");
        if (art) {
            fill(art, isAsked ? dev : null,
                `Which model is ${dev?.name || "it"}? Art is matched to a panel's size, and its name does not tell it.`);
        }
    }

    // One after the other, so the last choice is the one that is kept; only
    // its outcome is told.
    function save(mac, model) {
        const nr = ++newest;
        saving = saving.then(async () => {
            const r = await answer(() => window.pywebview.api.set_panel_model(mac, model || null));
            if (nr !== newest) return;
            if (r.ok) {
                const chosen = models.find(m => m.model === model);
                const name = record(mac)?.name || "The panel";
                window.showToast(chosen ? `${name}: ${sized(chosen)}` : `${name} goes by its name again`, "success");
            } else {
                window.showToast(`The model was not saved: ${r.error || "no reason given"}`, "error");
                document.querySelectorAll(".panel-model").forEach(host => { delete host.dataset.what; });
            }
            await window.refreshPanelFacts();
            draw();
        });
    }

    window.PanelModel = {
        isUnknown,

        // The page is on `dev` now.
        show(dev) {
            shown = dev ? dev.address : null;
            this.refresh();
        },

        // What is known of the panels may have changed.
        refresh() {
            draw();
            // Read when first asked for, and again at each refresh until it is
            // there: never from draw(), which a failed read calls.
            if (["unknown", "owner"].includes(sourceOf(shown))) readModels();
            const now = JSON.stringify([shown, sourceOf(shown), record(shown)?.model]);
            if (now === said) return;
            said = now;
            window.dispatchEvent(new CustomEvent("panel-model", { detail: { mac: shown, source: sourceOf(shown) } }));
        },

        // Whether `mac` must be asked about first; if so the question is put.
        ask(mac) {
            if (!isUnknown(mac)) return false;
            window.showToast("Choose the panel's model first", "info");
            document.querySelector("#art-panel-model select")?.focus();
            return true;
        },
    };
})();
