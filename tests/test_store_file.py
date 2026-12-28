"""`divoom_gui/store_file.py`'s own rules; what the app does with them is in
test_damaged_stores.py. The daemon's `store_file.rs` has the same tests."""

import fcntl
import json
import os
import re
import time
from pathlib import Path

import pytest

from divoom_gui import store_file
from divoom_lib.utils import store_lock

NOON = time.gmtime(1_798_027_200)
RUST = Path(__file__).parent.parent / "divoomd" / "src"


def test_three_damaged_files_in_one_second_have_three_names(tmp_path):
    path = tmp_path / "links.json"
    for text in ("one", "two", "three"):
        path.write_text(text)
        store_lock.put_aside(path, NOON)
    kept = {p.name: p.read_text() for p in tmp_path.iterdir()}
    assert kept == {
        "links.damaged-20261223T120000Z.json": "one",
        "links.damaged-20261223T120000Z-2.json": "two",
        "links.damaged-20261223T120000Z-3.json": "three",
    }
    assert {p.stat().st_mode & 0o777 for p in tmp_path.iterdir()} == {0o600}


@pytest.mark.parametrize(
    "raw",
    [b"", b'"\xff\xfe"', b"[" * 200_000, b'{"x": NaN}', b"[]", b'{"links": [{"id": 1, "args": {}}]}', b'{"wall": {}}'],
    ids=["empty", "not text", "too deep", "NaN", "a list", "an id that is a number", "a wall without slots"],
)
def test_what_is_damaged(tmp_path, raw):
    path = tmp_path / "links.json"
    path.write_bytes(raw)
    assert store_file.load(path) == {}
    [kept] = tmp_path.glob("links.damaged-*")
    assert kept.read_bytes() == raw


SHAPES = json.loads((Path(__file__).parent / "fixtures" / "store_shapes.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", [name for name in SHAPES if name != "about"])
def test_the_shapes_the_daemon_reads_too(tmp_path, name):
    for text, whole in SHAPES[name]:
        (tmp_path / name).write_text(text)
        store_file.load(tmp_path / name)
        assert (tmp_path / name).exists() is whole, text


def test_the_reason_never_quotes_the_file(tmp_path, caplog):
    (tmp_path / "presets.json").write_text('{"token": 918273645x}')
    store_file.load(tmp_path / "presets.json")
    assert "not JSON at line 1, column 20" in caplog.text
    assert "918273645" not in caplog.text


def test_a_blocked_file_is_named_once_and_again_after_it_was_good(tmp_path, caplog):
    path = tmp_path / "presets.json"
    path.mkdir()
    for _ in range(3):
        assert store_file.load(path) == {}
    assert caplog.text.count("presets.json cannot be read") == 1
    path.rmdir()
    store_file.load(path)
    path.mkdir()
    store_file.load(path)
    assert caplog.text.count("presets.json cannot be read") == 2


def test_what_cannot_be_put_aside_is_blocked(tmp_path):
    path = tmp_path / "presets.json"
    path.write_text("damaged")
    (tmp_path / store_lock.LOCK_NAME).touch()
    tmp_path.chmod(0o500)
    try:
        with pytest.raises(store_file.StoreBlocked, match="cannot be put aside"):
            store_file.change(path, lambda value: value)
    finally:
        tmp_path.chmod(0o700)
    assert path.read_text() == "damaged"


def test_a_folder_that_cannot_be_locked_refuses_the_change(tmp_path):
    (tmp_path / store_lock.LOCK_NAME).mkdir()
    with pytest.raises(store_file.StoreBlocked, match="cannot be locked"):
        store_file.change(tmp_path / "presets.json", lambda value: value)


def test_a_change_that_fails_leaves_the_file_and_the_lock_free(tmp_path):
    path = tmp_path / "presets.json"
    path.write_text('{"Mine": {}}')
    with pytest.raises(ValueError, match="not JSON compliant"):
        store_file.change(path, lambda value: {**value, "x": float("nan")})
    assert path.read_text() == '{"Mine": {}}'
    assert store_file.change(path, lambda value: {**value, "x": 1}) == {"Mine": {}, "x": 1}
    assert json.loads(path.read_text()) == {"Mine": {}, "x": 1}


def test_a_lock_another_program_holds_ends_the_wait(tmp_path):
    fd = os.open(tmp_path / store_lock.LOCK_NAME, os.O_CREAT | os.O_WRONLY)
    fcntl.flock(fd, fcntl.LOCK_EX)
    waits = store_lock.lock(tmp_path / "presets.json", patience=0)
    with pytest.raises(store_file.StoreBlocked, match="does not let go"):
        waits.__enter__()
    os.close(fd)
    with store_lock.lock(tmp_path / "presets.json", patience=0):
        pass


def test_the_daemon_takes_the_same_lock_and_gives_the_same_name():
    """Two locks, or two names, would be no protection from the other program."""
    rust = (RUST / "store_file.rs").read_text(encoding="utf-8")
    assert re.search(r'LOCK_NAME: &str = "(.*)";', rust)[1] == store_lock.LOCK_NAME
    assert "try_lock()" in rust  # flock, on macOS and Linux
    # Each side's test pins the name for the same second.
    assert '"a.damaged-20261223T120000Z-2.json"' in (RUST / "store_file_tests.rs").read_text(encoding="utf-8")
