"""config.ini is changed one writer at a time, whole or not at all (DV.PANELCHOICES).

Each writer read the file, changed its own setting and wrote all of it back, with no lock: of two at
once one setting was gone. A file that could not be read counted as an empty one and was written over.
"""

import ast
import configparser
import fcntl
import json
import re
import threading
from pathlib import Path

import pytest

from divoom_gui import settings_backup, window_theme
from divoom_gui.scanner_mixin import ScannerMixin
from divoom_gui.weather_city import WeatherCityMixin
from divoom_lib import lifecycle_config, settings_devices, settings_file
from tests.support.gallery_sync_common import _Host

ROOT = Path(__file__).resolve().parents[1]
PANEL = "aa:00:00:00:00:01"


class App(_Host, ScannerMixin, WeatherCityMixin):
    pass


#: Every place that changes a setting: the change, and what the file then holds.
WRITERS = {
    "gallery sort": (lambda: App().set_gallery_filter(0), "gallery", "gallery_sort", "0"),
    "scan settings": (lambda: App().save_scan_settings(77, 3), "gui", "timeout", "77"),
    "panels found": (lambda: App()._cache_discovered([{"address": PANEL}]), "gui", "last_detected_count", "1"),
    "last panel": (lambda: App()._persist_last_connected(PANEL), "gui", "last_connected_device", PANEL),
    "weather city": (lambda: App().set_weather_city("1", "2", "Den"), "weather", "city_name", "Den"),
    "theme": (lambda: window_theme.write_choice("light"), "gui", "theme", "light"),
    "keep the daemon": (lambda: lifecycle_config.set_keep_daemon_alive(True), "gui", "keep_daemon_alive", "true"),
    "quit the menu bar": (
        lambda: lifecycle_config.set_quit_menubar_on_exit(False),
        "gui",
        "quit_menubar_on_exit",
        "false",
    ),
    "a panel's style": (lambda: settings_devices.set_style(PANEL, 3), "gallery", "aa-00-00-00-00-01", "3"),
    "the panels pushed to": (
        lambda: settings_devices.set_registered([PANEL]),
        "hot_channel",
        "panels",
        PANEL.upper(),
    ),
}
each_writer = pytest.mark.parametrize("name", WRITERS)


