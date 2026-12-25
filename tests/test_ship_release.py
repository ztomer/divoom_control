"""DV.SHIPKIT: `goh ship --bump patch` can release this repo.

goh refused divoom-control ("tags releases but declares no GOH_SHIP_RELEASE"). The kit it names,
`scripts/ship_release.sh`, does what `scripts/release.sh` cannot do for itself: bump the five version
places, cut CHANGELOG's Unreleased, commit, push (release.sh refuses a tag off origin/main), wait for
and exec release.sh, which reads CI once (EST.CIWAIT: never a wait).

SEAMS: DIVOOM_LOOPCTL names the CI door (a stub here, answering loopctl's exit codes), and
`scripts/release.sh` in the fixture is a stub that records when it ran and the version it read. Nothing
here touches GitHub, tags or builds a DMG.

DV.CIDOOR: both scripts read CI only through `loopctl.py ci SHA --repo divoom-control` (`--wait` in the
kit, one read in release.sh's ci_gate). loopctl judges the jobs, with .gatesrc's LOOP_CI_ADVISORY
naming the macOS `gate` job as reported-never-blocking (DV.CIADVISORY); its own tests pin that
judgement, these pin the call and every exit code: 0 green, 1 red or unread, 3 pending, 4 no CI,
75 throttled. Only 0 releases.

TEETH (each watched red): treat exit 3 or 4 as green and the not-green rows go red; drop `--wait` and
the call-shape row goes red; drop the `git push` and the pushed-sha rows go red; call release.sh before
the release step and the ordering row goes red; ignore the door's exit code and the not-green and throttled
rows go red; drop a crate from bump_version.CRATES and the version-places rows go red; delete the
.gatesrc lines and the declaration rows go red.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.support.repo_template import RepoTemplate, git, run_root

REPO = Path(__file__).resolve().parents[1]
GOH = Path(os.environ.get("GOH_DIR") or Path.home() / "Projects" / "gates_of_heck")

CHANGELOG = """# Changelog

## Unreleased

- **A thing is fixed (X.1).** It was broken; now it is not.

## v1.0.0 — the first release (2026-01-01)

- **First.** It shipped.
"""
LOCK = """[[package]]
name = "divoom-menubar"
version = "1.0.0"

[[package]]
name = "divoomd"
version = "1.0.0"

[[package]]
name = "nowplaying"
version = "1.0.0"
"""
RELEASE_STUB = """#!/usr/bin/env bash
REPO="o/n"
V="$(sed -n 's/^version = "\\(.*\\)"/\\1/p' pyproject.toml)"
echo "release.sh $V" >> "$STUB_LOG"
"""
# DV.CIDOOR: loopctl's CI door, stubbed. It records its argv and answers with the exit codes in STUB_CI_RC
# (":"-joined, one per call, the last repeating): 0 green, 1 red or unread, 3 pending, 4 no CI, 75 throttled.
LOOPCTL_STUB = """#!/usr/bin/env python3
import os, sys
with open(os.environ["STUB_LOG"], "a") as f:
    f.write("loopctl " + " ".join(sys.argv[1:]) + "\\n")
