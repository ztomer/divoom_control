"""Each heavy push step declares what it reads, and the lists stay true (DV.PUSHSCOPE).

`.gatesrc` runs a step as `[scope=a+b] CMD`: a push that changes nothing under
those paths, nor a file CMD names, leaves the step unrun and says so. A path
missing from a list is a push that should have gone red and did not, so what the
Rust sources, their manifests and the steps' own scripts read is found again here
on every push. The browser step's reads are watched while it runs, by
tests/support/scope_guard.py.
"""

from __future__ import annotations

import os
import re
import tomllib
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.support.scope_guard import BROWSER_STEP, STEP, StepReads, ci_steps

REPO = Path(__file__).resolve().parents[1]

RUST_STEPS = (
    "cargo clippy -p divoomd --no-default-features --all-targets --locked -- -D warnings",
    "cargo test -p divoomd --no-default-features --locked",
    "./scripts/check_linux_build.sh",
    "./scripts/check_linux_all_features.sh",
    "./scripts/rust_coverage.sh",
)

#: What the coverage step runs: goh's gate, as its own source has it (checked below).
COVERAGE_RUN = "cargo test --no-run --locked --workspace $KINDS --all-features"

#: Steps that run on every push, by how they start, and why no list of paths would do.
UNSCOPED = {
    '"$GOH_DIR/': "goh's own gates read the whole tree, and rust_gate.sh the day's advisories",
    "python3 tools/": "a second each, and most read across the languages",
    'python3 "$GOH_DIR/': "reads the workflows, this list and every script",
    "cargo build -p divoomd --no-default-features --locked": "check_built_binaries.py and the Python and "
    "browser suites read target/debug, which only this step makes when the Rust tests are left out",
    "./scripts/ble_free_after.sh cargo build -p divoomd --locked": "the same: it leaves target/debug BLE-free",
}

#: Reached only when the product runs; no Rust test starts it. (file, what it names): why.
NOT_READ_BY_A_STEP = {
    ("divoomd/src/spp.rs", "divoom_client"): "the SPP bridge the daemon starts for a Bluetooth Classic panel",
}


def _steps() -> dict[str, tuple[str, ...]]:
    return dict(ci_steps((REPO / ".gatesrc").read_text(encoding="utf-8")))


def _under(path: str, scope: tuple[str, ...]) -> bool:
    return any(path == s or path.startswith(f"{s}/") for s in scope)


def _relative(path: Path) -> str:
    """`path` without its `..` parts, from the repo root (`.`: the root itself)."""
    return os.path.relpath(path, REPO)


_INCLUDE = re.compile(r'\binclude(?:_str|_bytes)?!\(\s*r?#*"([^"]+)"|#\[path\s*=\s*"([^"]+)"\]')
_UP = re.compile(r'"/?((?:[^"\\\n]*/)?\.\./[^"\\\n]*)"')
_ABOVE_CRATE = re.compile(
    r'(?:"CARGO_MANIFEST_DIR"|\bcurrent_dir\(\))[^;]*?\.(?:parent|ancestors)\(|\.(?:join|push)\("\.\."\)'
)
_MARKER = re.compile(r'\bfind_root_containing\(\s*"([^"]+)"')


def rust_reads(source: str, rel: str, crate: str) -> Iterator[str]:
    """The paths `source` (the file `rel` of `crate`) names, from the repo root.

    An `include_*!` and a `#[path]` start at the file; any other literal with a
    `..` starts at the crate, where cargo runs its tests and where a
    `CARGO_MANIFEST_DIR` join starts; `find_root_containing` starts at the repo.
    A walk up from the crate could end anywhere, so it is the repo itself, `.`.
    Not seen: a path put together from variables, and a walk split over statements.
    """
    code = re.sub(r"^\s*//.*$", "", source, flags=re.MULTILINE)
    for found in _INCLUDE.finditer(code):
        yield _relative((REPO / rel).parent / (found.group(1) or found.group(2)))
    for found in _UP.finditer(_INCLUDE.sub("", code)):
        yield _relative(REPO / crate / found.group(1))
    yield from _MARKER.findall(code)
    yield from ("." for _ in _ABOVE_CRATE.finditer(code))


def _crates() -> list[str]:
    return tomllib.loads((REPO / "Cargo.toml").read_text(encoding="utf-8"))["workspace"]["members"]


def _every_rust_read() -> set[tuple[str, str]]:
    found = set()
    for crate in _crates():
        for path in sorted((REPO / crate).rglob("*.rs")):
            rel = path.relative_to(REPO).as_posix()
            found |= {(rel, read) for read in rust_reads(path.read_text(encoding="utf-8"), rel, crate)}
    return found


