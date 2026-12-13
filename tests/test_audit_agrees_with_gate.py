"""A plain `cargo audit` here and the push gate's audit read the same rulings (DC.CHRONOUNMAINT).

The gate audits Cargo.lock through goh's advisory-db wrapper, which adds `--ignore ID` for every
goh shared ruling (gates/shared_advisories.toml) whose crate the lock carries. A plain
`cargo audit` reads only .cargo/audit.toml. So a crate a shared ruling covers made the two
disagree: RUSTSEC-2026-0543 (chrono unmaintained, via rmcp 3.10.0) was red under the plain
audit and green at the gate. They agree when every shared ruling that applies to this lock is
also this repo's own ratchet entry, or when no shared ruling applies at all -- the state since
rmcp 3.12 made chrono an optional default feature, which divoomd's `default-features = false`
leaves off.
"""

from __future__ import annotations

import os
import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "Cargo.lock"
AUDIT_TOML = ROOT / ".cargo" / "audit.toml"
# goh through its resolver (GOH_DIR; tests/conftest.py names it when the caller did not).
GOH_DIR = Path(os.environ.get("GOH_DIR", "/nonexistent-goh"))
SHARED = GOH_DIR / "gates" / "shared_advisories.toml"


def _lock_crates() -> set[str]:
    return {p["name"] for p in tomllib.loads(LOCK.read_text())["package"]}


def _own_ignores_with_reason() -> set[str]:
    """IDs .cargo/audit.toml ignores, each on a line carrying a `# reason`."""
    return set(re.findall(r'"(RUSTSEC-\d{4}-\d{4})",\s*#\s*\S', AUDIT_TOML.read_text()))


def test_chrono_is_out_of_the_lock() -> None:
    # RUSTSEC-2026-0543: chrono is unmaintained (every version, no patch). Nothing here may
    # bring it back: rmcp keeps it behind its `chrono` feature, so a dependency that turns that
    # on (or a direct chrono use) is the regression this names.
    assert "chrono" not in _lock_crates(), (
        "chrono is in Cargo.lock again (RUSTSEC-2026-0543, unmaintained): `cargo tree -i chrono` names who brought it"
    )


@pytest.mark.skipif(not SHARED.is_file(), reason=f"needs goh's shared rulings at {SHARED}")
def test_every_shared_ruling_that_applies_is_our_own_ratchet_entry() -> None:
    rulings = tomllib.loads(SHARED.read_text()).get("advisory", [])
    crates = _lock_crates()
    own = _own_ignores_with_reason()
    silent = [
        f"{r['id']} ({r['crate']} via {r['blocker']})" for r in rulings if r["crate"] in crates and r["id"] not in own
    ]
    assert not silent, (
        "the gate's audit ignores these through goh's shared rulings but a plain `cargo audit` "
        f"here fires them, so the two disagree: {silent}. Drop the crate from the lock, or add "
        "the ID to .cargo/audit.toml with its reason"
    )
