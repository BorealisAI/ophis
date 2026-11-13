"""Fork: a would-be-uncaught failure parks a failure session through the real
resolve hook; resolve continues the program, decline raises, caught failures
never park, and chain() falls through to a model handler."""
import sys
import threading
import time

import pytest

from ophis.harness.apps.live_heal import make_handler as model_handler
from ophis.harness.model import ScriptedModel
from ophis.resolve import chain, using
from ophis.workbench import entry, session as S

needs_fork = pytest.mark.skipif(not hasattr(sys, "_ophis_set_resolve_hook"), reason="requires the Ophis fork")


@pytest.fixture(autouse=True)
def _clean():
    S.close_current()
    yield
    S.close_current()


def _wait_for_session(timeout=5):
    deadline = time.time() + timeout
    while S.current() is None and time.time() < deadline:
        time.sleep(0.005)
    return S.current()


def _finish_later(action, value=None):
    def run():
        sess = _wait_for_session()
        assert sess is not None
        sess.finish(action, value)
    t = threading.Thread(target=run, daemon=True); t.start(); return t


@needs_fork
def test_uncaught_keyerror_parks_and_resolves():
    rates = {"US": 0.07}
    t = _finish_later("resolve", "0.0")
    with using(entry.make_handler(connected=lambda: True, timeout=10, boundary=sys._getframe(0))):
        assert rates["APAC"] == 0.0
    t.join(5)


@needs_fork
def test_decline_raises_the_original():
    t = _finish_later("decline")
    with using(entry.make_handler(connected=lambda: True, timeout=10, boundary=sys._getframe(0))):
        with pytest.raises(KeyError):
            {}["missing"]
    t.join(5)


@needs_fork
def test_a_caught_failure_never_parks():
    with using(entry.make_handler(connected=lambda: True, timeout=10, boundary=sys._getframe(0))):
        try:
            {}["missing"]
        except KeyError:
            pass
    assert S.current() is None


@needs_fork
def test_chain_falls_through_to_the_model_on_decline():
    t = _finish_later("decline")
    handler = chain(entry.make_handler(connected=lambda: True, timeout=10, boundary=sys._getframe(0)),
                    model_handler(ScriptedModel([], chat_reply="0.5"), boundary=sys._getframe(0)))
    with using(handler):
        assert {"US": 1.0}["APAC"] == 0.5
    t.join(5)


@needs_fork
def test_hasattr_getattr_default_and_iteration_never_park():
    class C:
        @property
        def p(self):
            return self._missing

    class Seq:
        def __getitem__(self, i):
            return [1, 2, 3][i]

    parked = []

    class _Never:
        def wait(self):
            return ("decline",)

    def fake_open(kind, frames, failure=None, timeout=None):
        parked.append(failure.op)
        return _Never()

    original = S.open_session
    S.open_session = fake_open
    try:
        with using(entry.make_handler(connected=lambda: True, wait="always", timeout=1,
                                      boundary=sys._getframe(0))):
            assert hasattr(C(), "p") is False
            assert getattr(C(), "p", "dflt") == "dflt"
            assert list(Seq()) == [1, 2, 3]
    finally:
        S.open_session = original
    assert parked == []
