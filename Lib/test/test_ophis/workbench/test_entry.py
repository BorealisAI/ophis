"""Entry points on stock Python: breakpoint() parks the caller; the failure
handler's gating rules (would-be-caught, no client) without the fork."""
import sys
import threading
import time

from ophis.resolve import FailureContext, Resolve
from ophis.workbench import entry, session as S

from test.test_ophis.support import OphisTestCase


class EntryTests(OphisTestCase):
    def setUp(self):
        super().setUp()
        # A real breakpoint() call in this file routes through
        # entry.breakpointhook(), which -- once ophis.workbench.server has been
        # imported anywhere in the process (Task 5's entry._ensure_server wiring)
        # -- would auto-start the REAL workbench server (and, on the fork, its
        # resolve hook) as a side effect of a Task-4 test that knows nothing
        # about it. Neutralize that for the duration of each test so this file
        # tests the breakpoint hook alone, and chdir to an empty tmp_path as a
        # second line of defense (nothing should write there, but if it did, it
        # would not be the repo root).
        self.chdir(self.tmp_path)
        S.close_current()
        old_hook = sys.breakpointhook
        old_ensure_server = entry._ensure_server
        entry._ensure_server = None

        def teardown():
            # Stop before restoring sys.breakpointhook so that IF a server did get
            # started, its stop() sees sys.breakpointhook is still entry.breakpointhook
            # and its uninstall_breakpointhook() call actually fires, instead of
            # being a no-op because we already clobbered the hook ourselves first.
            from ophis.workbench import server as _W
            _W.stop()
            entry._ensure_server = old_ensure_server
            sys.breakpointhook = old_hook
            S.close_current()

        self.addCleanup(teardown)

    def test_breakpoint_parks_the_caller_until_continue(self):
        entry.install_breakpointhook()
        box, ready = {}, threading.Event()

        def work():
            total = 5
            ready.set()
            breakpoint()
            box["after"] = total * 2

        t = threading.Thread(target=work, daemon=True); t.start(); self.assertTrue(ready.wait(5))
        deadline = __import__("time").time() + 5
        while S.current() is None and __import__("time").time() < deadline:
            __import__("time").sleep(0.01)
        sess = S.current()
        self.assertEqual(sess.kind, "breakpoint")
        self.assertTrue(sess.status()["frame"]["qualname"].endswith("work"))
        self.assertEqual(sess.locals(0)["total"], "5")
        sess.finish("continue"); t.join(5)
        self.assertEqual(box["after"], 10)

    def test_uninstall_restores_the_previous_hook(self):
        old = sys.breakpointhook
        entry.install_breakpointhook()
        self.assertIs(sys.breakpointhook, entry.breakpointhook)
        entry.uninstall_breakpointhook()
        self.assertIs(sys.breakpointhook, old)

    def _ctx(self, frame=None):
        return FailureContext(op="subscript", frame=frame or sys._getframe(0), operands=({}, "k"), exception=KeyError("k"))

    def test_handler_declines_when_no_client_is_connected(self):
        h = entry.make_handler(connected=lambda: False, timeout=1)
        self.assertIsNone(h(self._ctx()))
        self.assertIsNone(S.current())

    def test_handler_waits_when_wait_policy_is_always_and_times_out_to_decline(self):
        h = entry.make_handler(connected=lambda: False, wait="always", timeout=0.2, boundary=sys._getframe(0))
        self.assertIsNone(h(self._ctx()))

    def _finish_when_parked(self, action, value=None, timeout=5):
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

    def test_handler_parks_and_returns_the_resolved_value(self):
        code = "CA"
        h = entry.make_handler(connected=lambda: True, timeout=30, boundary=sys._getframe(0))
        t = self._finish_when_parked("resolve", "code + '!'")
        out = h(self._ctx(sys._getframe(0)))
        t.join(5)
        self.assertIsInstance(out, Resolve)
        self.assertEqual(out.value, "CA!")

    def test_handler_declines_a_failure_off_the_main_thread(self):
        """The resolve hook is process-wide and fires on every thread. Parking a
        thread the workbench itself runs on (uvicorn's event loop, the MCP SDK's
        tool workers) wedges the workbench: the client's next request is never
        answered, so nobody can release the park. Only the main thread parks."""
        h = entry.make_handler(connected=lambda: True, wait="always", timeout=30, boundary=sys._getframe(0))
        box = {}

        def off_main():
            box["out"] = h(self._ctx(sys._getframe(0)))

        t = threading.Thread(target=off_main, daemon=True); t.start(); t.join(5)
        self.assertFalse(t.is_alive(), msg="the handler parked a non-main thread")
        self.assertIsNone(box["out"])
        self.assertIsNone(S.current())

    def test_wait_policy_is_read_from_env_per_call(self):
        self.delenv("OPHIS_WORKBENCH_WAIT", raising=False)
        h = entry.make_handler(connected=lambda: False, timeout=0.2, boundary=sys._getframe(0))
        self.assertIsNone(h(self._ctx()))
        self.assertIsNone(S.current())

        self.setenv("OPHIS_WORKBENCH_WAIT", "always")
        start = time.monotonic()
        self.assertIsNone(h(self._ctx()))
        elapsed = time.monotonic() - start
        self.assertGreaterEqual(elapsed, 0.2)
        self.assertIsNone(S.current())

    def test_failure_timeout_reads_env(self):
        self.delenv("OPHIS_WORKBENCH_TIMEOUT", raising=False)
        self.assertEqual(entry.failure_timeout(), 300.0)
        self.setenv("OPHIS_WORKBENCH_TIMEOUT", "12.5")
        self.assertEqual(entry.failure_timeout(), 12.5)
