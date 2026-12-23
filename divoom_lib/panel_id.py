"""Which text names a panel, and the one spelling of its name.

A panel is named by the address of the link that reaches it: the id
CoreBluetooth gives it (a UUID), a Bluetooth MAC, BlueZ's name for one
(``hci0/dev_<MAC>``), or ``LAN:`` and an IPv4 address. ``PanelId.parse`` is the
only place that decides whether a text is one of those, and two ids are the
same panel when their ``PanelId`` is equal, so letter case never splits a
panel in two.

``divoomd/src/panel_id.rs`` is the same rule for the daemon; both run
``tests/fixtures/panel_ids.json``.
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass

_UUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_MAC = re.compile(r"[0-9a-f]{2}(:[0-9a-f]{2}){5}|[0-9a-f]{2}(-[0-9a-f]{2}){5}")
_BLUEZ = re.compile(r"(hci[0-9]+)/dev_([0-9a-f]{2}(?:_[0-9a-f]{2}){5})")
_LAN = "lan:"
_LAN_KEY = "lan-"


@dataclass(frozen=True)
class PanelId:
    """A panel's id, spelled as the daemon spells it. Made by :meth:`parse`."""

    text: str

    def __str__(self) -> str:
        return self.text

    @classmethod
    def parse(cls, text) -> PanelId | None:
        """The panel ``text`` names, or ``None`` when it names none."""
        low = str(text or "").strip().lower()
        if low.startswith(_LAN):
            try:
                return cls(f"LAN:{ipaddress.IPv4Address(low.removeprefix(_LAN))}")
            except ValueError:
                return None
        if _UUID.fullmatch(low):
            return cls(low)
        if _MAC.fullmatch(low):
            return cls(low.replace("-", ":").upper())
        if bluez := _BLUEZ.fullmatch(low):
            return cls(f"{bluez[1]}/dev_{bluez[2].upper()}")
        return None

    @property
    def key(self) -> str:
        """The id as an INI key, which can hold no ``:`` and no capitals."""
        return self.text.lower().replace(":", "-")

    @classmethod
    def from_key(cls, key: str) -> PanelId | None:
        """The panel an INI key names, or ``None``."""
        if key.startswith(_LAN_KEY):
            return cls.parse(_LAN + key.removeprefix(_LAN_KEY))
        return cls.parse(key)
