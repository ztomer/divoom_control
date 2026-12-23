"""Fixtures for the legacy suite: the repo root and examples/ on sys.path so
`divoom_lib` (retained core) and `divoom_legacy` both import, and the same
opt-in flags and leak guard the main suite uses (imported, not copied).

    python3 -m pytest examples/tests -q
"""

import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
for entry in (str(_REPO), str(_REPO / "examples")):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from support import scope_guard  # noqa: E402

scope_guard.install()

from tests.conftest import *  # noqa: E402,F401,F403 — hooks + fixtures


@pytest.fixture(autouse=True)
def _reads_stay_in_the_steps_scope(request):
    """A read outside the push step's declared scope fails the test it happened in
    (one made while collecting fails the first test). Only when this suite runs
    alone: beside tests/, the process reads the whole product."""
    yield
    here = Path(__file__).resolve().parent
    cwd = request.config.invocation_params.dir
    alone = all((cwd / arg.split("::")[0]).resolve().is_relative_to(here) for arg in request.config.args)
    outside = scope_guard.GUARD.take()
    assert not (alone and outside), (
        f"read outside the scope .gatesrc declares for {scope_guard.STEP}: {outside}. "
        "Add the path to that scope, or move a test of product code to tests/."
    )
