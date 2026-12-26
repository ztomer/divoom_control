"""The build/install platform gate: 64-bit only, and macOS is Apple silicon only.

House policy: Apple no longer ships or supports Intel Macs, and no build of this
repo has ever been compiled, run, or tested on a 32-bit host. Both are HARD
failures -- never a warning, never a fallback build.

This gate was this repo's reference implementation and then lost its home.
`scripts/build_libdivoom.sh` carried it inline and this file drove it; the C
encoder chain went (`9a1cade`, 2026-09-25) and took both with it, so every
build/install entry point was back to checking `uname -s` alone and an x86_64 Mac
built and shipped a bundle nobody had run (landed in f89bf75).

The check lives once now, in `scripts/lib/platform_gate.sh`, and each entry point
calls it with the policy it needs:

  core  -- builds the cross-platform daemon core. Linux (x86_64/amd64,
           aarch64/arm64) is still supported -- the `rust-core` CI job's target --
           which is why the gate is per script and not global.
  macos -- produces a macOS artifact (.app, .dmg, .dylib, an installed bundle):
           Apple silicon only.

SEAM: the scripts read DIVOOM_BUILD_OS / DIVOOM_BUILD_ARCH instead of calling
`uname` themselves, so BOTH directions are testable on this one machine, and
DIVOOM_BUILD_GATE_ONLY stops the caller immediately after the gate, so the ACCEPT
direction does not have to do the slow work.

ONE SHELL FOR THE TABLE, NOT 120 (DV.SPAWNPLATFORMROWS). One bash per entry point and host
asked the same library the same question over and over. The library's decision
returns now (`divoom_platform_verdict`), so one bash answers for every entry point
on every host, each with the policy and the reason its own call names. Two real
runs per entry point, one refused and one accepted, show that the script asks
before it does anything and stops at the answer.

TEETH: every case here was watched red. Delete a rejection branch from
`platform_gate.sh` and its rows go red; drop the `divoom_platform_gate` call from
an entry point and that entry point's runs go red; narrow the accepted-arch list
and the accept rows go red.

HONEST SCOPE: this is about the scripts a person runs. `.github/workflows/*.yml`
names its own `runs-on` runner, and that label is its platform contract.
"""

from __future__ import annotations

import re
import shlex
import shutil
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
GATE = "scripts/lib/platform_gate.sh"

# (entry point, policy) -- the contract this file holds each script to. A wrong
# policy here is a red row, which is the point: "macOS-only" and "core" are
# facts about what the script produces, and they are asserted, not assumed.
ENTRY_POINTS: tuple[tuple[str, str], ...] = (
    ("build.sh", "core"),
    ("install.sh", "macos"),
    ("scripts/build_release.sh", "macos"),
    ("scripts/build_nowplaying_helper.sh", "macos"),
    ("scripts/make_app_bundle.sh", "macos"),
    ("scripts/make_dev_daemon_app.sh", "macos"),
    ("widget/build.sh", "macos"),
)

ALL_SCRIPTS = [script for script, _ in ENTRY_POINTS]

# The gate must stop a script at the gate. Every gated script exits within
# milliseconds, so a case that reaches this bound did NOT stop there.
GATE_DEADLINE_S = 30

GATE_CALL_RE = re.compile(r"^\s*divoom_platform_gate\s+(core|macos)\b")

MAX_STARTS = 1 + 2 * len(ENTRY_POINTS)  # the whole table once, and two real runs for each entry point
_starts: list[str] = []


@pytest.fixture(scope="module", autouse=True)
def _one_shell_answers_for_every_host() -> Iterator[None]:
    """A row that starts a shell of its own is how this file came to 120 of them."""
    _starts.clear()
    yield
    assert len(_starts) <= MAX_STARTS, f"{len(_starts)} bash starts, at most {MAX_STARTS}: {_starts}"


