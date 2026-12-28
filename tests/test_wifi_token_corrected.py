"""DV.TOKENCORRECTED: a Wi-Fi panel typed in again with another token gets it.

The second Add kept the first token and the page said the panel was saved, so a
panel that did not answer went on not answering. The page sends 0 for an empty
token field, so 0 is "no token typed" and never wipes a saved one.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from divoom_gui.scanner_mixin import ScannerMixin
from tests.support.presets_manager_common import Host, _cfg_dir, home  # noqa: F401

SETTINGS_JS = Path(__file__).parent.parent / "divoom_gui" / "web_ui" / "settings_hardware.js"
IP, OTHER = "192.0.2.7", "192.0.2.8"


class Page(Host, ScannerMixin):
    discovered_list = ()


def _saved(home):  # noqa: F811
    return json.loads((_cfg_dir(home) / "presets.json").read_text(encoding="utf-8"))["lan_devices"]


def test_another_token_for_a_saved_panel_replaces_it(home):  # noqa: F811
    page = Page()
    assert page.add_lan_device(IP, 111) == "added"
    assert page.add_lan_device(OTHER, 333) == "added"
    assert page.add_lan_device(IP, 222) == "corrected"
    assert page._lan_token_for(IP) == 222, "the connect uses the corrected one"
    assert _saved(home) == [{"ip": IP, "token": 222}, {"ip": OTHER, "token": 333}]


@pytest.mark.parametrize("empty", [0, None])
def test_an_empty_token_field_keeps_the_saved_token(home, empty):  # noqa: F811
    page = Page()
    page.add_lan_device(IP, 111)
    assert page.add_lan_device(IP, empty) == "kept"
    assert page._lan_token_for(IP) == 111


def test_the_same_token_again_changes_nothing_and_says_so(home):  # noqa: F811
    page = Page()
    page.add_lan_device(IP, 111)
    assert page.add_lan_device(IP, 111) == "kept"
    assert _saved(home) == [{"ip": IP, "token": 111}]


def test_a_panel_saved_without_a_token_takes_one(home):  # noqa: F811
    page = Page()
    assert page.add_lan_device(IP, 0) == "added"
    assert page.add_lan_device(IP, 222) == "corrected"
    assert page._lan_token_for(IP) == 222


def test_a_corrected_token_leaves_the_rest_of_the_row_and_every_copy_agrees(home):  # noqa: F811
    """The connect takes the first row with the address; an older file can hold two."""
    rows = [{"ip": IP, "token": 1, "name": "Den"}, {"ip": OTHER, "token": 3}, {"ip": IP, "token": 2}]
    (_cfg_dir(home) / "presets.json").write_text(json.dumps({"lan_devices": rows, "My wall": {}}), encoding="utf-8")
    assert Page().add_lan_device(IP, 222) == "corrected"
    assert _saved(home) == [{"ip": IP, "token": 222, "name": "Den"}, rows[1], {"ip": IP, "token": 222}]


_PAGE = r"""
const fs = require("fs"), vm = require("vm");
const [js, answers, why] = process.argv.slice(-3);
const said = JSON.parse(answers).map(answer => {
    let ready;
    const field = value => ({ value, on: {}, style: {}, addEventListener(event, run) { this.on[event] = run; } });
    const parts = { "add-lan-btn": field(), "lan-ip-input": field("192.0.2.7"), "lan-token-input": field(""),
                    "lan-probe-result": field() };
    const out = { sent: null, toast: null };
    const window = {
        DivoomState: {}, updateDeviceSelectorDropdown() {}, showToast: (text, kind) => { out.toast = [text, kind]; },
        pywebview: { api: {
            add_lan_device: (...sent) => { out.sent = sent; return { then: run => run(answer) }; },
            get_last_lan_error: () => ({ then: run => run(why) }),
            load_lan_devices: () => ({ then() {} }), store_notes: () => ({ then() {} }),
        } },
    };
    const document = { getElementById: id => parts[id] || null, querySelectorAll: () => [], querySelector: () => null,
                       addEventListener: (_event, run) => { ready = run; } };
    // Nothing waits: the page's delayed first loads are not this test's subject.
    vm.runInNewContext(fs.readFileSync(js, "utf8"), { window, document, console, setTimeout() {} });
    ready();
    parts["add-lan-btn"].on.click();
    return { ...out, line: parts["lan-probe-result"].textContent, look: parts["lan-probe-result"].className };
});
process.stdout.write(JSON.stringify(said));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_the_page_says_which_of_them_happened(home, monkeypatch):  # noqa: F811
    host = Page()
    answers = [host.add_lan_device(IP, 111), host.add_lan_device(IP, 222), host.add_lan_device(IP, 0)]
    with monkeypatch.context() as broken:
        broken.setattr(
            "divoom_gui.store_file.atomic_write_text", lambda *a, **k: (_ for _ in ()).throw(OSError("full"))
        )
        answers.append(host.add_lan_device(IP, 333))
    done = subprocess.run(
        ["node", "-e", _PAGE, "--", str(SETTINGS_JS), json.dumps(answers), host.get_last_lan_error()],
        capture_output=True,
        text=True,
        check=True,
        stdin=subprocess.DEVNULL,
    )
    added, corrected, kept, failed = json.loads(done.stdout)
    assert added["sent"] == [IP, 0], "an empty token field is sent as 0"
    assert added["toast"] == [f"Added Wi-Fi device: {IP}", "success"]
    assert added["line"] == "Device registered successfully."
    # The daemon links with the token it was given last: nothing changes on a
    # panel that is linked until it connects again.
    assert corrected["toast"] == [f"New token saved for {IP}", "success"]
    assert corrected["line"] == "Token saved. It is used from the next connect."
    assert kept["toast"] == [f"{IP} is already registered", "info"]
    assert kept["line"] == "Already registered. Nothing was changed."
    assert "success" not in kept["look"]
    assert failed["toast"] == [
        f"{IP} was not saved: the settings file could not be written. Try again.",
        "error",
    ]
    assert failed["line"] == "Could not register device."
