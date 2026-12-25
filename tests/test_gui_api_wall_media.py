import json
import asyncio
import os
from unittest.mock import AsyncMock, MagicMock, patch
from pathlib import Path
import pytest

from tests.support.gui_api_base import GuiApiTestBase


class TestGuiApiWallMedia(GuiApiTestBase):
    def _fake_wall_client(self):
        """A fake daemon client for wall ops: wall_configure succeeds and
        device_call (target='wall') records the dotted method + returns True."""
        fake = MagicMock()
        fake.wall_configure.return_value = {"success": True, "wall": True}
        fake.device_status.return_value = {
            "success": True,
            "connected": False,
            "mac": None,
            "lan_ip": None,
            "wall": True,
        }
        fake.device_call.return_value = {"success": True, "result": True}
        return fake

    def test_wall_operations(self):
        """R17 P5: wall ops route through the daemon-owned wall via device_call
        (target='wall')."""
        fake = self._fake_wall_client()
        self.api._daemon_client = fake
        slots = {"AA:BB:CC:DD:EE:FF": {"x": 0, "y": 0, "size": 16, "width": 120, "height": 120}}
        self.api.update_wall_slots(json.dumps(slots))
        self.assertEqual(self.api.wall_slots, slots)

        # The bench's wall selector is the mac a wall write names (P5.6).
        self.assertTrue(self.api.set_solid_light("MatrixWall", "00FFCC", 100)["success"])
        fake.device_call.assert_called_with(
            "set_light", ["00FFCC", 100], {}, target="wall", blobs=None, token=None, mac=None
        )

        self.assertTrue(self.api.set_clock("MatrixWall", 3)["success"])
        # show_clock is called with clock=3 (kwargs)
        last = fake.device_call.call_args
        self.assertEqual(last.args[0], "show_clock")
        self.assertEqual(last.kwargs.get("target"), "wall")

    def test_vj_and_visualization_selectors(self):
        """2.c/2.d: VJ + EQ selectors dispatch to the daemon-owned wall."""
        fake = self._fake_wall_client()
        self.api._daemon_client = fake
        self.api.update_wall_slots(
            json.dumps({"AA:BB:CC:DD:EE:FF": {"x": 0, "y": 0, "size": 16, "width": 120, "height": 120}})
        )

        self.assertTrue(self.api.set_vj_effect("MatrixWall", 5)["success"])
        self.assertEqual(fake.device_call.call_args.args[0], "show_effects")

        self.assertTrue(self.api.set_visualization("MatrixWall", 3)["success"])
        self.assertEqual(fake.device_call.call_args.args[0], "show_visualization")

    def test_vj_visualization_no_target(self):
        """With no connected device and no wall, selectors fail gracefully (no raise)."""
        self.api.wall_slots = {}
        self.assertFalse(self.api.set_vj_effect("MatrixWall", 0)["success"])
        self.assertFalse(self.api.set_visualization("MatrixWall", 0)["success"])
        self.assertFalse(self.api.set_vj_effect(None, 0)["success"])

    def test_hot_channel_bridges_delegate(self):
        """4.c/4.d: the target bridge writes the app's SETTINGS (the one home
        for the device list) and the schedule bridge writes hotchannel.json."""
        cfg = {"enabled": False, "interval": 3600}
        with (
            patch("divoom_lib.settings_devices.set_registered", return_value=True) as mset,
            patch(
                "divoom_lib.settings_devices.registered_devices",
                return_value=[("a9fccb71-3d3d-4de3-c381-0de382cdc4aa", 18)],
            ),
            patch("divoom_lib.hotchannel_config.load_config", return_value=cfg),
            patch("divoom_lib.hotchannel_config.save_config", return_value=True) as msave,
        ):
            self.assertTrue(self.api.set_sync_targets(json.dumps(["AA", "BB"])))
            mset.assert_called_once_with(["AA", "BB"], {}, [])

            self.assertEqual(json.loads(self.api.get_hot_channel_config())["interval"], 3600)

            self.assertTrue(self.api.save_hot_channel_config(json.dumps({"enabled": True})))
            msave.assert_called_once()

            cands = json.loads(self.api.get_sync_candidates())
            sel = {c["address"]: c["selected"] for c in cands}
            self.assertTrue(sel.get("a9fccb71-3d3d-4de3-c381-0de382cdc4aa"))

    def test_ticker_preview_returns_data_url(self):
        """5.d: get_ticker_preview returns the daemon's frame as a PNG data URL.

        R70 P3.1: the seam is `render_widget`, not the GUI's own Yahoo fetch
        and PIL renderer.
        """
        import base64 as _b64

        client = MagicMock()
        client.render_widget.return_value = {
            "success": True,
            "kind": "stocks",
            "size": 32,
            "frame_rgb_b64": _b64.b64encode(bytes(32 * 32 * 3)).decode(),
            "symbol": "AAPL",
            "price": 100.0,
            "change": 1.0,
            "pct_change": 1.0,
        }
        with patch.object(type(self.api), "_client", lambda self: client):
            res = json.loads(self.api.get_ticker_preview("AA:00:00:00:00:01", "AAPL", 32))
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["size"], 32)
        self.assertEqual(res["price"], 100.0)
        self.assertTrue(res["preview"].startswith("data:image/png;base64,"))

    def test_apply_stock_ticker_no_target(self):
        """5.a: clear failure when the call names no panel (P5.7: it used to
        mean "the panel the bench selected last")."""
        import base64 as _b64

        self.api.wall_slots = {}
        client = MagicMock()
        client.render_widget.return_value = {
            "success": True,
            "kind": "stocks",
            "size": 16,
            "frame_rgb_b64": _b64.b64encode(bytes(16 * 16 * 3)).decode(),
            "symbol": "AAPL",
            "price": 1.0,
            "change": 0.0,
            "pct_change": 0.0,
        }
        with patch.object(type(self.api), "_client", lambda self: client):
            res = json.loads(self.api.apply_stock_ticker("", "AAPL"))
        self.assertFalse(res["success"])
        self.assertEqual(res["error"], "No panel selected")
        client.device_call.assert_not_called()

    def test_ticker_persistence(self):
        """5.e: tickers save/load, de-duped and upper-cased."""
        import tempfile, os
        from pathlib import Path as _P

        tmp = _P(tempfile.mkdtemp()) / "tickers.json"
        # Override the setUp-wide Path.exists=False so the read path works.
        with (
            patch.object(type(self.api), "_tickers_path", lambda self: tmp),
            patch("pathlib.Path.exists", return_value=True),
        ):
            self.assertTrue(self.api.set_tickers(json.dumps(["aapl", "AAPL", "btc-usd", ""])))
            self.assertEqual(json.loads(self.api.get_tickers()), ["AAPL", "BTC-USD"])

    def _sysmon_client(self, size=32, **overrides):
        """A daemon stub whose reply carries a correctly sized RGB frame.

        R70 P1.3: the widget asks `render_widget(kind="sysmon")` now, through
        the single `_widget_frame` funnel, so that is the seam stubbed here.
        The behaviour these tests assert is unchanged — only the command name
        moved. (A MagicMock answers ANY attribute, so leaving `sysmon` stubbed
        would have let the call through and returned a Mock where a dict was
        expected: green stub, broken widget.)
        """
        import base64 as _b64

        reply = {
            "success": True,
            "size": size,
            "kind": "sysmon",
            "cpu": 12,
            "mem": 43,
            "battery": 80,
            "frame_rgb_b64": _b64.b64encode(bytes(size * size * 3)).decode(),
        }
        reply.update(overrides)
        stub = MagicMock()
        stub.render_widget.return_value = reply
        return stub

    def test_system_stats_refuses_a_short_frame_instead_of_drawing_it(self):
        """A truncated buffer must not be shown as if it were the device's frame."""
        client = self._sysmon_client(size=32, frame_rgb_b64="AAAA")
        with patch.object(type(self.api), "_client", lambda self: client):
            prev = json.loads(self.api.get_system_stats_preview(32))
            self.assertFalse(prev["ok"])
            self.assertIn("expected", prev["error"])

    def test_system_stats_reports_an_unavailable_daemon(self):
        """No daemon is an honest error, not an idle-looking zeroed gauge.

        DIVOOM_SOCKET is redirected to a path that does not exist. With no
        client, the reason lookup falls back to DEFAULT_SOCKET_PATH and reads
        the REAL `/tmp/divoom.sock.failure` — so on a machine where a daemon
        start had ever lost a race, this asserted against a leftover sidecar
        from that attempt and failed with "another divoomd is already
        listening". The machine's state is not this test's subject.
        """
        import shutil

        from divoom_client.socket_path import scratch_socket_dir

        sock_dir = scratch_socket_dir("dv-wm-")
        try:
            with (
                patch.dict(os.environ, {"DIVOOM_SOCKET": os.path.join(sock_dir, "absent.sock")}),
                patch.object(type(self.api), "_client", lambda self: None),
            ):
                prev = json.loads(self.api.get_system_stats_preview(16))
                self.assertFalse(prev["ok"])
                self.assertIn("background service", prev["error"])
        finally:
            shutil.rmtree(sock_dir, ignore_errors=True)

    def test_unreachable_daemon_gets_a_sentence_not_an_errno(self):
        """`[Errno 2] No such file or directory` in a widget card is noise.

        The transport marks unreachability with a FIELD (`unreachable`), so the
        GUI can say something human without matching on error text.
        """
        client = MagicMock()
        client.render_widget.return_value = {
            "success": False,
            "error": "[Errno 2] No such file or directory",
            "unreachable": True,
        }
        with patch.object(type(self.api), "_client", lambda self: client):
            prev = json.loads(self.api.get_system_stats_preview(16))
        self.assertFalse(prev["ok"])
        self.assertNotIn("Errno", prev["error"], "raw errno must not reach the card")
        self.assertIn("background service", prev["error"])

    def test_the_failure_reason_is_read_from_the_clients_own_socket(self):
        """The `<socket>.failure` sidecar lives next to the socket in USE.

        Reading it from an env-var guess means a session started with --socket
        silently falls back to the generic message, exactly when the specific
        one would help most.
        """
        from pathlib import Path as _P

        from divoom_client.socket_path import scratch_socket_dir

        sock = _P(scratch_socket_dir("dv-wm-")) / "custom.sock"
        sock.with_suffix(".sock.failure").write_text(
            "reason: /tmp/custom.sock is a regular file, not a socket\n"
            "remedy: Move or delete that file yourself, then start the daemon again.\n"
            "transient: false\n"
        )
        client = MagicMock()
        client.socket_path = str(sock)
        client.render_widget.return_value = {"success": False, "error": "[Errno 2]", "unreachable": True}
        with patch.object(type(self.api), "_client", lambda self: client):
            prev = json.loads(self.api.get_system_stats_preview(16))
        self.assertFalse(prev["ok"])
        self.assertIn("not a socket", prev["error"], "the daemon's own recorded reason should reach the card")

    def test_a_daemon_level_error_is_surfaced_verbatim(self):
        """The opposite case: the daemon ANSWERED, so use its words, not ours."""
        client = MagicMock()
        client.render_widget.return_value = {"success": False, "error": "sysmon is disabled"}
        with patch.object(type(self.api), "_client", lambda self: client):
            prev = json.loads(self.api.get_system_stats_preview(16))
        self.assertFalse(prev["ok"])
        self.assertEqual(prev["error"], "sysmon is disabled")

    def test_stock_ticker_apply(self):
        """The stock tile comes from the DAEMON, and the push uses those bytes.

        R70 P3.1. This used to stub `media_source.fetch_stock_ticker` and
        `render_stock_ticker_frame` — the GUI's own Yahoo call and its own PIL
        renderer, drawing a second version of the tile
        `live_jobs/render.rs::render_stock` draws for the device off the same
        endpoint.

        Stubbing the daemon seam is also what keeps this test OFFLINE. Left
        pointed at the old stubs after the migration it silently reached the
        real Yahoo API through a live daemon and asserted against a moving
        share price.
        """
        import base64 as _b64

        frame = _b64.b64encode(bytes(16 * 16 * 3)).decode()
        client = MagicMock()
        client.render_widget.return_value = {
            "success": True,
            "kind": "stocks",
            "size": 16,
            "frame_rgb_b64": frame,
            "symbol": "AAPL",
            "price": 105.5,
            "change": 1.2,
            "pct_change": 1.15,
        }
        dev = MagicMock()
        dev.display.show_image = AsyncMock(return_value=True)
        self.api.lighting._display = lambda mac, **_kw: dev if mac == "AA:00:00:00:00:01" else None
        with (
            patch.object(type(self.api), "_client", lambda self: client),
            patch.object(self.api, "_size_of", side_effect=lambda mac, default=16: 16),
        ):
            res_dict = json.loads(self.api.apply_stock_ticker("AA:00:00:00:00:01", "AAPL"))
            self.assertTrue(res_dict["success"])
            self.assertEqual(res_dict["price"], 105.5)
            self.assertEqual(res_dict["change"], 1.2)
            client.render_widget.assert_called_once_with("stocks", size=16, params={"symbol": "AAPL"})
            dev.display.show_image.assert_awaited_once()

    def test_ticker_preview_and_push_come_from_one_call(self):
        """The property P3 exists to restore: the tile and the matrix are the
        same bytes, because one call produced both."""
        import base64 as _b64

        raw = bytes(range(256)) * 3  # 768 bytes = a 16x16 RGB frame
        client = MagicMock()
        client.render_widget.return_value = {
            "success": True,
            "kind": "stocks",
            "size": 16,
            "frame_rgb_b64": _b64.b64encode(raw).decode(),
            "symbol": "AAPL",
            "price": 1.0,
            "change": 0.0,
            "pct_change": 0.0,
        }
        with patch.object(type(self.api), "_client", lambda self: client):
            preview = json.loads(self.api.get_ticker_preview("AA:00:00:00:00:01", "AAPL", 16))
        self.assertTrue(preview["ok"], preview)

        from PIL import Image

        written = Image.open(Path(__file__).resolve().parent.parent / "scratch" / "stocks_16.png")
        self.assertEqual(written.convert("RGB").tobytes(), raw, "the preview must be the daemon's bytes, unaltered")

    def test_lan_device_operations(self):
        """Add / load / delete LAN devices against a real temp presets file (the
        writers are atomic — temp-file + os.replace — so a write_text mock would
        be bypassed; use real storage instead)."""
        import tempfile

        # This test needs a real file on disk, so drop setUp's global
        # Path.exists/Path.home patches for its duration.
        self.presets_patcher.stop()
        self.home_patcher.stop()
        try:
            with tempfile.TemporaryDirectory() as d:
                presets = Path(d) / "presets.json"
                with patch.object(self.api, "_get_presets_file", return_value=presets):
                    # Add device
                    self.assertEqual(self.api.add_lan_device("192.168.1.100", 123), "added")

                    # Load devices
                    devices = json.loads(self.api.load_lan_devices())
                    self.assertEqual(len(devices), 1)
                    self.assertEqual(devices[0]["ip"], "192.168.1.100")
                    self.assertIs(devices[0]["token_saved"], True)

                    # Delete device
                    self.assertTrue(self.api.delete_lan_device("192.168.1.100"))

                    # Load again to check empty
                    self.assertEqual(json.loads(self.api.load_lan_devices()), [])
        finally:
            # Restore so tearDown's stop() calls match.
            self.presets_patcher.start()
            self.home_patcher.start()

    def test_run_async_times_out_instead_of_hanging(self):
        """A3: a wedged async chain must not block the JS-API thread forever — it
        raises after the timeout instead."""

        async def _hang():
            await asyncio.sleep(5)

        with self.assertRaises(RuntimeError):
            self.api._run_async(_hang(), timeout=0.2)

    def test_run_async_returns_result(self):
        async def _quick():
            return 42
