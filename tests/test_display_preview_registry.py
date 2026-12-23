"""The play_gallery_art API bridge: what it refuses, and that a cached file goes to the panel named."""

from pathlib import Path
from unittest.mock import MagicMock, patch

from divoom_gui.gallery_sync import GallerySyncMixin


class DummyApi(GallerySyncMixin):
    def __init__(self):
        self._daemon_client = MagicMock()
        self._window = MagicMock()

    def _client(self):
        return self._daemon_client

    def display_wall_image(self, mac: str, path: str, cell_size: int | None = None) -> dict:
        return {"success": True, "mac": mac, "path": path}


def test_play_gallery_art_missing_file_id():
    api = DummyApi()
    res = api.play_gallery_art("11:22:33:44:55:01", "")
    assert res == {"success": False, "error": "missing file_id"}


def test_play_gallery_art_naming_no_panel_is_refused():
    """P5.7: it pushed to the panel the bench selected when it RAN."""
    res = DummyApi().play_gallery_art("", "art123")
    assert res == {"success": False, "error": "No panel selected"}


def test_play_gallery_art_cached_file(tmp_path: Path):
    api = DummyApi()
    cache_dir = tmp_path / ".config" / "divoom-control" / "cache_gallery"
    cache_dir.mkdir(parents=True, exist_ok=True)
    file_id = "group1/M00/01/TEST/art123"
    safe_name = file_id.replace("/", "_")
    gif_file = cache_dir / f"{safe_name}.gif"
    gif_file.write_bytes(
        b"GIF89a\x01\x00\x01\x00\x80\x00\x00\xff\xff\xff\x00\x00\x00!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
    )

    with patch.object(Path, "home", return_value=tmp_path):
        res = api.play_gallery_art("11:22:33:44:55:01", file_id)
        assert res.get("success") is True
        assert res.get("path") == str(gif_file.absolute())
        assert res.get("mac") == "11:22:33:44:55:01"
