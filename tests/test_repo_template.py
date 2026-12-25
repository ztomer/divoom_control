"""One template a run, and copies that share nothing (DV.SPAWNRELEASEFIXTURE).

TEETH (each watched red): drop the `built` mark and the second-asker row goes red; drop the flock and
the lock row goes red; drop the rmtree and the half-built row goes red; drop the origin rewrite in
copy_to and the copies-apart row goes red; drop the workerinput branch and the run_root row goes red.
"""

from __future__ import annotations

import fcntl
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.support.repo_template import RepoTemplate, git, run_root


def test_the_second_asker_reads_what_the_first_built(tmp_path: Path) -> None:
    builds: list[Path] = []

    def build(root: Path) -> None:
        builds.append(root)
        (root / "f").write_text("x")

    first, second = (RepoTemplate.shared(tmp_path, "t", build) for _ in range(2))
    assert builds == [tmp_path / "t"]
    assert first.root == second.root
    assert (second.copy_to(tmp_path / "copy") / "f").read_text() == "x"


def test_the_build_runs_under_the_lock_the_other_workers_wait_on(tmp_path: Path) -> None:
    def build(_root: Path) -> None:
        with (tmp_path / "t.lock").open("a") as other, pytest.raises(BlockingIOError):
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)

    RepoTemplate.shared(tmp_path, "t", build)


def test_a_build_that_failed_part_way_is_made_again_from_nothing(tmp_path: Path) -> None:
    def broken(root: Path) -> None:
        (root / "half").write_text("x")
        raise RuntimeError("cut short")

    with pytest.raises(RuntimeError, match="cut short"):
        RepoTemplate.shared(tmp_path, "t", broken)
    whole = RepoTemplate.shared(tmp_path, "t", lambda root: (root / "whole").touch())
    assert [p.name for p in whole.root.iterdir()] == ["whole"]


def test_the_run_root_is_shared_by_workers_and_never_reaches_past_the_run(tmp_path: Path) -> None:
    factory = SimpleNamespace(getbasetemp=lambda: tmp_path / "popen-gw0")
    assert run_root(SimpleNamespace(workerinput={}), factory) == tmp_path
    assert run_root(SimpleNamespace(), factory) == tmp_path / "popen-gw0"


def test_a_push_in_one_copy_leaves_the_other_copy_and_the_template_where_they_were(tmp_path: Path) -> None:
    def build(root: Path) -> None:
        git(root, "init", "-q", "--bare", "-b", "main", "origin.git")
        git(root, "clone", "-q", str(root / "origin.git"), "work")
        git(root / "work", "commit", "-q", "--allow-empty", "-m", "base")
        git(root / "work", "push", "-q", "origin", "HEAD:main")

    template = RepoTemplate.shared(tmp_path, "t", build)
    a, b = template.copy_to(tmp_path / "a"), template.copy_to(tmp_path / "b")
    base = git(b / "origin.git", "rev-parse", "main")
    git(a / "work", "commit", "-q", "--allow-empty", "-m", "mine")
    git(a / "work", "push", "-q", "origin", "HEAD:main")
    assert git(a / "origin.git", "rev-parse", "main") == git(a / "work", "rev-parse", "HEAD") != base
    assert git(b / "origin.git", "rev-parse", "main") == base
    template.assert_untouched()
