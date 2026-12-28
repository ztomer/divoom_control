// spatial_stage.js — Dieter Rams & Susan Kare Spatial Hardware Workbench
// Persistent top-stage controller for multi-device fleet (16x16 & 64x64),
// freeform 2D positioning, live pixel mirrors, and contextual inspector.

(function() {
    'use strict';

    const el = window.uiEl;
    let stageMounted = false;
    let selectedMac = null;
    // The panel whose channel the controls were last synced to by a refresh.
    // A refresh re-renders; only a CHANGE of panel moves the user's tab.
    let syncedMac = null;
    let isWallMode = false;
    let tick = 0;
    const devicePositions = {};
    // Which room the bench draws. A panel's room itself is read through
    // SpatialRooms.roomOf every time and written by assignRoom alone: the
    // bench keeps no copy (U.4 -- a copy merged with Object.assign never lost
    // a removed room, and the next drag wrote it back).
    let activeRoomFilter = 'all';

    function initSpatialStage() {
        if (stageMounted) return;
        const mount = document.getElementById('spatial-stage-mount');
        if (!mount) return;

        // Load saved collapsed state (defaults to true for compact appbar ribbon)
        // Open by default (user request 2026-09-13); a deliberate collapse is remembered.
        let isCollapsed = localStorage.getItem('spatial_stage_collapsed') === 'true';

        function updateStageCollapseState() {
            const ribbonView = document.getElementById('appbar-ribbon-view');
            const benchView = document.getElementById('appbar-bench-view');
            const centerBtn = document.getElementById('stage-center-btn');
            const snapBtn = document.getElementById('stage-snap-btn');
            const toggleText = document.getElementById('stage-toggle-text');

            if (isCollapsed) {
                mount.style.display = 'none';
                if (ribbonView) ribbonView.style.display = 'flex';
                if (benchView) benchView.style.display = 'none';
                if (centerBtn) centerBtn.style.display = 'none';
                if (snapBtn) snapBtn.style.display = 'none';
                if (toggleText) toggleText.textContent = 'Bench';
            } else {
                mount.style.display = 'block';
                if (ribbonView) ribbonView.style.display = 'none';
                if (benchView) benchView.style.display = 'flex';
                if (centerBtn) centerBtn.style.display = 'inline-flex';
                if (snapBtn) snapBtn.style.display = 'inline-flex';
                if (toggleText) toggleText.textContent = 'Ribbon';
                refreshBenchNodes();
            }
        }

        stageMounted = true;
        updateStageCollapseState();

        const toggleBtn = document.getElementById('stage-toggle-btn');
        if (toggleBtn) {
            toggleBtn.addEventListener('click', () => {
                isCollapsed = !isCollapsed;
                localStorage.setItem('spatial_stage_collapsed', isCollapsed ? 'true' : 'false');
                updateStageCollapseState();
            });
        }

        const centerBtn = document.getElementById('stage-center-btn');
        if (centerBtn) {
            centerBtn.addEventListener('click', centerDevices);
        }

        const snapBtn = document.getElementById('stage-snap-btn');
        if (snapBtn) {
            snapBtn.addEventListener('click', snapToDesk);
        }

        const roomSelect = document.getElementById('deck-room-select');
        if (roomSelect) {
            roomSelect.addEventListener('change', (e) => {
                // assignRoom announces the change; the listener below redraws.
                if (e.target.value === '__add_new__') {
                    const name = prompt('Enter new room name:');
                    const added = name ? window.SpatialRooms.addRoom(name) : false;
                    if (added && selectedMac) window.SpatialRooms.assignRoom(selectedMac, added);
                    else if (selectedMac) updateInspector(getSelectedDevice());
                    return;
                }
                if (selectedMac) window.SpatialRooms.assignRoom(selectedMac, e.target.value);
            });
        }

        window.addEventListener('divoom:rooms-updated', () => {
            updateRoomFilterTabs();
            if (selectedMac) { const dev = getSelectedDevice(); if (dev) updateInspector(dev); }
            refreshBenchNodes();
        });

        // The deck's brightness, volume and power controls are panel_facts.js's
        // (P5.1): one sender each, naming the panel, read from the daemon.

        // The arrangement is the daemon's (spatial_rooms.js): the bench says
        // it is loading until that copy is here, and draws from it after.
        window.SpatialRooms.loadTopology();
        window.addEventListener('divoom:topology-state', () => { if (!window.SpatialRooms.isLoaded()) refreshBenchNodes(); });
        window.addEventListener('divoom:topology-loaded', () => {
            Object.keys(devicePositions).forEach(k => delete devicePositions[k]);
            Object.assign(devicePositions, window.SpatialRooms.getSavedPositions());
            updateRoomFilterTabs();
            refreshBenchNodes();
        });

        refreshBenchNodes();
        startAnimationLoop();
    }

    // The panels the daemon reported -- and nothing else. With none, the
    // bench says so (showNoPanels); it drew an invented four-panel fleet (P5.5).
    function getDeviceList() {
        return (window.DivoomState && window.DivoomState.discoveredDevices) || [];
    }

    const NO_PANELS = 'No panels yet. Scan for one under Settings → Devices.';
    function showNoPanels(bench, ribbonChips) {
        selectedMac = null;
        syncedMac = null;
        bench.replaceChildren(el('div', 'spatial-bench-empty', [el('span', '', NO_PANELS),
            el('button', 'glow-btn compact', 'Open Settings', { type: 'button', id: 'spatial-bench-scan' })],
            { id: 'spatial-bench-empty' }));
        document.getElementById('spatial-bench-scan')?.addEventListener('click', () => document.getElementById('appbar-settings-btn')?.click());
        if (ribbonChips) ribbonChips.replaceChildren(el('span', 'spatial-ribbon-empty', NO_PANELS));
        updateInspector(null);
    }

    // What a panel is and how it is drawn: panel_facts.js, from the daemon's
    // model and resolution (P5.1) -- never from the name.
    const SCALE = 0.65;
    const resolveSpec = (dev) => window.panelEnclosure(dev);

    // Until the daemon's copy of the arrangement is here there is nothing
    // true to draw: the bench says so, and why it is still waiting (rule #12).
    function showLoading(bench, ribbonChips) {
        const st = window.SpatialRooms.loadStatus();
        const why = st.state === 'retrying'
            ? `Still waiting for the daemon (try ${st.attempts}${st.error ? `: ${st.error}` : ''}). Retrying.`
            : 'Reading the saved arrangement from the daemon.';
        bench.replaceChildren(el('div', 'spatial-bench-empty',
            [el('span', 'spatial-bench-loading-title', 'Loading the arrangement…'), el('span', '', why)],
            { id: 'spatial-bench-loading', role: 'status', 'aria-live': 'polite' }));
        if (ribbonChips) ribbonChips.innerHTML = '<span class="spatial-ribbon-empty">Loading the arrangement…</span>';
    }

    function getSelectedDevice() {
        const list = getDeviceList();
        return list.find(d => d.address === selectedMac) || list[0];
    }

    function updateRoomFilterTabs() {
        const container = document.getElementById('stage-room-filters');
        if (!container) return;
        if (window.SpatialRooms && typeof window.SpatialRooms.renderFilterPills === 'function') {
            window.SpatialRooms.renderFilterPills(container, activeRoomFilter, (newFilter) => {
                activeRoomFilter = newFilter; updateRoomFilterTabs(); refreshBenchNodes();
            }, getDeviceList());
        }
    }

    function refreshBenchNodes() {
        const bench = document.getElementById('spatial-bench');
        if (!bench) return;
        if (window.SpatialDrag?.deferWhileDragging(refreshBenchNodes)) return;
        bench.innerHTML = '';

        Object.assign(devicePositions, window.SpatialRooms.getSavedPositions());

        const devices = getDeviceList();
        const ribbonChips = document.getElementById('spatial-ribbon-chips');
        if (ribbonChips) ribbonChips.innerHTML = '';
        updateRoomFilterTabs();
        window.WallSend?.refresh();
        // "No panels" is true whatever the arrangement says; with panels, the
        // bench waits for the daemon's arrangement before drawing any.
        if (devices.length === 0) { showNoPanels(bench, ribbonChips); return; }
        if (!window.SpatialRooms.isLoaded()) { showLoading(bench, ribbonChips); return; }

        let defaultX = 20;
        const placed = devices.map((dev, idx) => {
            const addr = dev.address || ('dev-' + idx), spec = resolveSpec(dev);
            const w = Math.round(spec.w_mm * SCALE), h = Math.round(spec.h_mm * SCALE);
            let pos = window.SpatialRooms ? window.SpatialRooms.findPosition(devicePositions, addr) : devicePositions[addr];
            if (!pos) pos = { x: defaultX, y: Math.max(10, 160 - h) };
            defaultX += w + 12;
            return { addr, spec, w, h, pos };
        });
        // Saved places are often older than the panel's real size (laid out
        // for the generic chassis): drawn at real sizes, the panels are made
        // not to overlap, keeping their order and rows (SpatialSnap.separate,
        // which the wall's slots go through too). Every panel, whatever the
        // room filter, so a panel is drawn in one place in every view. The
        // drawn place is what a drag starts from; the store changes only when
        // the owner moves a panel.
        const apart = window.SpatialSnap.separate(
            placed.map(p => ({ id: p.addr, x: p.pos.x, y: p.pos.y, w: p.w, h: p.h })),
            { height: window.SpatialSnap.BENCH_HEIGHT });
        placed.forEach(p => { if (apart[p.addr]) p.pos = apart[p.addr]; devicePositions[p.addr] = p.pos; });

        devices.forEach((dev, idx) => {
            const { addr, spec, w, h, pos } = placed[idx];
            const sw = Math.round(spec.screen_mm * SCALE), pw = spec.pw, ph = spec.ph;

            // A restored selection that is not a listed panel: fall back to the
            // first -- PROVISIONALLY: the daemon owns the active panel and may
            // already have one; its broadcast then moves the highlight.
            if (idx === 0 && (!selectedMac || !devices.some(d => (d.address || 'dev-0') === selectedMac))) setSelected(addr, true);
            const isSelected = selectedMac === addr;

            if (isSelected) updateInspector(dev);
            if (ribbonChips) ribbonChips.appendChild(ribbonChip(addr, dev, isSelected));
            // A room draws exactly its own panels; the rest are absent, not greyed (U.4).
            if (!window.SpatialRooms.inRoom(addr, activeRoomFilter)) return;

            // Create node element with model-proportional sizing
            const node = document.createElement('div');
            node.id = `spatial-node-${addr}`;
            node.className = `spatial-node form-${spec.form}` + (isSelected ? ' selected' : '');
            node.style.left = `${pos.x}px`;
            node.style.top = `${pos.y}px`;
            node.style.width = `${w}px`;
            node.style.height = `${h}px`;
            node.style.zIndex = isSelected ? '20' : '10';

            const name = dev.name || spec.name, side = `width: ${sw}px; height: ${sw}px;`;
            node.append(
                el('div', 'spatial-node-header', [el('span', 'spatial-node-name', name, { title: name }), window.jewelEl(dev)],
                    { style: 'width: 100%;' }),
                el('div', 'spatial-node-screen', el('canvas', 'spatial-node-canvas', null,
                    { id: `stage-canvas-${addr}`, width: pw, height: ph, style: side }), { style: `${side} margin: auto;` }));

            // Node Click Selection & Drag
            node.addEventListener('mousedown', (e) => {
                highlightNode(addr, dev);
                window.SpatialDrag.start(e, { addr, node, dev, positions: devicePositions, nameOf: (d) => d.name || resolveSpec(d).name });
            });

            bench.appendChild(node);
        });
        if (!bench.querySelector('.spatial-node')) showEmptyRoom(bench);
        // Show the selected panel's preview and channel controls the first time
        // the bench shows it -- not on every refresh: a scan result re-renders
        // the bench. And a refresh never moves the channel tab once the user
        // has opened one: the startup scan lands a second after load, and
        // moving the user off the tab they opened is not a re-render's call.
        // A selection the USER makes (highlightNode) still moves it.
        if (devices.length > 0 && selectedMac && selectedMac !== syncedMac) {
            syncedMac = selectedMac;
            const activeDev = devices.find(d => (d.address || 'dev-0') === selectedMac) || devices[0];
            const activeAddr = activeDev.address || selectedMac;
            const savedCh = (typeof window.getDeviceChannel === 'function') ? window.getDeviceChannel(activeAddr) : null;
            if (savedCh && window.DisplayPreviewRegistry) {
                window.DisplayPreviewRegistry.get(activeAddr).setActivity(savedCh.channel, savedCh.opts || {});
            }
            if (typeof window.restoreDevicePreview === 'function') {
                window.restoreDevicePreview(activeAddr, null, { keepTab: !!window.DivoomState?.channelChosen });
            }
        }
        drawNodes();
    }

    // The ribbon (the collapsed bench) shows no room filter, so it lists every panel.
    function ribbonChip(addr, dev, isSelected) {
        const chip = document.createElement('button');
        chip.type = 'button';
        chip.className = 'spatial-ribbon-chip' + (isSelected ? ' active' : '');
        chip.append(window.jewelEl(dev), ` ${dev.name || 'Screen'}`);
        chip.addEventListener('click', () => selectDevice(addr, dev));
        return chip;
    }

    // A room with no panels says so, by name, and where to add one.
    function showEmptyRoom(bench) {
        const box = document.createElement('div');
        box.id = 'spatial-bench-room-empty';
        box.className = 'spatial-bench-empty';
        const msg = document.createElement('span');
        msg.textContent = `No panels in ${activeRoomFilter}. Add one with Devices.`;
        box.appendChild(msg);
        bench.appendChild(box);
    }

    const jewelClass = (dev) => window.jewelClassFor(dev);
    // The ONE way the selection changes: bench state, Python's proxy and the
    // daemon's active panel move together (provisional = bench placeholder,
    // the daemon is not told).
    function setSelected(addr, provisional) {
        const changed = addr !== selectedMac;
        selectedMac = addr;
        try { window.pywebview?.api?.select_device?.(addr, !!provisional); } catch (_) {}
        // Per-panel views that are not channel controls (the hot verdict line)
        // follow the selection from here.
        if (changed) window.dispatchEvent(new CustomEvent('divoom:panel-selected', { detail: { mac: addr } }));
    }

    // The daemon said which panel is active (a menubar switch, a CLI call,
    // its own first-link default): follow it. Same funnel as a click, and
    // the daemon ignores a re-selection of its own choice, so no loop.
    function followSelection(addr) {
        if (!addr || addr === selectedMac) return;
        const dev = (window.DivoomState?.discoveredDevices || []).find(d => (d.address || 'dev-0') === addr);
        if (dev) highlightNode(addr, dev); else setSelected(addr, true);
    }

    function highlightNode(addr, dev) {
        setSelected(addr);
        syncedMac = addr;
        document.querySelectorAll('.spatial-node').forEach(n => { n.classList.remove('selected'); n.style.zIndex = '10'; });
        const activeNode = document.getElementById(`spatial-node-${addr}`);
        if (activeNode) { activeNode.classList.add('selected'); activeNode.style.zIndex = '25'; }
        const bm = document.getElementById('banner-device-mac'), bn = document.getElementById('banner-device-name');
        if (bm) bm.textContent = addr;
        if (bn) { const s = resolveSpec(dev); bn.textContent = dev.name || s.name; }
        updateInspector(dev);
        updateRibbonSelection();
        if (typeof window.restoreDevicePreview === 'function') window.restoreDevicePreview(addr);
        const savedCh = (typeof window.getDeviceChannel === 'function') ? window.getDeviceChannel(addr) : null;
        const act = savedCh ? { kind: savedCh.channel, opts: savedCh.opts } : window.DivoomState?.deviceActivity?.[addr];
        if (act?.kind) {
            const card = document.querySelector(`.tab-btn[data-channel="${act.kind}"]`);
            if (card) {
                document.querySelectorAll('.tab-btn[data-channel]').forEach(c => c.classList.remove('active'));
                card.classList.add('active');
                window.DivoomState.activeChannel = act.kind;
                if (window.showChannelPanel) window.showChannelPanel(act.kind);
            }
        }
        if (typeof window.syncChannelControlsToDisplay === "function") {
            window.syncChannelControlsToDisplay(addr);
        }
        // The channel cards follow the PANEL IN HAND (P3.6). The daemon
        // describes each panel -- the vendor app's own per-model switches --
        // so the radio card and the VJ channel belong to the panel that has
        // them. They used to be decided when a panel CONNECTED, so selecting
        // a second panel left the FIRST panel's abilities on screen: a radio
        // offered to a panel with no radio, and the VJ channel offered to a
        // panel that has none. The panels differ, and the bar has to follow
        // the one in hand. Last, so a panel that cannot show the channel it
        // was on is moved off it rather than left showing a channel it does
        // not have.
        if (typeof window.updateChannelButtonsVisibility === "function") {
            window.updateChannelButtonsVisibility(addr);
        }
    }

    function selectDevice(addr, dev) {
        highlightNode(addr, dev);
        if (typeof window.connectDevice === 'function') {
            window.connectDevice(dev.name || resolveSpec(dev).name, addr);
        }
    }

    // The deck shows the display the rest of the page writes to: the wall
    // when it is chosen (P6.6), else the bench's panel. It showed the bench's
    // panel with the wall chosen, so its levels changed one panel of the wall.
    function showDeck() {
        updateInspector(getDeviceList().length ? getSelectedDevice() : null);
    }

    function updateWallInspector(deck, nameEl, tagEl) {
        const slots = Object.keys(window.DivoomState?.assignedSlots || {});
        const linked = slots.filter(m => window.panelIsLinked(m)).length;
        deck?.querySelectorAll('.deck-slider-row, #deck-device-power').forEach(el => { el.hidden = false; });
        deck?.querySelectorAll('.deck-room-row').forEach(el => { el.hidden = true; });
        const n = document.getElementById('deck-wall-note'); if (n) n.hidden = true;
        if (nameEl) nameEl.textContent = 'Virtual Wall';
        // The text carries the state; the jewel only reinforces it.
        if (tagEl) tagEl.textContent = linked === slots.length ? `${slots.length} panels` : `${linked} of ${slots.length} panels linked`;
        const dot = document.getElementById('deck-device-dot');
        if (dot) dot.className = `spatial-jewel ${linked === slots.length ? 'online' : 'amber'}`;
        if (window.PanelLevels) window.PanelLevels.show('MatrixWall');
    }

    function updateInspector(dev) {
        const nameEl = document.getElementById('deck-device-name'), tagEl = document.getElementById('deck-device-tag');
        const roomSelect = document.getElementById('deck-room-select');
        const deck = document.getElementById('sidebar-device-deck');
        const isWall = window._activeDeviceMac?.() === 'MatrixWall';
        window.PanelModel?.show(isWall ? null : dev);
        if (isWall) { updateWallInspector(deck, nameEl, tagEl); return; }
        // No panel: the deck says so and shows no levels, room or power.
        deck?.querySelectorAll('.deck-slider-row, .deck-room-row, #deck-device-power').forEach(el => { el.hidden = !dev; });
        if (!dev) { const n = document.getElementById('deck-wall-note'); if (n) n.hidden = true; }
        if (!dev) {
            if (nameEl) nameEl.textContent = 'No panel selected';
            if (tagEl) tagEl.textContent = '–';
            const dot = document.getElementById('deck-device-dot'); if (dot) dot.className = 'spatial-jewel standby';
            if (window.PanelLevels) window.PanelLevels.show(null);
            return;
        }
        const spec = resolveSpec(dev), addr = dev.address || 'dev';

        if (nameEl) nameEl.textContent = dev.name || spec.name;
        // The size the daemon resolved; unknown says so rather than guessing.
        if (tagEl) tagEl.textContent = spec.pixels ? `${spec.pixels}×${spec.pixels}` : '–';
        const deckDot = document.getElementById('deck-device-dot'); if (deckDot) deckDot.className = `spatial-jewel ${jewelClass(dev)}`;
        if (roomSelect) {
            window.SpatialRooms.populateSelect(roomSelect, window.SpatialRooms.roomOf(addr));
        }
        // Why it is not a wall slot, when the daemon says it cannot be (P6.1).
        const wallNote = document.getElementById('deck-wall-note');
        if (wallNote) { wallNote.hidden = !dev.wallRefusal; wallNote.textContent = dev.wallRefusal || ''; }
        // Its own brightness and volume, read from the daemon (P5.1).
        if (window.PanelLevels) window.PanelLevels.show(addr);
    }

    function updateRibbonSelection() {
        const chips = document.querySelectorAll('.spatial-ribbon-chip');
        const devices = getDeviceList();
        chips.forEach((chip, idx) => {
            const d = devices[idx];
            chip.classList.toggle('active', !!(d && d.address === selectedMac));
        });
    }

    // Center and Snap arrange the panels the bench is drawing: the room's.
    const shownDevices = () => getDeviceList().filter(d => window.SpatialRooms.inRoom(d.address, activeRoomFilter));

    function centerDevices() {
        if (!window.SpatialRooms.isLoaded()) return;
        const devs = shownDevices(), bench = document.getElementById('spatial-bench');
        if (!devs.length || !bench) return;
        let minX = Infinity, maxX = -Infinity;
        devs.forEach(d => {
            const a = d.address || 'dev', p = devicePositions[a] || { x: 20, y: 50 };
            const w = Math.round(resolveSpec(d).w_mm * SCALE);
            if (p.x < minX) minX = p.x;
            if (p.x + w > maxX) maxX = p.x + w;
        });
        if (minX === Infinity) return;
        const dx = Math.max(10, Math.round((bench.clientWidth - (maxX - minX)) / 2)) - minX;
        devs.forEach(d => { const a = d.address || 'dev'; if (devicePositions[a]) devicePositions[a].x += dx; });
        window.SpatialRooms.savePositions(devicePositions);
        refreshBenchNodes();
    }

    function snapToDesk() {
        if (!window.SpatialRooms.isLoaded()) return;
        let curX = 20;
        shownDevices().forEach((dev) => {
            const addr = dev.address || 'dev', spec = resolveSpec(dev);
            devicePositions[addr] = { x: curX, y: Math.max(10, 165 - Math.round(spec.h_mm * SCALE)) };
            curX += Math.round(spec.w_mm * SCALE) + 12;
        });
        window.SpatialRooms.savePositions(devicePositions);
        refreshBenchNodes();
    }

    // Draw every node's screen NOW; the frame loop only animates. WebKit runs no
    // frames for an off-screen window, so a node a broadcast built then (or a
    // canvas the engine dropped) stayed blank (DV.BENCHBLANK): a rebuild draws
    // its nodes, and so does the page coming back on screen.
    function drawNodes() {
        getDeviceList().forEach((dev, idx) => {
            const addr = dev.address || ('dev-' + idx);
            const cvs = document.getElementById(`stage-canvas-${addr}`);
            if (window.DisplayPreviewRegistry) {
                const display = window.DisplayPreviewRegistry.get(addr);
                const wallSlot = window.DivoomState?.assignedSlots?.[addr];
                if (wallSlot) display.setWallSlot(wallSlot);
                if (cvs) display.renderTo(cvs, tick);
            } else if (cvs) {
                const ctx = cvs.getContext('2d');
                ctx.fillStyle = '#07080a';
                ctx.fillRect(0, 0, cvs.width, cvs.height);
            }
        });
    }

    function startAnimationLoop() {
        function renderLoop() {
            if (window.DivoomCovered?.hold(renderLoop)) return;  // DV.BGLAUNCH: stopped while covered
            // Ask for the next frame first: a draw that throws must not end the loop.
            requestAnimationFrame(renderLoop);
            tick++;
            drawNodes();
        }
        document.addEventListener('visibilitychange', () => { if (document.visibilityState !== 'hidden') drawNodes(); });
        window.addEventListener('pageshow', drawNodes);
        window.addEventListener('divoom:preview-frame-loaded', drawNodes);
        renderLoop();
    }

    window.SpatialStage = { init: initSpatialStage, refresh: refreshBenchNodes, snap: snapToDesk, center: centerDevices, getSelectedMac: () => selectedMac, followSelection: followSelection, select: highlightNode, showDeck: showDeck };

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', initSpatialStage);
    } else {
        setTimeout(initSpatialStage, 50);
    }
})();
