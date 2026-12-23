/* playlists.js — browse the user's cloud-hosted playlists (Playlist/GetMyList)
   and push one to the device (Playlist/SendDevice, LAN-only). No thumbnails
   from this API — a plain text list with name + item count, like
   cloud_clock_faces.js's clock-face browser. */

document.addEventListener("DOMContentLoaded", () => {
    const listEl = document.getElementById("cloud-playlist-list");
    if (!listEl) return;

    function renderPlaylistList(playlists) {
        if (!playlists || playlists.length === 0) {
            listEl.innerHTML = `<div class="empty-list">No playlists in your Divoom account.</div>`;
            return;
        }
        listEl.replaceChildren(...playlists.map(p => window.uiEl("div", "cloud-clock-row", [
            window.uiEl("span", "cloud-clock-name", [`${p.Name} `,
                window.uiEl("span", "", `(${p.Count ?? 0} items)`, { style: "color:var(--text-muted);" })]),
            window.uiEl("button", "cloud-clock-apply-btn", "Push", { type: "button" }),
        ], { "data-play-id": p.PlayId })));
    }

    function loadPlaylists() {
        if (!window.pywebview?.api?.get_my_playlists) return;
        listEl.innerHTML = `<div class="empty-list">Loading…</div>`;
        window.pywebview.api.get_my_playlists().then(reply => {
            const playlists = window.DivoomCloud.unwrap(reply, listEl, "No playlists.");
            if (playlists === null) return;
            renderPlaylistList(playlists);
        }).catch(() => {
            listEl.innerHTML = `<div class="empty-list">Failed to load playlists.</div>`;
        });
    }
    window.loadPlaylists = loadPlaylists;

    if (document.getElementById("pixel-playlists")?.classList.contains("active")) {
        loadPlaylists();
    }

    listEl.addEventListener("click", (e) => {
        const btn = e.target.closest(".cloud-clock-apply-btn");
        if (!btn) return;
        // The panel this click is for, resolved now (P5.6).
        const t = window.ChannelSettings.target();
        if (!t) return;
        const row = btn.closest(".cloud-clock-row");
        const playId = parseInt(row?.getAttribute("data-play-id"));
        if (!playId || !window.pywebview?.api?.push_playlist) return;
        btn.disabled = true;
        window.pywebview.api.push_playlist(t.mac, playId).then(res => {
            btn.disabled = false;
            /* R71 P3.4: {ok, error, cause}, not a bool — see photo_albums.js. */
            const ok = res && res.ok;
            window.showToast(
                ok ? "Playlist pushed to device"
                   : window.DivoomCloud.problemText(res, "Failed to push playlist"),
                ok ? "success" : "error", " LAN");
            if (ok && window.setDeviceActivity) {
                window.setDeviceActivity(t.mac, "playlist", { playId });
            }
        }).catch(() => {
            btn.disabled = false;
            window.showToast("Failed to push playlist", "error");
        });
    });
});