@pytest.fixture
def ini(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv(settings_devices.CONFIG_ENV, raising=False)
    path = tmp_path / ".config" / "divoom-control" / "config.ini"
    path.parent.mkdir(parents=True)
    path.write_text("[mine]\nkept = yes\n", encoding="utf-8")
    return path


def held(path):
    parser = configparser.ConfigParser()
    parser.read(path, encoding="utf-8")
    return parser


@pytest.fixture
def between(monkeypatch):
    """Runs ``second`` while ``first`` is between its read and its write, until it is through or
    waits for the lock; then lets both end."""

    def run(first, second):
        write, flock = configparser.RawConfigParser.write, fcntl.flock
        stopped = threading.Event()
        other = threading.Thread(target=lambda: (second(), stopped.set()))

        def locking(fd, how):
            try:
                flock(fd, how)
            except BlockingIOError:
                stopped.set()
                raise

        def writing(parser, *args, **kwargs):
            if threading.current_thread() is not other and not other.ident:
                other.start()
                assert stopped.wait(60), "the second writer neither ended nor waited"
            return write(parser, *args, **kwargs)

        monkeypatch.setattr(fcntl, "flock", locking)
        monkeypatch.setattr(configparser.RawConfigParser, "write", writing)
        first()
        other.join()

    return run


@each_writer
def test_two_changes_at_once_are_both_kept(ini, between, name):
    change, section, key, value = WRITERS[name]
    other = "theme" if name != "theme" else "gallery sort"
    second, its_section, its_key, its_value = WRITERS[other]
    between(change, second)
    now = held(ini)
    assert now.get("mine", "kept") == "yes"
    assert now.get(section, key, fallback=None) == value
    assert now.get(its_section, its_key, fallback=None) == its_value
    assert ini.stat().st_mode & 0o777 == 0o600


def test_a_restored_config_is_not_undone_by_a_change_under_way(ini, between, tmp_path):
    backup = tmp_path / "backup.json"
    backup.write_text(json.dumps({"config_ini": "[mine]\nkept = restored\n"}), encoding="utf-8")
    between(WRITERS["theme"][0], lambda: settings_backup.import_from(backup, ini.parent))
    assert held(ini).get("mine", "kept") == "restored"


UNUSABLE = {
    "not readable": (b"[mine]\nkept = yes\n", 0o000),
    "no ini": (b"kept = yes\n", 0o600),
    "not text": (b"[mine]\nkept = \xff\n", 0o600),
}


@pytest.mark.parametrize("state", UNUSABLE)
@each_writer
def test_a_file_that_cannot_be_read_is_not_written_over(ini, name, state):
    raw, mode = UNUSABLE[state]
    ini.write_bytes(raw)
    ini.chmod(mode)
    assert not WRITERS[name][0]()
    ini.chmod(0o600)
    assert ini.read_bytes() == raw


@each_writer
def test_a_change_without_the_lock_is_refused(ini, name):
    before = ini.read_bytes()
    (ini.parent / ".stores.lock").mkdir()
    assert not WRITERS[name][0]()
    assert ini.read_bytes() == before


def test_a_reason_never_quotes_the_file(ini):
    ini.write_text("password = planted-secret\n", encoding="utf-8")
    with pytest.raises(OSError, match=r"config\.ini is damaged .MissingSectionHeaderError.") as refused:
        settings_file.save(ini, "gui", {"theme": "light"})
    assert "planted-secret" not in str(refused.value)


def test_a_restore_keeps_a_damaged_config_aside(ini, tmp_path):
    ini.write_text("password = mine\n", encoding="utf-8")
    backup = tmp_path / "backup.json"
    backup.write_text(json.dumps({"config_ini": "[a]\nb = c\n"}), encoding="utf-8")
    settings_backup.import_from(backup, ini.parent)
    assert ini.read_text(encoding="utf-8") == "[a]\nb = c\n"
    [kept] = ini.parent.glob("config.damaged-*Z.ini")
    assert kept.read_text(encoding="utf-8") == "password = mine\n"


def test_a_restore_over_a_config_that_cannot_be_read_writes_nothing(ini, tmp_path):
    backup = tmp_path / "backup.json"
    backup.write_text(json.dumps({"presets": {"Mine": {}}, "config_ini": "[a]\nb = c\n"}), encoding="utf-8")
    ini.chmod(0)
    with pytest.raises(OSError, match=r"config\.ini cannot be read, and is not written over"):
        settings_backup.import_from(backup, ini.parent)
    ini.chmod(0o600)
    assert ini.read_text(encoding="utf-8") == "[mine]\nkept = yes\n"
    assert not (ini.parent / "presets.json").exists()


# ── no writer beside the one ──────────────────────────────────────────────────

#: What a call that puts bytes in a file, or a file in another's place, is named.
_WRITES = {
    *("atomic_write_config", "atomic_write_text", "write_text", "write_bytes"),
    *("copy", "copy2", "copyfile", "move", "rename"),
}
#: The functions of the app that answer config.ini's path to other files.
_PATHS = {"config_path", "config_file"}


def _called(node):
    return getattr(node.func, "attr", getattr(node.func, "id", ""))


def _writes(node):
    """Whether this call writes a file: ``open`` with a mode that does, and ``replace`` not on text."""
    name = _called(node)
    if name == "open":
        modes = [a.value for a in (*node.args, *(k.value for k in node.keywords)) if isinstance(a, ast.Constant)]
        return any(isinstance(m, str) and re.fullmatch(r"[rbt]*[wax+][wax+bt]*", m) for m in modes)
    if name == "replace":
        return len(node.args) == 1 or getattr(getattr(node.func, "value", None), "id", "") == "os"
    return name in _WRITES


def config_writers(source):
    """The functions in ``source`` with a call that writes config.ini: the call names the file, asks a
    function for its path, or uses a name that was given either."""
    tree = ast.parse(source)
    functions = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    paths = set(_PATHS)

    def names_it(node, given):
        return any(
            (isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.endswith("config.ini"))
            or (isinstance(n, ast.Call) and _called(n) in paths)
            or (isinstance(n, ast.Name) and n.id in given)
            for n in ast.walk(node)
        )

    def given_in(body, given):
        for n in (n for part in body for n in ast.walk(part)):
            if isinstance(n, ast.Assign) and names_it(n.value, given):
                given = given | {t.id for t in n.targets if isinstance(t, ast.Name)}
        return given

    module = given_in([n for n in tree.body if isinstance(n, ast.Assign)], set())
    paths |= {
        f.name
        for f in functions
        for n in ast.walk(f)
        if isinstance(n, ast.Return) and n.value and names_it(n.value, module)
    }
    return {
        f.name
        for f in functions
        for n in ast.walk(f)
        if isinstance(n, ast.Call) and _writes(n) and names_it(n, given_in(f.body, module))
    }


@pytest.mark.parametrize(
    "source",
    [
        "def f(p):\n    (p / 'config.ini').write_text('x')",
        "def f(p):\n    open(p / 'config.ini', 'w').write('x')",
        "def f(p, cfg):\n    atomic_write_config(p / 'config.ini', cfg, mode=0o600)",
        "def f(p):\n    os.replace(p, p.parent / 'config.ini')",
        "def g(p):\n    return p / 'config.ini'\ndef f(cfg):\n    atomic_write_config(g(), cfg)",
        "def f(cfg):\n    settings_devices.config_path().write_text('x')",
        "P = HOME / 'config.ini'\ndef f(cfg):\n    P.write_text('x')",
        "def f(cfg, path=None):\n    path = path or config_file()\n    atomic_write_config(path, cfg)",
    ],
)
def test_the_search_finds_a_planted_writer(source):
    assert "f" in config_writers(source)


@pytest.mark.parametrize(
    "source",
    [
        "def f(p):\n    'config.ini is read here'\n    p.write_text('x')",
        "def f(p):\n    return open(p / 'config.ini').read().replace('a', 'b')",
        "def f(p):\n    settings_file.save(p / 'config.ini', 'gui', {})",
        "def f(p):\n    text = {'a': (p / 'config.ini').read_text()}['a']\n    p.write_text('x')",
    ],
)
def test_the_search_leaves_a_reader_alone(source):
    assert config_writers(source) == set()


def test_no_other_python_writes_config_ini():
    found = set()
    for folder in ("divoom_gui", "divoom_lib", "divoom_client", "scripts", "packaging"):
        for path in (ROOT / folder).rglob("*.py"):
            name = path.relative_to(ROOT).as_posix()
            found |= {(name, function) for function in config_writers(path.read_text(encoding="utf-8"))}
    assert found == set(), "change config.ini through divoom_lib/settings_file.py"


def test_no_other_rust_writes_config_ini():
    """``store_file::change_text`` is the daemon's one way. A file that names config.ini, or asks for
    its path, writes nothing itself."""
    writes = re.compile(r"write_private\(|fs::(write|rename|copy)\(|File::create|OpenOptions|create_beside\(")
    named, found = set(), []
    for crate in ("divoomd", "divoom-menubar", "nowplaying"):
        for path in (ROOT / crate / "src").rglob("*.rs"):
            code = re.sub(r"(?m)^\s*//.*$", "", path.read_text(encoding="utf-8").split("#[cfg(test)]\nmod tests")[0])
            if path.name.endswith("_tests.rs") or not re.search(r'config\.ini"|config_file_path', code):
                continue
            named.add(path.name)
            found += [f"{path.name}: {m[0]}" for m in writes.finditer(code)]
    assert {"mod.rs", "settings_devices.rs"} <= named, "the search looks where the file is named"
    assert found == []
