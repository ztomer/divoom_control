/* settings_hardware.js — Theme, scanner, LAN, transport, cloud */
/* settings.js — Bluetooth scanning, Wi-Fi screen lists, theme modes, and cloud credentials */

/* The cloud status box has ONE renderer. Startup and the save path used to
   paint it separately and had already drifted (one said "Save your
   credentials", the other "Save credentials"); a second fact to show, where
   the password lives, would have drifted too.
   state: "connected" | "signed_out" | "failed". Signed-out is a setup step,
   not a fault, so it is not painted as an alarm. */
window.renderCloudStatus = function(state, conf) {
    const box = document.getElementById("divoom-cloud-status-box");
    if (!box) return;
    conf = conf || {};
    const tint = state === "connected" ? "34, 197, 94"
               : state === "failed" ? "239, 68, 68" : "148, 163, 184";
    box.style.display = "flex";
    box.style.background = `rgba(${tint}, 0.15)`;
    box.style.border = `1px solid rgba(${tint}, 0.3)`;
    box.style.color = state === "connected" ? "#22c55e" : state === "failed" ? "#ef4444" : "#94a3b8";
    if (state === "connected") {
        const who = document.createElement("b");
        who.textContent = conf.cloud_email || conf.email || "";
        const store = conf.cloud_password_store
            ? ` Password stored in ${conf.cloud_password_store}.` : "";
        box.replaceChildren("Connected as ", who, store);
    } else if (state === "failed") {
        box.replaceChildren("Authentication failed. Check the email and password.");
    } else {
        box.replaceChildren("Not signed in. Save credentials to log in.");
    }
};

/* Re-read the shared store after a save so the box shows what the daemon
   holds (email, and where the password went), not what the form sent. */
window.refreshCloudStatus = function() {
    if (!(window.pywebview && window.pywebview.api && window.pywebview.api.load_config)) return;
    window.pywebview.api.load_config().then(raw => {
        const conf = typeof raw === "string" ? JSON.parse(raw || "{}") : (raw || {});
        window.renderCloudStatus(conf.cloud_connected ? "connected" : "signed_out", conf);
    }).catch(() => {});
};

// The Version card: dashboard, daemon and protocol versions, read live.
// Rendered by one function so the note about a mismatch cannot drift
// from the numbers it is about.
window.renderVersions = function(v) {
    const set = (id, text) => { const el = document.getElementById(id); if (el) el.textContent = text; };
    const app = v && v.app ? v.app : "?";
    const daemon = v && v.daemon ? v.daemon : (v && v.daemon_reachable === false ? "not running" : "?");
    set("app-version", "v" + app);
    set("version-app", app);
    set("version-daemon", daemon);
    set("version-protocol", v && v.protocol ? v.protocol : "?");
    const note = document.getElementById("version-note");
    if (note) {
        const mismatch = v && v.daemon && v.app && v.daemon !== v.app;
        note.hidden = !mismatch;
        note.textContent = mismatch ? `The daemon is ${v.daemon} but the dashboard is ${app}: restart the app so both come from the same install.` : "";
    }
};

