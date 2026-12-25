# Agent rules — divoom-control

Shared rules for any coding agent working in this repo (opencode, Claude, etc.).

## CORE RULE: keep the roadmap and changelog current after every round

This project is worked across multiple agents/sessions (opencode + Claude) that
**share this git working tree**. They CANNOT share a live session (separate
conversation stores), so the handoff is file-based. **On entry, read
`docs/ROADMAP.md`** (what is open) and `git log --oneline` (what just landed).
After **each round of work**, before you stop, leave the tree so the *next*
session can pick up without re-deriving state:

1. **docs/ROADMAP.md** — add open work as a Plan item (status, why, **Done
   when**, optional **Depends on**; the file's header defines the format and
   `tests/test_roadmap_shape.py` enforces it) and DELETE items that shipped.
   This is the ONE forward-looking document: there is no separate handoff file
   and no second backlog. Per-round plans are pruned to git history once their round
   ships (house rule: a per-feature plan graveyard rots and misleads later
   sessions). Write a round plan while a round is in flight if it helps, then
   prune it on the way out.
2. **CHANGELOG.md** — add/extend the round's entry (what shipped, where, why).
   Per-round narrative belongs here, not in the roadmap.
3. **Commit** the work with a clear, scoped message (one logical change per
   commit) so `git log` is a faithful, readable history of the round.
4. **Tests green** before you call a round done (`python3 -m pytest`), and state
   the pass/skip counts in the CHANGELOG entry.

The git history + `docs/ROADMAP.md` + CHANGELOG ARE the cross-session memory.
Treat them as the source of truth; do not rely on conversation context
surviving. (Claude Code reads `CLAUDE.md` which points here; opencode reads this
`AGENTS.md` directly.) To recover pruned plans and older handoff prose, see the
"Historical" section of `docs/README.md`.

**Also read `docs/CHANNEL_ARCHITECTURE.md` on entry** — hard-won invariants (image
pipeline, 0x8B protocol, dual-impl anti-drift, "ACK ≠ success", when to use C).
These are lessons paid for in real shipped bugs; don't relearn them.

> To read an opencode session for context: `opencode session list` (newest
> first), then `opencode export <id>` dumps the one you want as JSON (`info` +
> `messages`). Never write a session id into these docs — ids are deleted with
> their sessions, and `tests/test_agent_docs_no_session_ids.py` fails on one.

## Project conventions

- **Device protocol truth**: the decompiled APK (`references/apk/decompiled_src/`)
  + `references/divoom-refs/` (futpib, hass-divoom, …). Don't invent command
  IDs/enums — cite the source. NOTE: `references/apk/APK_INTELLIGENCE_REPORT.md`
  is a convenience summary and has been **wrong** on details — verify against the
  decompiled source. See `docs/CHANNEL_ARCHITECTURE.md`.
- **GUI**: PyWebView. Python bridge in `divoom_gui/api/tools.py` (+ mixins); web
  UI in `divoom_gui/web_ui/` (modular css/js; large views live in templates per
  domain, e.g. `alarms_editor.js`, `templates_tools.js`).
- **Hardware**: macOS Bluetooth TCC is granted per RESPONSIBLE PROCESS. A daemon
  launched from a shell has no grant, and the first BLE scan gets it killed with
  **SIGABRT and no message at all** — which reads exactly like a crash in your
  change and is not one (a Rust panic always prints). The real app is unaffected:
  the GUI launches the daemon and owns the grant. For terminal work, either build
  BLE-free (`cargo build -p divoomd --no-default-features`) or install the bundle
  (`scripts/build_release.sh` + `scripts/install_local.sh`; with the local signing
  identity from `scripts/make_signing_identity.sh` the grant survives rebuilds)
  and drive `/tmp/divoom.sock`. A mock-only test that SIGABRTs in an ungranted
  terminal is a code finding: production is touching the radio on a path that
  does not need it. `cargo test` rebuilds
  `target/debug/divoomd` WITH default features, so redo the BLE-free build after
  any test run. The hardware packet, the traced dev daemon and how to read a wire
  trace: "Hardware reference" in `docs/ROADMAP.md`.
