"""The suite's push step reads only what it declares (DV.TESTLEGACYSCOPE).

`.gatesrc` runs this suite as `[scope=...] ./scripts/legacy_tests.sh`: a push
that changes nothing under those paths leaves it unrun. That is only honest
while the list is complete, so every run checks it. An audit hook sees each
repository file the process opens, and each one it hands to a child, and the
test during which a file outside the scope was read fails and names it. A read
is added in a file the scope covers, so the push that adds it runs this.

Not seen: a file only tested for existence, a relative `os.open`, and what a
child opens by itself.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
STEP = "./scripts/legacy_tests.sh"

_PYC = re.compile(r"__pycache__/([^./]+)\.[^/]*$")
_WRITES = os.O_WRONLY | os.O_RDWR | os.O_CREAT
# Bound here: tests of the suite patch both names on `os.path`.
_abspath, _isfile = os.path.abspath, os.path.isfile


def declared_scope(gatesrc: str) -> tuple[str, ...]:
    """The paths `.gatesrc` declares for this suite's step."""
    found = re.findall(rf"\[scope=([^\],]+)\] {re.escape(STEP)}(?=[:'])", gatesrc)
    if len(found) != 1:
        raise ValueError(f"want one `[scope=...] {STEP}` step in .gatesrc, found {len(found)}")
    return tuple(found[0].split("+"))


class ScopeGuard:
    """Collects the repository files read outside `scope`."""

    def __init__(self, repo: Path, scope: tuple[str, ...]) -> None:
        self.root = f"{repo}{os.sep}"
        self.scope = scope
        self.outside: set[str] = set()
        self._written: set[str] = set()

    def covers(self, rel: str) -> bool:
        if rel.startswith(".pytest_cache/"):  # pytest's own state, in no commit
            return True
        return any(rel == s or rel.startswith(f"{s}/") for s in self.scope)

    def _note(self, path: object, *, writes: bool = False) -> None:
        if not isinstance(path, str | bytes | os.PathLike):
            return
        try:
            full = _abspath(os.fsdecode(path))
        except OSError:  # a relative path in a directory that is gone
            return
        if not full.startswith(self.root):
            return
        if writes:
            self._written.add(full)
        elif full not in self._written and _isfile(full):
            rel = _PYC.sub(r"\1.py", full[len(self.root) :])
            if not self.covers(rel):
                self.outside.add(rel)

    def hook(self, event: str, args: tuple) -> None:
        if event == "open":
            path, mode, flags = args
            # `os.open` (no mode) may name an entry of a `dir_fd` the event does not
            # carry (shutil.rmtree does): only its absolute paths can be placed.
            if mode is not None or os.path.isabs(os.fsdecode(path)):
                self._note(path, writes=bool((flags or 0) & _WRITES))
        elif event == "subprocess.Popen":
            words = args[1] if isinstance(args[1], list | tuple) else ()
            for word in (args[0], *words):
                self._note(word)

    def take(self) -> list[str]:
        """The files read outside the scope since the last call."""
        found = sorted(self.outside)
        self.outside.clear()
        return found


GUARD = ScopeGuard(REPO, declared_scope((REPO / ".gatesrc").read_text(encoding="utf-8")))


def install() -> None:
    """Watch this process from here on (an audit hook is never removed)."""
    sys.addaudithook(GUARD.hook)