@pytest.fixture(scope="module")
def bare_env(tmp_path_factory: pytest.TempPathFactory) -> dict[str, str]:
    """An environment in which a script can find itself and nothing else.

    PATH holds `dirname` alone, and the house TUI (one script loads it before the
    gate) is an empty file. A script that did not stop at the gate dies at its
    first tool instead of installing an app, and a tool called BEFORE the gate
    leaves its "command not found" beside the gate's own words.
    """
    root = tmp_path_factory.mktemp("bare")
    dirname = shutil.which("dirname")
    assert dirname, "no dirname on this host"
    (root / "bin").mkdir()
    (root / "bin" / "dirname").symlink_to(dirname)
    (root / "goh" / "tui").mkdir(parents=True)
    (root / "goh" / "tui" / "lib.sh").touch()
    return {"PATH": str(root / "bin"), "HOME": str(root), "GOH_DIR": str(root / "goh")}


def _bash(what: str, *args: str, env: dict[str, str], rows: str = "") -> subprocess.CompletedProcess[str]:
    """The one place this file starts a shell, so the starts can be counted."""
    _starts.append(what)
    bash = shutil.which("bash")
    assert bash, "no bash on this host"
    try:
        return subprocess.run(
            [bash, *args],
            cwd=REPO,
            capture_output=True,
            text=True,
            input=rows,
            timeout=GATE_DEADLINE_S,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired:
        pytest.fail(f"{what} did not stop at the platform gate within {GATE_DEADLINE_S}s: it started real work")


def _gate_call(script: str) -> tuple[str, str]:
    """The policy and the reason SCRIPT itself hands to the gate."""
    lines = (REPO / script).read_text(encoding="utf-8").splitlines()
    calls = [shlex.split(line)[1:] for line in lines if GATE_CALL_RE.match(line)]
    assert len(calls) == 1, f"{script}: expected one divoom_platform_gate call, found {calls}"
    policy, why = calls[0]
    return policy, why


# ── the table: every entry point on every host ──────────────────────────────


INTEL_ARCHES = ["x86_64", "amd64"]
WIDE_ARCHES = ["i686", "i386", "armv7l", "armhf", "riscv64"]
UNSUPPORTED_OSES = ["FreeBSD", "OpenBSD", "SunOS", "Windows_NT"]

HOSTS: list[tuple[str, str]] = [
    *(("Darwin", arch) for arch in INTEL_ARCHES),
    *((os_name, arch) for os_name in ("Linux", "Darwin") for arch in WIDE_ARCHES),
    *((os_name, "x86_64") for os_name in UNSUPPORTED_OSES),
    ("Darwin", "arm64"),
    *(("Linux", arch) for arch in ("x86_64", "amd64", "aarch64")),
]


@dataclass(frozen=True)
class Expected:
    """What the gate must answer for one kind of host, and why it matters."""

    status: int
    says: tuple[str, ...] = ()


def _expected(policy: str, os_name: str, arch: str) -> Expected:
    """The policy, written a second time and in other words than the gate's."""
    if os_name not in ("Darwin", "Linux"):
        # An unsupported OS must HARD-FAIL. R67: the OS branch printed "Building
        # a generic .so with -shared." and kept going, shipping a binary for a
        # platform nobody has compiled, run, or tested.
        return Expected(1, ("Unsupported OS", os_name))
    if arch in WIDE_ARCHES:
        # 32-bit and exotic hosts previously fell through to a silent build.
        return Expected(1, ("64-bit only", arch))
    if os_name == "Darwin" and arch in INTEL_ARCHES:
        # Apple dropped Intel Macs; so did we. The message must not imply Linux
        # x86_64 is gone too -- it isn't.
        return Expected(1, ("Intel", arch, "Linux x86_64 remains supported"))
    if os_name == "Linux" and policy == "macos":
        # The .app/.dmg/.dylib scripts are macOS by construction -- a TCC
        # artifact, a MediaRemote private framework -- and must say so.
        return Expected(1, ("macOS-only",))
    # Apple silicon for all of them, and 64-bit Linux for the daemon core (the
    # `rust-core` CI job builds it on Ubuntu): the gate must not over-reject.
    return Expected(0)


# Reads "script, policy, why, os, arch" lines and answers each with the verdict's
# own words between two marks. Then the gate itself is asked once with nothing
# set, so that what it leaves behind for build.sh can be read.
ASK_ALL = r"""
set -euo pipefail
. "$1"
while IFS=$'\t' read -r script policy why os arch; do
  printf '@row %s %s %s\n' "$script" "$os" "$arch"
  status=0
  divoom_platform_verdict "$policy" "$why" "$os" "$arch" 2>&1 || status=$?
  printf '@status %s\n' "$status"
done
uname() { if [ "$1" = -s ]; then echo Linux; else echo aarch64; fi; }
divoom_platform_gate core
declare -p DIVOOM_BUILD_OS DIVOOM_BUILD_ARCH
"""
ANSWER_RE = re.compile(r"^@row (\S+) (\S+) (\S+)\n(.*?)^@status (\d+)\n", re.M | re.S)


def test_every_entry_point_answers_for_every_host(bare_env: dict[str, str]) -> None:
    """Every entry point on twenty hosts, each row judged and named by itself."""
    calls = {script: _gate_call(script) for script in ALL_SCRIPTS}
    assert {script: policy for script, (policy, _) in calls.items()} == dict(ENTRY_POINTS)
    rows = [(script, os_name, arch) for script in ALL_SCRIPTS for os_name, arch in HOSTS]
    r = _bash(
        "the table",
        "-c",
        ASK_ALL,
        "ask-all",
        GATE,
        env=bare_env,
        rows="".join("\t".join((script, *calls[script], os_name, arch)) + "\n" for script, os_name, arch in rows),
    )
    answers = {(m[1], m[2], m[3]): (int(m[5]), m[4]) for m in ANSWER_RE.finditer(r.stdout)}

    wrong: list[str] = []
    for script, os_name, arch in rows:
        row = f"{script} on {os_name}/{arch}"
        if (script, os_name, arch) not in answers:
            wrong.append(f"{row}: no answer")
            continue
        status, text = answers[script, os_name, arch]
        want = _expected(calls[script][0], os_name, arch)
        if status != want.status:
            wrong.append(f"{row}: status {status}, expected {want.status}: {text!r}")
        wrong += [f"{row}: the refusal must say {say!r}: {text!r}" for say in want.says if say not in text]
        if want.status == 0 and text:
            wrong.append(f"{row}: accepted, yet it says {text!r}")
        if "generic" in text.lower():
            wrong.append(f"{row}: the gate must refuse, not announce a fallback build: {text!r}")
    assert not wrong, f"{len(wrong)} wrong of {len(rows)} rows:\n  " + "\n  ".join(wrong) + f"\n{r.stderr}"

    # build.sh branches on these two after the gate, so they must hold what the
    # gate read from `uname` and reach the programs it starts.
    left_behind = r.stdout.rsplit("@status", 1)[1].splitlines()[1:]
    assert (r.returncode, r.stderr) == (0, ""), r.stderr
    assert left_behind == ['declare -x DIVOOM_BUILD_OS="Linux"', 'declare -x DIVOOM_BUILD_ARCH="aarch64"']


# ── the real scripts: asked first, and obeyed ───────────────────────────────


def _run_to_the_gate(script: str, os_name: str, arch: str, env: dict[str, str]) -> tuple[int, str, str]:
    r = _bash(
        f"{script} on {os_name}/{arch}",
        script,
        env={**env, "DIVOOM_BUILD_OS": os_name, "DIVOOM_BUILD_ARCH": arch, "DIVOOM_BUILD_GATE_ONLY": "1"},
    )
    return r.returncode, r.stdout, r.stderr


@pytest.mark.parametrize(("script", "policy"), ENTRY_POINTS)
def test_a_refused_host_stops_the_script_before_any_work(script: str, policy: str, bare_env: dict[str, str]) -> None:
    """The whole output is the refusal: nothing ran before it, nothing after it."""
    if policy == "core":
        host = ("Darwin", "x86_64")
        refusal = (
            "✗ macOS Intel (x86_64) is not supported — Apple silicon (arm64) only.\n"
            "  Linux x86_64 remains supported; this gate is macOS-specific.\n"
        )
    else:
        host = ("Linux", "x86_64")
        refusal = f"✗ macOS-only: {_gate_call(script)[1]} (got Linux/x86_64).\n"
    assert _run_to_the_gate(script, *host, bare_env) == (1, "", refusal)


@pytest.mark.parametrize(("script", "policy"), ENTRY_POINTS)
def test_an_accepted_host_passes_the_gate_and_did_nothing_before(
    script: str, policy: str, bare_env: dict[str, str]
) -> None:
    """Apple silicon for the macOS scripts, Linux for the one that builds there."""
    host = ("Linux", "x86_64") if policy == "core" else ("Darwin", "arm64")
    assert _run_to_the_gate(script, *host, bare_env) == (0, f"gate ok: {host[0]}/{host[1]} ({policy})\n", "")


# ── the class, not the instances ────────────────────────────────────────────
#
# The item this closes exists because the gate was deleted from ONE script at a
# time and nobody noticed for twelve days. Per-script rows do not stop that; a
# rule about every script does.

# Files that may call `uname` themselves, and why. An entry here is a claim that
# the call decides nothing; if one goes stale (the call is gone), the claim is a
# lie and the test says so.
UNAME_ALLOWED: dict[str, str] = {
    "scripts/lib/platform_gate.sh": "the gate itself -- this is where uname is read",
    "scripts/linux_remote/test_host.sh": "prints the REMOTE host's identity for the operator; decides nothing",
}

# A platform read: `uname`, with or without a flag cluster (`-s`, `-m`, and the
# combined `-srm` a report uses). Whether it feeds a decision or a print is a
# question for the allowlist below, not for the pattern.
UNAME_RE = re.compile(r"\buname\b(?:\s+-[a-zA-Z]+)?")


def _tracked_shell_scripts() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "*.sh"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
        stdin=subprocess.DEVNULL,
    ).stdout
    return [line for line in out.splitlines() if line.strip()]


