"""A push step reads only what it declares (DV.TESTLEGACYSCOPE, DV.PUSHSCOPE).

`.gatesrc` runs the retired library's suite as `[scope=...] ./scripts/legacy_tests.sh`
and the browser suites as `[scope=...] ./scripts/browser_e2e.sh`: a push that
changes nothing under those paths leaves the step unrun. That is only honest while
the list is complete, so every run checks it. An audit hook sees each repository
file the process opens, and each one it hands to a child, and the test during which
a file outside the scope was read fails and names it. A read is added in a file the
scope covers, so the push that adds it runs the step.

Not seen: a file only tested for existence, a relative `os.open`, and what a
child opens by itself.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Generator
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
STEP = "./scripts/legacy_tests.sh"
BROWSER_STEP = "./scripts/browser_e2e.sh"

_PYC = re.compile(r"__pycache__/([^./]+)\.[^/]*$")
_WRITES = os.O_WRONLY | os.O_RDWR | os.O_CREAT
# Bound here: tests of the suite patch both names on `os.path`.
_abspath, _isfile = os.path.abspath, os.path.isfile


def ci_steps(gatesrc: str) -> list[tuple[str, tuple[str, ...]]]:
    """Every push step of `.gatesrc`, in order: its command, and the paths it declares (none: ())."""
    found = re.search(r"^GOH_CI_STEPS='([^']*)'", gatesrc, re.MULTILINE)
    if found is None:
        raise ValueError("no GOH_CI_STEPS in .gatesrc")
    steps = []
    for step in found.group(1).split(":"):
        scope = re.match(r"\[scope=([^\],]+)\] ", step)
        steps.append((step[scope.end() :], tuple(scope.group(1).split("+"))) if scope else (step, ()))
    return steps


def declared_scope(gatesrc: str, step: str = STEP) -> tuple[str, ...]:
    """The paths `.gatesrc` declares for `step`."""
    found = [scope for command, scope in ci_steps(gatesrc) if command == step and scope]
    if len(found) != 1:
        raise ValueError(f"want one `[scope=...] {step}` step in .gatesrc, found {len(found)}")
    return found[0]


class ScopeGuard:
    """Collects the repository files read outside `scope`."""

    def __init__(self, repo: Path, scope: tuple[str, ...]) -> None:
        self.root = f"{repo}{os.sep}"
        self.scope = scope
        self.outside: set[str] = set()
        self._written: set[str] = set()

    def covers(self, rel: str) -> bool:
        # In no commit: pytest's own state, and what cargo built from paths a scope names.
        if rel.startswith((".pytest_cache/", "target/")):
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


def step_guard(step: str) -> ScopeGuard:
    return ScopeGuard(REPO, declared_scope((REPO / ".gatesrc").read_text(encoding="utf-8"), step))


def refusal(step: str, outside: list[str]) -> str:
    return (
        f"read outside the scope .gatesrc declares for {step}: {outside}. "
        "Add the path to that scope, or move the test to a suite that reads it."
    )


class StepReads:
    """The pytest plugin of a step that runs alone: a read outside its scope fails
    the test it happened in (one made while collecting fails the first test)."""

    def __init__(self, step: str) -> None:
        self.step = step
        self.guard = step_guard(step)

    def watch(self) -> StepReads:
        sys.addaudithook(self.guard.hook)
        return self

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_call(self) -> Generator[None, object, object]:
        result = yield
        outside = self.guard.take()
        assert not outside, refusal(self.step, outside)
        return result


GUARD = step_guard(STEP)


def install() -> None:
    """Watch this process from here on (an audit hook is never removed)."""
    sys.addaudithook(GUARD.hook)
