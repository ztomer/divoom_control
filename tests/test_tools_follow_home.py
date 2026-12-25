"""The tools look in the HOME of the moment, not in the one at their import (DV.IMPORTBOUND)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[1]


def _then_home(script: str, home: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """The tool, imported first; HOME moves to an empty directory after."""
    spec = importlib.util.spec_from_file_location("_follows_home", REPO / script)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "_follows_home", module)  # @dataclass looks its module up here
    spec.loader.exec_module(module)
    monkeypatch.setenv("HOME", str(home))
    return module


def test_the_launchd_gate_reads_the_agents_of_a_moved_home(tmp_path, monkeypatch):
    tool = _then_home("tools/check_launchd_jobs.py", tmp_path, monkeypatch)
    assert tool.agents_dir() == tmp_path / "Library" / "LaunchAgents"


def test_the_feature_gate_reads_the_index_of_a_moved_home(tmp_path, monkeypatch, capsys):
    tool = _then_home("tools/check_cargo_features.py", tmp_path, monkeypatch)
    index = tmp_path / ".cargo" / "registry" / "index"
    assert tool.main() == 2
    assert str(index) in capsys.readouterr().err
    with pytest.raises(FileNotFoundError, match="no index cache at"):
        tool.index_entries("serde")
    entry = {"name": "serde", "vers": "1.0.0"}
    cached = index / "a-registry" / ".cache" / "se" / "rd" / "serde"
    cached.parent.mkdir(parents=True)
    cached.write_bytes(b"\x01\x00" + json.dumps(entry).encode() + b"\x00")
    assert tool.index_entries("serde") == (entry,)


def test_the_pid_probe_looks_for_camoufox_in_a_moved_home(tmp_path, monkeypatch, capsys):
    tool = _then_home("scripts/recycled_pid_probe.py", tmp_path, monkeypatch)
    assert tool.main(["1"]) == 2
    assert f"looked in {tmp_path}/Library/Caches/camoufox" in capsys.readouterr().err
