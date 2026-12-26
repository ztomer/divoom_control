#!/usr/bin/env python3
"""
divoom-control CLI — command-line interface for the divoom_lib.

Usage:
    divoom-control scan [--timeout SECONDS]
    divoom-control capabilities [--mac AA:BB:CC:DD:EE:FF]
    divoom-control set-volume N  [--mac ...]
    divoom-control set-brightness N [--mac ...]
    divoom-control set-model [NAME|--forget] [--mac ...]   (which model a panel is; no NAME lists them)
    divoom-control set-radio FREQ  [--mac ...]   (e.g. 875 = 87.5 MHz)
    divoom-control set-alarm HH:MM [--mac ...]
    divoom-control push-image PATH  [--mac ...]
    divoom-control push-gif PATH    [--mac ...]
    divoom-control pair --mac ... --type TivooMax
    divoom-control identify
    divoom-control preview [--json|--widget] [--out DIR] [--mac ...]   (read-only)

A thin wrapper over the lib — it does connect / disconnect + one operation,
then exits. The goal is to be scriptable from cron, the menubar, or
shell pipelines. Use the GUI for interactive use.

Design notes:
- No argparse tree that requires every command to be registered; the
  top-level dispatcher does the routing. New commands are easy to add.
- All commands log to stderr; results print to stdout (so they can be piped).
- Exit codes: 0 = success, 1 = runtime error, 2 = usage error.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path
from typing import Any, Awaitable, Callable

# ── Argument parsing ───────────────────────────────────────────────────


def _shared_flags(*, defaults: bool) -> argparse.ArgumentParser:
    """The flags every verb accepts, before or after the subcommand.

    Built twice. The top-level copy carries the defaults; the copy attached to
    each subparser carries NONE (`argparse.SUPPRESS`): a subparser writes its
    defaults over the namespace, so with defaults of its own it reset a flag
    given BEFORE the subcommand -- `divoom-control --mac X select` failed with
    "--mac is required" (D.CLIMAC). Suppressed, the subcommand writes only
    what it was actually given, in either position.
    """

    def d(value):
        return value if defaults else argparse.SUPPRESS

    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--mac", default=d(None), help="Target device MAC (default: first discovered).")
    shared.add_argument(
        "--socket",
        default=d(None),
        help="Daemon Unix socket to talk to (default: /tmp/divoom.sock). "
        "Needed to reach a dev daemon on its own path; the "
        "device verbs had no way to say this before.",
    )
    shared.add_argument("--timeout", type=float, default=d(10.0), help="BLE scan timeout in seconds (default: 10).")
    shared.add_argument(
        "--type", dest="device_type", default=d(None), help="Explicit device_type (overrides registry)."
    )
    shared.add_argument(
        "--json", action="store_true", default=d(False), help="Output JSON instead of human-readable text."
    )
    shared.add_argument("--verbose", "-v", action="store_true", default=d(False), help="Verbose logging.")
    return shared


def build_parser() -> argparse.ArgumentParser:
    # The shared flags are accepted before or after the subcommand; see
    # `_shared_flags` for why the subcommands get a copy without defaults.
    shared = _shared_flags(defaults=False)

    p = argparse.ArgumentParser(
        prog="divoom-control",
        description="Command-line interface for the divoom_lib.",
        parents=[_shared_flags(defaults=True)],
    )
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("scan", parents=[shared], help="Scan for nearby Divoom devices.")
    sub.add_parser("capabilities", parents=[shared], help="Print the active device's capabilities.")
    sub.add_parser(
        "select",
        parents=[shared],
        help="Make --mac the ACTIVE panel for every client (bench, menubar, mac-less commands).",
    )
    sub.add_parser(
        "identify", parents=[shared], help="Print raw BLE manufacturer_data for a new device, for fingerprinting."
    )

    # SETTERS (require a value)
    p_vol = sub.add_parser("set-volume", parents=[shared], help="Set volume (0-15).")
    p_vol.add_argument("value", type=int)

    p_bri = sub.add_parser("set-brightness", parents=[shared], help="Set brightness (0-100).")
    p_bri.add_argument("value", type=int)

    p_model = sub.add_parser(
        "set-model", parents=[shared], help="Say which model a panel is; without NAME, list the models."
    )
    p_model.add_argument("name", nargs="?", metavar="NAME", help='As the list names it, e.g. "Pixoo64".')
    p_model.add_argument("--forget", action="store_true", help="Take the answer back: its name decides again.")

    p_fm = sub.add_parser("set-radio", parents=[shared], help="Set FM frequency (MHz × 10, e.g. 875 = 87.5).")
    p_fm.add_argument("freq_x10", type=int)

    p_al = sub.add_parser("set-alarm", parents=[shared], help="Set a one-shot alarm at HH:MM.")
    p_al.add_argument("time", help="HH:MM (24h)")

    p_wx = sub.add_parser(
        "set-temperature", parents=[shared], help="Set the device's weather channel (temperature + icon)."
    )
    p_wx.add_argument("temperature", type=int, help="Temperature in Celsius (range: -127..128).")
    p_wx.add_argument(
        "--weather",
        default="clear",
        choices=["clear", "cloudy", "thunderstorm", "rain", "snow", "fog"],
        help="Weather condition (default: clear).",
    )

    p_img = sub.add_parser("push-image", parents=[shared], help="Push a local image to the device.")
    p_img.add_argument("path", type=Path)

    p_gif = sub.add_parser("push-gif", parents=[shared], help="Push a local animated GIF.")
    p_gif.add_argument("path", type=Path)

    # READ-ONLY (WG.5a): what each panel shows, as the daemon last drew it.
    p_prev = sub.add_parser(
        "preview", parents=[shared], help="Print what each panel is showing (read-only; --json, --out DIR)."
    )
    p_prev.add_argument("--out", default=None, help="Also write each frame to DIR/<id>.png|gif and report its path.")
    p_prev.add_argument(
        "--widget",
        action="store_true",
        help="Print the answer as a SpaceBarKit widget reading, one widget per panel (WG.5).",
    )

    # REGISTRY — pair reuses the shared --mac and --type, both required
    # at the handler level (see cmd_pair). Defining them again here would
    # conflict with the inherited definitions.
    sub.add_parser("pair", parents=[shared], help="Pair a MAC address with a device type (saves to registry).")

    # MCP server (R15 §5; R28 routes through the daemon): stdio JSON-RPC
    # server. It does NOT open its own BLE connection — the daemon is the
    # sole device owner, so the MCP server is a thin daemon client and
    # exposes its tools (docs/MCP_SERVER.md) to MCP-compatible clients (Claude Desktop, Cursor,
    # Cline, Continue, etc.).
    p_mcp = sub.add_parser(
        "mcp-server",
        parents=[shared],
        help="Start the MCP stdio JSON-RPC server (routes through the daemon).",
    )
    # --socket comes from `shared` now, so it works on every verb rather than
    # only this one. The auto-spawn note moved to the shared help text.
    # The tools that overwrite panel state the daemon cannot read back
    # (set_alarm, set_low_power, set_radio, set_screen_orientation) are
    # offered only when asked for; passed through to `divoomd mcp`.
    p_mcp.add_argument(
        "--allow-destructive",
        action="store_true",
        help="Also offer the MCP tools that overwrite panel state "
        "the daemon cannot read back (alarms, orientation, "
        "low-power mode, radio).",
    )
    p_mcp.add_argument(
        "--host",
        default=None,
        help="Connect to a remote daemon on this TCP host instead of the local socket (sets DIVOOM_DAEMON_HOST).",
    )
    p_mcp.add_argument("--port", type=int, default=9009, help="TCP port of the remote daemon (default 9009).")
    p_mcp.add_argument(
        "--token", default=None, help="Shared secret for a remote (TCP) daemon (falls back to DIVOOM_DAEMON_TOKEN)."
    )

    # Headless daemon (R16): owns the device + macOS notification routing and
    # serves status/notification events over a Unix socket. The GUI and menubar
    # are thin clients of it.
    p_daemon = sub.add_parser(
        "daemon",
        parents=[shared],
        help="Run the headless daemon (device + macOS notification routing + event socket).",
    )
    p_daemon.add_argument(
        "--host",
        default=None,
        help="Also listen on this TCP host (e.g. 0.0.0.0 for LAN). Requires --token or DIVOOM_DAEMON_TOKEN.",
    )
    p_daemon.add_argument("--port", type=int, default=9009, help="TCP port for the network listener (default 9009).")
    p_daemon.add_argument(
        "--token", default=None, help="Shared secret required for TCP clients (falls back to DIVOOM_DAEMON_TOKEN)."
    )

    # macOS menubar agent (R15 §6): native Cocoa status item that
    # connects to the daemon as a client. No BLE, no socket server.
    sub.add_parser(
        "menubar",
        parents=[shared],
        help="Launch the macOS menubar agent (connects to daemon).",
    )
    return p


# ── Helpers ───────────────────────────────────────────────────────────


from divoom_lib.cli_commands import (
    _err,
    _print,
    cmd_daemon,
    cmd_identify,
    cmd_mcp_server,
    cmd_menubar,
    cmd_pair,
    cmd_scan,
    cmd_select,
)

# The device verbs live in their own module (they act on a panel; the rest do
# not), and four of them are `divoomd` subcommands now.
from divoom_lib.cli_device_verbs import (
    cmd_capabilities,
    cmd_push_gif,
    cmd_push_image,
    cmd_set_alarm,
    cmd_set_brightness,
    cmd_set_model,
    cmd_set_radio,
    cmd_set_temperature,
    cmd_set_volume,
)


from divoom_lib.cli_preview import cmd_preview

# ── Dispatcher ────────────────────────────────────────────────────────


COMMANDS: dict[str, Callable[[argparse.Namespace], Awaitable[int]]] = {
    "scan": cmd_scan,
    "select": cmd_select,
    "capabilities": cmd_capabilities,
    "set-volume": cmd_set_volume,
    "set-brightness": cmd_set_brightness,
    "set-model": cmd_set_model,
    "set-radio": cmd_set_radio,
    "set-alarm": cmd_set_alarm,
    "set-temperature": cmd_set_temperature,
    "push-image": cmd_push_image,
    "push-gif": cmd_push_gif,
    "pair": cmd_pair,
    "identify": cmd_identify,
    "preview": cmd_preview,
    "mcp-server": cmd_mcp_server,
    "daemon": cmd_daemon,
    "menubar": cmd_menubar,
}


async def amain(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    handler = COMMANDS.get(args.command)
    if handler is None:
        parser.print_help()
        return 2
    import inspect

    if inspect.iscoroutinefunction(handler):
        return await handler(args)
    else:
        return handler(args)


def main() -> int:
    try:
        return asyncio.run(amain())
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
