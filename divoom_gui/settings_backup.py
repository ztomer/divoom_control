"""What the "Backup & Restore" card writes to one file and reads back.

The four stores (``store_file.STORES``) go through their own reader and writer:
the panels' places and links are in the backup since DV.DAMAGEDSTORES, and an
older backup without them leaves those files as they are.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from divoom_gui import store_file
from divoom_lib.utils.atomic_io import atomic_write_text

logger = logging.getLogger("divoom_gui")

#: The backup's key for each file it holds as JSON.
_STORES = {name.removesuffix(".json"): name for name in store_file.STORES}
_OTHERS = {name.removesuffix(".json"): name for name in ("alarms.json", "hotchannel.json", "notification_routing.json")}


def export_to(path: Path, folder: Path) -> None:
    """Write the backup. Raises when a store cannot be read: a backup without
    it would look whole."""
    data = {}
    for key, name in _STORES.items():
        value = store_file.load_or_refuse(folder / name)
        if value is not None:
            data[key] = value

    config_file = folder / "config.ini"
    if config_file.exists():
        data["config_ini"] = config_file.read_text(encoding="utf-8")

    for key, name in _OTHERS.items():
        if (folder / name).exists():
            try:
                data[key] = json.loads((folder / name).read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                logger.warning(f"Failed to read {name} for export: {e}")

    # It holds the account's password and the Wi-Fi panels' tokens.
    atomic_write_text(path, json.dumps(data, indent=2), mode=0o600)


def import_from(path: Path, folder: Path) -> None:
    """Restore what the backup holds. Raises before the first write when a part
    is not what its file holds, or a file it would replace cannot be read."""
    data = json.loads(path.read_text(encoding="utf-8"))
    stores = {key: name for key, name in _STORES.items() if key in data}
    for key, name in stores.items():
        if not store_file.is_whole(name, data[key]):
            raise ValueError(f"the backup's {key} is not what {name} holds; nothing was restored")
        store_file.load_or_refuse(folder / name)

    for key, name in stores.items():
        store_file.change(folder / name, lambda _, value=data[key]: value)
    if "config_ini" in data:
        # It holds the cloud password.
        atomic_write_text(folder / "config.ini", data["config_ini"], mode=0o600)
    for key, name in _OTHERS.items():
        if key in data:
            atomic_write_text(folder / name, json.dumps(data[key], indent=2))
