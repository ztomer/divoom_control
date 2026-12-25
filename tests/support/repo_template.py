"""One real git setup built per session, and a private copy of it for each test.

The release-script tests run the real scripts on real git, but each built the same bare origin,
clone, commit and push for itself. `RepoTemplate` builds that once; `copy_to` hands out a copy made
in process, with the clones' origin pointed at the copy. A copy still pointing at the template
would push into it and reach the next test, so `assert_untouched` compares the whole template,
byte for byte, with what the build left.

A session fixture is one per pytest-xdist worker, not one per run. `RepoTemplate.shared` in
`run_root(...)` is one per run: the workers meet at a lock and the first one there builds.
"""

from __future__ import annotations

import fcntl
import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest


def git(cwd: Path, *args: str) -> str:
    """git as a fixed test identity, without the background maintenance a commit starts."""
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
    }
    done = subprocess.run(
        ["git", "-c", "maintenance.auto=false", *args],
        cwd=cwd,
        env=env,
        check=True,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
    )
    return done.stdout.strip()


def _contents(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def run_root(config: pytest.Config, factory: pytest.TempPathFactory) -> Path:
    """The run's own temp root: under xdist the parent of this worker's, which all workers share."""
    base = factory.getbasetemp()
    return base.parent if hasattr(config, "workerinput") else base


class RepoTemplate:
    """A finished directory of repositories; wrap it only once everything in it is built."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._built = _contents(root)

    @classmethod
    def shared(cls, base: Path, name: str, build: Callable[[Path], None]) -> RepoTemplate:
        """The template NAME in BASE, made by BUILD for the first asker; the others wait and read it.
        A build that failed part-way is thrown away and made again by the next asker."""
        root, built = base / name, base / f"{name}.built"
        with (base / f"{name}.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if not built.exists():
                shutil.rmtree(root, ignore_errors=True)
                root.mkdir()
                build(root)
                built.touch()
        return cls(root)

    def copy_to(self, dest: Path) -> Path:
        shutil.copytree(self.root, dest, dirs_exist_ok=True)
        for config in dest.rglob(".git/config"):
            text = config.read_text()
            if str(self.root) in text:
                config.write_text(text.replace(str(self.root), str(dest)))
        return dest

    def assert_untouched(self) -> None:
        now = _contents(self.root)
        changed = sorted(k for k in self._built.keys() | now.keys() if self._built.get(k) != now.get(k))
        assert not changed, f"a test wrote into the template the next test is copied from: {changed}"
