"""Session: the parked state machine and the read-only tools, exercised with a
real worker thread parked in a real frame. No MCP here."""
import threading
import time

import pytest

from ophis.workbench import session as S


@pytest.fixture(autouse=True)
def _clean():
    S.close_current()
    yield
    S.close_current()


def _park(kind="breakpoint", timeout=None, **locals_):
    """Park a worker thread inside `inner` (with the given locals) and return
    (thread, box). box['outcome'] holds what wait() returned."""
    box = {}
    ready = threading.Event()

    def inner(**kw):
        answer = 42
        items = {"US": 1, "CA": 2}
        sess = S.open_session(kind, S.frames_from(S.current_frame()), timeout=timeout)
        ready.set()
        box["outcome"] = sess.wait()
        box["after"] = answer

    t = threading.Thread(target=inner, kwargs=locals_, daemon=True)
    t.start()
    assert ready.wait(5)
    return t, box


def test_open_publishes_current_and_finish_releases():
    t, box = _park()
    sess = S.current()
    assert sess is not None and sess.kind == "breakpoint"
    r = sess.finish("continue")
    assert r["ok"] is True
    t.join(5)
    assert not t.is_alive()
    assert box["outcome"] == ("continue",)
    assert S.current() is None


def test_status_and_frames_describe_the_parked_frame():
    t, box = _park()
    sess = S.current()
    st = sess.status()
    assert st["kind"] == "breakpoint"
    assert st["frame"]["qualname"].endswith("inner")
    assert st["frame"]["file"].endswith("test_session.py")
    assert isinstance(st["parked_seconds"], float)
    fr = sess.frames()
    assert fr[0]["qualname"].endswith("inner") and fr[0]["index"] == 0
    assert len(fr) >= 2
    sess.finish("continue"); t.join(5)


def test_locals_render_with_describe_value():
    t, box = _park()
    sess = S.current()
    loc = sess.locals(0)
    assert loc["answer"] == "42"
    assert loc["items"] == "{'US': 1, 'CA': 2}"
    sess.finish("continue"); t.join(5)


def test_evaluate_runs_in_the_frame_and_reports_errors():
    t, box = _park()
    sess = S.current()
    assert sess.evaluate(0, "answer * 2") == {"ok": True, "value": "84"}
    r = sess.evaluate(0, "items['ZZ']")
    assert r["ok"] is False and "KeyError" in r["error"]
    sess.finish("continue"); t.join(5)


def test_source_by_frame_index():
    t, box = _park()
    sess = S.current()
    src = sess.source(frame_index=0)
    assert "def inner(" in src["source"]
    assert src["file"].endswith("test_session.py")
    sess.finish("continue"); t.join(5)


def test_wrong_action_is_rejected_and_session_stays_open():
    t, box = _park()
    sess = S.current()
    r = sess.finish("resolve", "1")
    assert r["ok"] is False and "breakpoint" in r["error"]
    assert S.current() is sess
    sess.finish("continue"); t.join(5)


def test_failure_session_times_out_as_decline():
    t, box = _park(kind="failure", timeout=0.2)
    t.join(5)
    assert not t.is_alive()
    assert box["outcome"] == ("decline",)


def test_failure_resolve_evaluates_the_value_in_the_frame():
    t, box = _park(kind="failure", timeout=30)
    sess = S.current()
    r = sess.finish("resolve", "answer + 1")
    assert r["ok"] is True
    t.join(5)
    assert box["outcome"] == ("resolve", 43)


def test_second_session_waits_for_the_first():
    t1, b1 = _park()
    first = S.current()
    t2 = threading.Thread(target=lambda: _park_direct(), daemon=True)

    def _park_direct():
        sess = S.open_session("breakpoint", S.frames_from(S.current_frame()))
        b1["second"] = sess
        sess.wait()

    t2.start()
    time.sleep(0.2)
    assert S.current() is first and "second" not in b1
    first.finish("continue"); t1.join(5)
    deadline = time.time() + 5
    while "second" not in b1 and time.time() < deadline:
        time.sleep(0.01)
    assert S.current() is b1["second"]
    b1["second"].finish("continue"); t2.join(5)
