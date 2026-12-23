"""Which tests open a browser, judged from the code each one can run.

``scripts/browser_e2e.sh`` runs exactly these (``pytest --browser-only``). It
used to run every test of every file whose text says ``playwright``: 136 of 373
opened no browser and ran a second time in ``scripts/py_ci.sh`` on the same push
(DV.TESTBROWSERLIST).

A test opens a browser when ``tests.support.browser.require_browser`` -- the one
seam every launch goes through -- is reachable from its body, its fixtures or
its parameters. The names each code object uses are resolved in the module that
defines it, and followed while they lead to code under ``tests/``.

The walk errs towards keeping a test, and a test it still misses is red rather
than run nowhere: every default run reaches the seam in each browser test, and
:func:`refuse_unselected` fails the one the browser step would leave out.
"""

from __future__ import annotations

import functools
import importlib
import inspect
import types
from collections.abc import Iterator

#: The test now running (``tests/conftest.py`` sets it), for the seam to name.
current = None


def _seam():
    from tests.support import browser

    return browser.require_browser


def _is_ours(module_name: str | None) -> bool:
    return (module_name or "").split(".")[0] == "tests"


def _codes(code: types.CodeType) -> Iterator[types.CodeType]:
    yield code
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            yield from _codes(const)


def _uses(func: types.FunctionType, owner: type | None) -> Iterator[object]:
    """The objects ``func`` can reach by name: its module's globals, what it
    imports inside its body, its own class, its closure and its defaults."""
    names = {n for code in _codes(func.__code__) for n in code.co_names}
    # A dotted name is a module the body imports: `from tests.support.browser import launch`.
    modules = [importlib.import_module(n) for n in sorted(names) if n.startswith("tests.")]
    for name in sorted(names):
        if name in func.__globals__:
            value = func.__globals__[name]
            if isinstance(value, types.ModuleType):
                modules.append(value)
            yield value
        if owner is not None:
            yield inspect.getattr_static(owner, name, None)
    for module in modules:
        if _is_ours(module.__name__):
            yield from (vars(module)[n] for n in names if n in vars(module))
    for cell in func.__closure__ or ():
        try:
            yield cell.cell_contents
        except ValueError:  # not bound yet
            continue
    yield from func.__defaults__ or ()
    yield from (func.__kwdefaults__ or {}).values()


def _functions(value: object, owner: type | None) -> Iterator[tuple[types.FunctionType, type | None]]:
    """The plain functions behind ``value``: a method, a wrapper, a class."""
    if isinstance(value, functools.partial):
        yield from _functions(value.func, owner)
    elif isinstance(value, staticmethod | classmethod | types.MethodType):
        yield from _functions(value.__func__, owner)
    elif isinstance(value, property):
        yield from _functions(value.fget, owner)
    elif isinstance(value, type):
        if _is_ours(value.__module__):
            for klass in value.__mro__:
                for member in vars(klass).values():
                    if not isinstance(member, type):
                        yield from _functions(member, value)
    elif isinstance(value, types.FunctionType):
        yield value, owner
        inner = inspect.unwrap(value)
        if inner is not value:
            yield inner, owner


def reaches_browser(*roots: object, owner: type | None = None) -> bool:
    """Can any of ``roots`` get to ``require_browser``?"""
    seam = _seam()
    todo = [f for root in roots for f in _functions(root, owner)]
    seen: set[tuple[int, type | None]] = set()
    while todo:
        func, cls = todo.pop()
        if func is seam:
            return True
        if (id(func), cls) in seen or not _is_ours(func.__module__):
            continue
        seen.add((id(func), cls))
        for value in _uses(func, cls):
            # A method found through its class keeps that class for `self.other()`.
            todo += _functions(value, cls)
    return False


def opens_a_browser(item) -> bool:
    fixtures = [d.func for defs in item._fixtureinfo.name2fixturedefs.values() for d in defs]
    params = item.callspec.params.values() if hasattr(item, "callspec") else ()
    return reaches_browser(item.obj, *fixtures, *params, owner=getattr(item, "cls", None))


def keep_browser_tests(config, items: list) -> None:
    """Drop every collected test that opens no browser (``--browser-only``)."""
    kept, dropped = [], []
    for item in items:
        (kept if opens_a_browser(item) else dropped).append(item)
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        items[:] = kept


def refuse_unselected() -> None:
    """Called by the seam in a run without browsers: fail a test the browser
    step would leave out, which would otherwise be skipped here and run nowhere."""
    if current is not None and not opens_a_browser(current):
        raise AssertionError(
            f"{current.nodeid} opens a browser, but tests/support/browser_selection.py cannot see "
            "that from its code, so scripts/browser_e2e.sh would never run it: call "
            "require_browser() in the test itself"
        )
