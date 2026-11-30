"""No home-derived path is bound when a module is imported (DV.CFGIMPORTBIND).

`divoom_lib/lifecycle_config.py` bound `CONFIG_FILE = Path.home() / ...` at
import and used it as a default argument, so a harness that pointed HOME (or
`Path.home`) at a temp dir after the import still had `set_keep_daemon_alive`
write the real `~/.config/divoom-control/config.ini`. `window_theme` had the
same shape (3b9ce81). The class is closed by a scan: a module-level binding or
a default argument whose value reaches `Path.home()`, `expanduser`, or the HOME
variable -- directly or through another such binding -- fails here. Paths are
resolved by a function at call time instead.

ALLOWED names today's remaining instances, all in divoom_client; an entry that
no longer matches fails, so the list only shrinks.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCOPE = ("divoom_lib", "divoom_gui", "divoom_client", "divoomd")

#: (file, binding) -> why it is still bound at import. Only shrinks.
ALLOWED = {
    ("divoom_client/daemon_config.py", "CONFIG_DIR"): "25 call sites; CLS.PATHRESOLUTIONSEAM",
    ("divoom_client/daemon_config.py", "CONFIG_FILE"): "25 call sites; CLS.PATHRESOLUTIONSEAM",
    ("divoom_client/daemon_config.py", "load_daemon_config(path=)"): "default is CONFIG_FILE; CLS.PATHRESOLUTIONSEAM",
    ("divoom_client/helper_identity.py", "CONFIG_DIR"): "RUN_DIR root; CLS.PATHRESOLUTIONSEAM",
    ("divoom_client/helper_identity.py", "RUN_DIR"): "9 call sites; CLS.PATHRESOLUTIONSEAM",
    ("divoom_client/notification_router.py", "ROUTING_PATH"): "read by gui_api and tests; CLS.PATHRESOLUTIONSEAM",
}


def _reaches_home(node: ast.AST, tainted: set[str]) -> bool:
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            f = n.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
            if name in ("home", "expanduser"):
                return True
            first = n.args[0] if n.args else None
            if name in ("getenv", "get") and isinstance(first, ast.Constant) and first.value == "HOME":
                return True
        if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant) and n.slice.value == "HOME":
            return True
        if isinstance(n, ast.Name) and n.id in tainted:
            return True
    return False


def _module_statements(body):
    """Statements that run at import: the module body and its top-level if/try blocks."""
    for st in body:
        yield st
        if isinstance(st, ast.If | ast.Try):
            handlers = [h.body for h in getattr(st, "handlers", [])]
            for block in (st.body, st.orelse, getattr(st, "finalbody", []), *handlers):
                yield from _module_statements(block)


def bound_at_import(source: str) -> list[str]:
    """Names (and `func(arg=)` defaults) whose import-time value reaches the home directory."""
    tree = ast.parse(source)
    tainted: set[str] = set()
    found: list[str] = []
    for st in _module_statements(tree.body):
        targets, value = [], None
        if isinstance(st, ast.Assign):
            targets, value = st.targets, st.value
        elif isinstance(st, ast.AnnAssign) and st.value is not None:
            targets, value = [st.target], st.value
        if value is not None and _reaches_home(value, tainted):
            for t in targets:
                for n in ast.walk(t):
                    if isinstance(n, ast.Name):
                        tainted.add(n.id)
                        found.append(n.id)
    for fn in ast.walk(tree):
        if isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef):
            args = fn.args
            positional = args.posonlyargs + args.args
            pairs = list(zip(positional[len(positional) - len(args.defaults) :], args.defaults, strict=True))
            pairs += [(a, d) for a, d in zip(args.kwonlyargs, args.kw_defaults, strict=True) if d is not None]
            found += [f"{fn.name}({a.arg}=)" for a, d in pairs if _reaches_home(d, tainted)]
    return found


def _scan() -> set[tuple[str, str]]:
    hits = set()
    for top in SCOPE:
        for path in sorted((ROOT / top).rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            hits |= {(rel, name) for name in bound_at_import(path.read_text(encoding="utf-8"))}
    return hits


def test_no_home_path_is_bound_at_import():
    extra = sorted(_scan() - set(ALLOWED))
    assert extra == [], f"resolve these at call time (a function), not at import: {extra}"


def test_every_allowed_entry_still_matches():
    stale = sorted(set(ALLOWED) - _scan())
    assert stale == [], f"fixed: delete from ALLOWED: {stale}"


@pytest.mark.parametrize(
    "planted",
    [
        "from pathlib import Path\nCONFIG = Path.home() / 'x'\n",
        "import os\nCONFIG = os.path.expanduser('~/x')\n",
        "import os\nH = os.environ['HOME']\n",
        "from pathlib import Path\nD = Path.home()\nF = D / 'c.ini'\ndef read(path=F): ...\n",
        "from pathlib import Path\ndef read(*, path=Path.home() / 'c.ini'): ...\n",
    ],
)
def test_the_scan_sees_a_planted_binding(planted):
    assert bound_at_import(planted), planted


def test_the_scan_passes_a_call_time_resolution():
    ok = "from pathlib import Path\ndef config_file():\n    return Path.home() / 'c.ini'\ndef read(path=None): ...\n"
    assert bound_at_import(ok) == []


def test_set_keep_daemon_alive_writes_under_the_home_it_is_called_with(tmp_path, monkeypatch):
    """HOME moves after the import; the write follows it."""
    from divoom_lib import lifecycle_config

    monkeypatch.setenv("HOME", str(tmp_path))
    assert lifecycle_config.set_keep_daemon_alive(True)
    cfg = tmp_path / ".config" / "divoom-control" / "config.ini"
    assert cfg.is_file(), "the flag was written outside the HOME in force"
    assert lifecycle_config.get_keep_daemon_alive() is True
    assert lifecycle_config.set_quit_menubar_on_exit(False)
    assert lifecycle_config.get_quit_menubar_on_exit() is False
