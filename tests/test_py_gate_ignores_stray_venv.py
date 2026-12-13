"""The Python gate gives one verdict whether or not a stray .venv exists (DC.VENV).

This repo declares no project environment (no uv.lock, no committed .venv). A
stray `uv run` here once made a ruff-less .venv, and goh's runner rule (a .venv
before the pinned interpreter) then drove ruff through it and refused the gate.
.gatesrc names GOH_PY_RUNNER, so the gate's tools resolve from the pinned
interpreter (the same one CI provisions from .python-version) and an untracked
.venv cannot change the verdict.
"""

import json
import os
import shutil
import subprocess
import sys
import venv
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
GOH_DIR = Path(os.environ.get("GOH_DIR", Path.home() / "Projects" / "gates_of_heck"))
PY_STAGED = GOH_DIR / "gates" / "py_staged.sh"

pytestmark = pytest.mark.skipif(
    not PY_STAGED.is_file() or shutil.which("git") is None,
    reason=f"needs gates_of_heck at {GOH_DIR} and git",
)


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    shutil.copy(ROOT / ".python-version", repo / ".python-version")
    # The repo's ceilings file is not in the fixture; the floor rule set is enough here.
    rc = (ROOT / ".gatesrc").read_text().splitlines()
    kept = [line for line in rc if not line.startswith("GOH_PY_LINT_CEILINGS=")]
    (repo / ".gatesrc").write_text("\n".join(kept) + "\n")
    (repo / "ok.py").write_text('print("ok")\n')
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull}
    for cmd in (
        ["git", "init", "-q"],
        ["git", "add", "-A"],
    ):
        subprocess.run(cmd, cwd=repo, check=True, env=env, stdin=subprocess.DEVNULL)
    return repo


def _gate(repo: Path) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GOH_PY")}
    env.pop("VIRTUAL_ENV", None)
    env["GOH_DIR"] = str(GOH_DIR)
    return subprocess.run(
        [str(PY_STAGED), "--all", "."],
        cwd=repo,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )


def test_ruffless_venv_does_not_change_the_verdict(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    without = _gate(repo)
    assert without.returncode == 0, without.stdout + without.stderr

    venv.create(repo / ".venv", with_pip=False)  # the stray, ruff-less venv
    assert not (repo / ".venv" / "bin" / "ruff").exists()
    with_venv = _gate(repo)
    assert with_venv.returncode == without.returncode, with_venv.stdout + with_venv.stderr
    assert ".venv/bin/python" not in with_venv.stdout + with_venv.stderr


GOH_BIN = GOH_DIR / "bin" / "goh"


def test_runner_is_a_literal_that_names_the_pin() -> None:
    """goh's one .gatesrc reader takes assignments only (GOH.ONEGATESRC), so the
    runner is written literally (DC.GATESRCPLAIN); this keeps it equal to its
    source, .python-version, so a pin bump that forgets the runner is red."""
    pin = (ROOT / ".python-version").read_text().strip()
    lines = [line for line in (ROOT / ".gatesrc").read_text().splitlines() if line.startswith("GOH_PY_RUNNER=")]
    assert lines == [f'GOH_PY_RUNNER="python{pin} -m"'], lines


@pytest.mark.skipif(not GOH_BIN.is_file(), reason=f"needs goh at {GOH_BIN}")
def test_goh_reads_the_gatesrc() -> None:
    # spawn-ok: goh's .gatesrc reader is the subject; it refuses a non-assignment.
    out = subprocess.run(
        [str(GOH_BIN), "gatesrc", "--root", str(ROOT), "GOH_PY_RUNNER"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert out.returncode == 0, out.stdout + out.stderr
    pin = (ROOT / ".python-version").read_text().strip()
    assert json.loads(out.stdout) == {"GOH_PY_RUNNER": f"python{pin} -m"}, out.stdout


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
