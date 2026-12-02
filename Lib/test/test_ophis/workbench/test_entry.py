# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Entry points on stock Python: breakpoint() parks the caller through the
channel; the failure handler's gating rules; what happens when nobody listens."""
import io
import sys
import threading
import time

from ophis.resolve import FailureContext, Resolve
from ophis.workbench import channel, entry, session as S

from test.test_ophis.support import OphisTestCase
from test.test_ophis.workbench._client import Tool, ToolThread


class EntryTests(OphisTestCase):
    def setUp(self):
        super().setUp()
        self.chdir(self.tmp_path)
        self.sock = self.tmp_path / "wb.sock"
        self.setenv("OPHIS_WORKBENCH_SOCKET", str(self.sock))
        self.delenv("OPHIS_WORKBENCH_WAIT", raising=False)
        self.delenv("OPHIS_WORKBENCH_TIMEOUT", raising=False)
        S.close_current()
        old_hook = sys.breakpointhook

        def teardown():
            sys.breakpointhook = old_hook
            S.close_current()
        self.addCleanup(teardown)

    def _tool(self):
        tool = Tool(self.sock)
        self.addCleanup(tool.close)
        return tool

    def test_breakpoint_parks_the_caller_until_continue(self):
        entry.install_breakpointhook()
        tool = self._tool()
        box, ready = {}, threading.Event()

        def work():
            total = 5
            ready.set()
            breakpoint()
            box["after"] = total * 2

        def script(conn):
            self.assertEqual(conn.hello["kind"], "breakpoint")
            self.assertTrue(conn.hello["qualname"].endswith("work"))
            self.assertEqual(conn.result("locals", frame_index=0)["total"], "5")
            return conn.result("finish", action="continue")

        tt = ToolThread(tool, script)
        t = threading.Thread(target=work, daemon=True)
        t.start()
        self.assertEqual(tt.join(), {"ok": True, "action": "continue"})
        t.join(5)
        self.assertEqual(box["after"], 10)

    def test_uninstall_restores_the_previous_hook(self):
        old = sys.breakpointhook
        entry.install_breakpointhook()
        self.assertIs(sys.breakpointhook, entry.breakpointhook)
        entry.uninstall_breakpointhook()
        self.assertIs(sys.breakpointhook, old)

    def _ctx(self, frame=None):
        return FailureContext(op="subscript", frame=frame or sys._getframe(0), operands=({}, "k"), exception=KeyError("k"))

    def test_handler_declines_at_once_when_nobody_listens(self):
        h = entry.make_handler(timeout=30, boundary=sys._getframe(0))
        start = time.monotonic()
        self.assertIsNone(h(self._ctx()))
        self.assertLess(time.monotonic() - start, 2)
        self.assertIsNone(S.current())

    def test_wait_always_keeps_looking_until_the_deadline_then_declines(self):
        h = entry.make_handler(wait="always", timeout=0.6, boundary=sys._getframe(0))
        start = time.monotonic()
        self.assertIsNone(h(self._ctx()))
        self.assertGreaterEqual(time.monotonic() - start, 0.55)
        self.assertIsNone(S.current())

    def test_wait_policy_is_read_from_env_per_call(self):
        h = entry.make_handler(timeout=0.5, boundary=sys._getframe(0))
        start = time.monotonic()
        self.assertIsNone(h(self._ctx()))
        self.assertLess(time.monotonic() - start, 0.4)
        self.setenv("OPHIS_WORKBENCH_WAIT", "always")
        start = time.monotonic()
        self.assertIsNone(h(self._ctx()))
        self.assertGreaterEqual(time.monotonic() - start, 0.45)

    def test_handler_parks_and_returns_the_resolved_value(self):
        code = "CA"
        tool = self._tool()
        tt = ToolThread(tool, lambda c: (self.assertEqual(c.hello["kind"], "failure"),
                                         c.result("finish", action="resolve", value="code + '!'"))[1])
        h = entry.make_handler(timeout=30, boundary=sys._getframe(0))
        out = h(self._ctx(sys._getframe(0)))
        tt.join()
        self.assertIsInstance(out, Resolve)
        self.assertEqual(out.value, "CA!")

    def test_handler_declines_a_failure_off_the_main_thread(self):
        """The resolve hook is process-wide and fires on every thread. Only the
        main thread parks; a failure on any other thread is declined, even when
        a tool is listening."""
        tool = self._tool()
        h = entry.make_handler(wait="always", timeout=30, boundary=sys._getframe(0))
        box = {}

        def off_main():
            box["out"] = h(self._ctx(sys._getframe(0)))

        t = threading.Thread(target=off_main, daemon=True); t.start(); t.join(5)
        self.assertFalse(t.is_alive(), msg="the handler parked a non-main thread")
        self.assertIsNone(box["out"])
        self.assertIsNone(S.current())

    def test_failure_timeout_reads_env(self):
        self.assertEqual(entry.failure_timeout(), 300.0)
        self.setenv("OPHIS_WORKBENCH_TIMEOUT", "12.5")
        self.assertEqual(entry.failure_timeout(), 12.5)

    def test_breakpoint_without_a_tool_and_without_a_terminal_prints_one_line_and_continues(self):
        entry.install_breakpointhook()
        self.setattr(sys, "stdin", io.StringIO(""))
        err = io.StringIO()
        self.setattr(sys, "stderr", err)
        breakpoint()
        self.assertIn("no tool is listening", err.getvalue())
        self.assertEqual(err.getvalue().count("\n"), 1)

    def test_breakpoint_without_a_tool_on_a_terminal_falls_back_to_pdb(self):
        entry.install_breakpointhook()

        class Terminal(io.StringIO):
            def isatty(self):
                return True

        calls = []
        import pdb

        class FakePdb:
            def set_trace(self, frame):
                calls.append(frame.f_code.co_name)

        self.setattr(sys, "stdin", Terminal(""))
        self.setattr(pdb, "Pdb", FakePdb)
        breakpoint()
        self.assertEqual(calls, ["test_breakpoint_without_a_tool_on_a_terminal_falls_back_to_pdb"])

    def test_breakpoint_wait_always_parks_when_a_tool_appears_later(self):
        self.setenv("OPHIS_WORKBENCH_WAIT", "always")
        entry.install_breakpointhook()
        box = {}

        def work():
            breakpoint()
            box["done"] = True

        t = threading.Thread(target=work, daemon=True)
        t.start()
        time.sleep(0.6)
        self.assertNotIn("done", box)
        tool = self._tool()
        conn = tool.accept()
        self.assertEqual(conn.hello["kind"], "breakpoint")
        conn.result("finish", action="continue")
        t.join(5)
        conn.close()
        self.assertTrue(box["done"])

    def test_the_tool_vanishing_continues_a_breakpoint(self):
        entry.install_breakpointhook()
        tool = self._tool()
        box = {}

        def work():
            breakpoint()
            box["done"] = True

        t = threading.Thread(target=work, daemon=True)
        t.start()
        conn = tool.accept()
        conn.close()
        t.join(5)
        self.assertTrue(box.get("done"))
        self.assertIsNone(S.current())

    def test_the_tool_vanishing_declines_a_failure(self):
        tool = self._tool()
        tt = ToolThread(tool, lambda c: None)       # accept, say nothing, hang up
        h = entry.make_handler(timeout=30, boundary=sys._getframe(0))
        start = time.monotonic()
        self.assertIsNone(h(self._ctx(sys._getframe(0))))
        self.assertLess(time.monotonic() - start, 5)
        tt.join()

    def test_a_failure_session_times_out_to_decline_and_the_socket_closes(self):
        tool = self._tool()
        seen = {}

        def script(conn):
            seen["closed"] = conn.closed(timeout=5)   # never answers, never finishes

        tt = ToolThread(tool, script)
        h = entry.make_handler(timeout=0.5, boundary=sys._getframe(0))
        start = time.monotonic()
        self.assertIsNone(h(self._ctx(sys._getframe(0))))
        self.assertGreaterEqual(time.monotonic() - start, 0.45)
        tt.join()
        self.assertTrue(seen["closed"])

    def test_a_breakpoint_inside_an_operation_returns_at_once(self):
        entry.install_breakpointhook()
        tool = self._tool()
        err = io.StringIO()

        def work():
            breakpoint()

        def script(conn):
            reply = conn.call("evaluate", frame_index=0, expr="__import__('builtins').breakpoint() or 'passed'")
            conn.result("finish", action="continue")
            return reply

        tt = ToolThread(tool, script)
        t = threading.Thread(target=work, daemon=True)
        t.start()
        reply = tt.join()
        t.join(5)
        self.assertEqual(reply["result"], {"ok": True, "value": "'passed'"})
