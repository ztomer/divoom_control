"""DV.DAMAGEDSTORES: the app's own files when what is on the disk is not what
the app wrote.

A damaged file read as "nothing saved" and the next write went over it: the
saved walls, the Wi-Fi panels and their tokens, or the found panels were gone.
A damaged one is put aside under a dated name now, a file that cannot be read is
left alone, and the backup holds the layout and the links too.
"""

import json
import logging
import os
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from divoom_gui import store_file
from divoom_gui.scanner_mixin import ScannerMixin
from tests.support.presets_manager_common import Host, _cfg_dir, home  # noqa: F401


class App(Host, ScannerMixin):
    def __init__(self):
        super().__init__()
        self.wall_slots = {}
        self.discovered_list = []

    def _client(self):
        return None


def _add_panel(app):
    app.add_lan_device("192.0.2.7", 5)


def _save_slots(app):
    app.update_wall_slots(json.dumps({"AA:BB:CC:00:00:01": {"name": "Desk"}}))


def _scan(app):
    app._cache_discovered([{"address": "AA:BB:CC:00:00:01", "name": "Desk"}])


#: The file, two damaged contents, and what the app does that writes it.
CASES = {
    "add a Wi-Fi panel": ("presets.json", '{"lan_devices": [{"ip": "192.0.2.1", "tok', '["x"]', _add_panel),
    "arrange the wall": ("presets.json", '{"My wall": {"slots"', '{"lan_devices": "x"}', _save_slots),
    "delete a Wi-Fi panel": ("presets.json", "", "\ufeff{}", lambda app: app.delete_lan_device("192.0.2.1")),
    "scan": ("discovered_devices.json", '[{"address": "C0:FF', '["not a panel"]', _scan),
}
params = pytest.mark.parametrize("case", CASES)


def _aside(folder, name):
    stem = name.removesuffix(".json")
    return sorted(p.read_text(encoding="utf-8") for p in folder.glob(f"{stem}.damaged-2*Z*.json"))


@params
def test_a_damaged_file_is_kept_and_a_second_one_beside_it(home, caplog, case):  # noqa: F811
    name, first, second, act = CASES[case]
    path = _cfg_dir(home) / name
    for text in (first, second):
        path.write_text(text, encoding="utf-8")
        with caplog.at_level(logging.WARNING, logger="divoom_gui"):
            act(App())
        json.loads(path.read_text(encoding="utf-8"))
    assert _aside(path.parent, name) == sorted([first, second])
    assert caplog.text.count(f"{name} was damaged") == 2
    assert "192.0.2.1" not in caplog.text.replace("ip=192.0.2.1", "")

    # The page names them too.
    notes = json.loads(App().store_notes())
    assert len(notes) == 2
    assert all(note.startswith(f"{name} was damaged") and ".damaged-2" in note for note in notes)


@params
def test_a_file_that_cannot_be_read_is_left_as_it_is(home, caplog, case):  # noqa: F811
    name, _, _, act = CASES[case]
    path = _cfg_dir(home) / name
    path.write_text("[]" if case == "scan" else "{}", encoding="utf-8")
    before = path.read_bytes()
    path.chmod(0)
    try:
        with caplog.at_level(logging.WARNING, logger="divoom_gui"):
            act(App())
            notes = json.loads(App().store_notes())
    finally:
        path.chmod(0o600)
    assert path.read_bytes() == before
    assert _aside(path.parent, name) == []
    assert f"{name} cannot be read" in caplog.text
    assert "Permission denied" in caplog.text
    assert [note.partition(":")[0] for note in notes] == [f"{name} cannot be read, and is not written over"]


def test_a_missing_file_is_not_damaged(home, caplog):  # noqa: F811
    app = App()
    with caplog.at_level(logging.WARNING, logger="divoom_gui"):
        app.load_config()
        assert json.loads(app.load_lan_devices()) == []
        assert json.loads(app.get_known_devices()) == []
        assert app._lan_token_for("192.0.2.1") == 0
        assert app._device_name_for("AA:BB:CC:00:00:01") is None
        assert json.loads(app.store_notes()) == []
    assert "damaged" not in caplog.text


def test_a_token_that_is_no_number_is_no_token(home):  # noqa: F811
    path = _cfg_dir(home) / "presets.json"
    path.write_text(json.dumps({"lan_devices": [{"ip": "192.0.2.1", "token": "x"}]}), encoding="utf-8")
    assert App()._lan_token_for("192.0.2.1") == 0


def test_the_page_leaves_the_daemons_damaged_file_to_the_daemon(home):  # noqa: F811
    path = _cfg_dir(home) / "links.json"
    path.write_text("{", encoding="utf-8")
    assert json.loads(App().store_notes()) == []
    assert path.read_text(encoding="utf-8") == "{"


