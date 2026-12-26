"""`divoom-control set-model`: the owner says which model a panel is (DV.PANELREGISTRY).

A panel of no known model gets no pixel art, and the command line named no way out. The daemon
holds the list and the answer; what is checked here is what the verb asks of it and says.
`tests/test_cli_device_verbs.py` runs it against a real daemon.
"""

from __future__ import annotations

import json

import pytest

from divoom_lib import cli, cli_commands, cli_device_verbs
from tests.support.cli_common import _parse

MODELS = [
    {"model": "TimeboxEvo", "name": "TimeBox-Evo (TimeboxEvo)", "width": 16, "height": 16},
    {"model": "TimeBoxEvoPro", "name": "Timebox-Evo (TimeBoxEvoPro)", "width": 16, "height": 16},
    {"model": "Pixoo64Wifi", "name": "Pixoo64", "width": 64, "height": 64},
]


class _Daemon:
    def __init__(self):
        self.said = []
        self.listed = {"success": True, "models": MODELS}
        self.answer = None

    def panel_models(self):
        return self.listed

    def panel_set(self, address, *, model):
        self.said.append((address, model))
        size = next((m["width"] for m in MODELS if m["model"] == model), None)
        what = {"model": model, "model_source": "owner" if model else "unknown", "width": size, "height": size}
        return self.answer or {"success": True, **what}


@pytest.fixture
def daemon(monkeypatch):
    async def panel(_args):
        return "PX"

    client = _Daemon()
    monkeypatch.setattr(cli_commands, "_daemon_client", lambda *_a, **_k: client)
    monkeypatch.setattr(cli_device_verbs, "resolve_target_mac", panel)
    return client


async def _run(*argv):
    return await cli.COMMANDS["set-model"](_parse("set-model", *argv))


async def test_without_a_name_it_lists_the_models_and_changes_nothing(daemon, capsys):
    assert await _run() == 0
    assert "Pixoo64  64x64" in capsys.readouterr().out.splitlines()
    assert await _run("--json") == 0
    assert json.loads(capsys.readouterr().out) == MODELS
    assert daemon.said == []


@pytest.mark.parametrize(
    ("name", "model"),
    [("Pixoo64", "Pixoo64Wifi"), ("pixoo64wifi", "Pixoo64Wifi"), ("TimeboxEvo", "TimeboxEvo")],
)
async def test_a_model_is_named_as_listed_or_by_its_app_name(daemon, capsys, name, model):
    assert await _run(name) == 0
    assert daemon.said == [("PX", model)]
    assert f"PX: {model} (owner)" in capsys.readouterr().out


async def test_the_answer_is_taken_back(daemon, capsys):
    assert await _run("--forget") == 0
    assert daemon.said == [("PX", None)]
    assert capsys.readouterr().out == "PX: model unknown\n"
    assert await _run("--forget", "--json") == 0
    assert json.loads(capsys.readouterr().out)["model_source"] == "unknown"


@pytest.mark.parametrize(
    ("argv", "code", "why"),
    [
        (["Pixoo128"], 2, "no model is called 'Pixoo128'"),
        (["Pixoo64", "--forget"], 2, "not both"),
    ],
)
async def test_what_cannot_be_said_is_refused_before_the_daemon_is_told(daemon, capsys, argv, code, why):
    with pytest.raises(SystemExit) as exc:
        await _run(*argv)
    assert exc.value.code == code
    assert why in capsys.readouterr().err
    assert daemon.said == []


async def test_the_daemons_reason_is_shown(daemon, capsys):
    daemon.answer = {"success": False, "error": "the disk is full"}
    with pytest.raises(SystemExit) as exc:
        await _run("Pixoo64")
    assert exc.value.code == 1 and "the disk is full" in capsys.readouterr().err
    daemon.listed = {"success": False, "error": "no answer"}
    with pytest.raises(SystemExit) as exc:
        await _run()
    assert exc.value.code == 1 and "no answer" in capsys.readouterr().err
