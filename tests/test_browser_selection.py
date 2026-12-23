"""Which tests the browser step keeps (tests/support/browser_selection.py).

No playwright browser starts here: the functions below are read, not run.

Agreement with the real suite was measured when the rule was written: the 237
tests that skip at ``require_browser`` in a run without --run-browser were all
kept, of 2767. These are the ways a test gets to the seam, one case each, and
the guard for a way nobody thought of.
"""

from __future__ import annotations

import functools
from types import SimpleNamespace

import pytest

from tests.support import browser
from tests.support import browser_selection as sel
from tests.support.browser import launch as launch_browser


def _helper(p):
    return launch_browser(p)


class _Suite:
    def open(self):
        return browser.launch_sync(None)

    def through_self(self):
        return self.open()

    def reads_only(self):
        return browser.main_world("1")


def _imports_in_its_body():
    from tests.support.browser import require_browser

    require_browser()


def _through_another_suite():
    from tests.test_e2e_bench_snap import _open

    return _open


def _nested():
    async def main():
        await _helper(None)

    return main


def _hidden():
    getattr(browser, "require_" + "browser")()


def _plain():
    return browser.launch_options_for(network=False, launching=False)


def _item(func, *, cls=None, fixtures=(), params=None):
    defs = {f.__name__: [SimpleNamespace(func=f)] for f in fixtures}
    item = SimpleNamespace(obj=func, cls=cls, nodeid=func.__name__, _fixtureinfo=SimpleNamespace(name2fixturedefs=defs))
    if params:
        item.callspec = SimpleNamespace(params=params)
    return item


BROWSER = [
    _item(_helper),
    _item(_Suite.through_self, cls=_Suite),
    _item(_imports_in_its_body),
    _item(_through_another_suite),
    _item(_nested),
    _item(_plain, params={"opener": functools.partial(_helper, None)}),
    _item(_plain, fixtures=[_imports_in_its_body]),
    _item(_plain, params={"opener": _helper}),
]
NO_BROWSER = [_item(_plain), _item(_Suite.reads_only, cls=_Suite), _item(_plain, fixtures=[_plain], params={"n": 3})]


def test_every_way_to_the_seam_is_kept_and_the_rest_is_dropped():
    dropped = []

    def deselected(items):
        dropped.extend(items)

    config = SimpleNamespace(hook=SimpleNamespace(pytest_deselected=deselected))
    items = [*NO_BROWSER, *BROWSER]
    sel.keep_browser_tests(config, items)
    assert items == BROWSER
    assert dropped == NO_BROWSER


def test_a_browser_test_the_rule_cannot_see_is_red_not_skipped(monkeypatch):
    """Skipped here and left out there, it would run nowhere."""
    monkeypatch.setattr(browser, "RUN_BROWSER", False)
    monkeypatch.setattr(sel, "current", _item(_hidden))
    with pytest.raises(AssertionError, match="_hidden opens a browser, but"):
        _hidden()
    monkeypatch.setattr(sel, "current", _item(_imports_in_its_body))
    with pytest.raises(pytest.skip.Exception):
        _imports_in_its_body()


def test_the_running_test_is_the_one_judged(request):
    assert sel.current is request.node
