"""A settings file that is never lost to a bad read (DV.DAMAGEDSTORES).

Every store used to read "missing", "damaged" and "not readable" as the same
thing, nothing saved, and the next write went over whatever was there. They are
told apart here:

- missing: nothing was saved. Start with the default.
- damaged: the bytes were read and are not what the file holds. It is renamed
  to ``<name>.damaged-<UTC time>.json``, never over an earlier one, and the app
  starts with the default. The log and the page name both files.
- blocked: the file could not be read (permission, disk), or a damaged one could
  not be put aside. It is left as it is, and a change is refused with the reason.

A change is made to what is on the disk at that moment, under one lock per
folder, because the daemon writes some of these files too. The lock is
``flock``, as in ``single_instance``. A read takes no lock: every write is a
rename of a whole file.

``divoomd/src/store_file.rs`` is the same rules for the daemon;
``tests/test_store_file.py`` holds the two together.
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from divoom_lib.utils.atomic_io import atomic_write_text

logger = logging.getLogger("divoom_gui.store_file")

#: The lock every change in a folder takes, in the daemon too.
LOCK_NAME = ".stores.lock"

#: How long a change waits for another program's. A write takes milliseconds, so
#: a lock held for this long belongs to a program that hangs.
PATIENCE_S = 5.0


class StoreBlocked(OSError):
    """The file is left as it is; the text says why, for the log and the page."""


class _Damaged(ValueError):
    pass


def _is_presets(value: Any) -> bool:
    return isinstance(value, dict) and _is_rows(value.get("lan_devices") or [])


def _is_layout(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and isinstance(value.get("devices", {}), dict)
        and isinstance(value.get("rooms", []), list)
    )


def _is_links(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and _is_rows(value.get("links", []))
        and all(isinstance(link.get("id"), str) and "args" in link for link in value.get("links", []))
        and (value.get("wall") is None or _is_wall(value["wall"]))
    )


def _is_wall(value: Any) -> bool:
    return isinstance(value, dict) and isinstance(value.get("slots"), dict) and type(value.get("cell_size")) is int


def _is_rows(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(row, dict) for row in value)


#: Each store: what it holds when it is missing, and its shape. In the order a
#: restore writes them: the daemon drops a place in the layout when neither the
#: found panels nor the links name its panel, so the layout comes last.
STORES: dict[str, tuple[Callable[[], Any], Callable[[Any], bool]]] = {
    "presets.json": (dict, _is_presets),
    "discovered_devices.json": (list, _is_rows),
    "links.json": (dict, _is_links),
    "topology.json": (dict, _is_layout),
}

_said: dict[Path, str] = {}


def is_whole(name: str, value: Any) -> bool:
    """Whether ``value`` has the shape of the store ``name``."""
    return STORES[name][1](value)


def load(path: Path) -> Any:
    """What the store holds, or its default. A damaged one is put aside; why a
    blocked one is left alone goes to the log, once."""
    try:
        value = _load(path)
    except StoreBlocked as e:
        if _said.get(path) != str(e):
            _said[path] = str(e)
            logger.warning(str(e))
        return STORES[path.name][0]()
    _said.pop(path, None)
    return STORES[path.name][0]() if value is None else value


def load_or_refuse(path: Path) -> Any:
    """What the store holds, or None when it holds nothing. Raises
    ``StoreBlocked`` when it cannot be read: for a caller that must not take
    "cannot be read" for "nothing saved"."""
    return _load(path)


def change(path: Path, edit: Callable[[Any], Any]) -> Any:
    """Write ``edit(what the store holds now)``, and return it.

    ``edit`` must not read or change another store: the lock is the folder's.
    Raises ``StoreBlocked`` when the file cannot be read or locked, ``OSError``
    when it cannot be written; it is then as it was.
    """
    with _lock(path):
        value = _settle(path)
        value = edit(STORES[path.name][0]() if value is None else value)
        atomic_write_text(path, json.dumps(value, indent=2, allow_nan=False))
    return value


def notes(folder: Path) -> list[str]:
    """What the page says about the stores in ``folder``: each damaged file that
    was kept, and each store that cannot be read."""
    found = []
    for name in STORES:
        path = folder / name
        kept = sorted(p.name for p in folder.glob(f"{path.stem}.damaged-*"))
        found += [f"{name} was damaged. It is kept as {k}, and a new one was started." for k in kept]
        try:
            _read(path)
        except StoreBlocked as e:
            found.append(str(e))
        except _Damaged:
            pass  # its owner puts it aside when it reads it
    return found


def _load(path: Path) -> Any:
    try:
        return _read(path)
    except _Damaged:
        # Read again under the lock: another program may have put it aside and
        # written a good one since.
        with _lock(path):
            return _settle(path)


def _read(path: Path) -> Any:
    """The store's value, or None when there is no file."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as e:
        raise StoreBlocked(f"{path.name} cannot be read, and is not written over: {e.strerror}") from None
    # The reason goes to the log, so it never quotes the file: it can hold a
    # Wi-Fi panel's token.
    try:
        value = json.loads(raw.decode("utf-8"), parse_constant=_no_constant)
    except json.JSONDecodeError as e:
        raise _Damaged(f"not JSON at line {e.lineno}, column {e.colno}") from None
    except (ValueError, RecursionError) as e:
        raise _Damaged(f"not JSON ({type(e).__name__})") from None
    if not is_whole(path.name, value):
        raise _Damaged("not what this file holds")
    return value


def _no_constant(name: str) -> None:
    raise ValueError(name)  # NaN is not JSON, and the daemon cannot read it


def _settle(path: Path) -> Any:
    """Read under the lock, and put a damaged file aside."""
    try:
        return _read(path)
    except _Damaged as e:
        why = str(e)
    try:
        kept = _put_aside(path, time.gmtime())
    except OSError as e:
        raise StoreBlocked(
            f"{path.name} is damaged ({why}) and cannot be put aside, so it is not written over: {e.strerror}"
        ) from None
    logger.warning(f"{path.name} was damaged ({why}); it is kept as {kept}, and a new one is started")
    return None


def _put_aside(path: Path, now: time.struct_time) -> Path:
    """Rename ``path`` to its dated name, or the first free one after it."""
    path.chmod(0o600)  # the bytes may hold a token, whatever mode the file had
    dated = f"{path.stem}.damaged-{time.strftime('%Y%m%dT%H%M%SZ', now)}"
    kept, n = path.with_name(f"{dated}.json"), 1
    while os.path.lexists(kept):
        n += 1
        kept = path.with_name(f"{dated}-{n}.json")
    path.rename(kept)
    return kept


@contextmanager
def _lock(path: Path, patience: float | None = None) -> Iterator[None]:
    name = path.parent / LOCK_NAME
    give_up = time.monotonic() + (PATIENCE_S if patience is None else patience)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(name, os.O_CREAT | os.O_WRONLY, 0o600)
    except OSError as e:
        raise StoreBlocked(f"{path.name} is not written: {name} cannot be locked: {e.strerror}") from None
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= give_up:
                    raise StoreBlocked(
                        f"{path.name} is not written: another program holds {name} and does not let go"
                    ) from None
                time.sleep(0.005)
        yield
    finally:
        os.close(fd)