def test_changes_made_at_once_are_all_kept(home):  # noqa: F811
    """Each page call runs in a thread of its own."""
    start = threading.Barrier(12)

    def add(n):
        start.wait()
        App().add_lan_device(f"192.0.2.{n}", n)

    threads = [threading.Thread(target=add, args=(n,)) for n in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    saved = json.loads((_cfg_dir(home) / "presets.json").read_text(encoding="utf-8"))
    assert len(saved["lan_devices"]) == 12


STORES = {
    "presets": ("presets.json", {"lan_devices": [{"ip": "192.0.2.1", "token": 5}], "My wall": {"a": 1}}),
    "topology": ("topology.json", {"devices": {"AA:BB:CC:00:00:01": {"x": 1}}, "rooms": ["Den"]}),
    "links": ("links.json", {"links": [{"id": "AA:BB:CC:00:00:01", "args": {}}], "wall": None}),
    "discovered_devices": ("discovered_devices.json", [{"address": "AA:BB:CC:00:00:01"}]),
}


def test_a_backup_holds_the_layout_and_the_links_and_restores_them(home, tmp_path):  # noqa: F811
    folder = _cfg_dir(home)
    for name, value in STORES.values():
        (folder / name).write_text(json.dumps(value), encoding="utf-8")
    backup = tmp_path / "backup.json"
    assert App()._export_settings_to_path(str(backup)) is True
    held = json.loads(backup.read_text(encoding="utf-8"))
    assert held == {key: value for key, (_, value) in STORES.items()}
    assert backup.stat().st_mode & 0o777 == 0o600

    # On another Mac, and over a damaged file.
    for name, _ in STORES.values():
        (folder / name).unlink()
    (folder / "topology.json").write_text("{", encoding="utf-8")
    assert App()._import_settings_from_path(str(backup)) is True
    for name, value in STORES.values():
        assert json.loads((folder / name).read_text(encoding="utf-8")) == value
    assert _aside(folder, "topology.json") == ["{"]


def test_an_old_backup_leaves_the_files_it_does_not_hold(home, tmp_path):  # noqa: F811
    folder = _cfg_dir(home)
    for name, value in STORES.values():
        (folder / name).write_text(json.dumps(value), encoding="utf-8")
    backup = tmp_path / "old.json"
    backup.write_text(json.dumps({"presets": {"Old wall": {}}, "alarms": [1]}), encoding="utf-8")
    assert App()._import_settings_from_path(str(backup)) is True
    assert json.loads((folder / "presets.json").read_text(encoding="utf-8")) == {"Old wall": {}}
    for key in ("topology", "links", "discovered_devices"):
        name, value = STORES[key]
        assert json.loads((folder / name).read_text(encoding="utf-8")) == value


def test_a_backup_with_one_bad_part_restores_nothing(home, tmp_path, caplog):  # noqa: F811
    folder = _cfg_dir(home)
    (folder / "presets.json").write_text('{"Mine": {}}', encoding="utf-8")
    backup = tmp_path / "bad.json"
    backup.write_text(json.dumps({"presets": {"Other": {}}, "topology": {"devices": []}}), encoding="utf-8")
    assert App()._import_settings_from_path(str(backup)) is False
    assert (folder / "presets.json").read_text(encoding="utf-8") == '{"Mine": {}}'
    assert not (folder / "topology.json").exists()
    assert "topology" in caplog.text


def _files(folder):
    return {p.name: p.read_bytes() for p in folder.iterdir()}


@pytest.mark.parametrize(
    "bad",
    [
        {"config_ini": None},
        {"config_ini": 5},
        {"config_ini": "password = planted-secret"},  # no section: the app's own reader refuses it
        {"config_ini": "[a]\nb = \ud800"},  # text no UTF-8 file can hold
        {"alarms": "x"},
        {"hotchannel": [1]},
        {"hotchannel": {"interval": float("inf")}},
        {"notification_routing": {"mail": 1}},
        {"notification_routing": [1]},
        {"links": {"links": [], "x": float("nan")}},
    ],
)
def test_no_bad_part_of_a_backup_changes_a_file(home, tmp_path, caplog, bad):  # noqa: F811
    folder = _cfg_dir(home)
    (folder / "presets.json").write_text('{"Mine": {}}', encoding="utf-8")
    (folder / "config.ini").write_text("[a]\nb = mine\n", encoding="utf-8")
    (folder / "topology.json").write_text("{", encoding="utf-8")  # damaged: not even put aside
    before = _files(folder)
    backup = tmp_path / "bad.json"
    backup.write_text(json.dumps({"presets": {"Other": {}}, "topology": {}, "alarms": {}} | bad), encoding="utf-8")
    assert App()._import_settings_from_path(str(backup)) is False
    assert _files(folder) == before
    assert next(iter(bad)) in caplog.text, "the log names the part"
    assert "planted-secret" not in caplog.text


def test_a_file_that_is_not_a_backup_is_not_restored(home, tmp_path):  # noqa: F811
    backup = tmp_path / "list.json"
    backup.write_text("[]", encoding="utf-8")
    assert App()._import_settings_from_path(str(backup)) is False


def test_a_backup_holds_no_part_a_restore_would_refuse(home, tmp_path, caplog):  # noqa: F811
    folder = _cfg_dir(home)
    (folder / "hotchannel.json").write_text("[]", encoding="utf-8")
    (folder / "alarms.json").write_text("{}", encoding="utf-8")
    backup = tmp_path / "backup.json"
    assert App()._export_settings_to_path(str(backup)) is True
    assert json.loads(backup.read_text(encoding="utf-8")) == {"alarms": {}}
    assert "hotchannel" in caplog.text

    # A store or the account's file is never left out in silence. 1e999 reads
    # as a number no JSON can hold.
    for name, text in (("config.ini", "password = planted-secret"), ("presets.json", '{"x": 1e999}')):
        (folder / name).write_text(text, encoding="utf-8")
        assert App()._export_settings_to_path(str(tmp_path / "second.json")) is False
        assert not (tmp_path / "second.json").exists()
        (folder / name).unlink()
    assert "planted-secret" not in caplog.text


def test_a_restore_writes_the_panels_before_their_places(home, tmp_path, monkeypatch):  # noqa: F811
    """The daemon drops the place of a panel that neither the links nor the
    found panels name, and it may read between two writes."""
    folder = _cfg_dir(home)
    backup = tmp_path / "backup.json"
    backup.write_text(json.dumps({key: value for key, (_, value) in STORES.items()}), encoding="utf-8")
    write, there = store_file.atomic_write_text, []

    def writing(path, text):
        if path.name == "topology.json":
            there.extend(p.name for p in folder.iterdir())
        write(path, text)

    monkeypatch.setattr(store_file, "atomic_write_text", writing)
    assert App()._import_settings_from_path(str(backup)) is True
    assert {"links.json", "discovered_devices.json"} <= set(there)


@pytest.mark.parametrize("direction", ["export", "import"])
def test_a_backup_never_skips_a_file_it_cannot_reach(home, tmp_path, caplog, direction):  # noqa: F811
    """A backup without the links would say it succeeded; so would a restore."""
    folder = _cfg_dir(home)
    (folder / "links.json").write_text('{"links": []}', encoding="utf-8")
    (folder / "links.json").chmod(0)
    (folder / "presets.json").write_text('{"Mine": {}}', encoding="utf-8")
    backup = tmp_path / "backup.json"
    if direction == "export":
        assert App()._export_settings_to_path(str(backup)) is False
        assert not backup.exists()
    else:
        backup.write_text(json.dumps({"presets": {}, "links": {"links": []}}), encoding="utf-8")
        assert App()._import_settings_from_path(str(backup)) is False
        assert (folder / "presets.json").read_text(encoding="utf-8") == '{"Mine": {}}'
    os.chmod(folder / "links.json", 0o600)
    assert "links.json cannot be read" in caplog.text


_PAGE = r"""
const fs = require("fs"), vm = require("vm");
const [web, notes] = process.argv.slice(-2);
let ready;
const el = () => ({ style: {}, addEventListener() {}, querySelector: () => el(), appendChild() {} });
const line = { hidden: true, textContent: "" };
const window = {
    DivoomState: {}, updateDeviceSelectorDropdown() {},
    pywebview: { api: { store_notes: () => ({ then: draw => draw(notes) }) } },
};
const document = { getElementById: id => (id === "store-notes" ? line : null), createElement: el,
                   querySelectorAll: () => [], querySelector: () => null,
                   addEventListener: (_event, run) => { ready = run; } };
const later = [];
vm.runInNewContext(fs.readFileSync(`${web}/settings_hardware.js`, "utf8"),
                   { window, document, console, setTimeout: run => later.push(run) });
ready();
// The page loads it by itself, a moment after it is ready.
later.filter(run => run === window.loadStoreNotes).forEach(run => run());
process.stdout.write(JSON.stringify(line));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("notes", [[], ["presets.json was damaged.", "links.json cannot be read."]])
def test_the_page_draws_the_notes_beside_the_backup(notes):
    web = Path(__file__).parent.parent / "divoom_gui" / "web_ui"
    done = subprocess.run(
        ["node", "-e", _PAGE, "--", str(web), json.dumps(notes)],
        capture_output=True,
        text=True,
        check=True,
        stdin=subprocess.DEVNULL,
    )
    assert json.loads(done.stdout) == {"hidden": not notes, "textContent": "\n".join(notes)}
    assert 'id="store-notes"' in (web / "templates_settings.js").read_text(encoding="utf-8")
