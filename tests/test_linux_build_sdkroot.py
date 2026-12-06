"""The Linux cross-lint hands cargo-zigbuild the macOS SDK once (GOH.SDKROOTENV).

cargo-zigbuild's `zig cc` asks `xcrun --sdk macosx --show-sdk-path` on EVERY C compile when
SDKROOT is unset: 414 of the 506 xcrun starts in one push gate came from aws-lc-sys's build script
under scripts/check_linux_build.sh (eslogger, 2026-12-06). The script now sets SDKROOT for its own
cargo, from the SDK the gate already asked for (goh's GOH_SDKROOT) or one ask of its own, gate or
not: cc-rs fingerprints SDKROOT (rerun-if-env-changed), so an interactive run and a gate run see
the same value and the Linux build dir never rebuilds for it.
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_linux_build.sh"
GOH = pathlib.Path(os.environ.get("GOH_DIR", pathlib.Path.home() / "Projects" / "gates_of_heck"))
TARGET = "x86_64-unknown-linux-gnu"

pytestmark = pytest.mark.skipif(
    not (GOH / "lib" / "sdkroot_env.sh").is_file(), reason="goh's lib/sdkroot_env.sh is absent"
)


def _run(tmp_path: pathlib.Path, **env: str) -> tuple[str, list[str]]:
    """The script over fake tools: what SDKROOT cargo-zigbuild saw, and every xcrun ask."""
    bin_dir, sdk = tmp_path / "bin", tmp_path / "SDKs" / "MacOSX.sdk"
    bin_dir.mkdir()
    sdk.mkdir(parents=True)
    seen, asks = tmp_path / "seen", tmp_path / "asks"
    tools = {
        "cargo-zigbuild": f'#!/bin/sh\nprintf "%s" "${{SDKROOT-UNSET}}" > "{seen}"\n',
        "zig": "#!/bin/sh\nexit 0\n",
        "rustup": f"#!/bin/sh\necho {TARGET}\n",
        "xcrun": f'#!/bin/sh\necho "$*" >> "{asks}"\necho "{sdk}"\n',
    }
    for name, body in tools.items():
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    base = {k: v for k, v in os.environ.items() if not k.startswith(("SDKROOT", "GOH_SDKROOT"))}
    base.pop("DEVELOPER_DIR", None)
    base.pop("DIVOOM_SKIP_LINUX_CHECK", None)
    full = {**base, "PATH": f"{bin_dir}:/usr/bin:/bin", "TMPDIR": str(tmp_path),
            "GOH_DIR": str(GOH), **env}  # fmt: skip
    r = subprocess.run(
        ["bash", str(SCRIPT)], env=full, capture_output=True, text=True, check=False,
        stdin=subprocess.DEVNULL, timeout=60,
    )  # fmt: skip
    assert r.returncode == 0, r.stdout + r.stderr
    lines = asks.read_text().splitlines() if asks.exists() else []
    return seen.read_text(), lines


def test_the_gates_sdk_reaches_cargo_zigbuild_and_nothing_is_asked(tmp_path) -> None:
    gate_sdk = tmp_path / "Gate.sdk"
    gate_sdk.mkdir()
    sdk, asks = _run(tmp_path, GOH_SDKROOT=str(gate_sdk), GOH_SDKROOT_DEV="")
    assert (sdk, asks) == (str(gate_sdk), [])


@pytest.mark.skipif(sys.platform != "darwin", reason="the SDK is asked for on macOS only")
def test_run_by_hand_it_asks_once_for_its_own_cargo(tmp_path) -> None:
    sdk, asks = _run(tmp_path)
    assert sdk == str(tmp_path / "SDKs" / "MacOSX.sdk")
    assert asks == ["--sdk macosx --show-sdk-path"]


def test_a_callers_sdkroot_is_kept(tmp_path) -> None:
    mine = tmp_path / "Mine.sdk"
    mine.mkdir()
    assert _run(tmp_path, SDKROOT=str(mine), GOH_SDKROOT="/gate.sdk", GOH_SDKROOT_DEV="") == (
        str(mine),
        [],
    )
