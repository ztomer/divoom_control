"""WG.5: `divoom-control preview --widget` is the preview answer as a SpaceBarKit
widget reading (ZoneWM D-0333, v1), one widget per panel.

The widget app (widget/, DivoomPreviewWidget.app) draws exactly this document
with SpaceBarKit's one renderer, so the mapping is held here, pure: a panel the
daemon streamed a frame to is a `value` carrying THOSE bytes as its image; every
other state is a placeholder with the daemon's own reason, never a blank image
that looks like data (house rule #12). Ids are keyed by the panel's stable id,
so a docked place survives a restart (engineering rule #10).
"""

from __future__ import annotations

import json
import re

from divoom_lib.cli_preview import ENTRY_KEYS, OWNER, widget_reading

PNG = "data:image/png;base64,iVBORw0KGgo="
GIF = "data:image/gif;base64,R0lGODlh"
ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _entry(**kw) -> dict:
    e = dict.fromkeys(ENTRY_KEYS)
    e.update(kw)
    return e


def _framed(dev_id="AA:00:00:00:00:0A", name="Ditoo-Pro", url=PNG, frames=1):
    mime = "image/gif" if url.startswith("data:image/gif") else "image/png"
    return _entry(
        id=dev_id,
        name=name,
        connected=True,
        model="DITOO",
        width=16,
        height=16,
        state="frame",
        source="music_job",
        age_s=12.4,
        frame={"data_url": url, "mime": mime, "width": 16, "height": 16, "frames": frames},
    )


def _answer(*devices, daemon_state="running", reason=None) -> dict:
    return {"daemon": {"state": daemon_state, "reason": reason}, "now_ms": 1, "devices": list(devices)}


def test_a_streamed_frame_is_a_value_carrying_the_same_bytes():
    doc = widget_reading(_answer(_framed()), taken=100.0)
    assert doc["v"] == 1
    assert doc["owner"] == OWNER == "com.divoom.control"
    assert doc["taken"] == 100.0
    (w,) = doc["widgets"]
    assert w["state"] == "value"
    assert w["headline"] == "Ditoo-Pro"
    assert w["image"] == {"data_url": PNG, "pixelated": True}
    assert "why" not in w


def test_an_animation_keeps_its_gif_bytes():
    (w,) = widget_reading(_answer(_framed(url=GIF, frames=4)), taken=1.0)["widgets"]
    assert w["image"]["data_url"] == GIF


def test_every_absent_state_is_a_placeholder_with_the_daemon_reason_and_no_image():
    states = {
        "device_rendered": "unavailable",
        "nothing_sent": "unavailable",
        "offline": "unavailable",
        "not_linked": "unavailable",
        "unknown": "unavailable",
        "daemon_not_running": "unavailable",
        "daemon_unsupported": "unavailable",
        "undecoded": "failed",
        "error": "failed",
    }
    devices = [_entry(id=f"dev-{i}", state=s, reason=f"because {s}", model="TivooMax") for i, s in enumerate(states)]
    widgets = widget_reading(_answer(*devices), taken=1.0)["widgets"]
    assert [w["state"] for w in widgets] == list(states.values())
    for w, s in zip(widgets, states, strict=True):
        assert w["why"] == f"because {s}"
        assert "image" not in w
        assert w["headline"] == "TivooMax"


def test_ids_are_stable_reverse_dns_in_the_owner_namespace_one_per_panel():
    devices = [_framed("AA:00:00:00:00:0A"), _framed("e9a41e1e-9a96-974f-ce44-54f16d616f28", name=None)]
    widgets = widget_reading(_answer(*devices), taken=1.0)["widgets"]
    ids = [w["id"] for w in widgets]
    assert ids == [
        "com.divoom.control.preview.aa-00-00-00-00-0a",
        "com.divoom.control.preview.e9a41e1e-9a96-974f-ce44-54f16d616f28",
    ]
    assert all(ID_RE.match(i) for i in ids)
    # no name: the headline is the model, never empty
    assert widgets[1]["headline"] == "DITOO"


def test_the_same_panel_listed_twice_is_one_widget():
    widgets = widget_reading(_answer(_framed("AA:00:00:00:00:0A"), _framed("aa:00:00:00:00:0a")), taken=1.0)["widgets"]
    assert len(widgets) == 1


def test_no_panel_at_all_is_one_placeholder_saying_why():
    doc = widget_reading(_answer(daemon_state="not_running", reason="no divoomd daemon is answering"), taken=1.0)
    (w,) = doc["widgets"]
    assert w["id"] == "com.divoom.control.preview"
    assert w["state"] == "unavailable"
    assert w["why"] == "no divoomd daemon is answering"
    doc = widget_reading(_answer(), taken=1.0)
    assert doc["widgets"][0]["why"]


def test_the_cli_prints_the_reading(monkeypatch, capsys):
    import asyncio
    import types

    from divoom_lib import cli_preview

    monkeypatch.setattr(cli_preview, "collect", lambda client, mac: _answer(_framed()))
    monkeypatch.setattr("divoom_lib.cli_commands._socket_path", lambda args: "/nonexistent.sock")
    args = types.SimpleNamespace(mac=None, out=None, json=False, widget=True)
    assert asyncio.run(cli_preview.cmd_preview(args)) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["widgets"][0]["image"]["data_url"] == PNG


def test_the_parser_offers_widget():
    from divoom_lib.cli import build_parser

    ns = build_parser().parse_args(["preview", "--widget"])
    assert ns.widget is True


def test_the_widget_app_parity_fixture_is_this_mapping():
    """widget/Tests/Fixtures/preview_widget_parity.json is what the Swift widget's own mapping
    (DaemonPreviews.reading) is held to; it must be exactly this function's output."""
    from pathlib import Path

    fixture = json.loads((Path(__file__).parents[1] / "widget/Tests/Fixtures/preview_widget_parity.json").read_text())
    for case in fixture["cases"]:
        assert widget_reading(case["answer"], fixture["taken"]) == case["reading"], case["name"]


def test_a_panel_drawn_channel_is_shown_as_that_channel():
    """DV.WIDGETCLOCK: the clock is the daemon's drawing of the time, every other channel its
    name; an older daemon that names no channel keeps the honest placeholder."""
    png = "data:image/png;base64,iVBORw0KGgo="

    def one(**extra):
        d = {
            "id": "AA:00",
            "name": "Ditoo",
            "width": 16,
            "height": 16,
            "state": "device_rendered",
            "reason": "the panel draws it",
            "source": "switch_channel",
            **extra,
        }
        return widget_reading({"devices": [d]}, 1.0)["widgets"][0]

    clock = one(channel="clock", channel_name="Clock", rendering={"data_url": png})
    assert (clock["state"], clock["image"]["data_url"], clock["headline"]) == ("value", png, "Ditoo")
    named = one(channel="visualizer", channel_name="Visualizer", rendering=None)
    assert (named["state"], named["headline"], named["detail"]) == ("value", "Visualizer", "drawn by the panel")
    assert "image" not in named and "Ditoo" in named["tip"]
    old = one()
    assert (old["state"], old["why"]) == ("unavailable", "the panel draws it")
