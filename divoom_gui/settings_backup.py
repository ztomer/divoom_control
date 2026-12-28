"""What the "Backup & Restore" card writes to one file and reads back.

The four stores (``store_file.STORES``) go through their own reader and writer:
the panels' places and links are in the backup since DV.DAMAGEDSTORES, and an
older backup without them leaves those files as they are.

One rule, ``_text_of``, says what each part may hold. A restore asks it for every
part before the first write, and a backup is written by it too, so what is backed
up can be restored (DV.TOKENCORRECTED).
"""

from __future__ import annotations

import configparser
import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from divoom_gui import store_file
from divoom_lib import settings_file
from divoom_lib.utils.atomic_io import atomic_write_text

logger = logging.getLogger("divoom_gui")

#: The backup's key for each file it holds as JSON.
_STORES = {name.removesuffix(".json"): name for name in store_file.STORES}
#: The same for the files that are not stores, each with the shape its readers take.
_OTHERS: dict[str, tuple[str, Callable[[Any], bool]]] = {
    # An older app kept one list, which today's reads as no alarms.
    "alarms": ("alarms.json", lambda value: isinstance(value, (dict, list))),
    "hotchannel": ("hotchannel.json", lambda value: isinstance(value, dict)),
    "notification_routing": (
        "notification_routing.json",
        lambda value: isinstance(value, list) and all(isinstance(rule, list) for rule in value),
    ),
}


def _text_of(key: str, value: Any) -> str:
    """The text of the file that the backup's ``key`` is kept in. Raises
    ``ValueError`` when ``value`` is not what that file holds; the reason goes to
    the log, so it never quotes the value."""
    try:
        if key == "config_ini":
            if not isinstance(value, str):
                raise ValueError("not text")
            value.encode("utf-8")
            configparser.ConfigParser().read_string(value)  # as the app reads it
            return value
        whole = store_file.is_whole(_STORES[key], value) if key in _STORES else _OTHERS[key][1](value)
        if not whole:
            raise ValueError("another shape")
        return json.dumps(value, indent=2, allow_nan=False)
    except ValueError, configparser.Error:
        name = "config.ini" if key == "config_ini" else f"{key}.json"
        raise ValueError(f"{key} is not what {name} holds") from None


def export_to(path: Path, folder: Path) -> None:
    """Write the backup. Raises when a store cannot be read: a backup without
    it would look whole."""
    data = {}
    for key, name in _STORES.items():
        value = store_file.load_or_refuse(folder / name)
        if value is not None:
            _text_of(key, value)
            data[key] = value

    settings = folder / "config.ini"
    if settings.exists():
        data["config_ini"] = _text_of("config_ini", settings.read_text(encoding="utf-8"))

    for key, (name, _) in _OTHERS.items():
        if (folder / name).exists():
            try:
                value = json.loads((folder / name).read_text(encoding="utf-8"))
                _text_of(key, value)
                data[key] = value
            except (OSError, ValueError) as e:
                logger.warning(f"Failed to read {name} for export: {e}")

    # It holds the account's password and the Wi-Fi panels' tokens.
    atomic_write_text(path, json.dumps(data, indent=2), mode=0o600)


def import_from(path: Path, folder: Path) -> None:
    """Restore what the backup holds. Raises before the first write when a part
    is not what its file holds, or a file it would replace cannot be read."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("the file is not a backup; nothing was restored")
    try:
        texts = {key: _text_of(key, data[key]) for key in (*_STORES, "config_ini", *_OTHERS) if key in data}
    except ValueError as e:
        raise ValueError(f"the backup's {e}; nothing was restored") from None
    stores = {key: name for key, name in _STORES.items() if key in data}
    # After the whole backup is checked: this puts a damaged file aside.
    for name in stores.values():
        store_file.load_or_refuse(folder / name)
    if "config_ini" in texts:
        settings_file.refuse_unreadable(folder / "config.ini")

    # One change after the other: each takes the folder's lock.
    for key, name in stores.items():
        store_file.change(folder / name, lambda _, value=data[key]: value)
    if "config_ini" in texts:
        settings_file.replace(folder / "config.ini", texts["config_ini"])
    for key, (name, _) in _OTHERS.items():
        if key in texts:
            atomic_write_text(folder / name, texts[key])
