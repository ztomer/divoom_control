"""The page's calls carried to the real GUI backend without a request from the page.

The app's page talks to its host through pywebview's bridge, a WebKit message handler, and
its Content-Security-Policy lets it open no connection at all (DV.NAMEASTEXT). A test page
that called the backend with ``fetch()`` needed a hole in that policy, so the eight tests
that did were refused under the policy the app ships. Here the browser driver carries the
call: the page never leaves its own document, and these tests run under the real policy.

The driver's exposed function exists only in camoufox's isolated world (probed 2026-12-24:
``undefined`` in the main world), which shares the document with the page's own. So a call
goes out as an event on ``document`` and its reply comes back as another, both plain strings.
"""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request

from tests.support.browser import add_init_js

#: Longer than any backend call: a page's call has no timeout of its own.
CALL_TIMEOUT_S = 120

#: Isolated world: hands each call to the driver and its reply back to the page.
_RELAY = """
document.addEventListener('host-call', async (e) => {
    const reply = await window.__hostCall(e.detail);
    document.dispatchEvent(new CustomEvent('host-reply', {detail: reply}));
});
"""

#: Main world: ``window.__host(name, args)`` resolves to ``{result}`` or ``{error}``.
_HOST = """
(() => {
    const waiting = new Map();
    let last = 0;
    document.addEventListener('host-reply', (e) => {
        const {id, reply} = JSON.parse(e.detail);
        waiting.get(id)(reply);
        waiting.delete(id);
    });
    window.__host = (name, args) => new Promise((done) => {
        waiting.set(++last, done);
        document.dispatchEvent(new CustomEvent('host-call', {detail: JSON.stringify({id: last, name, args})}));
    });
})();
"""

#: Straight to the loopback bridge, whatever proxy the machine names.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _post(bridge_url: str, name: str, args: list) -> dict:
    """``POST /call`` to ``tests/e2e_gui_bridge.py``; every failure is an ``error`` the page sees."""
    body = json.dumps({"method": name, "args": args}).encode()
    request = urllib.request.Request(f"{bridge_url}/call", data=body, headers={"Content-Type": "application/json"})
    try:
        with _OPENER.open(request, timeout=CALL_TIMEOUT_S) as answer:
            return json.loads(answer.read())
    except urllib.error.HTTPError as refused:  # the backend raised: its body says what
        return json.loads(refused.read())
    except OSError as gone:
        return {"error": f"the bridge did not answer: {gone}"}


async def install_host(page, bridge_url: str, shim: str) -> None:
    """Before ``goto``: give the page ``window.__host``, then run ``shim``, which builds
    ``window.pywebview`` on it."""

    async def host_call(_source, sent: str) -> str:
        call = json.loads(sent)
        reply = await asyncio.to_thread(_post, bridge_url, call["name"], call["args"])
        return json.dumps({"id": call["id"], "reply": reply})

    await page.expose_binding("__hostCall", host_call)
    await page.add_init_script(_RELAY)
    await add_init_js(page, _HOST + shim)
