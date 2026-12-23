"""R53 round 32 — multi-persona CONVERGENCE-pass fixes (not clean: 6 new bugs).

- get_memorial_time must tolerate a truncated-multibyte title (errors='replace'),
  not crash and lose all 10 memorials.
- media_source must import urllib.parse explicitly (was bound only via a
  urllib.request side-effect).

Its two product findings are pinned in tests/ (test_daemon_protocol.py: the
exclusive RPC timeout; test_gui_api_connection.py: scan_devices).
"""

import asyncio
import logging
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).parent.parent))


# ── Linus: memorial decode tolerance ────────────────────────────────────────


def test_get_memorial_time_tolerates_truncated_utf8():
    from divoom_legacy.scheduling.alarm import Alarm
    from divoom_lib import models as _c  # GMT_* / MEMORIAL_COUNT live in models

    gmt_len = _c.GMT_MEMORIAL_INFO_LENGTH
    count = _c.MEMORIAL_COUNT
    ts = _c.GMT_TITLE_NAME_START

    rec = bytearray(gmt_len)
    rec[ts : ts + 3] = b"\xf0\x9f\x8e"  # first 3 bytes of a 4-byte emoji → dangling
    response = bytes(rec) * count

    class _Dev:
        async def send_command_and_wait_for_response(self, _cmd):
            return response

    a = object.__new__(Alarm)
    a._divoom = _Dev()
    a.logger = logging.getLogger("t")

    res = asyncio.run(a.get_memorial_time())
    assert res is not None and len(res) == count, "must parse all records, not crash"


# ── Carmack: urllib.parse import ────────────────────────────────────────────


def test_media_source_imports_urllib_parse():
    import divoom_legacy.utils.media_source as ms

    # quote() is reachable without relying on urllib.request's import side-effect
    assert ms.urllib.parse.quote("a b") == "a%20b"
