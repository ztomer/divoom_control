/* wall_send.js — "Split & Sync Wall Art": one picture across the wall, and the
   button that says whom it changes (DV.PAGEFAULTS).

   The wall is the panels of the room called Wall. While no panel is in it, it
   is every panel on the bench: that is meant, and only a comment said so. The
   button now names what the click will change, from the one scope the click
   itself uses. */
(function () {
    "use strict";

    // The panels a send changes, their room (null: every panel), and the ones
    // the daemon will not make slots, in the same scope (P6.1).
    function scope() {
        const all = window.SpatialRooms ? window.SpatialRooms.getWallSlots() : (window.DivoomState.assignedSlots || {});
        const isWall = (room) => (room || "").toLowerCase() === "wall";
        const inWall = Object.keys(all).filter(mac => isWall(all[mac].room));
        const refusals = window.SpatialRooms ? window.SpatialRooms.getWallRefusals() : [];
        return {
            slots: inWall.length > 0 ? Object.fromEntries(inWall.map(mac => [mac, all[mac]])) : all,
            room: inWall.length > 0 ? all[inWall[0]].room : null,
            refused: refusals.filter(r => inWall.length === 0 || isWall(r.room)),
        };
    }

    // With no panel to name (none placed, or the arrangement not read yet) the
    // button says what it does; its click says what is missing.
    function label({ slots, room, refused }) {
        const count = Object.keys(slots).length;
        if (count === 0) return "Split & Push";
        const panels = count === 1 ? "1 panel" : `${count} panels`;
        if (room) return `Send to ${panels} in ${room}`;
        return count === 1 || refused.length > 0 ? `Send to ${panels}` : `Send to all ${panels}`;
    }

    function refresh() {
        const button = document.getElementById("apply-wall-art");
        if (button) button.textContent = label(scope());
    }

    function send() {
        const path = document.getElementById("file-path-input")?.value.trim();
        if (!path) {
            window.showToast("Please select an image file first", "error");
            return;
        }
        if (window.SpatialRooms && !window.SpatialRooms.isLoaded()) {
            window.showToast("The saved arrangement is still loading from the daemon. Try again in a moment.", "info");
            return;
        }
        const { slots, refused } = scope();
        // Said in the one toast this click raises, so the next cannot hide it.
        const leftOut = refused.map(r => `${r.name} is left out. ${r.reason}`).join(" ");
        if (Object.keys(slots).length === 0) {
            window.showToast(leftOut || "No screens configured on the Spatial Bench!", "error");
            return;
        }
        window.DivoomState.assignedSlots = slots;
        window.showToast(leftOut ? `Splitting the image. ${leftOut}` : "Splitting the image...", "info");
        const api = window.pywebview && window.pywebview.api;
        if (!api) return;
        api.update_wall_slots(JSON.stringify(slots));
        // A file the user drops is a PICTURE: it is scaled across the wall (D14).
        api.display_wall_image("MatrixWall", path, "picture", 16).then(res => {
            if (!window.DisplayWrite.report(res, { done: "Synchronized display wall", what: "the image",
                                                   failed: "Failed to split and sync wall image", slots })) return;
            const previews = res.previews || {};
            Object.keys(previews).forEach(mac => {
                if (window.setDevicePreview) window.setDevicePreview(mac, previews[mac]);
                if (window.setDeviceActivity) window.setDeviceActivity(mac, "image", { src: previews[mac] });
            });
            if (window.SpatialStage?.refresh) window.SpatialStage.refresh();
        });
    }

    window.WallSend = { refresh };
    document.addEventListener("DOMContentLoaded", () => {
        document.getElementById("apply-wall-art")?.addEventListener("click", send);
        refresh();
    });
})();
