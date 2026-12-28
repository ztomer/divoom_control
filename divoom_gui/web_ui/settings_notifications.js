/* settings_notifications.js — macOS Notification Center Mirroring & MCP Server toggles */

// Does this status/reply mean the daemon cannot read the Notification Center
// database -- i.e. it needs Full Disk Access? Decided by the daemon's stable
// `error_code` (P3.2), never by the prose: this used to look for the retired
// Python daemon's "PermissionError"/"sqlite3.OperationalError" text, which the
// Rust daemon never produces, so the prompt below could not fire.
window.macNotifNeedsPermission = function(s) {
    return !!s && s.error_code === "notification_db_unreadable";
};

document.addEventListener("DOMContentLoaded", () => {
    function api() { return window.pywebview && window.pywebview.api; }
    function dev() { return !window.requireDevice || window.requireDevice(); }
    // A setting of this app, kept in its settings file. One that was not written goes back to
    // what the file still says.
    function savedSetting(toggle, asked, ok, said) {
        if (!ok && toggle.checked === asked) toggle.checked = !asked;
        window.showToast(ok ? said : "The setting was not saved: the settings file could not be written. Try again.",
                         ok ? "success" : "error");
    }

    // ── R14 §3 — macOS notification mirroring (Settings → Devices card) ──
    const macToggle    = document.getElementById("macnotif-toggle");
    const macDetail    = document.getElementById("macnotif-detail");
    const macPill      = document.getElementById("macnotif-status-pill");
    const macRulesJson = document.getElementById("macnotif-rules-json");
    const macRulesSave = document.getElementById("macnotif-rules-save");
    const macRulesReset = document.getElementById("macnotif-rules-reset");
    const macRulesMsg  = document.getElementById("macnotif-rules-msg");
    const macRoutingPathEl = document.getElementById("macnotif-routing-path");

    let permissionsDialogShownThisSession = false;

    // The steps to let the daemon read the notifications. `program` is what the
    // daemon says macOS must list: its own app, inside Divoom.app, where the
    // list's file picker does not go by clicking, so its path is there to copy.
    window.showMacPermissionsDialog = function(program) {
        document.querySelectorAll(".arranger-popup.mac-permissions-popup").forEach(p => p.remove());

        const popup = document.createElement("div");
        popup.className = "arranger-popup mac-permissions-popup";
        popup.innerHTML = `
            <h3>Let divoomd read your notifications</h3>
            <p>Mirroring reads the Notification Center database. macOS lets only programs with Full Disk Access do that, and the one that reads it is <b>divoomd</b>, Divoom's background service.</p>
            <ol>
                <li>Open <b>System Settings</b>, then <b>Privacy &amp; Security</b>, then <b>Full Disk Access</b>.</li>
                <li>If <b>divoomd</b> is in the list, turn it on and go to step 4.</li>
                <li>If it is not, click <b>+</b>, press <b>Shift-Command-G</b>, paste this path and click <b>Open</b>:
                    <input id="mac-permissions-program" class="text-input text-mono-sm" type="text" readonly aria-label="Path of divoomd"></li>
                <li>Quit Divoom and its menu bar icon, open Divoom again, and turn mirroring on.</li>
            </ol>
            <div class="mac-permissions-actions">
                <button id="mac-permissions-close" class="glow-btn compact">Close</button>
            </div>
        `;
        document.body.appendChild(popup);
        const path = document.getElementById("mac-permissions-program");
        path.value = program || "divoomd";
        path.addEventListener("focus", () => path.select());
        document.getElementById("mac-permissions-close").addEventListener("click", () => popup.remove());
    };

    function setMacPill(state) {
        if (!macPill) return;
        macPill.textContent = state;
        if (state.toLowerCase().includes("error")) {
            macPill.dataset.state = "error";
        } else {
            macPill.dataset.state = state.toLowerCase();
        }
    }

    function renderMacNotifStatus(s) {
        if (!s) return;
        if (macRoutingPathEl && s.routing_path) macRoutingPathEl.textContent = s.routing_path;
        if (!s.platform_supported) {
            if (macToggle) { macToggle.disabled = true; macToggle.checked = false; }
            setMacPill("unsupported");
            if (macDetail) macDetail.textContent = "macOS notifications are only available on macOS.";
            return;
        }
        if (macToggle) macToggle.disabled = false;

        const isPermissionError = window.macNotifNeedsPermission(s);

        if (s.running) {
            setMacPill("running");
            if (macToggle) macToggle.checked = true;
        } else {
            if (isPermissionError) {
                setMacPill("Permission Error");
            } else {
                setMacPill(s.error ? "error" : "stopped");
            }
            if (macToggle) macToggle.checked = false;
        }

        if (isPermissionError) {
            if (macPill && !document.getElementById("macnotif-fix-permissions-btn")) {
                const fixBtn = document.createElement("button");
                fixBtn.id = "macnotif-fix-permissions-btn";
                fixBtn.className = "glow-btn compact";
                fixBtn.style.marginLeft = "10px";
                fixBtn.style.padding = "2px 8px";
                fixBtn.style.fontSize = "10px";
                fixBtn.style.background = "rgba(239,68,68,0.15)";
                fixBtn.style.borderColor = "rgba(239,68,68,0.3)";
                fixBtn.style.color = "#ef4444";
                fixBtn.textContent = "Fix Permissions...";
                fixBtn.addEventListener("click", (e) => {
                    e.preventDefault();
                    window.showMacPermissionsDialog(s.full_disk_access_for);
                });
                macPill.parentNode.appendChild(fixBtn);
            }
            
            if (!permissionsDialogShownThisSession) {
                permissionsDialogShownThisSession = true;
                window.showMacPermissionsDialog(s.full_disk_access_for);
            }
        } else {
            const fixBtn = document.getElementById("macnotif-fix-permissions-btn");
            if (fixBtn) fixBtn.remove();
        }

        const c = s.counters || { seen: 0, routed: 0, dropped: 0 };
        if (macDetail) {
            macDetail.textContent = [
                `status:    ${s.running ? "running" : (isPermissionError ? "divoomd needs Full Disk Access" : (s.error || "stopped"))}`,
                `db:        ${s.db_path || "(not found)"}`,
                `seen:      ${c.seen}`,
                `routed:    ${c.routed}`,
                `dropped:   ${c.dropped}`,
            ].join("\n");
        }
        if (macRulesJson && s.rules && !macRulesJson.dataset.dirty) {
            macRulesJson.value = JSON.stringify(s.rules, null, 2);
        }
    }

    function refreshMacNotifStatus() {
        const a = api();
        if (!a?.get_notification_listener_status) return;
        a.get_notification_listener_status().then(renderMacNotifStatus);
    }

    // The bridge is often not there yet at DOMContentLoaded (see syncLifecycleToggles).
    if (window.pywebview) refreshMacNotifStatus();
    else window.addEventListener("pywebviewready", refreshMacNotifStatus);
    // R59/event-driven: the daemon now broadcasts `notif_status` on every
    // monitor start/stop/error transition, so the 5s poll is gone. Keep the
    // one-shot probe above for the already-running monitor on first open.

    if (macToggle) {
        macToggle.addEventListener("change", async () => {
            const a = api();
            if (!a) return;
            try {
                if (macToggle.checked) {
                    const r = await a.start_notification_listener();
                    if (r && r.error) {
                        macToggle.checked = false;
                        const why = String(r.error).replace(/[.\s]+$/, "");
                        window.showToast(`Mirroring did not start: ${why}. ${window.macNotifNeedsPermission(r)
                            ? "Allow Full Disk Access, then turn it on again." : "Then turn it on again."}`, "error");
                        if (window.macNotifNeedsPermission(r)) {
                            window.showMacPermissionsDialog(r.full_disk_access_for);
                        }
                    }
                } else {
                    await a.stop_notification_listener();
                }
            } finally {
                refreshMacNotifStatus();
            }
        });
    }

    if (macRulesJson) {
        macRulesJson.addEventListener("input", () => {
            macRulesJson.dataset.dirty = "1";
            if (macRulesMsg) { macRulesMsg.textContent = "unsaved changes"; macRulesMsg.dataset.state = "warn"; }
        });
    }

    if (macRulesSave) {
        macRulesSave.addEventListener("click", async () => {
            const a = api();
            if (!a?.save_notification_routing) return;
            const r = await a.save_notification_routing(macRulesJson.value || "[]");
            if (r.error) {
                if (macRulesMsg) { macRulesMsg.textContent = r.error; macRulesMsg.dataset.state = "error"; }
                return;
            }
            delete macRulesJson.dataset.dirty;
            macRulesJson.value = JSON.stringify(r.rules, null, 2);
            if (macRulesMsg) { macRulesMsg.textContent = "saved"; macRulesMsg.dataset.state = "ok"; }
        });
    }

    if (macRulesReset) {
        macRulesReset.addEventListener("click", async () => {
            const a = api();
            if (!a?.save_notification_routing) return;
            // Pass an empty list to revert to DEFAULT_ROUTING.
            const r = await a.save_notification_routing("[]");
            if (r.error) {
                if (macRulesMsg) { macRulesMsg.textContent = r.error; macRulesMsg.dataset.state = "error"; }
                return;
            }
            delete macRulesJson.dataset.dirty;
            macRulesJson.value = JSON.stringify(r.rules, null, 2);
            if (macRulesMsg) { macRulesMsg.textContent = "reset to defaults"; macRulesMsg.dataset.state = "ok"; }
        });
    }

    // ── R15 §5: MCP server toggle ────────────────────────────────
    // R40 §9: keep-daemon-alive toggle (Connectivity → Background agent).
    const keepDaemonToggle = document.getElementById("keep-daemon-toggle");
    if (keepDaemonToggle) {
        keepDaemonToggle.addEventListener("change", () => {
            const asked = keepDaemonToggle.checked;
            api()?.set_keep_daemon_alive?.(asked).then(ok => {
                savedSetting(keepDaemonToggle, asked, ok, asked
                    ? "Menu bar will stay running after quit" : "Menu bar will close with the dashboard");
            });
        });
    }

    // Quit-menu-bar-on-exit toggle (Connectivity → Quit menu bar with dashboard).
    const quitMenubarToggle = document.getElementById("quit-menubar-toggle");
    if (quitMenubarToggle) {
        quitMenubarToggle.addEventListener("change", () => {
            const asked = quitMenubarToggle.checked;
            api()?.set_quit_menubar_on_exit?.(asked).then(ok => {
                savedSetting(quitMenubarToggle, asked, ok, asked
                    ? "Menu bar will quit with the dashboard" : "Menu bar will keep running (relaunch from tray)");
            });
        });
    }

    // Reflect the PERSISTED lifecycle-flag values into the toggles. This must wait
    // for the pywebview API to exist: at DOMContentLoaded `window.pywebview` is
    // often not injected yet, so a bare api() read was silently skipped and a
    // true-valued flag (e.g. quit_menubar_on_exit's default) showed as off — the
    // toggle kept its unchecked HTML default. Same guard as restoreScanSettings.
    function syncLifecycleToggles() {
        if (keepDaemonToggle)
            api()?.get_keep_daemon_alive?.().then(v => { keepDaemonToggle.checked = !!v; });
        if (quitMenubarToggle)
            api()?.get_quit_menubar_on_exit?.().then(v => { quitMenubarToggle.checked = !!v; });
    }
    if (window.pywebview) syncLifecycleToggles();
    else window.addEventListener("pywebviewready", syncLifecycleToggles);

    const mcpToggle = document.getElementById("mcp-toggle");
    const mcpStatusDetail = document.getElementById("mcp-status-detail");
    const mcpLog = document.getElementById("mcp-log");

    function renderMcpStatus(s) {
        if (!s) return;
        const running = !!s.running;
        if (mcpToggle) mcpToggle.checked = running;
        if (mcpStatusDetail) {
            mcpStatusDetail.textContent = running
                ? (s.pid ? `PID: ${s.pid}  mac: ${s.mac || "--"}` : "running")
                : "stopped";
        }
        if (mcpLog) {
            const lines = Array.isArray(s.last_log_lines) ? s.last_log_lines : [];
            mcpLog.textContent = lines.length ? lines.join("\n") : "No log entries yet.";
        }
    }

    function refreshMcpStatus() {
        if (!api()?.mcp_server_status) return;
        Promise.resolve(api().mcp_server_status()).then(s => renderMcpStatus(s));
    }

    if (mcpToggle) {
        mcpToggle.addEventListener("change", () => {
            if (mcpToggle.checked) {
                if (!api()?.start_mcp_server) return;
                mcpToggle.disabled = true;
                Promise.resolve(api().start_mcp_server("")).then(s => {
                    mcpToggle.disabled = false;
                    renderMcpStatus(s);
                });
            } else {
                if (!api()?.stop_mcp_server) return;
                mcpToggle.disabled = true;
                Promise.resolve(api().stop_mcp_server()).then(s => {
                    mcpToggle.disabled = false;
                    renderMcpStatus(s);
                });
            }
        });
    }

    // Refresh status on tab activation.
    window.addEventListener("tab-changed", (e) => {
        if (e.detail && e.detail.tab === "settings") {
            refreshMcpStatus();
        }
    });

    refreshMcpStatus();
});
