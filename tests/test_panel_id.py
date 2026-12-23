"""One rule for what names a panel, in two languages: these cases are the
daemon's too (``divoomd/src/panel_id.rs`` runs the same file)."""

import json
from pathlib import Path

import pytest

from divoom_lib.panel_id import PanelId

CASES = json.loads((Path(__file__).parent / "fixtures" / "panel_ids.json").read_text(encoding="utf-8"))["cases"]


@pytest.mark.parametrize(("text", "canonical", "key"), CASES)
def test_the_shared_cases(text, canonical, key):
    panel = PanelId.parse(text)
    if canonical is None:
        assert panel is None
        return
    assert (str(panel), panel.key) == (canonical, key)
    assert PanelId.parse(canonical) == panel
    assert PanelId.from_key(key) == panel


def test_no_text_is_no_panel():
    assert PanelId.parse(None) is None
    assert PanelId.from_key("lan-not-an-ip") is None