codes = os.environ["STUB_CI_RC"].split(":")
counter = os.environ["STUB_LOG"] + ".n"
n = int(open(counter).read()) if os.path.exists(counter) else 0
open(counter, "w").write(str(n + 1))
print("stub verdict " + codes[min(n, len(codes) - 1)])
sys.exit(int(codes[min(n, len(codes) - 1)]))
"""


def loopctl_stub(tmp: Path) -> str:
    path = tmp / "loopctl.py"
    path.write_text(LOOPCTL_STUB)
    return str(path)


BUILDS: Counter[str] = Counter()


def _origin_and_clone(root: Path) -> Path:
    origin, w = root / "origin.git", root / "work"
    git(root, "init", "-q", "--bare", "-b", "main", str(origin))
    git(root, "clone", "-q", str(origin), str(w))
    git(w, "checkout", "-q", "-b", "main")
    (w / "scripts" / "lib").mkdir(parents=True)
    return w


def _commit_and_push(w: Path) -> None:
    git(w, "add", ".")
    git(w, "commit", "-q", "-m", "base")
    git(w, "push", "-q", "origin", "main")


def _build_ship(root: Path) -> None:
    """A clone carrying the kit, a stub release.sh and the version places at 1.0.0."""
    BUILDS["work"] += 1
    w = _origin_and_clone(root)
    for name in ("ship_release.sh", "bump_version.py", "lib/release_net.sh"):
        shutil.copy(REPO / "scripts" / name, w / "scripts" / name)
    (w / "scripts" / "release.sh").write_text(RELEASE_STUB)
    (w / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "1.0.0"\n')
    for crate in ("divoomd", "divoom-menubar"):
        (w / crate).mkdir()
        (w / crate / "Cargo.toml").write_text(f'[package]\nname = "{crate}"\nversion = "1.0.0"\n')
    (w / "Cargo.lock").write_text(LOCK)
    (w / "CHANGELOG.md").write_text(CHANGELOG)
    _commit_and_push(w)


def _build_release(root: Path) -> None:
    """A clone carrying the REAL release.sh and its libs, HEAD on origin/main, version 9.9.9."""
    BUILDS["release_work"] += 1
    w = _origin_and_clone(root)
    for name in ("release.sh", "ble_free_after.sh"):
        shutil.copy(REPO / "scripts" / name, w / "scripts" / name)
    for lib in (REPO / "scripts" / "lib").iterdir():
        shutil.copy(lib, w / "scripts" / "lib" / lib.name)
    (w / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "9.9.9"\n')
    (w / "CHANGELOG.md").write_text(CHANGELOG.replace("v1.0.0", "v9.9.9"))
    (w / ".gatesrc").write_text("GOH_TAG_VERSION_SOURCES='pyproject:pyproject.toml'\n")
    _commit_and_push(w)


@pytest.fixture(scope="session")
def ship_template(pytestconfig: pytest.Config, tmp_path_factory: pytest.TempPathFactory) -> RepoTemplate:
    return RepoTemplate.shared(run_root(pytestconfig, tmp_path_factory), "ship_kit_template", _build_ship)


@pytest.fixture(scope="session")
def release_sh_template(pytestconfig: pytest.Config, tmp_path_factory: pytest.TempPathFactory) -> RepoTemplate:
    return RepoTemplate.shared(run_root(pytestconfig, tmp_path_factory), "release_sh_template", _build_release)


@pytest.fixture
def work(ship_template: RepoTemplate, tmp_path: Path) -> Iterator[Path]:
    """This test's own copy of the kit's clone, its origin beside it."""
    yield ship_template.copy_to(tmp_path) / "work"
    ship_template.assert_untouched()


@pytest.fixture
def release_work(release_sh_template: RepoTemplate, tmp_path: Path) -> Iterator[Path]:
    """This test's own copy of release.sh's clone, its origin beside it."""
    yield release_sh_template.copy_to(tmp_path) / "work"
    release_sh_template.assert_untouched()


def ship(
    w: Path,
    version: str,
    *,
    ci: str = "0",
    summary: str = "the thing is fixed",
) -> subprocess.CompletedProcess[str]:
    """CI is the exit codes the stub loopctl answers with (":"-joined); default green."""
    env = {
        **os.environ,
        "GOH_DIR": str(GOH),
        "GOH_SHIP_SUMMARY": summary,
        "STUB_LOG": str(w.parent / "stub.log"),
        "STUB_CI_RC": ci,
        "DIVOOM_LOOPCTL": loopctl_stub(w.parent),
        "NO_COLOR": "1",
    }
    return subprocess.run(
        ["bash", "scripts/ship_release.sh", version],
        cwd=w, env=env, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL, check=False,
    )  # fmt: skip


def log(w: Path) -> list[str]:
    p = w.parent / "stub.log"
    return p.read_text().splitlines() if p.exists() else []


def out(r: subprocess.CompletedProcess[str]) -> str:
    return r.stdout + r.stderr


def test_bumps_every_version_place_cuts_the_changelog_and_commits(work):
    r = ship(work, "1.0.1")
    assert r.returncode == 0, out(r)
    assert 'version = "1.0.1"' in (work / "pyproject.toml").read_text()
    for crate in ("divoomd", "divoom-menubar"):
        assert 'version = "1.0.1"' in (work / crate / "Cargo.toml").read_text()
    lock = (work / "Cargo.lock").read_text()
    assert lock.count('version = "1.0.1"') == 2
    assert 'name = "nowplaying"\nversion = "1.0.0"' in lock  # the standalone library keeps its own
    text = (work / "CHANGELOG.md").read_text()
    assert "## v1.0.1" in text and "the thing is fixed" in text
    assert text.index("## Unreleased") < text.index("## v1.0.1") < text.index("## v1.0.0")
    assert git(work, "log", "-1", "--format=%s") == "chore(release): version 1.0.1 - the thing is fixed"


@pytest.mark.parametrize("ask", ["first", "second"])
@pytest.mark.parametrize("fixture", ["work", "release_work"])
def test_a_second_test_gets_a_copy_not_a_second_build(request, fixture, ask):
    """DV.SPAWNRELEASEFIXTURE: each shape is built by the first test that asks for it, once a run."""
    assert (request.getfixturevalue(fixture) / ".git").is_dir()
    assert BUILDS[fixture] <= 1, f"the {ask} ask built {fixture} again"


def test_pushes_the_release_commit_then_releases_without_waiting_on_ci(work):
    """EST.CIWAIT: hosted CI is advisory (owner 2026-11-11). The kit pushes through the pre-push gate
    and hands over to release.sh, which reads CI once; the kit itself never asks CI, let alone waits."""
    r = ship(work, "1.0.1")
    assert r.returncode == 0, out(r)
    head = git(work, "rev-parse", "HEAD")
    assert git(work, "rev-parse", "origin/main") == head == git(work.parent / "origin.git", "rev-parse", "main")
    assert log(work) == ["release.sh 1.0.1"]


def test_no_kit_line_waits_on_hosted_ci():
    """EST.CIWAIT (goh GOH.CIWAIT): neither release script may poll or watch CI again."""
    for name in ("ship_release.sh", "release.sh"):
        code = [ln for ln in (REPO / "scripts" / name).read_text().splitlines() if not ln.lstrip().startswith("#")]
        body = "\n".join(code)
        assert "--wait" not in body and "run watch" not in body, name


def test_a_resumed_ship_does_not_bump_twice(work):
    assert ship(work, "1.0.1").returncode == 0
    before = git(work, "rev-parse", "HEAD")
    r = ship(work, "1.0.1")
    assert r.returncode == 0, out(r)
    assert git(work, "rev-parse", "HEAD") == before
    assert log(work)[-1] == "release.sh 1.0.1"


def released(work: Path) -> bool:
    return any(line.startswith("release.sh") for line in log(work))


def test_the_ci_door_is_loopctl_and_the_advisory_job_is_declared_in_gatesrc():
    """DV.CIDOOR: the jobs are judged by loopctl, which reads .gatesrc's LOOP_CI_ADVISORY; the
    scripts name no job and no GitHub API path, and the old reader is gone."""
    assert not (REPO / "scripts" / "lib" / "ci_jobs.py").exists()
    script = '. ./.gatesrc >/dev/null 2>&1; printf "%s" "$LOOP_CI_ADVISORY"'
    done = subprocess.run(
        ["bash", "-c", script], cwd=REPO, capture_output=True, text=True, check=True, stdin=subprocess.DEVNULL
    )
    assert done.stdout == "gate: runs the same ./tools/gate.sh the local pre-push gate already passed"
    for name in ("release.sh",):
        text = (REPO / "scripts" / name).read_text()
        assert "loopctl.py" in text and " ci " in text and "--repo divoom-control" in text
        assert "check-runs" not in text and "ci_jobs" not in text and '"gate"' not in text


def test_refuses_a_dirty_tree_before_changing_anything(work):
    (work / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "1.0.0"\n# edit\n')
    r = ship(work, "1.0.1")
    assert r.returncode != 0
    assert "uncommitted" in out(r)
    assert log(work) == []


def test_refuses_a_side_branch(work):
    git(work, "checkout", "-q", "-b", "side")
    r = ship(work, "1.0.1")
    assert r.returncode != 0
    assert "not the branch main" in out(r)


def test_refuses_a_version_that_is_not_above_the_current_one(work):
    r = ship(work, "0.9.0")
    assert r.returncode != 0
    assert "not above" in out(r)
    assert 'version = "1.0.0"' in (work / "pyproject.toml").read_text()


def test_refuses_a_lockfile_missing_a_product_crate(work):
    (work / "Cargo.lock").write_text(LOCK.replace('name = "divoomd"', 'name = "other"'))
    git(work, "commit", "-q", "-am", "lock")
    r = ship(work, "1.0.1")
    assert r.returncode != 0
    assert "no version line found in Cargo.lock (divoomd)" in out(r)


def test_refuses_an_empty_unreleased(work):
    (work / "CHANGELOG.md").write_text(
        CHANGELOG.replace("- **A thing is fixed (X.1).** It was broken; now it is not.\n", "")
    )
    git(work, "commit", "-q", "-am", "empty")
    r = ship(work, "1.0.1")
    assert r.returncode != 0
    assert log(work) == []


# ── release.sh's own ci_gate (the by-hand release) reads the same jobs the same way ────────────────────


def run_release_sh(
    w: Path, stubs: dict[str, str], env: dict[str, str], *flags: str
) -> subprocess.CompletedProcess[str]:
    """The real release.sh in `w`, with `stubs` (name: script) first on its PATH."""
    bindir = w.parent / "bin"
    bindir.mkdir(exist_ok=True)
    for name, body in stubs.items():
        (bindir / name).write_text(body)
        (bindir / name).chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "GOH_DIR": str(GOH),
        "STUB_LOG": str(w.parent / "stub.log"),
        "NO_COLOR": "1",
        **env,
    }
    return subprocess.run(
        ["bash", "scripts/release.sh", *flags],
        cwd=w, env=env, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL, check=False,
    )  # fmt: skip


def release(w: Path, ci: str) -> subprocess.CompletedProcess[str]:
    """Run release.sh up to and including ci_gate (DIVOOM_RELEASE_CI_ONLY stops there)."""
    stubs = {"gh": "#!/bin/sh\nexit 0\n"}  # preflight's `gh auth status` only
    env = {"STUB_CI_RC": ci, "DIVOOM_LOOPCTL": loopctl_stub(w.parent), "DIVOOM_RELEASE_CI_ONLY": "1"}
    return run_release_sh(w, stubs, env)


def test_release_sh_asks_the_door_once_and_proceeds_on_green(release_work):
    r = release(release_work, "0")
    assert r.returncode == 0, out(r)
    head = git(release_work, "rev-parse", "HEAD")
    assert log(release_work) == [f"loopctl ci {head} --repo divoom-control"]


@pytest.mark.parametrize(("rc", "code"), [("1", 1), ("2", 1), ("3", 1), ("4", 1), ("75", 75)])
def test_release_sh_refuses_a_ci_that_is_not_green_without_the_push_gate(release_work, rc, code):
    """No goh push gate in the pre-push hook: nothing local says HEAD was gated, so only green tags."""
    r = release(release_work, rc)
    assert r.returncode == code, out(r)
    assert "stub verdict " + rc in out(r)


def push_gated(w: Path) -> None:
    """The clone's pre-push hook is this repo's REAL one: goh's hook shim, whose bytes name no gate
    (it execs goh's gates/hook.sh, which runs push_gate.sh for pre-push). A hand-written hook naming
    push_gate.sh pinned the old shape and hid that release.sh no longer recognised the real one
    (v0.46.1's release refused a pending CI on 2026-12-08)."""
    hooks = w / ".githooks"
    hooks.mkdir(exist_ok=True)
    shutil.copy(REPO / ".githooks" / "pre-push", hooks / "pre-push")
    git(w, "config", "core.hooksPath", ".githooks")


@pytest.mark.parametrize("rc", ["3", "4", "75"])
def test_release_sh_tags_a_pending_ci_as_advisory_over_the_push_gate(release_work, rc):
    """EST.CIWAIT: pending, none or throttled is advisory when the pre-push hook is goh's push gate;
    one read, never a wait."""
    push_gated(release_work)
    r = release(release_work, rc)
    assert r.returncode == 0, out(r)
    assert "advisory" in out(r)
    head = git(release_work, "rev-parse", "HEAD")
    assert log(release_work) == [f"loopctl ci {head} --repo divoom-control"]


@pytest.mark.parametrize("rc", ["1", "2"])
def test_release_sh_refuses_a_red_ci_even_over_the_push_gate(release_work, rc):
    push_gated(release_work)
    r = release(release_work, rc)
    assert r.returncode == 1, out(r)
    assert "advisory" not in out(r)


def test_gatesrc_declares_the_kit_the_way_goh_reads_it():
    script = '. ./.gatesrc >/dev/null 2>&1; printf "%s|%s" "$GOH_SHIP_RELEASE" "$GOH_SHIP_RELEASE_PUSHES"'
    done = subprocess.run(
        ["bash", "-c", script], cwd=REPO, capture_output=True, text=True, check=True, stdin=subprocess.DEVNULL
    )
    assert done.stdout == "scripts/ship_release.sh {version}|1"
    assert (REPO / "scripts" / "ship_release.sh").stat().st_mode & 0o111


def test_the_real_release_sh_still_names_the_repo_the_kit_reads():
    text = (REPO / "scripts" / "release.sh").read_text()
    assert subprocess.run(
        ["sed", "-n", 's/^REPO="\\([^"]*\\)".*/\\1/p'], input=text, capture_output=True, text=True, check=True
    ).stdout.split() == ["ztomer/divoom_control"]


# ── DV.SHIPCUT (1): the kit cuts Unreleased itself, also into a version already bumped ─────────────


def test_the_0_45_6_shape_moves_unreleased_into_the_bumped_stanza_and_releases(work):
    """0.45.6 was bumped (its stanza written), then fix commits added `## Unreleased` entries, as agents
    are told to. The resumed ship skipped the cut and its check refused the tag ("move them into the
    v0.45.6 stanza"), so the coordinator moved them by hand (601c5bd). The kit moves them itself."""
    assert ship(work, "1.0.1").returncode == 0
    text = (work / "CHANGELOG.md").read_text()
    fix = "- **A later fix (X.2).** Landed after the bump, entered under Unreleased.\n"
    (work / "CHANGELOG.md").write_text(text.replace("## Unreleased\n", "## Unreleased\n\n" + fix, 1))
    git(work, "commit", "-q", "-am", "fix: a later fix")
    r = ship(work, "1.0.1")
    assert r.returncode == 0, out(r)
    text = (work / "CHANGELOG.md").read_text()
    unreleased = text[text.index("## Unreleased") : text.index("## v1.0.1")]
    assert unreleased.strip() == "## Unreleased", unreleased
    stanza = text[text.index("## v1.0.1") : text.index("## v1.0.0")]
    assert "A later fix (X.2)" in stanza and "A thing is fixed (X.1)" in stanza
    assert text.count("## v1.0.1") == 1
    assert not git(work, "status", "--porcelain", "--untracked-files=no")
    assert git(work, "rev-parse", "origin/main") == git(work, "rev-parse", "HEAD")
    assert log(work)[-1] == "release.sh 1.0.1"


def test_a_resumed_ship_with_an_empty_unreleased_commits_nothing(work):
    assert ship(work, "1.0.1").returncode == 0
    before = git(work, "rev-parse", "HEAD")
    r = ship(work, "1.0.1")
    assert r.returncode == 0, out(r)
    assert git(work, "rev-parse", "HEAD") == before


# ── DV.DIVOOMDSUITETWICE: the plain `cargo test` a push no longer repeats runs before the tag ──────────

CARGO_STUB = """#!/bin/sh
echo "cargo $* tags=[$(git tag -l)]" >> "$STUB_LOG"
[ "$1" = test ] && exit "$STUB_TEST_RC"
exit 0
"""


def release_to_the_tag(w: Path, test_rc: int) -> subprocess.CompletedProcess[str]:
    """release.sh with a disk image already built; its `gh` fails, so it ends where GitHub begins."""
    (w / "dist").mkdir()
    (w / "dist" / "Divoom-v9.9.9.dmg").write_bytes(b"image")
    stubs = {"gh": '#!/bin/sh\n[ "$1" = auth ]\n', "cargo": CARGO_STUB}
    env = {"STUB_TEST_RC": str(test_rc), "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
    return run_release_sh(w, stubs, env, "--skip-ci-check", "--skip-build")


def test_release_sh_runs_the_plain_rust_tests_before_it_tags(release_work):
    r = release_to_the_tag(release_work, 0)
    assert log(release_work) == [
        "cargo test --locked tags=[]",
        "cargo build -p divoomd --no-default-features --locked tags=[]",
    ], out(r)
    assert git(release_work, "ls-remote", "--tags", "origin", "v9.9.9"), out(r)


def test_a_red_rust_test_stops_release_sh_with_nothing_tagged(release_work):
    r = release_to_the_tag(release_work, 101)
    assert r.returncode == 101, out(r)
    assert log(release_work)[0] == "cargo test --locked tags=[]"
    assert git(release_work, "tag", "-l") == ""
    assert git(release_work, "ls-remote", "--tags", "origin") == ""
