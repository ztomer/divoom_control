/* gallery.js — Divoom Cloud community gallery fetcher + progressive item loader */

document.addEventListener("DOMContentLoaded", () => {
    const galleryContainer = document.getElementById("gallery-container");

    function removeTile(item) {
        // A genuinely broken image (decode failed, or a corrupt cached
        // preview that wouldn't load) gets removed from the gallery rather
        // than left as a black/unavailable tile (R64).
        if (!item || !item.parentNode) return;
        item.style.transition = "opacity .18s ease";
        item.style.opacity = "0";
        setTimeout(() => item.remove(), 180);
    }

    function lazyLoadAnimatedPreview(item, fileId, index) {
        if (fileId && window.pywebview && window.pywebview.api && window.pywebview.api.get_animated_preview) {
            setTimeout(() => {
                window.pywebview.api.get_animated_preview(fileId).then(gifUrl => {
                    const img = item.querySelector(".gallery-item-preview");
                    if (!img) return;
                    if (gifUrl) {
                        img.src = gifUrl;
                        img.classList.remove("is-loading", "is-unavailable");
                    } else if (img.classList.contains("is-loading")) {
                        // No cached preview at all AND the live decode also
                        // missed — this is a broken asset, not "still loading".
                        // Remove the tile rather than leave a dead skeleton.
                        removeTile(item);
                    }
                }).catch(() => {
                    const img = item.querySelector(".gallery-item-preview");
                    if (img && img.classList.contains("is-loading")) {
                        // Live fetch threw — broken asset, drop the tile.
                        removeTile(item);
                    }
                });
            }, 50 * index);
        }
    }

    // ── 1. CLOUD GALLERY FETCH ──
    function readTargetSize() {
        // The selected panel's resolution as the daemon resolved it (P5.1; it
        // was guessed from the name). The cloud serves 16, 32 and 64. It is
        // the ONLY size listed: pixel art is never rescaled to another panel,
        // so there is no size picker any more (D14).
        const size = window.panelPixels(window._activeDeviceMac()) || window.PANEL_FALLBACK_PIXELS;
        return size === 64 ? 64 : (size === 32 ? 32 : 16);
    }
    window.readGalleryTargetSize = readTargetSize;   // exposed for the e2e test

    // The gallery style picked, 18 ("Recommend") when none is. 0 is a style of
    // its own ("New"), so this never tests the number for truth.
    function styleOf(text) {
        const style = parseInt(text);
        return Number.isInteger(style) ? style : 18;
    }
    function pickedStyle() {
        return styleOf(document.querySelector("#gallery-classify-tabs .cat-btn.active")?.getAttribute("data-style"));
    }

    function showGalleryFault(text) {
        galleryContainer?.replaceChildren(window.uiEl("div", "empty-list", text,
            { style: "color:#ef4444; padding:20px; font-weight:600; text-align:center;" }));
    }

    // No art is listed for a panel of unknown model. That is a step to take
    // (the question stands above), not a fault; the art comes with the answer.
    const isAsking = () => !!galleryContainer?.querySelector(".gallery-asks-model");
    function askForModel() {
        if (!window.PanelModel.isUnknown(window._activeDeviceMac())) return false;
        window.DivoomState.loadedArtworks = [];
        window.DivoomState.selectedArtworkIndex = null;
        galleryContainer?.replaceChildren(window.uiEl("div", "empty-list gallery-asks-model",
            "The art drawn for this panel's size is listed here once its model is chosen."));
        return true;
    }
    window.addEventListener("panel-model", (e) => {
        if (!galleryContainer?.offsetParent) return;
        if (isAsking() !== (e.detail.source === "unknown")) loadGallery();
    });

    let galleryLoads = 0;
    function loadGallery() {
        const load = ++galleryLoads;
        if (askForModel()) return;
        const classify = pickedStyle();
        const fileSort = readGallerySort();
        if (galleryContainer) galleryContainer.innerHTML = `<div class="empty-list">Fetching public community gallery...</div>`;
        window.DivoomState.loadedArtworks = [];
        window.DivoomState.selectedArtworkIndex = null;
        const targetSize = readTargetSize();
        if (window.pywebview && window.pywebview.api) {
            window.pywebview.api.fetch_gallery(classify, targetSize, fileSort, window._activeDeviceMac() || null)
                .then(artworksJson => {
                    if (load !== galleryLoads) return;  // another style or panel was picked since
                    const artworks = JSON.parse(artworksJson);
                    if (artworks.error) {
                        window.showToast(artworks.error, "error");
                        showGalleryFault(artworks.error);
                        return;
                    }
                    window.DivoomState.loadedArtworks = artworks;
                    window.DivoomState.selectedArtworkIndex = null;
                    renderGallery(artworks);
                    window.showToast("Gallery loaded from cache", "success", " Cloud");
                });
        }
    }

    window.loadGallery = loadGallery;

    // What this page stores and reads back, one call after the other: the bridge
    // works each call on a thread of its own, so of two sent side by side the
    // older could be stored last, and a read could miss a save under way.
    let lastCall = Promise.resolve();
    function inTurn(call) {
        const answer = lastCall.then(call);
        lastCall = answer.catch(() => {});
        return answer;
    }

    // The selected panel, or "" (the backend's "default" style) when there is
    // none -- never the banner's "-" placeholder as if it were a panel (P5.5).
    function activeDeviceAddr() {
        return window._activeDeviceMac() || "";
    }
    let stylePicks = 0;  // a style read before the newest pick says nothing about it
    window.persistGalleryStyle = function(classify) {
        stylePicks++;
        if (window.pywebview?.api?.set_gallery_style) {
            const mac = activeDeviceAddr();
            inTurn(() => window.pywebview.api.set_gallery_style(mac, styleOf(classify))).catch(() => false).then(ok => {
                if (ok === false) {
                    window.showToast("The style was not saved. Try again.", "error");
                    showPanelStyle();
                }
                window.updateSyncTargetList();
            });
        }
    };
    window.loadPreferredGalleryStyle = function() {
        if (window.pywebview?.api?.get_gallery_style) {
            const mac = activeDeviceAddr(), picks = stylePicks;
            return inTurn(() => window.pywebview.api.get_gallery_style(mac)).then(style => {
                if (Number.isInteger(style) && picks === stylePicks) {
                    const tabs = document.getElementById("gallery-classify-tabs");
                    if (tabs) {
                        tabs.querySelectorAll(".cat-btn").forEach(b => {
                            b.classList.toggle("active", b.getAttribute("data-style") === String(style));
                        });
                    }
                }
                return style;
            });
        }
        return Promise.resolve(18);
    };
    // The style and the art shown are the selected panel's: a pick is stored for that panel.
    function showPanelStyle() {
        return window.loadPreferredGalleryStyle().then(() => { if (galleryContainer?.offsetParent) loadGallery(); });
    }
    window.addEventListener("divoom:selection-changed", showPanelStyle);

    // From a panel's row in the Routines card to where its style is chosen.
    function changeStyleOf(address, name) {
        if (!window.isKnownTarget(address)) {
            window.showToast(`${name} is not in the list of panels. Scan under Settings first.`, "error");
            return;
        }
        // Selected, not connected: a style needs no link. A saved Wi-Fi panel may not be on the bench.
        window.SpatialStage.select(address,
            window.DivoomState.discoveredDevices.find(d => d.address === address) || { address, name });
        document.querySelector('.nav-btn[data-tab="pixel-art"]').click();
        document.querySelector('.tab-btn[data-pixel-tab="pixel-gallery"]').click();
        const styles = document.getElementById("gallery-classify-tabs");
        showPanelStyle().then(() => (styles.querySelector(".cat-btn.active") || styles.querySelector(".cat-btn")).focus());
    }
    // The gallery's own name for a style. A panel with none chosen gets the one named here all the same.
    function styleText(c) {
        const name = document.querySelector(`#gallery-classify-tabs .cat-btn[data-style="${styleOf(c.gallery_style)}"]`)
            ?.textContent || `Style ${c.gallery_style}`;
        return [name, !c.style_chosen && "none chosen", !syncTargetState.get(c.address) && "Off"].filter(Boolean).join(" · ");
    }

    function readGallerySort() {
        const tabs = document.getElementById("gallery-sort-tabs");
        return parseInt(tabs?.querySelector(".tab-btn.active")?.getAttribute("data-sort")) || 1;
    }

    function persistGalleryFilter() {
        const sort = readGallerySort();
        if (window.pywebview?.api?.set_gallery_filter) {
            inTurn(() => window.pywebview.api.set_gallery_filter(sort));
        }
    }

    function loadGalleryFilter() {
        if (window.pywebview?.api?.get_gallery_filter) {
            window.pywebview.api.get_gallery_filter().then(json => {
                try {
                    const f = JSON.parse(json);
                    const sortTabs = document.getElementById("gallery-sort-tabs");
                    if (sortTabs) {
                        sortTabs.querySelectorAll(".tab-btn").forEach(b => {
                            b.classList.toggle("active", b.getAttribute("data-sort") === String(f.sort));
                        });
                    }
                } catch (e) { /* ignore */ }
            });
        }
    }

    document.addEventListener("click", (e) => {
        const btn = e.target.closest("#gallery-classify-tabs .cat-btn");
        if (!btn) return;
        document.querySelectorAll("#gallery-classify-tabs .cat-btn").forEach(b => b.classList.remove("active"));
        btn.classList.add("active");
        loadGallery();
        if (window.persistGalleryStyle) window.persistGalleryStyle(btn.getAttribute("data-style"));
    });

    document.addEventListener("click", (e) => {
        const btn = e.target.closest("#gallery-sort-tabs .tab-btn");
        if (!btn) return;
        document.querySelectorAll("#gallery-sort-tabs .tab-btn").forEach(b => b.classList.remove("active"));
        btn.classList.add("active");
        persistGalleryFilter();
        loadGallery();
    });

    function buildGalleryItem(art, idx) {
        const el = window.uiEl;
        const isLoading = !art.preview_url;
        const previewSrc = art.preview_url ? art.preview_url : "assets/pixoo.png";
        const img = el("img", "gallery-item-preview" + (isLoading ? " is-loading" : ""), null,
            { src: previewSrc, alt: art.name });
        const item = el("div", "gallery-item", [
            el("div", "gallery-item-preview-box", img),
            el("div", "gallery-item-info", [el("h5", "", art.name), el("span", "", ` ${art.likes}`)]),
        ], { "data-idx": idx });
        // A cached preview file that is corrupt/unreadable will fail to
        // load — drop the tile instead of showing a broken image.
        img.addEventListener("error", () => removeTile(item));

        item.addEventListener("click", () => {
            document.querySelectorAll(".gallery-item").forEach(i => i.classList.remove("selected", "active"));
            item.classList.add("selected", "active");
            window.DivoomState.selectedArtworkIndex = idx;

            // The display this click names -- a panel or the wall -- and the
            // push goes THERE, wherever the selection is when it lands (P5.7).
            const mac = window.ChannelSettings.mac();
            if (mac && window.DisplayPreviewRegistry) {
                window.DisplayPreviewRegistry.get(mac)?.unbindJob();
            }
            const currentImg = item.querySelector(".gallery-item-preview");
            const src = (currentImg && currentImg.src && !currentImg.src.includes("pixoo.png")) ? currentImg.src : (art.preview_url || null);
            if (mac && src && window.setDeviceActivity) {
                window.setDeviceActivity(mac, "image", { src: src, fileId: art.file_id, name: art.name });
            }

            if (mac && art.file_id && window.pywebview?.api?.play_gallery_art) {
                window.DisplayWrite.reportWhenDone(window.pywebview.api.play_gallery_art(mac, art.file_id),
                    { mac, done: `Pushed "${art.name}" to screen`, failed: `"${art.name}" was not shown` });
            }
        });

        return item;
    }

    function renderGallery(artworks) {
        if (galleryContainer) galleryContainer.innerHTML = "";

        if (!artworks || artworks.length === 0) {
            if (galleryContainer) galleryContainer.innerHTML = `<div class="empty-list">No gallery items found for classification.</div>`;
            return;
        }

        artworks.forEach((art, idx) => {
            const item = buildGalleryItem(art, idx);
            if (galleryContainer) {
                galleryContainer.appendChild(item);
                lazyLoadAnimatedPreview(item, art.file_id, idx);
            }
        });
    }

    // ── 2. ROUTINE SYNC TARGETS (Routines → Schedule device list) ──
    //
    // The card's state lives HERE, not in the DOM: a write that reads the
    // live checkboxes can see an empty list while the card is re-rendering,
    // and a write that says "these ARE the devices" would then empty the
    // settings -- four registered devices gone in one write, silently. The
    // card keeps what it was shown (`known`) and what is on (`checked`), and
    // the settings are told about both.
    let syncTargetState = new Map();
    // Counts the switches flipped: what was asked before the newest flip, a
    // save's answer or a read, says nothing about the card any more.
    let syncFlips = 0;

    window.renderSyncTargets = function(candidates) {
        const el = document.getElementById("sync-targets-list");
        if (!el) return;
        if (!Array.isArray(candidates) || candidates.length === 0) {
            el.innerHTML = `<span class="empty-list">No devices — scan under Settings, or add a Wi-Fi screen.</span>`;
            syncTargetState = new Map();
            return;
        }
        el.innerHTML = "";
        syncTargetState = new Map();
        candidates.forEach(c => {
            const row = document.createElement("div");
            row.className = "sync-device-row";

            const color = window.deviceColor(c.address);
            const accent = document.createElement("span");
            accent.className = "device-accent-dot";
            accent.style.background = color;
            accent.style.boxShadow = `0 0 6px ${color}`;
            accent.style.marginRight = "4px";
            accent.style.flexShrink = "0";

            const name = document.createElement("span");
            name.className = "target-name";
            name.textContent = c.name;
            name.title = c.name;
            name.style.cssText =
                "flex:0 1 auto; min-width:0; max-width:240px; overflow:hidden; "
                + "text-overflow:ellipsis; white-space:nowrap;";

            const status = document.createElement("span");
            status.className = "sync-now-row-status";
            status.dataset.addr = c.address;
            status.style.cssText = "font-size:11px; color:var(--text-muted); margin-left:auto; white-space:nowrap;";

            const toggle = document.createElement("label");
            toggle.className = "switch";
            toggle.style.margin = "0";
            const cb = document.createElement("input");
            cb.type = "checkbox";
            cb.value = c.address;
            cb.checked = !!c.selected;
            syncTargetState.set(c.address, !!c.selected);
            cb.addEventListener("change", () => {
                syncTargetState.set(c.address, cb.checked);
                style.textContent = styleText(c);
                persistSyncTargets(c.name);
            });
            const slider = document.createElement("span");
            slider.className = "slider-round";
            toggle.append(cb, slider);

            const style = window.uiEl("span", "sync-row-style", styleText(c));
            const change = window.uiEl("button", "glow-btn compact secondary", "Change",
                { type: "button", "aria-label": `Change the style of ${c.name}` });
            change.addEventListener("click", () => changeStyleOf(c.address, c.name));

            row.append(window.uiEl("div", "sync-row-line", [accent, name, status, toggle]),
                window.uiEl("div", "sync-row-line", [style, change]));
            el.appendChild(row);
        });
        // Each row's status is the panel's hot-channel verdict (U.5).
        if (window.paintSyncRows) window.paintSyncRows();
    }

    function persistSyncTargets(flipped) {
        if (window.pywebview && window.pywebview.api && window.pywebview.api.set_sync_targets) {
            const flip = ++syncFlips;
            // The switches as they are when it is sent, so the last call stores the last state.
            inTurn(() => {
                const known = [...syncTargetState.keys()], checked = known.filter(address => syncTargetState.get(address));
                return window.pywebview.api.set_sync_targets(JSON.stringify({ checked, known }));
            }).catch(() => false).then(ok => {
                if (ok || flip !== syncFlips) return;
                window.showToast(`${flipped} was not changed: the list of panels could not be saved. Try again.`, "error");
                window.updateSyncTargetList();
            });
        }
    }

    window.updateSyncTargetList = function() {
        if (window.pywebview && window.pywebview.api && window.pywebview.api.get_sync_candidates) {
            const flip = syncFlips;
            inTurn(() => window.pywebview.api.get_sync_candidates()).then(json => {
                if (flip !== syncFlips) return;
                try { window.renderSyncTargets(JSON.parse(json)); } catch (e) { /* ignore */ }
            });
        }
    }

    window.onGalleryItemLoaded = function(classify, targetSize, index, total, itemB64, fileSort) {
        try {
            const currentClassify = pickedStyle();
            const currentTargetSize = readTargetSize();
            const currentSort = readGallerySort();
            if (currentClassify !== classify || currentTargetSize !== targetSize
                || currentSort !== (fileSort ?? 1)) return;

            const rawJson = atob(itemB64);
            const art = JSON.parse(rawJson);

            // Clear "Fetching..." placeholder on first item when no cached items exist
            if (index === 0 && galleryContainer) {
                const existingItems = galleryContainer.querySelectorAll(".gallery-item");
                if (existingItems.length === 0) {
                    galleryContainer.innerHTML = "";
                    window.DivoomState.loadedArtworks = [];
                }
            }

            // Replace existing item at index, or append beyond current length
            if (index < (window.DivoomState.loadedArtworks?.length || 0)) {
                window.DivoomState.loadedArtworks[index] = art;
                const existingItem = galleryContainer?.querySelector(`.gallery-item[data-idx="${index}"]`);
                if (existingItem) {
                    const newItem = buildGalleryItem(art, index);
                    galleryContainer?.replaceChild(newItem, existingItem);
                    lazyLoadAnimatedPreview(newItem, art.file_id, index);
                    return;
                }
            } else {
                window.DivoomState.loadedArtworks.push(art);
            }

            const currentIdx = window.DivoomState.loadedArtworks.length - 1;
            const item = buildGalleryItem(art, currentIdx);
            if (galleryContainer) {
                galleryContainer.appendChild(item);
                lazyLoadAnimatedPreview(item, art.file_id, currentIdx);
            }
        } catch (e) {
            console.error("Failed to render progressive gallery item:", e);
        }
    };

    window.onGalleryBackgroundFetched = function(classify, targetSize, b64Data, fileSort) {
        try {
            const rawJson = atob(b64Data);
            const artworks = JSON.parse(rawJson);
            const currentClassify = pickedStyle();
            const currentTargetSize = readTargetSize();
            const currentSort = readGallerySort();
            if (currentClassify === classify && currentTargetSize === targetSize
                && currentSort === (fileSort ?? 1)) {
                // Only re-render if the number of items changed significantly,
                // otherwise progressive items already filled the gallery.
                const currentCount = window.DivoomState.loadedArtworks?.length || 0;
                if (Math.abs(currentCount - artworks.length) > 2) {
                    window.DivoomState.loadedArtworks = artworks;
                    window.DivoomState.selectedArtworkIndex = null;
                    renderGallery(artworks);
                    window.showToast("Gallery updated", "success", " Cloud");
                }
            }
        } catch (e) {
            console.error("Failed to process background gallery fetch:", e);
        }
    };

    window.onGalleryFetchError = function(classify, targetSize, isExpired, errMsg) {
        try {
            const currentClassify = pickedStyle();
            const currentTargetSize = readTargetSize();
            if (currentClassify !== classify || currentTargetSize !== targetSize) return;
            if (askForModel()) return;

            if (isExpired) {
                window.showToast("Credentials expired. Reconnect in Settings -> Divoom.", "error");
                showGalleryFault("Credentials expired. Please reconnect under Settings.");
            } else {
                window.showToast(`Fetch failed: ${errMsg}`, "error");
                showGalleryFault(`Fetch failed: ${errMsg}`);
            }
        } catch (e) {
            console.error("Failed to process gallery fetch error:", e);
        }
    };

    window.addEventListener("tab-changed", (e) => {
        if (e.detail.tab === "gallery" || e.detail.tab === "pixel-art") {
            // For pixel-art, only load if the gallery sub-tab is active
            if (e.detail.tab === "pixel-art") {
                const activeTab = document.querySelector(".tab-btn[data-pixel-tab].active");
                if (!activeTab || activeTab.getAttribute("data-pixel-tab") !== "pixel-gallery") return;
            }
            loadGallery();
        }
    });

    setTimeout(() => {
        window.updateSyncTargetList();
        loadGalleryFilter();  // local fn in this closure (not exposed on window)
        window.loadPreferredGalleryStyle();
    }, 1500);
});