document.addEventListener("DOMContentLoaded", () => {
    // ── 1. MAIN TAB SWITCH NAVIGATION ──
    // Every navigation entry: the sidebar's buttons and, since R32, the
    // appbar's Settings gear. The entry that reads active is DERIVED from the
    // one tab shown (CLS.DEVICESETTINGSSTATE): it used to be whichever button
    // was clicked, and the gear's active look was colour only, so with
    // Settings open nothing read as "you are here" (DV.SETTINGSACTIVE).
    const navEntries = document.querySelectorAll(".nav-btn[data-tab], .appbar-gear[data-tab]");
    const tabContents = document.querySelectorAll(".tab-content");

    function activateTab(targetTab) {
        navEntries.forEach(b => {
            const on = b.getAttribute("data-tab") === targetTab;
            b.classList.toggle("active", on);
            if (on) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
        });
        tabContents.forEach(t => t.classList.remove("active"));

        const el = document.getElementById(targetTab);
        if (el) el.classList.add("active");
        if (targetTab === "display-wall" && window.renderArrangerCanvas) window.renderArrangerCanvas();

        // Dispatch custom event to notify other scripts (e.g. widgets or gallery)
        window.dispatchEvent(new CustomEvent("tab-changed", { detail: { tab: targetTab } }));
    }

    navEntries.forEach(btn => {
        btn.addEventListener("click", () => activateTab(btn.getAttribute("data-tab")));
    });

    // R15 §6: honor ?tab=&card= (the menubar "Open Notifications..." item opens
    // the GUI focused on a tab/card). Best-effort; unknown values are ignored.
    try {
        const params = new URLSearchParams(window.location.search);
        const wantTab = params.get("tab");
        if (wantTab) {
            // R32: match any element carrying data-tab (the Settings gear lives
            // in the appbar now, not the sidebar) so ?tab=settings still works.
            const navBtn = document.querySelector(`[data-tab="${wantTab}"]`);
            if (navBtn) navBtn.click();
        }
        const wantCard = params.get("card");
        if (wantCard) {
            // Templates are injected async; give them a tick to mount.
            setTimeout(() => {
                const card = document.getElementById(`widget-card-${wantCard}`)
                    || document.getElementById(`${wantCard}-card`)
                    || document.getElementById(wantCard);
                if (card) card.scrollIntoView({ behavior: "smooth", block: "center" });
            }, 400);
        }
    } catch (e) { /* no-op */ }

    // Sub-settings tabs navigation click handler
    document.addEventListener("click", (e) => {
        const btn = e.target.closest(".tab-btn[data-settings-tab]");
        if (btn) {
            const settingsTabButtons = document.querySelectorAll(".tab-btn[data-settings-tab]");
            const settingsTabContents = document.querySelectorAll(".settings-tab-content");

            settingsTabButtons.forEach(b => b.classList.remove("active"));
            settingsTabContents.forEach(t => t.classList.remove("active"));

            btn.classList.add("active");
            const targetSubTab = btn.getAttribute("data-settings-tab");
            const targetEl = document.getElementById(targetSubTab);
            if (targetEl) {
                targetEl.classList.add("active");
            }
        }
    });

    // ── 2. THEME SELECTOR WIRING (R15 §1+§7: `.theme-mode-btn` keeps its name but is also a `.tab-btn`) ──
    const themeButtons = document.querySelectorAll(".theme-mode-btn");
    
    // The choice and what it draws live in theme_boot.js (DV.WEBUILIGHT); the buttons show the choice.
    function showChoice() {
        const choice = window.DivoomTheme ? window.DivoomTheme.choice() : "system";
        themeButtons.forEach(btn => {
            const on = btn.getAttribute("data-theme") === choice;
            btn.classList.toggle("active", on);
            btn.setAttribute("aria-selected", on ? "true" : "false");
        });
    }

    themeButtons.forEach(btn => {
        btn.addEventListener("click", () => {
            window.DivoomTheme?.choose(btn.getAttribute("data-theme"));
        });
    });
    document.addEventListener("divoom:theme", showChoice);
    showChoice();

    // ── 3. BLUETOOTH SCREEN SCANNER UI ──
    const scanBtn = document.getElementById("scan-btn");
    const scanSpinner = document.getElementById("scan-spinner");
    const el = window.uiEl;
    const deviceListUl = document.getElementById("device-list");

    const scanTimeout = document.getElementById("scan-timeout");
    if (scanTimeout) scanTimeout.value = window.SCAN_TIMEOUT_DEFAULT;

    // R42 §1: restore the persisted scan timeout/limit into the inputs —
    // they were saved on every change/scan but never read back, so the
    // template defaults reappeared each session.
    function restoreScanSettings() {
        window.pywebview?.api?.get_scan_settings?.().then(json => {
            try {
                const s = JSON.parse(json);
                const t = document.getElementById("scan-timeout");
                const l = document.getElementById("scan-limit");
                if (t && Number.isFinite(s.timeout)) t.value = s.timeout;
                if (l && Number.isFinite(s.limit)) l.value = s.limit;
            } catch (e) { /* keep template defaults */ }
        });
    }
    if (window.pywebview) restoreScanSettings();
    else window.addEventListener("pywebviewready", restoreScanSettings);

    function loadAppVersion() {
        const api = window.pywebview?.api;
        if (!api?.get_versions) return;
        Promise.resolve(api.get_versions())
            .then(raw => { try { window.renderVersions(typeof raw === "string" ? JSON.parse(raw) : raw); } catch (_) {} })
            .catch(() => {});
    }
    if (window.pywebview) loadAppVersion();
    else window.addEventListener("pywebviewready", loadAppVersion);

    // Persist scan timeout / limit values on change
    ["scan-timeout", "scan-limit"].forEach(id => {
        const el = document.getElementById(id);
        if (el) {
            el.addEventListener("change", () => {
                const t = parseInt(document.getElementById("scan-timeout")?.value) || window.SCAN_TIMEOUT_DEFAULT;
                const l = parseInt(document.getElementById("scan-limit")?.value);
                if (window.pywebview && window.pywebview.api && window.pywebview.api.save_scan_settings) {
                    window.pywebview.api.save_scan_settings(t, isNaN(l) ? 0 : l);
                }
            });
        }
    });

    // The scan's outcome, said where the scan lives (#scan-result). A scan
    // the user asked for ALSO toasts; the app's own startup scan does not --
    // it was nobody's gesture, and its toast landed on whatever screen was
    // open ("Scan failed (device backend unavailable)" over the Hot tab).
    // Alarm is for faults, in context (UI rule 4).
    function sayScan(text, kind, opts) {
        const el = document.getElementById("scan-result");
        if (el) {
            el.textContent = text;
            el.dataset.kind = kind;
        }
        if (!opts?.auto) window.showToast(text, kind);
    }

    window.runBleScan = function(opts) {
        if (!(opts && typeof opts === "object" && "auto" in opts)) opts = { auto: false };
        const timeout = parseInt(document.getElementById("scan-timeout")?.value) || window.SCAN_TIMEOUT_DEFAULT;
        const limit = parseInt(document.getElementById("scan-limit")?.value) || 0;

        if (scanSpinner) scanSpinner.style.display = "inline-block";
        if (scanBtn) scanBtn.disabled = true;
        window.setScanning?.(true);
        // Close THIS scan; the spinner and button come back only when no other
        // scan is still running (scans overlap: setScanning counts them).
        // Once only: a throw in the .then handler lands in .catch, which ends
        // the scan again, and a second close would end ANOTHER scan's count.
        let ended = false;
        const endScan = () => {
            if (ended) return;
            ended = true;
            window.setScanning?.(false);
            if (window.scansInFlight?.() > 0) return;
            if (scanSpinner) scanSpinner.style.display = "none";
            if (scanBtn) scanBtn.disabled = false;
        };

        if (window.pywebview && window.pywebview.api) {
            window.pywebview.api.scan_devices(timeout, limit)
                .then(devicesJson => {
                    endScan();

                    const devices = JSON.parse(devicesJson);
                    // R46 #5: merge (don't replace) so a device busy streaming a
                    // live widget — connected, hence not advertising, hence missed
                    // by this scan — stays selectable.
                    const merged = window.mergeDiscoveredDevices
                        ? window.mergeDiscoveredDevices(devices) : devices;
                    populateDeviceSelectors(merged);
                    sayScan(`✓ Found ${devices.length} screen${devices.length === 1 ? "" : "s"}`, "success", opts);
                    window.renderArrangerCanvas();
                    if (window.renderDeviceDots) window.renderDeviceDots();
                    if (window.refreshKnownDevices) window.refreshKnownDevices();
                })
                .catch(err => {
                    // The scan runs in the daemon, which can die mid-scan (e.g. a
                    // native BLE/CoreBluetooth crash on some Python builds). Don't
                    // leave the spinner stuck — re-enable + surface the error.
                    endScan();
                    const why = (err && err.message) ? err.message : "the background service did not answer";
                    sayScan(`✗ Scan failed: ${why}`, "error", opts);
                    console.error("scan_devices failed:", err);
                });
        } else {
            endScan();
            sayScan("✗ Scan failed: the app's bridge is not available", "error", opts);
        }
    }

    if (scanBtn) {
        scanBtn.addEventListener("click", window.runBleScan);
    }

    function populateDeviceSelectors(devices) {
        if (deviceListUl) {
            deviceListUl.innerHTML = "";
            if (devices.length === 0) {
                deviceListUl.innerHTML = `<tr><td colspan="4" class="empty-list">No BLE screens found.</td></tr>`;
            } else {
                devices.forEach(d => {
                    const color = window.deviceColor(d.address);
                    // Size and speaker as the daemon reports them (P5.1); a
                    // panel it has not described yet reads as unknown.
                    const px = window.panelPixels(d.address);
                    const spk = window.panelHasSpeaker(d.address);
                    const dot = el("span", "device-accent-dot", null,
                        { style: `background:${color}; box-shadow:0 0 6px ${color}; width:8px; height:8px; border-radius:50%; display:inline-block;` });
                    const tr = el("tr", "", [
                        el("td", "", el("div", "", [dot, el("span", "", d.name)], { style: "display:flex; align-items:center; gap:8px;" })),
                        el("td", "", el("span", "device-mac", d.address)),
                        el("td", "", px ? `${px}x${px}` : "–"),
                        el("td", "", spk === null ? "–" : (spk ? "Yes" : "No")),
                    ], { style: "cursor: pointer;" });
                    tr.addEventListener("click", () => {
                        window.connectDevice(d.name, d.address);
                    });
                    deviceListUl.appendChild(tr);
                });
            }
        }
        window.updateDeviceSelectorDropdown();
    }
    window.populateDeviceSelectors = populateDeviceSelectors;

    // ── 4. Wi-Fi (LAN) DEVICES MANAGER ──
    window.loadLanDevices = function() {
        if (window.pywebview && window.pywebview.api) {
            window.pywebview.api.load_lan_devices()
                .then(json => {
                    try {
                        const saved = JSON.parse(json);
                        // A row that names no address is listed, so it can be deleted, and offered nowhere.
                        window.DivoomState.registeredLanDevices = saved.filter(d => !d.unusable);
                        renderLanDevicesList(saved);
                        window.updateDeviceSelectorDropdown();
                        window.updateSyncTargetList?.();
                    } catch(e) {
                        window.DivoomState.registeredLanDevices = [];
                    }
                });
        }
    }

    function renderLanDevicesList(saved) {
        const tbody = document.getElementById("lan-device-list");
        if (!tbody) return;
        tbody.innerHTML = "";
        if (saved.length === 0) {
            tbody.innerHTML = '<tr><td colspan="5" class="empty-list">No Wi-Fi screens registered.</td></tr>';
            return;
        }
        saved.forEach(d => {
            const px = window.panelPixels(`LAN:${d.ip}`);
            const connectCell = el("td", "lan-connect-cell", ` ${d.ip}`,
                { style: `font-weight:600;${d.unusable ? "" : " cursor:pointer;"}` });
            const deleteBtn = el("button", "glow-btn compact delete-lan-btn", "Delete",
                { style: "margin:0; background:rgba(255, 68, 68, 0.15); border-color:#ef4444; color:#ef4444; padding: 4px 8px; font-size: 11px;" });
            const tr = el("tr", "", [
                connectCell,
                el("td", "", d.unusable ? "Not an IPv4 address" : d.token_saved ? "Token saved" : "No token"),
                el("td", "", px ? `${px}x${px}` : "–"),
                el("td", "", "—"),
                el("td", "", deleteBtn),
            ]);
            if (!d.unusable) connectCell.addEventListener("click", () => {
                window.connectDevice(`Local Network: ${d.ip}`, `LAN:${d.ip}`);
            });
            deleteBtn.addEventListener("click", (e) => {
                e.stopPropagation();
                if (window.pywebview && window.pywebview.api) {
                    window.pywebview.api.delete_lan_device(d.ip)
                        .then(ok => {
                            if (ok) {
                                window.showToast("Deleted Wi-Fi device", "success");
                                window.loadLanDevices();
                            } else {
                                window.showToast(`${d.ip} was not deleted: ${FILE_NOT_WRITTEN}`, "error");
                            }
                        });
                }
            });
            tbody.appendChild(tr);
        });
    }

    // The one way a saved Wi-Fi panel cannot be changed (`presets_manager.py`).
    const FILE_NOT_WRITTEN = "the settings file could not be written. Try again.";

    // What `add_lan_device` answers when it saved: the toast, its kind, the line
    // under the fields and its colour. A new token is only saved here: a panel
    // that is linked goes on with the old one until it connects again.
    const LAN_SAVED = {
        added: ip => [`Added Wi-Fi device: ${ip}`, "success", "Device registered successfully.", " success"],
        corrected: ip => [`New token saved for ${ip}`, "success", "Token saved. It is used from the next connect.", " success"],
        kept: ip => [`${ip} is already registered`, "info", "Already registered. Nothing was changed.", ""],
    };

    const addLanBtn = document.getElementById("add-lan-btn");
    if (addLanBtn) {
        addLanBtn.addEventListener("click", () => {
            const ipInput = document.getElementById("lan-ip-input");
            const tokenInput = document.getElementById("lan-token-input");
            const probeResult = document.getElementById("lan-probe-result");
            
            const ip = (ipInput?.value || "").trim();
            const token = parseInt(tokenInput?.value || "0");
            if (!ip) { window.showToast("Enter an IP Address", "error"); return; }
            
            if (probeResult) { probeResult.textContent = "Connecting..."; probeResult.className = "lan-probe-result"; }
            
            if (window.pywebview && window.pywebview.api) {
                window.pywebview.api.add_lan_device(ip, token)
                    .then(done => {
                        if (done) {
                            const [toast, kind, line, look] = LAN_SAVED[done](ip);
                            window.showToast(toast, kind);
                            if (probeResult) { probeResult.textContent = line; probeResult.className = `lan-probe-result${look}`; }
                            if (ipInput) ipInput.value = "";
                            if (tokenInput) tokenInput.value = "0";
                            window.loadLanDevices();
                        } else {
                            window.pywebview.api.get_last_lan_error()
                                .then(why => window.showToast(`${ip} was not saved: ${why}`, "error"));
                            window.loadStoreNotes();
                            if (probeResult) { probeResult.textContent = "Could not register device."; probeResult.className = "lan-probe-result error"; }
                        }
                    });
            }
        });
    }

    // R32: the transport-status polling panel was removed along with the
    // bottom-right corner indicator pill (its only consumer). The per-device
    // dots below the sidebar preview convey device/transport state now.

    // ── 6. CLOUD CREDENTIALS ──
    const saveCredsBtn = document.getElementById("save-creds-btn");
    if (saveCredsBtn) {
        saveCredsBtn.addEventListener("click", () => {
            const email = document.getElementById("settings-email").value.trim();
            const pwd = document.getElementById("settings-password").value.trim();

            if (!email || !pwd) {
                window.showToast("Email and Password are required!", "error");
                return;
            }

            window.showToast("Saving cloud credentials...", "info");
            if (window.pywebview && window.pywebview.api) {
                window.pywebview.api.save_credentials(email, pwd)
                    .then(res => {
                        if (res) {
                            window.showToast("Credentials configured & login cache generated!", "success");
                            window.renderCloudStatus("connected", { cloud_email: email });
                            window.refreshCloudStatus();
                        } else {
                            window.showToast("Authentication failed. Please verify credentials.", "error");
                            window.renderCloudStatus("failed");
                        }
                    });
            }
        });
    }

    // ── 7. BACKUP & RESTORE WIRING ──
    const exportSettingsBtn = document.getElementById("export-settings-btn");
    const importSettingsBtn = document.getElementById("import-settings-btn");

    if (exportSettingsBtn) {
        exportSettingsBtn.addEventListener("click", () => {
            if (window.pywebview && window.pywebview.api) {
                window.pywebview.api.export_settings_dialog().then(ok => {
                    if (ok) {
                        window.showToast("Settings exported successfully!", "success");
                    }
                });
            }
        });
    }

    if (importSettingsBtn) {
        importSettingsBtn.addEventListener("click", () => {
            if (window.pywebview && window.pywebview.api) {
                window.pywebview.api.import_settings_dialog().then(ok => {
                    if (ok) {
                        window.showToast("Settings imported successfully! Reloading...", "success");
                        setTimeout(() => {
                            window.location.reload();
                        }, 1500);
                    }
                });
            }
        });
    }

    // A settings file that was damaged and kept, or that cannot be read: its
    // name and what became of it, for as long as that is so.
    window.loadStoreNotes = function() {
        const line = document.getElementById("store-notes");
        const api = window.pywebview && window.pywebview.api;
        if (!line || !api || !api.store_notes) return;
        api.store_notes().then(json => {
            const notes = JSON.parse(json);
            line.textContent = notes.join("\n");
            line.hidden = notes.length === 0;
        });
    };

    // Initializers on mount after small delays
    setTimeout(window.loadLanDevices, 1200);
    setTimeout(window.loadStoreNotes, 1200);
});
