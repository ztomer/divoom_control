"""The auto-sync schedule's interval in its config file: long intervals round-trip,
and a value outside MIN_INTERVAL to MAX_INTERVAL is clamped when it is read."""

import json
from pathlib import Path

from divoom_lib.hotchannel_config import (
    DEFAULTS,
    MAX_INTERVAL,
    MIN_INTERVAL,
    load_config,
    save_config,
)


def test_long_interval_round_trips(tmp_path: Path, monkeypatch) -> None:
    """Saving 7d (604800) and 30d (2592000) round-trips through the
    config file."""
    cfg_file = tmp_path / "hotchannel.json"
    monkeypatch.setenv("DIVOOM_HOTCHANNEL_CONFIG", str(cfg_file))

    for value in (604800, 2592000):
        cfg = dict(DEFAULTS)
        cfg["enabled"] = True
        cfg["interval"] = value
        save_config(cfg)
        loaded = load_config()
        assert loaded["interval"] == value, f"Interval {value}s did not round-trip; got {loaded['interval']}."
        assert loaded["enabled"] is True


def test_max_interval_clamps_typos(tmp_path: Path, monkeypatch) -> None:
    """A typo (e.g. 6048000 instead of 604800) is clamped to MAX_INTERVAL
    on read, so the daemon doesn't end up waiting 70 days."""
    cfg_file = tmp_path / "hotchannel.json"
    monkeypatch.setenv("DIVOOM_HOTCHANNEL_CONFIG", str(cfg_file))
    cfg_file.write_text(json.dumps({"enabled": True, "interval": 6048000}))

    loaded = load_config()
    assert loaded["interval"] == MAX_INTERVAL, (
        f"interval=6048000 should be clamped to MAX_INTERVAL ({MAX_INTERVAL}); got {loaded['interval']}."
    )


def test_min_interval_unchanged(tmp_path: Path, monkeypatch) -> None:
    """Belt-and-braces: MIN_INTERVAL still clamps the floor."""
    cfg_file = tmp_path / "hotchannel.json"
    monkeypatch.setenv("DIVOOM_HOTCHANNEL_CONFIG", str(cfg_file))
    cfg_file.write_text(json.dumps({"enabled": True, "interval": 5}))

    loaded = load_config()
    assert loaded["interval"] == MIN_INTERVAL, (
        f"interval=5 should be clamped to MIN_INTERVAL ({MIN_INTERVAL}); got {loaded['interval']}."
    )
