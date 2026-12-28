"""The devices the app's settings register — the ONE home for that fact.

The hot-channel loop used to keep its own list of devices in
``hotchannel.json`` (``targets``) and its own per-device gallery
(``device_galleries``). That list was EMPTY: the loop was enabled, it was
scheduled, and it fetched nothing and pushed nothing — for 36 days, with
nothing anywhere saying so. Meanwhile the app's settings already knew the
devices: ``config.ini``'s ``[gallery]`` table is keyed by device address and
holds the gallery that device wants.

So the fact lives in the settings, and only in the settings. The GUI writes it
(the Routines card's device toggles, the gallery card's per-device style) and
the daemon reads it (``divoomd/src/settings_devices.rs``). There is no second
list to fill and no second list to drift.

Two facts, in two tables, because they are two choices: a panel may like a
gallery style and take no monthly push::

    [gallery]
    f90d2cc9-420e-65f9-9e06-f9554470fced = 18   <- the style a panel likes
    lan-192.168.1.50 = 3                         <- a key can hold no ":"
    gallery_sort = 1                             <- the table's own settings

    [hot_channel]
    panels = f90d2cc9-420e-65f9-9e06-f9554470fced, LAN:192.168.1.50

A file with no ``panels`` is from an older version, where a ``[gallery]`` row
meant both: its rows ARE its panels, and the first write lists them in
``panels``. ``divoom_lib/panel_id.py`` decides what names a panel. Anything
else in the list is a FINDING: the loop cannot resolve it, and it says so
rather than skipping it in silence.
"""

from __future__ import annotations

import configparser
import logging
import os
from pathlib import Path

from divoom_lib import settings_file
from divoom_lib.panel_id import PanelId

logger = logging.getLogger("divoom_gui")

# The gallery a device gets when the settings name none for it: the cloud's
# own "Recommend" gallery (classify 18), which is what the owner calls
# "monthly best". The same constant as the daemon's
# `cloud_category::DEFAULT_GALLERY_CLASSIFY`.
DEFAULT_CLASSIFY = 18

# The `[gallery]` table's own keys — settings, NOT devices. `matrixwall` is the
# style of the virtual wall, which is no panel.
RESERVED_KEYS = ("default", "matrixwall", "gallery_sort", "gallery_file_size")

# The ones that hold a style: with no panel selected, and with the wall.
_STYLE_KEYS = ("default", "matrixwall")

# Where the list of panels the hot channel pushes to is kept.
PANELS_SECTION = "hot_channel"
PANELS_OPTION = "panels"

# The environment override, so a test can point the table somewhere else.
CONFIG_ENV = "DIVOOM_CONTROL_CONFIG"


def config_path() -> Path:
    """Where the settings live."""
    override = os.environ.get(CONFIG_ENV)
    if override:
        return Path(override)
    return Path.home() / ".config" / "divoom-control" / "config.ini"


def _read_or_empty() -> configparser.ConfigParser:
    """The settings file for a reader. Never raises."""
    try:
        parser = configparser.ConfigParser()
        parser.read(config_path(), encoding="utf-8")
        return parser
    except Exception as e:  # a broken settings file is not a crash
        logger.warning("Could not read %s: %s", config_path(), e)
        return configparser.ConfigParser()


def _panel_ids(texts) -> tuple[list[PanelId], list[str]]:
    """The panels ``texts`` name, each once and in order, and the texts that
    name none."""
    panels: dict[PanelId, None] = {}
    refused = []
    for text in filter(None, (str(t).strip() for t in texts or [])):
        panel = PanelId.parse(text)
        if panel is None:
            refused.append(text)
        else:
            panels[panel] = None
    if refused:
        logger.warning("Not a panel the hot channel can reach: %s", ", ".join(refused))
    return list(panels), refused


def _registered(parser: configparser.ConfigParser) -> list[PanelId]:
    """The panels the settings push to."""
    listed = parser.get(PANELS_SECTION, PANELS_OPTION, fallback=None)
    if listed is not None:
        return _panel_ids(listed.split(","))[0]
    if not parser.has_section("gallery"):
        return []
    rows = (PanelId.from_key(key) for key in parser.options("gallery") if key not in RESERVED_KEYS)
    return list(dict.fromkeys(panel for panel in rows if panel))


def _store_registered(parser: configparser.ConfigParser, panels: list[PanelId]) -> None:
    if not parser.has_section(PANELS_SECTION):
        parser.add_section(PANELS_SECTION)
    parser.set(PANELS_SECTION, PANELS_OPTION, ", ".join(map(str, panels)))


