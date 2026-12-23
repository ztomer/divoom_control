"""R42: the wall split cache (the settings backup tests are in tests/test_r42_fixes.py)."""

import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

sys.path.append(str(Path(__file__).parent.parent))


@pytest.mark.asyncio
async def test_wall_split_cache(tmp_path, monkeypatch):
    from divoom_legacy.wall import DivoomWall

    # Mock home for ~/.config/divoom-control/cache_wall/
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    # Create mock device configs
    device_configs = [{"mac": "AA:BB:CC:DD:EE:FF", "x": 0, "y": 0, "size": 16}]

    # Patch Divoom class
    mock_divoom = MagicMock()
    mock_divoom.mac = "AA:BB:CC:DD:EE:FF"
    mock_divoom.display.show_image = AsyncMock(return_value=True)

    with patch("divoom_legacy.wall.Divoom", return_value=mock_divoom):
        wall = DivoomWall(device_configs)

        # Create a small dummy image file
        from PIL import Image

        img_path = tmp_path / "test_image.png"
        img = Image.new("RGB", (16, 16), color="red")
        img.save(img_path)

        ok = await wall.show_image(str(img_path))
        assert ok is True

    # Verify that the cropped quadrant was saved in the cache
    cache_dir = tmp_path / ".config" / "divoom-control" / "cache_wall"
    assert cache_dir.exists()

    # There should be exactly one png file in the cache directory
    cached_files = list(cache_dir.glob("*.png"))
    assert len(cached_files) == 1
    assert cached_files[0].name.endswith("AA_BB_CC_DD_EE_FF.png")