- **Tests**: hardware tests are gated/skip by default (`tests/conftest.py`);
  prefer the mock-device E2E (`examples/tests/test_e2e_mock_device.py`, the retired library's suite) for wire checks.
- **Does the app actually work?** `scripts/gui_pov.py` drives the REAL web UI
  against the REAL GUI backend against a REAL daemon, with no mocks in the
  chain, and checks the things a screenshot cannot: that the daemon is still
  ALIVE afterwards, that a live value is actually refreshing, and (with
  `--kill-daemon`) that the UI says so when the backend goes away. A green test
  suite is not an answer to this question — v0.28.1 shipped a daemon-killing
  crash past 2961 passing tests, and this script found it in twenty minutes.
- **Pictures of the page** come from `python3 tools/capture_ui.py --out DIR`: every tab, light and dark, no daemon.
- **Build discipline**: delete dead code; document the decision, not just the
  code; foundation before cutover; test before you trust.

## Release rule — CI must be green to cut a release

Cutting a release (`scripts/release.sh`) is only allowed when **GitHub CI is
green for the commit being tagged** (`check-runs` on HEAD all pass). The ONE
exception is **credit depletion** (GitHub Actions billing exhaustion) — that is a
money wall, not a code signal, so it does not block.

### CI is back up (2026-08-23) — `scripts/ci_local.sh` is still the pre-push gate

**Superseded state:** from 2026-08-17 GitHub Actions credits were exhausted and
CI always failed. That is no longer true — `a7a699f` re-enabled `tests.yml` and
it runs green on `main`. **A red check is a code signal again.**

**This repo is PUBLIC, and GitHub Actions on standard runners is FREE for public
repositories.** No credits are consumed by `divoom_control`, so "we are out of
credits" is not a reason to skip CI here — whatever the state of the account's
private-repo minutes. Verified 2026-08-23: runs 32663891706 and 32666052786 both
executed and went green while the account was believed to be out of credits.
Check `gh run list` before concluding CI is unavailable; the belief has now
outlived the fact twice, and the last time it did, v0.23.0 shipped on a red CI.

**`./scripts/ci_local.sh` remains the pre-push gate** regardless: it mirrors
`.github/workflows/tests.yml` job-for-job (house gates, Rust core without BLE,
Rust with BLE, the Python suite) and catches things before you spend a CI run.
Run it before every push and before any release.

**A change under `divoomd/`, its tests included, is checked for Linux before it
is committed: `./scripts/check_linux_build.sh`.** The push gate runs it, and
`check_linux_all_features.sh` after it; `cargo test` on this Mac does not. v0.23.0
shipped with a red `rust-core`, and the push of 2026-12-25 was refused for a test
that named a module only macOS has. These two lint: no test runs on Linux here.

**And never assume a red CI is billing — read the failure.** The whole point of
the gate is that "red" and "out of credits" look identical from the outside. The
v0.23.0 run had 4 of 5 jobs GREEN and one real failure; treating it as billing
skipped a diagnosis that took two minutes.

**A step that cannot fail is not a gate.** `python -m camoufox fetch` exits 0
when it installs nothing (a GitHub API rate limit produced three 403s, "Synced 0
versions from 0 repos.", and a green step). Any CI step that INSTALLS or
GENERATES something must verify the artifact, not the exit code — and a retry
must loop on the verification, because looping on an exit code never retries a
failure that exits 0. See `tools/camoufox_installed.py`.

**Check which transport/environment a defect actually needs before writing its
test.** This round's body-drain regression test was first written against the
TCP fixture and passed with the fix REMOVED; the bug only reproduces on AF_UNIX.
A test on the wrong transport is a green light bolted over the bug.

Do NOT mistake the pre-commit hook for CI. It is deliberately narrow so commits
stay fast, and is weaker in three ways: it checks only **staged** files, gates
only **divoomd** (never `divoom-menubar`), and runs **no tests**.

This is enforced structurally in `scripts/release.sh` (preflight `ci_gate`):
it aborts on a red or still-running check run, auto-allows a failure that reads
like credit/billing depletion, and refuses when CI status can't be verified. Then,
before it builds or tags, it runs the plain `cargo test --locked`: a push runs the
same tests once, in the coverage step, which leaves doc tests out.
`--skip-ci-check` is the manual override for the credit-depletion case only —
never use it to ship on a genuinely failing CI.