def _style(parser: configparser.ConfigParser, key: str) -> int:
    """The style row ``key`` names, else the table's ``default``, else the
    cloud's own default."""
    fallback = _classify_or(parser.get("gallery", "default", fallback=None), DEFAULT_CLASSIFY)
    return _classify_or(parser.get("gallery", key, fallback=None), fallback)


def _style_key(address: str) -> str | None:
    """The ``[gallery]`` row that holds ``address``'s style: a panel's, the
    wall's, or ``default`` when no panel is named. ``None`` for anything else."""
    name = str(address or "").strip().lower() or "default"
    if name in _STYLE_KEYS:
        return name
    panel = PanelId.parse(name)
    return panel.key if panel else None


def registered_devices() -> list[tuple[str, int]]:
    """The devices the settings register, with the gallery each one wants."""
    parser = _read_or_empty()
    return [(str(panel), _style(parser, panel.key)) for panel in _registered(parser)]


def device_classify(address: str) -> int:
    """The gallery one device wants, registered or not."""
    return _style(_read_or_empty(), _style_key(address) or "default")


def has_style(address: str) -> bool:
    """Whether a style was chosen for this device. Without one it gets the table's ``default``, the style
    picked with no panel selected, else the cloud's own."""
    return _as_classify(_read_or_empty().get("gallery", _style_key(address) or "default", fallback=None)) is not None


def set_style(address: str, classify: int) -> bool:
    """Remember the gallery style ``address`` likes. It registers nothing: a
    panel taken off the hot channel stays off when its style is changed."""
    key = _style_key(address)
    if key is None:
        logger.warning("No gallery style kept for %r: it names no panel", address)
        return False

    def edit(parser: configparser.ConfigParser) -> None:
        # Before the row is added: in an older file a row IS a registration.
        _store_registered(parser, _registered(parser))
        if not parser.has_section("gallery"):
            parser.add_section("gallery")
        parser.set("gallery", key, str(int(classify)))

    try:
        settings_file.change(config_path(), edit)
        return True
    except (OSError, TypeError, ValueError) as e:
        logger.warning("Could not save the gallery style to %s: %s", config_path(), e)
        return False


def _classify_or(value, fallback: int) -> int:
    """The gallery ``value`` names, else ``fallback``. The one place that asks,
    because the obvious ``or`` is wrong: gallery 0 is the style New."""
    classify = _as_classify(value)
    return fallback if classify is None else classify


def _as_classify(value) -> int | None:
    """A gallery id (0 is one: the style New), or ``None`` when the value is not one."""
    try:
        classify = int(str(value).strip())
    except TypeError, ValueError:
        return None
    return classify if classify >= 0 else None


def set_registered(addresses, galleries=None, known=None) -> bool:
    """Register ``addresses``; unregister only the devices the caller SAW.

    ``known`` is the set of devices the caller had in front of it. A device
    is unregistered only if it was in ``known`` and is not in ``addresses``.
    A caller that saw NOTHING unregisters nothing.

    That rule exists because the alternative was measured: the Routines card's
    toggles wrote the whole device list, and a write whose list happened to be
    empty (the card had not rendered yet, or was mid-rebuild) REPLACED the
    table with nothing -- four registered devices gone from the settings in
    one write, silently. A write that could wipe a fact because the caller's
    list was incomplete is the same defect as the empty list that started
    this: the fact was in two places and only one of them was ever filled in.

    ``galleries`` optionally carries a per-device gallery (address → id); an
    address that already had one keeps it, and one taken off keeps it too: the
    style is the panel's, not the push's. One that had none has none still: a
    row written for it would read as a choice nobody made. The rest of the
    settings file is untouched.

    An address that names no panel is refused, by name in the log, and the
    others are saved. ``True`` only when every one of them was.
    """
    wanted, refused = _panel_ids(addresses)
    seen, _ = _panel_ids(known)
    chosen = galleries if isinstance(galleries, dict) else {}
    styles = {PanelId.parse(address): style for address, style in chosen.items()}

    def edit(parser: configparser.ConfigParser) -> None:
        stays = [p for p in _registered(parser) if p not in seen or p in wanted]
        _store_registered(parser, list(dict.fromkeys(stays + wanted)))
        if not parser.has_section("gallery"):
            parser.add_section("gallery")
        for panel in wanted:
            if (style := _as_classify(styles.get(panel))) is not None:
                parser.set("gallery", panel.key, str(style))

    try:
        settings_file.change(config_path(), edit)
        return not refused
    except Exception as e:
        logger.error("Could not write the hot channel's panels to %s: %s", config_path(), e)
        return False
