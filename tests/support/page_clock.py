"""The page's long timers, run by the test instead of the clock.

``page.clock`` has no effect on the e2e browser (Firefox), so this holds every
``setTimeout``/``setInterval`` of a second or more, and :func:`advance` runs the
ones due and moves ``Date.now`` with them. Shorter ones (debounces, frames) run
as they always do. Install before ``goto``.
"""

from __future__ import annotations

from tests.support.browser import add_init_js, eval_js

_HELD_MS = 1000

_CLOCK = """(() => {
    const held = new Map();
    const real = { setTimeout: window.setTimeout, setInterval: window.setInterval,
                   clearTimeout: window.clearTimeout, clearInterval: window.clearInterval,
                   now: Date.now };
    let ahead = 0, next = 1e9;  // ids far from the browser's own
    const hold = (kind, every) => (fn, ms, ...args) => {
        if (!(ms >= %HELD%)) return real[kind].call(window, fn, ms, ...args);
        next += 1;
        held.set(next, { fn, args, at: ahead + ms, every: every ? ms : 0 });
        return next;
    };
    const drop = kind => id => { if (!held.delete(id)) real[kind].call(window, id); };
    window.setTimeout = hold('setTimeout', false);
    window.setInterval = hold('setInterval', true);
    window.clearTimeout = drop('clearTimeout');
    window.clearInterval = drop('clearInterval');
    const start = %START%;
    Date.now = () => (start === null ? real.now.call(Date) : start) + ahead;
    window.__advance = ms => {
        const end = ahead + ms;
        let ran = 0;
        for (;;) {
            const due = [...held].filter(([, t]) => t.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
            if (!due) break;
            const [id, timer] = due;
            ahead = timer.at;
            if (timer.every) timer.at += timer.every; else held.delete(id);
            timer.fn(...timer.args);
            ran += 1;
        }
        ahead = end;
        return ran;
    };
})();"""


async def install(page, *, now_ms: int | None = None, held_ms: int = _HELD_MS) -> None:
    """Hold the page's timers of ``held_ms`` or more; ``now_ms`` pins ``Date.now()`` as well."""
    start = "null" if now_ms is None else str(now_ms)
    await add_init_js(page, _CLOCK.replace("%HELD%", str(held_ms)).replace("%START%", start))


async def advance(page, ms: int) -> int:
    """Let ``ms`` pass for the held timers; returns how many ran."""
    return await eval_js(page, "(ms) => window.__advance(ms)", ms)
