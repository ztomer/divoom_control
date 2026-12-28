"""The lock every change to a file in the settings folder takes, in the daemon too.

One ``flock`` per folder, as in ``single_instance``. It belongs to an open file, so a change made
inside another waits for itself: make one, then the other. A read takes no lock: every write is a
rename of a whole file. ``divoomd/src/store_file.rs`` is the same lock and the same names.
"""

from __future__ import annotations

import fcntl
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

LOCK_NAME = ".stores.lock"

#: How long a change waits for another program's. A write takes milliseconds, so
#: a lock held for this long belongs to a program that hangs.
PATIENCE_S = 5.0


class StoreBlocked(OSError):
    """The file is left as it is; the text says why, for the log and the page."""


@contextmanager
def lock(path: Path, patience: float | None = None) -> Iterator[None]:
    """Hold the lock of ``path``'s folder. Raises ``StoreBlocked`` when it is not to be had."""
    name = path.parent / LOCK_NAME
    give_up = time.monotonic() + (PATIENCE_S if patience is None else patience)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(name, os.O_CREAT | os.O_WRONLY, 0o600)
    except OSError as e:
        raise StoreBlocked(f"{path.name} is not written: {name} cannot be locked: {e.strerror}") from None
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= give_up:
                    raise StoreBlocked(
                        f"{path.name} is not written: another program holds {name} and does not let go"
                    ) from None
                time.sleep(0.005)
        yield
    finally:
        os.close(fd)


def put_aside(path: Path, now: time.struct_time) -> Path:
    """Rename ``path`` to its dated name, or the first free one after it."""
    path.chmod(0o600)  # the bytes may hold a token, whatever mode the file had
    dated = f"{path.stem}.damaged-{time.strftime('%Y%m%dT%H%M%SZ', now)}"
    kept, n = path.with_name(f"{dated}{path.suffix}"), 1
    while os.path.lexists(kept):
        n += 1
        kept = path.with_name(f"{dated}-{n}{path.suffix}")
    path.rename(kept)
    return kept
