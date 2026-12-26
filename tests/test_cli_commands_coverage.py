"""
Coverage-focused unit tests for divoom_lib/cli_commands.py.

Scope: this file only. Every touchpoint that would normally open BLE or hit
the cloud/daemon is mocked — no real hardware/network calls are made here
(see docs/PLANNING_ROUND61.md item 1 + AGENTS.md hardware-in-loop notes).

Conventions follow tests/test_cli.py: build real argparse.Namespace objects
via ``cli_module.build_parser().parse_args([...])`` where practical, and a
lightweight ``FakeDivoom`` double for the command handlers that need a
connected device.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from divoom_lib import cli_commands
from divoom_lib import cli_device_verbs
from tests.support.cli_common import _parse


class FakeDivoom:
    """Shape-compatible stand-in for a connected ``Divoom`` instance, wired
    with AsyncMock namespaces for every sub-API the setter commands touch."""

    def __init__(self) -> None:
        self.capabilities = MagicMock()
        self.capabilities.has_fm = True
        self.capabilities.has_alarm = True
        self.capabilities.has_weather = True
        self.music = MagicMock()
        self.music.set_volume = AsyncMock(return_value=True)
        self.device = MagicMock()
        self.device.set_brightness = AsyncMock(return_value=True)
        self.radio = MagicMock()
        self.radio.set_radio_frequency = AsyncMock(return_value=True)
        self.alarm = MagicMock()
        self.alarm.set_alarm = AsyncMock(return_value=True)
        self.display = MagicMock()
        self.display.show_image = AsyncMock(return_value=True)
        self.disconnect = AsyncMock()


# ── _print helper: direct branch coverage ──────────────────────────────


def test_print_scalar_as_json(capsys) -> None:
    cli_commands._print("hello", as_json=True)
    out = json.loads(capsys.readouterr().out)
    assert out == {"result": "hello"}


def test_print_list_non_json(capsys) -> None:
    cli_commands._print(["a", "b"], as_json=False)
    assert capsys.readouterr().out.splitlines() == ["a", "b"]


def test_print_dict_non_json(capsys) -> None:
    cli_commands._print({"x": 1, "y": 2}, as_json=False)
    out = capsys.readouterr().out
    assert "x: 1" in out
    assert "y: 2" in out


# ── resolve_target_mac ──────────────────────────────────────────────────


class _FakeClient:
    """The daemon as the CLI sees it (2026-09-12: the CLI is a daemon client;
    it used to open BLE itself through the bleak facade)."""

    def __init__(self, *, status=None, per_mac=None, scan=None, connect=None):
        self.status = status or {"success": True, "connected": False, "mac": None, "devices": []}
        self.per_mac = per_mac or {}
        self.scan_reply = scan or {"success": True, "devices": []}
        self.connect_reply = connect or {"success": True, "connected": True}
        self.calls = []

    def device_status(self, mac=None):
        self.calls.append(("device_status", mac))
        if mac is not None:
            return self.per_mac.get(mac, {"success": True, "connected": False, "mac": mac})
        return self.status

    def scan(self, timeout=None, limit=None):
        self.calls.append(("scan", timeout))
        return self.scan_reply

    def connect_device(self, **kw):
        self.calls.append(("connect", kw.get("mac")))
        return self.connect_reply

    def device_call(self, method, args=None, kwargs=None, **kw):
        self.calls.append(("device_call", method, kw.get("mac")))
        return {"success": True, "result": True}


def _use_client(monkeypatch, client):
    # `_daemon_client` takes the parsed args now (it reads `--socket`), so the
    # stand-in accepts and ignores them. The `args` shape reaching it is
    # asserted by the `--socket` tests, not here.
    monkeypatch.setattr(cli_commands, "_daemon_client", lambda *a, **k: client)
    return client


async def test_resolve_target_mac_explicit_mac_connects_through_the_daemon(monkeypatch) -> None:
    client = _use_client(monkeypatch, _FakeClient())
    ns = SimpleNamespace(command="set-volume", mac="AA:BB", timeout=1.0, device_type=None)
    mac = await cli_device_verbs.resolve_target_mac(ns)
    assert mac == "AA:BB"
    assert ("connect", "AA:BB") in client.calls, "not linked yet: the daemon connects it"
    assert ("scan", 1.0) not in client.calls, "an explicit mac never scans"


async def test_resolve_target_mac_uses_the_single_linked_panel(monkeypatch) -> None:
    client = _use_client(
        monkeypatch,
        _FakeClient(
            status={"success": True, "connected": True, "mac": "CC:DD", "devices": [{"mac": "CC:DD"}]},
            per_mac={"CC:DD": {"success": True, "connected": True, "mac": "CC:DD"}},
        ),
    )
    ns = SimpleNamespace(command="set-volume", mac=None, timeout=1.0, device_type=None)
    mac = await cli_device_verbs.resolve_target_mac(ns)
    assert mac == "CC:DD"
    assert not any(c[0] in ("scan", "connect") for c in client.calls)


async def test_resolve_target_mac_refuses_to_guess_between_several_panels(monkeypatch) -> None:
    _use_client(
        monkeypatch,
        _FakeClient(
            status={"success": True, "connected": True, "mac": None, "devices": [{"mac": "AA:AA"}, {"mac": "BB:BB"}]},
        ),
    )
    ns = SimpleNamespace(command="set-volume", mac=None, timeout=1.0, device_type=None)
    with pytest.raises(SystemExit) as exc:
        await cli_device_verbs.resolve_target_mac(ns)
    assert exc.value.code == 2


async def test_resolve_target_mac_scans_through_the_daemon_when_nothing_is_linked(monkeypatch) -> None:
    client = _use_client(
        monkeypatch,
        _FakeClient(
            scan={"success": True, "devices": [{"address": "EE:FF", "name": "Pixoo"}]},
        ),
    )
    ns = SimpleNamespace(command="set-volume", mac=None, timeout=2.5, device_type=None)
    mac = await cli_device_verbs.resolve_target_mac(ns)
    assert mac == "EE:FF"
    assert ("scan", 2.5) in client.calls and ("connect", "EE:FF") in client.calls


async def test_resolve_target_mac_errors_when_no_devices_found(monkeypatch) -> None:
    _use_client(monkeypatch, _FakeClient())
    ns = SimpleNamespace(command="set-volume", mac=None, timeout=0.1, device_type=None)
    with pytest.raises(SystemExit) as exc:
        await cli_device_verbs.resolve_target_mac(ns)
    assert exc.value.code == 1


def test_no_daemon_is_a_refusal_not_a_spawn(monkeypatch) -> None:
    # A shell-spawned daemon has no Bluetooth grant and dies on its first
    # scan, so the CLI attaches to a running one or says what to start.
    import divoom_client.daemon_client as dc

    seen = {}

    def fake_ensure(*a, **kw):
        seen.update(kw)
        return None

    monkeypatch.setattr(dc, "ensure_daemon", fake_ensure)
    with pytest.raises(SystemExit) as exc:
        cli_commands._daemon_client()
    assert exc.value.code == 3
    assert seen.get("spawn") is False


# ── cmd_scan ─────────────────────────────────────────────────────────────


async def test_cmd_scan_prints_results(monkeypatch, capsys) -> None:
    _use_client(
        monkeypatch, _FakeClient(scan={"success": True, "devices": [{"address": "AA:BB:CC:DD:EE:FF", "name": "Pixoo"}]})
    )
    rc = await cli_commands.cmd_scan(_parse("scan"))
    assert rc == 0
    assert "AA:BB:CC:DD:EE:FF  Pixoo" in capsys.readouterr().out


async def test_cmd_scan_no_devices_found(monkeypatch, capsys) -> None:
    _use_client(monkeypatch, _FakeClient())
    rc = await cli_commands.cmd_scan(_parse("scan"))
    assert rc == 0
    assert "no Divoom devices found" in capsys.readouterr().out


async def test_a_refused_scan_is_an_error_not_an_empty_list(monkeypatch, capsys) -> None:
    # Live 2026-09-12: the GUI's own scan was running, the daemon answered
    # "scan already in progress", and the CLI printed "(no Divoom devices
    # found)". A refusal must read as a refusal, on every scan path.
    _use_client(monkeypatch, _FakeClient(scan={"success": False, "error": "scan already in progress"}))
    with pytest.raises(SystemExit) as exc:
        await cli_commands.cmd_scan(_parse("scan"))
    assert exc.value.code == 1
    assert "scan already in progress" in capsys.readouterr().err
    ns = SimpleNamespace(command="set-volume", mac=None, timeout=1.0, device_type=None)
    with pytest.raises(SystemExit) as exc:
        await cli_device_verbs.resolve_target_mac(ns)
    assert exc.value.code == 1
    assert "scan already in progress" in capsys.readouterr().err


async def test_cmd_select_makes_a_panel_active_through_the_daemon(monkeypatch, capsys) -> None:
    client = _use_client(monkeypatch, _FakeClient())
    client.select_device = lambda mac: client.calls.append(("select", mac)) or {"success": True, "selected": mac}
    rc = await cli_commands.cmd_select(_parse("select", "--mac", "AA:BB"))
    assert rc == 0
    assert ("select", "AA:BB") in client.calls
    assert "active panel: AA:BB" in capsys.readouterr().out
    with pytest.raises(SystemExit) as exc:
        await cli_commands.cmd_select(_parse("select"))
    assert exc.value.code == 2


async def test_cmd_scan_json(monkeypatch, capsys) -> None:
    _use_client(
        monkeypatch, _FakeClient(scan={"success": True, "devices": [{"address": "AA:BB:CC:DD:EE:FF", "name": "Pixoo"}]})
    )
    rc = await cli_commands.cmd_scan(_parse("scan", "--json"))
    assert rc == 0
    assert json.loads(capsys.readouterr().out) == [{"address": "AA:BB:CC:DD:EE:FF", "name": "Pixoo"}]


# ── cmd_capabilities: the DAEMON's description ──────────────────────────


async def test_cmd_capabilities_prints_the_daemons_description(monkeypatch, capsys) -> None:
    """P3.4: what a panel IS comes from the daemon -- its model, its size, its
    chassis, the features the vendor app enables for it and the screens it
    offers. The CLI used to print a table of its own."""
    client = _use_client(
        monkeypatch,
        _FakeClient(
            status={
                "success": True,
                "connected": True,
                "mac": "AA:BB:CC:DD:EE:FF",
                "devices": [{"mac": "AA:BB:CC:DD:EE:FF"}],
            },
            per_mac={
                "AA:BB:CC:DD:EE:FF": {
                    "success": True,
                    "connected": True,
                    "mac": "AA:BB:CC:DD:EE:FF",
                    "model": "DITOO",
                    "model_source": "name",
                    "width": 16,
                    "height": 16,
                    "chassis": {"family": "ditoo", "w_mm": 90.0, "h_mm": 114.0, "screen_mm": 64.0},
                    "features": {
                        "speaker": True,
                        "sd_card": True,
                        "radio": False,
                        "mic": True,
                        "clock_style": "ClockNormal16",
                    },
                    "screens": ["design", "alarm", "weather"],
                }
            },
        ),
    )

    async def fake_resolve(args):
        return "AA:BB:CC:DD:EE:FF"

    monkeypatch.setattr(cli_device_verbs, "resolve_target_mac", fake_resolve)
    rc = await cli_device_verbs.cmd_capabilities(_parse("capabilities"))
    assert rc == 0
    out = capsys.readouterr().out
    assert "DITOO" in out, out
    assert "ditoo" in out, out
    assert "radio" in out and "False" in out, out
    assert "weather" in out, out


async def test_cmd_capabilities_says_unknown_of_a_model_nobody_knows(monkeypatch, capsys) -> None:
    """DV.PANELREGISTRY: it named a source, "default", for a size that was a guess."""
    unknown = {"success": True, "model": None, "model_source": "unknown", "width": None, "height": None}
    _use_client(monkeypatch, _FakeClient(status=unknown, per_mac={"PX": unknown}))

    async def fake_resolve(args):
        return "PX"

    monkeypatch.setattr(cli_device_verbs, "resolve_target_mac", fake_resolve)
    assert await cli_device_verbs.cmd_capabilities(_parse("capabilities")) == 0
    lines = [line.split() for line in capsys.readouterr().out.splitlines()]
    assert ["model:", "unknown"] in lines and ["size:", "unknown"] in lines, lines
