"""Opt-in for local runs: one event loop per pytest process instead of one per `TestClient` request.

    python -m pytest -p tests.plugins.one_portal tests/<files> -q -n 4

A `TestClient` that is not a context manager starts a new loop for every request. On Windows each loop opens a pair of
loopback sockets, and a closed one holds its port for two minutes (TIME_WAIT): with several runs at once the 16384 dynamic
ports end, and a test hangs forever in `socket._fallback_socketpair`. Linux has a real socketpair — CI neither needs nor
loads this. Nothing else changes: `with TestClient(app)` keeps a loop of its own.
"""
import anyio.from_thread
from starlette.testclient import TestClient

_portal = None


def pytest_configure(config):
    global _portal
    _portal = anyio.from_thread.start_blocking_portal("asyncio")
    TestClient.portal = _portal.__enter__()


def pytest_unconfigure(config):
    global _portal
    if _portal is None:
        return
    TestClient.portal, closing, _portal = None, _portal, None
    closing.__exit__(None, None, None)
