"""The one place that changes ``config.ini`` (DV.PANELCHOICES).

Ten calls of the app and the daemon's sign-in each change a few settings of this one file. A change is
made to what is on the disk at that moment, under the settings folder's lock (``store_lock``), which
the daemon takes too (``store_file::change_text``). A file that cannot be read, or is no ini, is left as
it is and the change is refused with the reason: it holds the account and every other setting.

The file holds the cloud password where there is no keychain, so it is written 0600, and no reason
quotes it.
"""

from __future__ import annotations

import configparser
import contextlib
import logging
import time
from collections.abc import Callable, Mapping
from pathlib import Path

from divoom_lib.utils.atomic_io import atomic_write_config, atomic_write_text
from divoom_lib.utils.store_lock import StoreBlocked, lock, put_aside

logger = logging.getLogger("divoom_lib.settings_file")


class _Damaged(ValueError):
    pass


def change(path: Path, edit: Callable[[configparser.ConfigParser], None]) -> None:
    """Let ``edit`` change the settings on the disk now, and write them.

    ``edit`` must not change this file or a store by another call: the lock is the folder's.
    Raises ``StoreBlocked``, an ``OSError``, when the file cannot be read or locked; the file is as it was.
    """
    with lock(path):
        try:
            parser = _read(path)
        except _Damaged as e:
            raise StoreBlocked(f"{path.name} is damaged ({e}), and is not written over") from None
        edit(parser)
        atomic_write_config(path, parser, mode=0o600)


def save(path: Path, section: str, settings: Mapping[str, str]) -> None:
    """Store ``settings`` in ``section``; every other one stays. Raises as ``change`` does."""

    def put(parser: configparser.ConfigParser) -> None:
        if not parser.has_section(section):
            parser.add_section(section)
        for key, value in settings.items():
            parser.set(section, key, value)

    change(path, put)


def replace(path: Path, text: str) -> None:
    """Write a restored file over this one. A damaged one is put aside first; one that cannot be
    read is left, and ``StoreBlocked`` says why."""
    with lock(path):
        try:
            _read(path)
        except _Damaged as e:
            kept = put_aside(path, time.gmtime())
            logger.warning("%s was damaged (%s); it is kept as %s", path.name, e, kept)
        atomic_write_text(path, text, mode=0o600)


def refuse_unreadable(path: Path) -> None:
    """Raises ``StoreBlocked`` when ``replace`` would, for a caller that writes other files first."""
    with contextlib.suppress(_Damaged):  # ``replace`` puts it aside
        _read(path)


def _read(path: Path) -> configparser.ConfigParser:
    """The settings, none when there is no file. ``ConfigParser.read`` would skip a file it cannot
    open, and the next write would go over it."""
    parser = configparser.ConfigParser()
    try:
        parser.read_string(path.read_bytes().decode("utf-8"))
    except FileNotFoundError:
        pass
    except OSError as e:
        raise StoreBlocked(f"{path.name} cannot be read, and is not written over: {e.strerror}") from None
    except (configparser.Error, ValueError) as e:
        raise _Damaged(type(e).__name__) from None
    return parser
