"""BLE Hardening P6 (GUI): the Python API hands the daemon's connection state,
DEGRADED and a mid-session drop included, to the page. How the dot shows it is
``test_e2e_device_status_dot.py`` and ``test_e2e_transport_mark_greyscale.py``.
"""

import json


class _FakeClient:
    def __init__(self, status):
        self._status = status

    def device_status(self):
        return self._status


def _mixin(client):
    from divoom_gui.scanner_mixin import ScannerMixin

    m = ScannerMixin.__new__(ScannerMixin)
    m._client = lambda: client
    return m


def test_get_connection_state_passes_through_degraded():
    m = _mixin(_FakeClient({"connected": True, "connection_state": "degraded"}))
    out = json.loads(m.get_connection_state())
    # `selected` rides along (the daemon's ACTIVE panel); None when unknown.
    assert out == {"connected": True, "state": "degraded", "selected": None}


def test_get_connection_state_connected():
    m = _mixin(_FakeClient({"connected": True, "connection_state": "connected"}))
    out = json.loads(m.get_connection_state())
    assert out["connected"] is True and out["state"] == "connected"


def test_get_connection_state_no_daemon_is_disconnected():
    m = _mixin(None)
    out = json.loads(m.get_connection_state())
    assert out == {"connected": False, "state": "disconnected"}


def test_get_connection_state_swallows_errors():
    class _Boom:
        def device_status(self):
            raise RuntimeError("socket gone")

    out = json.loads(_mixin(_Boom()).get_connection_state())
    assert out == {"connected": False, "state": "disconnected"}
