"""The hot channel's panel list saves whole and stays as set (DV.HOTCHANNELSAVE).

Driven through the bridge calls the page makes. Two faults, both from one
table: a Wi-Fi or MAC address has a ``:`` in it, which an INI key cannot hold,
so one of them in the list lost the whole save; and a row meant both "this
panel likes style 3" and "push to this panel", so looking at the gallery put a
panel back that had been taken off.
"""

import json
from pathlib import Path

import pytest

from divoom_lib import settings_devices as sd
from tests.support.gallery_sync_common import _Host

BLE = "f90d2cc9-420e-65f9-9e06-f9554470fced"
OTHER = "a9fccb71-3d3d-4de3-c381-0de382cdc4aa"
LAN = "LAN:192.168.1.50"
MAC = "AA:00:00:00:00:01"
FIXTURE = Path(__file__).parent / "fixtures" / "hot_channel_config.ini"


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv(sd.CONFIG_ENV, raising=False)
    folder = tmp_path / ".config" / "divoom-control"
    folder.mkdir(parents=True)
    return folder / "config.ini"


def save(host, checked, known=None):
    return host.set_sync_targets(json.dumps({"checked": checked, "known": known or checked}))


def ticked(host):
    return [c["address"] for c in json.loads(host.get_sync_candidates()) if c["selected"]]


def on(host):
    return [address for address, _ in sd.registered_devices()]


@pytest.mark.parametrize("panel", [LAN, MAC, "hci0/dev_AA_00_00_00_00_02"])
def test_a_list_with_a_panel_of_any_link_saves_whole(config, panel):
    host = _Host()
    assert save(host, [BLE, panel, OTHER]) is True
    assert on(host) == [BLE, panel, OTHER]


def test_the_card_shows_a_saved_panel_ticked_once_however_it_is_spelled(config):
    (config.parent / "discovered_devices.json").write_text(
        json.dumps([{"address": BLE.upper(), "name": "Desk"}, {"address": MAC, "name": "Shelf"}])
    )
    host = _Host()
    assert save(host, [BLE, MAC, LAN]) is True
    assert ticked(host) == [BLE.upper(), MAC, LAN]


def add_wifi(config, *ips):
    rows = [{"ip": ip, "token": 7} for ip in ips]
    (config.parent / "presets.json").write_text(json.dumps({"lan_devices": rows}))


def test_a_wifi_panel_added_in_settings_is_offered_by_its_address(config):
    """DV.PANELCHOICES: the card never read the Wi-Fi panels a person typed in."""
    add_wifi(config, "192.168.1.50", "abc")
    (card,) = json.loads(_Host().get_sync_candidates())
    assert (card["address"], card["name"], card["selected"]) == (LAN, "Wi-Fi: 192.168.1.50", False)
    assert "token" not in card, "the token stays in presets.json"


def test_a_wifi_panel_is_offered_once_whatever_else_names_it(config):
    add_wifi(config, "192.168.1.50", "192.168.1.50")
    (config.parent / "discovered_devices.json").write_text(json.dumps([{"address": LAN, "name": "Den"}]))
    host = _Host()
    host.wall_slots = {LAN.lower(): {"name": "Wall"}}
    assert save(host, [LAN]) is True
    (card,) = json.loads(host.get_sync_candidates())
    assert (card["address"], card["name"], card["selected"]) == (LAN, "Den", True)


def test_a_wifi_panel_already_pushed_to_stays_on_when_another_switch_is_saved(config):
    """The card now shows a panel the settings held before: the next save must not
    read it as taken off."""
    host = _Host()
    assert save(host, [LAN]) is True
    add_wifi(config, "192.168.1.50", "192.168.1.51")
    shown = [c["address"] for c in json.loads(host.get_sync_candidates())]
    assert shown == [LAN, "LAN:192.168.1.51"]
    assert save(host, [*ticked(host), BLE], shown) is True
    assert on(host) == [LAN, BLE]


