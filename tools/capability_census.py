#!/usr/bin/env python3
"""capability_census.py — does everything the daemon owns live in the daemon?

**R72 P0.** R70 asked "does the GUI contain a second implementation?" and
answered it with a DENYLIST: five module names plus four PIL patterns, scoped to
`divoom_gui/`. That allowlist is empty and the class is not closed, because a
denylist enumerates forbidden MEANS while the invariant is about ownership of
ENDS. `divoom_auth` and `http.client` walk straight past a gate that stops
`divoom_lib.cloud` and `urllib.request`.

So this does not ban imports. It asks a different question, from the other
direction: **for every capability the daemon owns, is there Python that does
that job itself?**

Both halves are machine-generated on purpose. The two previous passes at this
class used hand-written lists and both missed things:

  OWNED    every match arm in the daemon's socket dispatch and its device_call
           modules -- read out of the Rust, never maintained by hand
  PYTHON   AST over the whole shipped Python surface (divoom_gui, divoom_client,
           scripts), not just divoom_gui/ -- the notification stack was invisible
           to R70 purely because of scope

Two shapes are reported, because the round's two confirmed findings have
different shapes and a census that only knew one would miss the other:

  DIRECT   a call `mod.name(...)` where `mod` is a divoom_lib module and `name`
           is a capability the daemon answers. This is F1: three GUI sites call
           `divoom_lib.divoom_auth.get_cached_credentials()` while the daemon
           answers `get_cached_credentials` and a wrapper already exists.

  WRAPPED  a function whose OWN name is a daemon capability, whose body reaches
           into divoom_lib to do the work. This is F2: `api/tools.py::sync_time`
           builds the payload through `divoom_lib.system.date_time`, and the
           daemon has had `sync_time` all along -- and the Python one was broken.

**This is a GATE as of R72 P5.1.** DIRECT and WRAPPED fail with no allowlist --
both are zero and any new one is the defect this round removed. REACHES is
allowlisted per row, each entry carrying the verdict from
`docs/CAPABILITY_MAP.md`, and the list is a ratchet: a new call fails, and so
does an entry that no longer matches.
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from _tui import counted, err, hr, info, ok, section, warn

REPO = Path(__file__).resolve().parent.parent
RUST = REPO / "divoomd" / "src"
PY_SURFACE = (REPO / "divoom_gui", REPO / "divoom_client", REPO / "scripts")

# A match arm is `"name" =>` or `"a" | "b" | "c" =>`, and the arms wrap across
# lines. Catching only the `=>` form would silently drop every alias but the
# last, which is most of the device_call surface.
_ARM_BEFORE = re.compile(r'"([a-z_][a-z_0-9.]*)"\s*(?:\||=>)')
_ARM_AFTER = re.compile(r'\|\s*"([a-z_][a-z_0-9.]*)"')

# divoom_lib subpackages that DO something a daemon owns. `utils.atomic_io` and
# `lifecycle_config` are deliberately absent: writing a config file the client
# owns is a client job, and flagging it would bury the real findings.
OWNED_LIB = (
    "cloud",
    "divoom_auth",
    "weather_provider",
    "media_decoder",
    "system",
    "display",
    "tools",
    "lan_transport",
    "wall",
    "hotchannel_config",
    # The settings' panel list and gallery styles — the ONE home for the hot channel's
    # device list. The GUI writes it; the daemon reads it. Shared state, the
    # same shape hotchannel_config was, so it is gated the same way.
    "settings_devices",
)


# ── the ratchet (R72 P5.1) ───────────────────────────────────────────────────
#
# DIRECT and WRAPPED have NO allowlist and never will: a call to a daemon
# capability through divoom_lib, or a capability reimplemented over it, is the
# defect this round removed. Both are zero as of R72 and any new one fails.
#
# REACHES is allowlisted, because those rows are legitimately per-row decisions
# (see docs/CAPABILITY_MAP.md) and the reason has to travel with the entry --
# an unexplained exemption is how a ratchet rots into a rubber stamp. Every
# entry names its verdict.
#
# It is a RATCHET, not an exemption list: an entry that stops matching also
# FAILS, so a fixed row takes its exemption with it instead of leaving a hole
# for the next one to slip through. That second property is the easy one to
# omit and the one that matters.
REACHES_ALLOWLIST: dict[str, str] = {
    # client-local: pure preference resolution, env vars and a saved city.
    "divoom_gui/media_sync.py::resolve_location": "client-local — pure, no network; the daemon fetches the weather",
    "divoom_gui/weather_city.py::saved_location": "client-local — which city the user picked is the client's own state",
    # shared-state: one file, two parsers, held in step by
    # tools/check_hotchannel_parity.py rather than by deleting either reader.
    "divoom_gui/gallery_sync.py::hotchannel_config.load_config": "shared-state — gated by check_hotchannel_parity.py",
    "divoom_gui/gallery_sync.py::hotchannel_config.save_config": "shared-state — gated by check_hotchannel_parity.py",
    # The settings' panels: the GUI writes them, the daemon reads them.
    # ONE home for the device list — the same table, not a second copy.
    "divoom_gui/gallery_hot_api.py::settings_devices.registered_devices": "shared-state — one home for the fact; gated by check_hotchannel_parity.py",
    "divoom_gui/gallery_sync.py::settings_devices.device_classify": "shared-state — one home for the fact; gated by check_hotchannel_parity.py",
    "divoom_gui/gallery_sync.py::settings_devices.has_style": "shared-state — a panel's own style, or none",
    "divoom_gui/gallery_sync.py::settings_devices.registered_devices": "shared-state — one home for the fact; gated by check_hotchannel_parity.py",
    "divoom_gui/gallery_sync.py::settings_devices.set_style": "shared-state — gated by check_hotchannel_parity.py",
    "divoom_gui/gallery_sync.py::settings_devices.set_registered": "shared-state — one home for the fact; gated by check_hotchannel_parity.py",
}


def row(text: str) -> None:
    """One census finding, on STDOUT.

    The house `err()` writes to stderr, which is right for a gate and wrong
    here: piped through `head` the findings surfaced above the section headers
    that explain them, so the report read as though the tool had crashed.
    """
    print(f"  \u2717 {text}", flush=True)


def daemon_capabilities() -> set[str]:
    """Every command the daemon answers, read from its Rust match arms."""
    caps: set[str] = set()
    files = [RUST / "daemon" / "dispatch.rs"]
    files += sorted((RUST / "device_call").glob("*.rs"))
    for f in files:
        if not f.is_file():
            continue
        text = f.read_text(encoding="utf-8", errors="ignore")
        caps |= set(_ARM_BEFORE.findall(text))
        caps |= set(_ARM_AFTER.findall(text))
    # The bare tail of a dotted alias is the name a GUI method would share.
    return caps | {c.rsplit(".", 1)[-1] for c in caps if "." in c}


# Both the retained core and the retired library (examples/divoom_legacy,
# 2026-09-14) count as "the library": a reimplementation over either is the
# same finding.
_LIB_PREFIXES = ("divoom_lib", "divoom_legacy")


def _is_lib(name: str) -> bool:
    return any(name == p or name.startswith(p + ".") for p in _LIB_PREFIXES)


def _divoom_lib_aliases(tree: ast.AST) -> dict[str, str]:
    """Local name -> library path, for both import spellings."""
    out: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and _is_lib(node.module or ""):
            for a in node.names:
                out[a.asname or a.name] = f"{node.module}.{a.name}"
        elif isinstance(node, ast.Import):
            for a in node.names:
                if _is_lib(a.name):
                    out[a.asname or a.name.split(".")[0]] = a.name
    return out


def _is_owned_lib(path: str) -> bool:
    tail = path
    for prefix in _LIB_PREFIXES:
        if path.startswith(prefix + "."):
            tail = path[len(prefix) + 1 :]
            break
    return any(tail == m or tail.startswith(m + ".") for m in OWNED_LIB)


def scan_python(caps: set[str]) -> tuple[list[tuple], list[tuple], list[tuple]]:
    """(direct, wrapped, reaches) — Python doing a job the daemon owns.

    The third category exists because the first two match on NAME, and the
    invariant is about the WORK. `media_sync.py` calls
    `divoom_lib.weather_provider._resolve_location(None)` -- weather resolution,
    which the daemon owns -- and neither name-based rule sees it: the function
    is not a daemon command name, and it is bare-imported so there is no
    `mod.attr` to match. A census that reported clean while that stood would be
    measuring its own rules rather than the invariant.

    REACHES is deliberately lower-confidence and listed separately: a call into
    an owned module MIGHT be a pure helper. It is a read-and-decide list, not an
    accusation.
    """
    direct: list[tuple] = []
    wrapped: list[tuple] = []
    reaches: list[tuple] = []
    for root in PY_SURFACE:
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*.py")):
            try:
                tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
            except SyntaxError:
                continue
            aliases = _divoom_lib_aliases(tree)
            owned_aliases = {k: v for k, v in aliases.items() if _is_owned_lib(v)}
            rel = path.relative_to(REPO)

            # DIRECT: mod.capability — and REACHES for everything else that
            # reaches into an owned module.
            #
            # ATTRIBUTES, not just Calls. Proving the gate bites showed that
            # `_cb = divoom_auth.get_cached_credentials` -- the same duplicate,
            # bound instead of invoked -- walked straight past a Call-only scan.
            # A reference you are about to call is a reference to a job the
            # daemon owns.
            seen_here: set[tuple[str, str]] = set()
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Name)
                    and node.value.id in owned_aliases
                ):
                    where = f"{rel}:{node.lineno}"
                    lib = owned_aliases[node.value.id]
                    if node.attr in caps:
                        direct.append((where, node.attr, lib))
                    else:
                        reaches.append((where, f"{node.value.id}.{node.attr}", lib))
                elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in owned_aliases:
                    # `from divoom_lib.weather_provider import resolve_location`
                    # then `resolve_location(...)` — no attribute to match on.
                    key = (f"{rel}:{node.lineno}", node.func.id)
                    if key not in seen_here:
                        seen_here.add(key)
                        reaches.append((key[0], node.func.id, owned_aliases[node.func.id]))

            # WRAPPED: def <capability>(...) whose body reaches into divoom_lib
            for fn in ast.walk(tree):
                if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                if fn.name not in caps:
                    continue
                local = _divoom_lib_aliases(fn)
                used = {k: v for k, v in local.items() if _is_owned_lib(v)}
                used |= {
                    k: v
                    for k, v in owned_aliases.items()
                    if any(isinstance(n, ast.Name) and n.id == k for n in ast.walk(fn))
                }
                if used:
                    wrapped.append((f"{rel}:{fn.lineno}", fn.name, ", ".join(sorted(set(used.values())))))
    return direct, wrapped, reaches


def main() -> int:
    caps = daemon_capabilities()
    section("capability census")
    info(f"daemon owns {len(caps)} command names (socket dispatch + device_call match arms)")

    direct, wrapped, reaches = scan_python(caps)

    section("DIRECT — Python calling a daemon capability through divoom_lib")
    if direct:
        for where, name, lib in sorted(direct):
            row(f"{name}()  <- {where}  via {lib}")
    else:
        ok("none")

    section("WRAPPED — a daemon capability reimplemented over divoom_lib")
    if wrapped:
        for where, name, libs in sorted(wrapped):
            row(f"{name}()  <- {where}  uses {libs}")
    else:
        ok("none")

    section("REACHES — a call into an owned module, name not a command")
    if reaches:
        for where, name, lib in sorted(reaches):
            key = f"{where.split(':')[0]}::{name}"
            verdict = REACHES_ALLOWLIST.get(key)
            if verdict:
                # Decided, not a finding. Marking these ✗ read as ten failures
                # on a passing run, which is how a report stops being read.
                info(f"  · {name}()  <- {where}  [{verdict}]")
            else:
                row(f"{name}()  <- {where}  in {lib}  UNDECIDED")
    else:
        ok("none")

    hr()
    failed = False

    if direct or wrapped:
        err(f"[capability] {counted(len(direct) + len(wrapped), 'site')} do a job the daemon owns")
        info("These have no allowlist by design. Route them through the daemon.")
        failed = True

    seen = {f"{w.split(':')[0]}::{n}" for w, n, _lib in reaches}
    unlisted = sorted(seen - set(REACHES_ALLOWLIST))
    stale = sorted(set(REACHES_ALLOWLIST) - seen)

    if unlisted:
        err(f"[capability] {counted(len(unlisted), 'new call')} into an owned module")
        for k in unlisted:
            info(f"  {k}")
        info("Decide it in docs/CAPABILITY_MAP.md, then add it here WITH the")
        info("verdict — an unexplained entry is how a ratchet becomes a rubber")
        info("stamp.")
        failed = True

    if stale:
        err(f"[capability] {counted(len(stale), 'stale allowlist entry', 'stale allowlist entries')}")
        for k in stale:
            info(f"  {k} no longer matches — delete it")
        info("A fixed row must take its exemption with it, or it leaves a hole")
        info("for the next one.")
        failed = True

    if failed:
        return 1

    ok(f"[capability] OK — 0 DIRECT, 0 WRAPPED, {len(seen)} allowlisted REACHES")
    return 0


if __name__ == "__main__":
    sys.exit(main())