def _outside(reads: set[tuple[str, str]], scope: tuple[str, ...]) -> list[tuple[str, str]]:
    """The reads `scope` does not hold. A directory above a declared path is there when that is."""
    held = {read for read in reads if _under(read[1], scope) or any(s.startswith(f"{read[1]}/") for s in scope)}
    return sorted(reads - held)


@pytest.mark.parametrize("step", [*RUST_STEPS, BROWSER_STEP, STEP])
def test_a_heavy_step_declares_paths_that_exist(step: str) -> None:
    scope = _steps()[step]
    assert scope, f"{step} runs on every push: it declares no scope"
    # goh runs a step whose scope names a missing path on every push.
    assert [p for p in scope if not (REPO / p).exists()] == []


def test_every_other_step_runs_on_every_push_for_a_reason() -> None:
    steps = _steps()
    bare = [step for step, scope in steps.items() if not scope]
    unexplained = [step for step in bare if not step.startswith(tuple(UNSCOPED))]
    assert unexplained == [], "scope it, or say in UNSCOPED why it runs on every push"
    assert [start for start in UNSCOPED if not any(step.startswith(start) for step in bare)] == []
    assert {step for step, scope in steps.items() if scope} == {*RUST_STEPS, BROWSER_STEP, STEP}


def _features(crate: str, command: str) -> frozenset[str]:
    """The features `command` builds `crate` with."""
    table = tomllib.loads((REPO / crate / "Cargo.toml").read_text(encoding="utf-8")).get("features", {})
    if "--all-features" in command:
        return frozenset(table) - {"default"}
    on, todo = set(), [] if "--no-default-features" in command else ["default"]
    while todo:
        name = todo.pop()
        if name in table and name not in on:
            on.add(name)
            todo += table[name]
    return frozenset(on - {"default"})


def sets_run_by(step: str) -> set[tuple[str, frozenset[str]]]:
    """Each crate whose tests `step` runs, with the features it runs them with."""
    command = COVERAGE_RUN if step == "./scripts/rust_coverage.sh" else step
    if not re.search(r"\bcargo test\b", command):
        return set()
    crates = re.findall(r"(?:-p|--package)[ =](\S+)", command) or _crates()
    return {(crate, _features(crate, command)) for crate in crates}


def test_a_push_runs_every_crates_tests_and_no_set_of_them_twice() -> None:
    """The coverage run and a plain `cargo test` build the same features (DV.DIVOOMDSUITETWICE)."""
    runs = [(run, step) for step in _steps() for run in sets_run_by(step)]
    assert {crate for (crate, _), _ in runs} == set(_crates())
    twice = {run: steps for run, _ in runs if len(steps := [step for r, step in runs if r == run]) > 1}
    assert twice == {}, "two steps of one push run the same tests"
    # The Bluetooth code and the tests that need it left out are both there.
    assert {features for (crate, features), _ in runs if crate == "divoomd"} == {frozenset(), frozenset({"ble"})}


def test_the_coverage_step_runs_what_this_file_says_it_does() -> None:
    goh = Path(os.environ.get("GOH_DIR") or Path.home() / ".local/share/goh/root")
    assert 'coverage_gate.sh" --lang rust' in (REPO / "scripts" / "rust_coverage.sh").read_text(encoding="utf-8")
    assert COVERAGE_RUN in (goh / "gates" / "_coverage_rust.sh").read_text(encoding="utf-8"), (
        "goh's coverage run changed: if it no longer runs every crate's tests, a push needs a step that does"
    )


def test_a_crate_only_the_coverage_step_tests_has_no_doc_test() -> None:
    """goh's coverage run leaves doc tests out: such a crate's would run at the release only."""
    plain = {crate for step in _steps() if "cargo test" in step for crate, _ in sets_run_by(step)}
    doc = re.compile(r"^\s*//[/!]\s*```", re.MULTILINE)
    left_out = [
        path.relative_to(REPO).as_posix()
        for crate in set(_crates()) - plain
        for path in (REPO / crate / "src").rglob("*.rs")
        if doc.search(path.read_text(encoding="utf-8"))
    ]
    assert left_out == [], "a doc test there needs a `cargo test --doc` step in .gatesrc"


def test_the_rust_steps_share_one_list_and_the_browser_step_holds_it() -> None:
    steps = _steps()
    lists = {steps[step] for step in RUST_STEPS}
    assert len(lists) == 1, lists
    # The browser suites start the daemon this tree builds.
    assert [p for p in lists.pop() if not _under(p, steps[BROWSER_STEP])] == []


