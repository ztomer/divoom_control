"""The guard that keeps this suite's declared scope honest (DV.TESTLEGACYSCOPE)."""

import subprocess

import pytest

from tests.support.scope_guard import GUARD, REPO, STEP, ScopeGuard, declared_scope


def _sees(rel, act):
    """Whether `act` makes the live guard note `rel`; what it held before stays."""
    held = set(GUARD.outside)
    GUARD.outside.clear()
    act()
    seen = GUARD.take()
    GUARD.outside.update(held)
    assert set(seen) <= {rel}, seen
    return seen == [rel]


def test_a_read_outside_the_scope_is_seen_and_named():
    assert _sees("divoom_gui/gui_main.py", (REPO / "divoom_gui" / "gui_main.py").read_bytes)


def test_a_file_handed_to_a_child_is_seen(tmp_path):
    def start():
        # The real event, and no child: the program does not exist.
        with pytest.raises(FileNotFoundError):
            subprocess.run([str(tmp_path / "absent"), str(REPO / "README.md")], stdin=subprocess.DEVNULL, check=True)

    assert _sees("README.md", start)


def test_reads_inside_the_scope_pass():
    assert not _sees("divoom_lib/framing.py", (REPO / "divoom_lib" / "framing.py").read_bytes)
    assert not _sees("pytest.ini", (REPO / "pytest.ini").read_bytes)


def test_cached_bytecode_counts_as_its_source_and_own_output_does_not(tmp_path):
    guard = ScopeGuard(tmp_path, ("lib",))
    pyc = tmp_path / "app" / "__pycache__" / "main.cpython-315.pyc"
    pyc.parent.mkdir(parents=True)
    pyc.touch()
    made = tmp_path / "made.gif"
    guard.hook("open", (str(made), "wb", 0o1101))
    made.touch()
    for path in (pyc, made, tmp_path / "absent"):
        guard.hook("open", (str(path), "rb", 0))
    assert guard.take() == ["app/main.py"]
    assert guard.take() == []


def test_an_entry_of_a_removed_directory_is_not_taken_for_the_repos():
    # shutil.rmtree opens each entry by its bare name; the repo has a file of that name.
    assert not _sees("divoom-control", lambda: GUARD.hook("open", ("divoom-control", None, 0)))


def test_a_sibling_of_a_scoped_path_is_not_covered():
    guard = ScopeGuard(REPO, ("tests/conftest.py", "divoom_lib"))
    assert guard.covers("divoom_lib/models/commands.py")
    assert not guard.covers("divoom_lib_extra/x.py")
    assert not guard.covers("tests/conftest.pyi")


def test_every_declared_path_exists():
    # goh runs a step whose scope names a missing path on every push.
    missing = [p for p in GUARD.scope if not (REPO / p).exists()]
    assert missing == []


def test_a_step_without_a_scope_is_refused():
    with pytest.raises(ValueError, match="found 0"):
        declared_scope(f"GOH_CI_STEPS='a:{STEP}:b'")
