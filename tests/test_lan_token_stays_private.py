"""A panel's Wi-Fi token is in no log line, no answer to the page and no page.

DV.WIFITOKENSHOWN (2026-12-23): `add_lan_device` logged the token in clear and
Settings drew it in a table. The token is what lets a program command the panel,
so it has one home (presets.json) and one use (the connect). Everything else
says THAT one is saved. One planted value, looked for in every place it was.
"""

import json
import logging
import shutil
import subprocess
from pathlib import Path

import pytest

from divoom_gui.scanner_mixin import ScannerMixin
from tests.support.presets_manager_common import Host, _cfg_dir, home  # noqa: F401

REPO = Path(__file__).parent.parent
SETTINGS_JS = REPO / "divoom_gui" / "web_ui" / "settings_hardware.js"
TOKEN = 918273645
IP = "192.168.7.7"


@pytest.fixture
def every_log_line(caplog):
    caplog.set_level(logging.DEBUG)
    return caplog


def test_no_caller_logs_the_token_it_was_given(home, every_log_line):  # noqa: F811
    class Page(Host, ScannerMixin):
        discovered_list = ()

    class Daemon:
        asked = None

        def connect_device(self, **kwargs):
            self.asked = kwargs
            return {"success": False, "connected": False}

    page, daemon = Page(), Daemon()
    assert page.add_lan_device(IP, TOKEN) == "added"
    page.load_lan_devices()
    assert page._link(daemon, f"LAN:{IP}") is False
    assert page.delete_lan_device(IP) is True

    # The connect is the one place that needs it, and still gets it.
    assert daemon.asked["lan_token"] == TOKEN
    assert IP in every_log_line.text, "the lines were captured"
    assert str(TOKEN) not in every_log_line.text


def test_no_answer_to_the_page_holds_the_token(home):  # noqa: F811
    (_cfg_dir(home) / "config.ini").write_text(f"[lan]\ndevice_ip = {IP}\nlocal_token = {TOKEN}\n")
    page = Host()
    page.add_lan_device(IP, TOKEN)
    page.add_lan_device("192.168.7.8", 0)
    config = page.load_config()
    assert json.loads(config)["lan_ip"] == IP, "config.ini was read"
    assert str(TOKEN) not in config
    assert json.loads(page.load_lan_devices()) == [
        {"ip": IP, "token_saved": True},
        {"ip": "192.168.7.8", "token_saved": False},
    ]


_PAGE = r"""
const fs = require("fs"), vm = require("vm");
const rows = [];
let ready;
const list = { style: {}, addEventListener() {}, appendChild(row) { rows.push(JSON.stringify(row)); } };
// All a row says: its texts, its attributes, and what it holds.
const uiEl = (tag, className, content, attrs) => ({ tag, content, attrs, addEventListener() {} });
const [js, devices] = process.argv.slice(-2);
const window = {
    DivoomState: {}, uiEl, panelPixels: () => 64, updateDeviceSelectorDropdown() {},
    pywebview: { api: { load_lan_devices: () => ({ then: draw => draw(devices) }) } },
};
const document = { getElementById: id => (id === "lan-device-list" ? list : null),
                   querySelectorAll: () => [], querySelector: () => null,
                   addEventListener: (_event, run) => { ready = run; } };
// Nothing waits: the page's delayed first loads are not this test's subject.
vm.runInNewContext(fs.readFileSync(js, "utf8"), { window, document, console, setTimeout() {} });
ready();
window.loadLanDevices();
process.stdout.write(JSON.stringify(rows));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_the_page_says_a_token_is_saved_and_never_which():
    # The old answer's shape rides along: a page that draws `token` is the defect.
    devices = [{"ip": IP, "token_saved": True, "token": TOKEN}, {"ip": "192.168.7.8", "token_saved": False}]
    done = subprocess.run(
        ["node", "-e", _PAGE, "--", str(SETTINGS_JS), json.dumps(devices)],
        capture_output=True,
        text=True,
        check=True,
        stdin=subprocess.DEVNULL,
    )
    saved, none = json.loads(done.stdout)
    assert str(TOKEN) not in saved
    assert '{"tag":"td","content":"Token saved"}' in saved
    assert '{"tag":"td","content":"No token"}' in none
