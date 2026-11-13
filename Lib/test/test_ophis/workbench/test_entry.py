"""Entry points on stock Python: breakpoint() parks the caller; the failure
handler's gating rules (would-be-caught, no client) without the fork."""
import sys
import threading
import time

import pytest

from ophis.resolve import FailureContext, Resolve
from ophis.workbench import entry, session as S


@pytest.fixture(autouse=True)
def _clean(tmp_path, monkeypatch):
    # A real breakpoint() call in this file routes through
    # entry.breakpointhook(), which -- once ophis.workbench.server has been
    # imported anywhere in the process (Task 5's entry._ensure_server wiring)
    # -- would auto-start the REAL workbench server (and, on the fork, its
    # resolve hook) as a side effect of a Task-4 test that knows nothing
    # about it. Neutralize that for the duration of each test so this file
    # tests the breakpoint hook alone, and chdir to an empty tmp_path as a
    # second line of defense (nothing should write there, but if it did, it
    # would not be the repo root).
    monkeypatch.chdir(tmp_path)
    S.close_current()
    old_hook = sys.breakpointhook
    old_ensure_server = entry._ensure_server
    entry._ensure_server = None
    yield
    # Stop before restoring sys.breakpointhook so that IF a server did get
    # started, its stop() sees sys.breakpointhook is still entry.breakpointhook
    # and its uninstall_breakpointhook() call actually fires, instead of
    # being a no-op because we already clobbered the hook ourselves first.
    from ophis.workbench import server as _W
    _W.stop()
    entry._ensure_server = old_ensure_server
    sys.breakpointhook = old_hook
    S.close_current()


def test_breakpoint_parks_the_caller_until_continue():
    entry.install_breakpointhook()
    box, ready = {}, threading.Event()

    def work():
        total = 5
        ready.set()
        breakpoint()
        box["after"] = total * 2

    t = threading.Thread(target=work, daemon=True); t.start(); assert ready.wait(5)
    deadline = __import__("time").time() + 5
    while S.current() is None and __import__("time").time() < deadline:
        __import__("time").sleep(0.01)
    sess = S.current()
    assert sess.kind == "breakpoint"
    assert sess.status()["frame"]["qualname"].endswith("work")
    assert sess.locals(0)["total"] == "5"
    sess.finish("continue"); t.join(5)
    assert box["after"] == 10


def test_uninstall_restores_the_previous_hook():
    old = sys.breakpointhook
    entry.install_breakpointhook()
    assert sys.breakpointhook is entry.breakpointhook
    entry.uninstall_breakpointhook()
    assert sys.breakpointhook is old


def _ctx(frame=None):
    return FailureContext(op="subscript", frame=frame or sys._getframe(0), operands=({}, "k"), exception=KeyError("k"))


def test_handler_declines_when_no_client_is_connected():
    h = entry.make_handler(connected=lambda: False, timeout=1)
    assert h(_ctx()) is None
    assert S.current() is None


def test_handler_waits_when_wait_policy_is_always_and_times_out_to_decline():
    h = entry.make_handler(connected=lambda: False, wait="always", timeout=0.2, boundary=sys._getframe(0))
    assert h(_ctx()) is None


def _finish_when_parked(action, value=None, timeout=5):
    """Release the session the MAIN thread is about to park in, from a helper
    thread (the main thread is the one blocked, so it cannot release itself)."""
    def run():
        deadline = time.time() + timeout
        while S.current() is None and time.time() < deadline:
            time.sleep(0.01)
        sess = S.current()
        assert sess is not None
        assert sess.kind == "failure" and sess.status()["failure"]["op"] == "subscript"
        sess.finish(action, value)
    t = threading.Thread(target=run, daemon=True); t.start(); return t


def test_handler_parks_and_returns_the_resolved_value():
    code = "CA"
    h = entry.make_handler(connected=lambda: True, timeout=30, boundary=sys._getframe(0))
    t = _finish_when_parked("resolve", "code + '!'")
    out = h(_ctx(sys._getframe(0)))
    t.join(5)
    assert isinstance(out, Resolve) and out.value == "CA!"


def test_handler_declines_a_failure_off_the_main_thread():
    """The resolve hook is process-wide and fires on every thread. Parking a
    thread the workbench itself runs on (uvicorn's event loop, the MCP SDK's
    tool workers) wedges the workbench: the client's next request is never
    answered, so nobody can release the park. Only the main thread parks."""
    h = entry.make_handler(connected=lambda: True, wait="always", timeout=30, boundary=sys._getframe(0))
    box = {}

    def off_main():
        box["out"] = h(_ctx(sys._getframe(0)))

    t = threading.Thread(target=off_main, daemon=True); t.start(); t.join(5)
    assert not t.is_alive(), "the handler parked a non-main thread"
    assert box["out"] is None
    assert S.current() is None


def test_wait_policy_is_read_from_env_per_call(monkeypatch):
    monkeypatch.delenv("OPHIS_WORKBENCH_WAIT", raising=False)
    h = entry.make_handler(connected=lambda: False, timeout=0.2, boundary=sys._getframe(0))
    assert h(_ctx()) is None
    assert S.current() is None

    monkeypatch.setenv("OPHIS_WORKBENCH_WAIT", "always")
    start = time.monotonic()
    assert h(_ctx()) is None
    elapsed = time.monotonic() - start
    assert elapsed >= 0.2
    assert S.current() is None


def test_failure_timeout_reads_env(monkeypatch):
    monkeypatch.delenv("OPHIS_WORKBENCH_TIMEOUT", raising=False)
    assert entry.failure_timeout() == 300.0
    monkeypatch.setenv("OPHIS_WORKBENCH_TIMEOUT", "12.5")
    assert entry.failure_timeout() == 12.5