@pytest.mark.parametrize("panel", [BLE, BLE.upper(), LAN, MAC])
def test_a_panel_taken_off_stays_off_after_a_style_click(config, panel):
    host = _Host()
    assert save(host, [panel, OTHER]) is True
    assert save(host, [OTHER], known=[panel, OTHER]) is True
    assert host.set_gallery_style(panel, 3) is True
    assert on(host) == [OTHER]
    assert host.get_gallery_style(panel) == 3, "the style is still remembered"
    assert save(host, [panel, OTHER]) is True
    assert dict(sd.registered_devices())[OTHER] == 18
    assert host.get_gallery_style(panel) == 3, "ticking the panel again keeps its style"


def test_the_last_panel_taken_off_stays_off_after_a_style_click(config):
    host = _Host()
    assert save(host, [BLE]) is True
    assert save(host, [], known=[BLE]) is True
    assert host.set_gallery_style(BLE, 3) is True
    assert on(host) == []


def test_an_older_file_keeps_its_panels_through_the_first_style_click(config):
    """Until this version a row in ``[gallery]`` WAS the registration."""
    config.write_text(f"[gallery]\n{BLE} = 17\ngallery_sort = 1\n", encoding="utf-8")
    host = _Host()
    assert on(host) == [BLE]
    assert host.set_gallery_style(OTHER, 3) is True
    assert sd.registered_devices() == [(BLE, 17)]
    assert host.get_gallery_style(OTHER) == 3


def test_text_that_names_no_panel_is_refused_and_the_rest_is_saved(config, caplog):
    host = _Host()
    assert save(host, ["Timoo-light-4", LAN]) is False
    assert on(host) == [LAN]
    assert "Timoo-light-4" in caplog.text
    assert host.set_gallery_style("Timoo-light-4", 3) is False
    assert "timoo" not in config.read_text(encoding="utf-8").lower()


def test_the_walls_style_is_kept_and_is_no_panel(config):
    host = _Host()
    assert host.set_gallery_style("MatrixWall", 3) is True
    assert host.get_gallery_style("MatrixWall") == 3
    assert on(host) == []


def test_a_list_edited_by_hand_loses_only_what_names_no_panel(config, caplog):
    config.write_text(f"[hot_channel]\npanels = {LAN}, desk, , {LAN.lower()}\n", encoding="utf-8")
    assert sd.registered_devices() == [(LAN, 18)]
    assert "desk" in caplog.text


def test_a_settings_file_that_cannot_be_read_is_not_overwritten(config):
    """A write starts from what is there; what cannot be read cannot be kept."""
    broken = "[gui]\ntimeout = 120\n[gui]\ntimeout = 9\n"
    config.write_text(broken, encoding="utf-8")
    host = _Host()
    assert save(host, [BLE]) is False
    assert host.set_gallery_style(BLE, 3) is False
    assert config.read_text(encoding="utf-8") == broken


def test_the_file_is_the_one_the_daemon_is_tested_on(config):
    """``divoomd/src/settings_devices.rs`` reads this same fixture."""
    config.write_text("[gallery]\ngallery_sort = 1\n", encoding="utf-8")
    host = _Host()
    assert save(host, [BLE, LAN, MAC]) is True
    assert host.set_gallery_style(MAC, 9) is True
    assert host.set_gallery_style(OTHER, 3) is True
    assert config.read_text(encoding="utf-8") == FIXTURE.read_text(encoding="utf-8")


def test_a_style_that_is_no_number_changes_nothing(config):
    assert _Host().set_gallery_style(BLE, "oops") is False
    assert not config.exists()


def cards(host):
    return {c["address"]: (c["gallery_style"], c["style_chosen"]) for c in json.loads(host.get_sync_candidates())}


def test_the_card_tells_a_chosen_style_from_none(config):
    """With none chosen a push sends the gallery's own default; ticking the panel is no choice of a style."""
    host = _Host()
    assert save(host, [BLE, LAN, OTHER]) is True
    assert host.set_gallery_style(LAN, 18) is True
    assert cards(host) == {BLE: (18, False), LAN: (18, True), OTHER: (18, False)}
    # The style picked with no panel selected is what a panel without its own gets, ticked before or after.
    assert host.set_gallery_style("", 3) is True
    assert save(host, [BLE, LAN, OTHER, MAC]) is True
    assert cards(host) == {BLE: (3, False), LAN: (18, True), OTHER: (3, False), MAC: (3, False)}
    assert dict(sd.registered_devices()) == {BLE: 3, LAN: 18, OTHER: 3, MAC: 3}