def test_uname_is_read_only_through_the_gate() -> None:
    """No script may decide the platform on its own.

    A `uname -s` comparison in a new build script is exactly how this class came
    back, so the rule is mechanical: `uname` appears in the gate, and nowhere
    else except the places listed above with a reason.
    """
    offenders: list[str] = []
    for rel in _tracked_shell_scripts():
        text = (REPO / rel).read_text(encoding="utf-8", errors="replace")
        if not UNAME_RE.search(text):
            continue
        if rel not in UNAME_ALLOWED:
            offenders.append(f"{rel}: reads `uname` outside {GATE}")
    assert not offenders, "expected every platform decision to go through divoom_platform_gate:\n  " + "\n  ".join(
        offenders
    )


def _reads_uname(rel: str) -> bool:
    """Does this file read `uname` today? A missing file reads nothing."""
    path = REPO / rel
    if not path.is_file():
        return False
    return bool(UNAME_RE.search(path.read_text(encoding="utf-8", errors="replace")))


def test_the_uname_allowlist_has_no_stale_entries() -> None:
    """An allowance nobody re-reads is how the next one gets in."""
    stale = [rel for rel in UNAME_ALLOWED if not _reads_uname(rel)]
    assert not stale, f"these no longer read `uname` -- drop them: {stale}"


@pytest.mark.parametrize("script", ALL_SCRIPTS)
def test_every_entry_point_goes_through_the_gate(script: str) -> None:
    """A gateway that one caller can skip is not a gateway."""
    text = (REPO / script).read_text(encoding="utf-8", errors="replace")
    calls = [line for line in text.splitlines() if GATE_CALL_RE.match(line) and not line.strip().startswith("#")]
    assert calls, f"{script} never calls divoom_platform_gate"
    assert f"scripts/lib/platform_gate.sh" in text, f"{script} calls the gate without sourcing {GATE}"