def test_every_file_the_rust_sources_name_is_in_the_scope() -> None:
    reads = _every_rust_read()
    named = {read for _, read in reads}
    assert {"docs/MCP_SERVER.md", "tests/fixtures/panel_ids.json"} <= named, "the reader no longer finds what is there"
    outside = _outside(reads, _steps()[RUST_STEPS[0]])
    assert outside == sorted(NOT_READ_BY_A_STEP), "add the path to the Rust steps' scope in .gatesrc"


def test_every_crate_and_path_dependency_is_in_the_scope() -> None:
    scope = _steps()[RUST_STEPS[0]]
    crates = _crates()
    named = {*crates, "Cargo.toml", "Cargo.lock", ".cargo/config.toml"}
    for crate in (".", *crates):
        manifest = (REPO / crate / "Cargo.toml").read_text(encoding="utf-8")
        named |= {_relative(REPO / crate / path) for path in re.findall(r'\bpath\s*=\s*"([^"]+)"', manifest)}
    assert [path for path in sorted(named) if not _under(path, scope)] == []


@pytest.mark.parametrize("step", [*RUST_STEPS, BROWSER_STEP])
def test_every_script_a_step_calls_is_in_its_scope(step: str) -> None:
    scope = _steps()[step]
    todo, seen = re.findall(r"\./(scripts/[\w.-]+)", step), set()
    named = set(todo)
    while todo:
        script = todo.pop()
        seen.add(script)
        code = re.sub(r"^\s*#.*$", "", (REPO / script).read_text(encoding="utf-8"), flags=re.MULTILINE)
        called = {c for c in re.findall(r"\b((?:scripts|tools)/[\w.-]+\.(?:sh|py))\b", code) if (REPO / c).is_file()}
        todo += [c for c in called - seen if c.endswith(".sh")]
        seen |= called
    # goh reads the files the command itself names without being told.
    assert [s for s in sorted(seen - named) if not _under(s, scope)] == []


def test_a_new_read_outside_the_scope_is_named() -> None:
    scope = _steps()[RUST_STEPS[0]]
    planted = {
        'include_str!("../../docs/x.md")': "docs/x.md",
        'include_bytes!(\n    "../../divoom_gui/x.bin"\n)': "divoom_gui/x.bin",
        '#[path = "../../tools/x.rs"]\nmod x;': "tools/x.rs",
        'Path::new(env!("CARGO_MANIFEST_DIR")).join("../docs/x.md")': "docs/x.md",
        'concat!(env!("CARGO_MANIFEST_DIR"), "/../README.md")': "README.md",
        'std::fs::read_to_string("../CHANGELOG.md")': "CHANGELOG.md",
        'find_root_containing("divoom_gui")': "divoom_gui",
        'Path::new(env!("CARGO_MANIFEST_DIR"))\n    .parent()': ".",
        'include_str!(r"../../docs/x.md")': "docs/x.md",
        'root.join("..").join("docs")': ".",
        'read("../../elsewhere/x.md")': "../elsewhere/x.md",
    }
    for source, read in planted.items():
        reads = {("divoomd/src/a.rs", r) for r in rust_reads(source, "divoomd/src/a.rs", "divoomd")}
        assert _outside(reads, scope) == [("divoomd/src/a.rs", read)], source


def test_a_read_inside_the_scope_or_in_a_comment_is_quiet() -> None:
    source = '// include_str!("../../docs/x.md")\ninclude_str!("b.rs"); include_str!("../../docs/MCP_SERVER.md");'
    assert set(rust_reads(source, "divoomd/src/a.rs", "divoomd")) == {"divoomd/src/b.rs", "docs/MCP_SERVER.md"}


def test_a_browser_test_that_reads_outside_its_steps_scope_fails() -> None:
    plugin = StepReads(BROWSER_STEP)
    inside, outside = plugin.pytest_runtest_call(), plugin.pytest_runtest_call()
    next(inside)
    plugin.guard.hook("open", (str(REPO / "divoom_gui" / "gui_main.py"), "r", 0))
    assert plugin.guard.covers("target/debug/divoomd")  # built from the crates, which the scope names
    with pytest.raises(StopIteration):
        inside.send(None)
    next(outside)
    plugin.guard.hook("open", (str(REPO / "README.md"), "r", 0))
    with pytest.raises(AssertionError, match=r"browser_e2e\.sh: \['README\.md'\]"):
        outside.send(None)
