# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# LICENSE file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""The channel: every operation over a real Unix socket against a minimal test
client, the wire's error replies, a refused socket, the path rules, fork."""
import json
import os
import socket
import stat
import sys
import threading
import time
import warnings

from ophis.workbench import channel, session as S

from test.test_ophis.support import OphisTestCase
from test.test_ophis.workbench._client import Tool, ToolThread


def _park_in_thread(box, kind="breakpoint", **kw):
    """A worker thread that parks through the channel with a few locals."""
    ready = threading.Event()

    def work():
        n = 7
        label = "seven"
        ready.set()
        box["outcome"] = channel.park(kind, S.frames_from(sys._getframe(0)), **kw)
        box["after"] = n

    t = threading.Thread(target=work, daemon=True)
    t.start()
    assert ready.wait(5)
    return t


_rerun_state = {}


def rerun_me(x=1):
    _rerun_state["ready"].set()
    _rerun_state["outcome"] = channel.park("breakpoint", S.frames_from(sys._getframe(0)))


class ChannelTests(OphisTestCase):
    def setUp(self):
        super().setUp()
        self.chdir(self.tmp_path)
        self.sock = self.tmp_path / "wb.sock"
        self.setenv("OPHIS_WORKBENCH_SOCKET", str(self.sock))
        self.delenv("OPHIS_WORKBENCH_WAIT", raising=False)
        S.close_current()
        self.addCleanup(S.close_current)
        self.tool = Tool(self.sock)
        self.addCleanup(self.tool.close)

    def test_hello_says_what_is_parked(self):
        box = {}
        t = _park_in_thread(box)
        conn = self.tool.accept()
        h = conn.hello
        self.assertEqual((h["type"], h["protocol"], h["kind"], h["pid"]), ("hello", channel.PROTOCOL, "breakpoint", os.getpid()))
        self.assertEqual(h["qualname"], "_park_in_thread.<locals>.work")
        self.assertTrue(h["file"].endswith("test_channel.py") and isinstance(h["line"], int))
        conn.result("finish", action="continue")
        t.join(5)
        self.assertEqual(box["outcome"], ("continue",))
        conn.close()

    def test_the_read_only_operations_and_evaluate_over_the_wire(self):
        box = {}
        t = _park_in_thread(box)
        conn = self.tool.accept()
        st = conn.result("status")
        self.assertEqual(st["kind"], "breakpoint")
        self.assertEqual(st["frame"]["qualname"], "_park_in_thread.<locals>.work")
        frames = conn.result("frames")
        self.assertEqual(frames[0]["index"], 0)
        self.assertEqual(conn.result("locals", frame_index=0)["n"], "7")
        self.assertIn("ok", conn.result("locals", frame_index=99))
        self.assertIn("def work", conn.result("source")["source"])
        self.assertEqual(conn.result("evaluate", frame_index=0, expr="n + 1"), {"ok": True, "value": "8"})
        self.assertEqual(conn.result("evaluate", frame_index=0, expr="1/0")["ok"], False)
        self.assertEqual(conn.result("finish", action="continue"), {"ok": True, "action": "continue"})
        t.join(5)
        conn.close()

    def test_swap_revert_rerun_over_the_wire(self):
        import importlib
        import test.test_ophis.workbench._target as target
        importlib.reload(target)
        self.addCleanup(importlib.reload, target)
        box = {}
        t = _park_in_thread(box)
        conn = self.tool.accept()
        r = conn.result("swap", qualname="test.test_ophis.workbench._target.rate_for",
                        new_source="def rate_for(region):\n    return 0.5\n")
        self.assertIs(r["ok"], True)
        self.assertEqual(target.rate_for("US"), 0.5)
        self.assertIs(conn.result("revert")["ok"], True)
        self.assertEqual(target.rate_for("US"), 0.07)
        conn.result("finish", action="continue")
        t.join(5)
        conn.close()

    def test_a_reply_for_an_unknown_operation_a_bad_argument_and_garbage_is_an_error(self):
        box = {}
        t = _park_in_thread(box)
        conn = self.tool.accept()
        self.assertIn("unknown operation", conn.call("nope")["error"])
        reply = conn.call("evaluate", frame_index=0, surprise=1)
        self.assertIn("surprise", reply["error"])
        conn.sock.sendall(b"this is not json\n")
        self.assertIn("not valid JSON", conn.read()["error"])
        conn.send([1, 2])
        self.assertIn("JSON object", conn.read()["error"])
        conn.send({"id": 5, "op": "evaluate", "args": "x"})
        self.assertEqual(conn.read()["id"], 5)
        conn.result("finish", action="continue")
        t.join(5)
        conn.close()

    def test_finish_can_arrive_while_a_rerun_is_still_running(self):
        gate = threading.Event()
        started = threading.Event()
        _rerun_state.clear()
        _rerun_state["ready"] = threading.Event()
        t = threading.Thread(target=rerun_me, daemon=True)
        t.start()
        self.assertTrue(_rerun_state["ready"].wait(5))
        conn = self.tool.accept()

        def slow(x):
            started.set()
            gate.wait(10)
            return x

        # rerun resolves the function by qualname from the module: point it at `slow`
        self.setattr(sys.modules[__name__], "rerun_me", slow)
        conn.send({"id": 1, "op": "rerun", "args": {"frame_index": 0}})
        self.assertTrue(started.wait(5))
        conn.send({"id": 2, "op": "finish", "args": {"action": "continue"}})
        reply = conn.read()
        self.assertEqual((reply["id"], reply["result"]), (2, {"ok": True, "action": "continue"}))
        t.join(5)
        self.assertEqual(_rerun_state["outcome"], ("continue",))
        gate.set()                      # the rerun is still running when the session is released
        self.assertTrue(conn.closed())

    def test_the_socket_closes_on_release(self):
        box = {}
        t = _park_in_thread(box)
        conn = self.tool.accept()
        conn.result("finish", action="continue")
        self.assertTrue(conn.closed())
        t.join(5)
        conn.close()

    # -- who may be connected to -------------------------------------------------

    def test_a_world_writable_socket_is_refused_and_treated_as_nobody_listening(self):
        os.chmod(self.sock, 0o666)
        self.assertIn("writable by others", channel.refusal(str(self.sock)))
        self.assertIsNone(channel.park("failure", S.frames_from(sys._getframe(0)), timeout=5))

    def test_a_world_writable_directory_is_refused(self):
        d = self.tmp_path / "open"
        d.mkdir()
        os.chmod(d, 0o777)
        tool = Tool(d / "wb.sock")
        self.addCleanup(tool.close)
        self.assertIn("writable by others", channel.refusal(str(d / "wb.sock")))
        self.setenv("OPHIS_WORKBENCH_SOCKET", str(d / "wb.sock"))
        self.assertIsNone(channel.park("failure", S.frames_from(sys._getframe(0)), timeout=5))

    def test_a_group_writable_directory_is_refused(self):
        d = self.tmp_path / "grp"
        d.mkdir()
        os.chmod(d, 0o770)
        tool = Tool(d / "wb.sock")
        self.addCleanup(tool.close)
        self.assertIn("writable by others", channel.refusal(str(d / "wb.sock")))

    def test_a_socket_or_directory_owned_by_someone_else_is_refused(self):
        self.assertIsNone(channel.refusal(str(self.sock)))
        self.setattr(os, "geteuid", lambda: os.stat(self.tmp_path).st_uid + 1)
        why = channel.refusal(str(self.sock))
        self.assertIn("not owned by this user", why)
        self.assertIn(str(self.tmp_path), why)

    def test_a_file_that_is_not_a_socket_is_refused(self):
        other = self.tmp_path / "plain"
        other.write_text("x")
        self.assertIn("is not a socket", channel.refusal(str(other)))

    def test_a_missing_socket_is_not_a_refusal(self):
        self.assertIsNone(channel.refusal(str(self.tmp_path / "absent.sock")))

    def test_a_path_that_is_too_long_names_the_variable(self):
        long = self.tmp_path / ("x" * 120) / "wb.sock"
        self.setenv("OPHIS_WORKBENCH_SOCKET", str(long))
        with self.assertRaises(channel.WorkbenchError) as cm:
            channel.park("failure", S.frames_from(sys._getframe(0)), timeout=5)
        self.assertIn("OPHIS_WORKBENCH_SOCKET", str(cm.exception))

    def test_the_default_path_is_fixed_when_remembered(self):
        self.delenv("OPHIS_WORKBENCH_SOCKET")
        channel.forget_default_path()
        self.addCleanup(channel.forget_default_path)
        first = channel.remember_default_path()
        self.assertEqual(first, str(self.tmp_path / ".ophis" / "workbench.sock"))
        other = self.tmp_path / "elsewhere"
        other.mkdir()
        self.chdir(other)
        self.assertEqual(channel.socket_path(), first)

    # -- fork ---------------------------------------------------------------------

    def test_a_forked_child_starts_unparked_with_no_channel(self):
        box = {}
        t = _park_in_thread(box)
        conn = self.tool.accept()
        self.assertIsNotNone(S.current())
        self.assertEqual(len(channel._connections), 1)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            pid = os.fork()
        if pid == 0:
            code = 1
            try:
                if S.current() is None and not channel._connections:
                    code = 0
            finally:
                os._exit(code)
        _, status = os.waitpid(pid, 0)
        self.assertEqual(os.waitstatus_to_exitcode(status), 0)
        # the parent's connection still works
        self.assertEqual(conn.result("evaluate", frame_index=0, expr="n")["value"], "7")
        conn.result("finish", action="continue")
        t.join(5)
        conn.close()


class ChannelFixTests(OphisTestCase):
    """Regressions found in review."""

    def setUp(self):
        super().setUp()
        self.chdir(self.tmp_path)
        self.sock = self.tmp_path / "wb.sock"
        self.setenv("OPHIS_WORKBENCH_SOCKET", str(self.sock))
        self.delenv("OPHIS_WORKBENCH_WAIT", raising=False)
        self.set_workbench_disabled(False)
        S.close_current()
        self.addCleanup(S.close_current)
        self.tool = Tool(self.sock)
        self.addCleanup(self.tool.close)

    def test_a_successful_finish_after_a_refused_one_still_gets_its_reply(self):
        box = {}
        t = _park_in_thread(box, kind="failure", timeout=30)
        conn = self.tool.accept()
        refused = conn.call("finish", action="continue")       # not valid for a failure session
        self.assertIs(refused["result"]["ok"], False)
        reply = conn.call("finish", action="decline")          # the reply must not be lost to the close
        self.assertEqual(reply["result"], {"ok": True, "action": "decline"})
        t.join(5)
        self.assertEqual(box["outcome"], ("decline",))
        self.assertTrue(conn.closed())
        conn.close()

    def test_two_concurrent_finishes_each_get_an_answer(self):
        box = {}
        t = _park_in_thread(box)
        conn = self.tool.accept()
        conn.send({"id": 1, "op": "finish", "args": {"action": "continue"}})
        try:
            conn.send({"id": 2, "op": "finish", "args": {"action": "continue"}})
        except OSError:
            # The first finish can release the process, which closes its end,
            # before the second is written: the "finds the socket closed" case
            # below, met while sending.
            pass
        replies = {}
        try:
            while True:
                r = conn.read()
                replies[r["id"]] = r
        except EOFError:
            pass
        # The finish that released the process always gets its reply. The other
        # may arrive too ("already finished") or find the socket closed.
        self.assertEqual([r["result"]["ok"] for r in replies.values()].count(True), 1)
        t.join(5)
        conn.close()

    def test_a_direct_park_or_dial_is_stopped_by_the_guard(self):
        from ophis.workbench.entry import WorkbenchDisabled
        self.set_workbench_disabled(True)
        with self.assertRaises(WorkbenchDisabled):
            channel.park("breakpoint", S.frames_from(sys._getframe(0)))
        sess = S.open_session("breakpoint", S.frames_from(sys._getframe(0)))
        with self.assertRaises(WorkbenchDisabled):
            channel.dial(sess, retry=False)
        sess.abandon()
        self.tool.listener.settimeout(0.3)
        with self.assertRaises(OSError):
            self.tool.listener.accept()                       # nothing connected

    def test_a_listener_of_another_user_is_dropped(self):
        self.setattr(channel, "peer_uid", lambda sock: os.geteuid() + 1)
        tt = ToolThread(self.tool, lambda c: c.closed(timeout=5))
        # ToolThread reads a hello first; the process must hang up without one.
        self.assertIsNone(channel.park("failure", S.frames_from(sys._getframe(0)), timeout=5))
        with self.assertRaises(EOFError):
            tt.join()

    def test_no_peer_credential_call_means_no_connection(self):
        def unsupported(sock):
            raise channel.WorkbenchError("this platform has no peer-credential call")
        self.setattr(channel, "peer_uid", unsupported)
        self.assertIsNone(channel.park("failure", S.frames_from(sys._getframe(0)), timeout=5))

    def test_the_peer_credential_lookup_reports_this_user_for_a_real_connection(self):
        a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        self.assertEqual(channel.peer_uid(a), os.geteuid())

    def test_a_long_default_path_falls_back_to_a_short_one_in_the_temp_directory(self):
        import hashlib
        import tempfile
        # Fixed directories, not tmp_path: a test worker's own temporary directory may be long.
        self.setattr(tempfile, "gettempdir", lambda: "/tmp/ophis-test-tmp")
        short = "/tmp/ophis-test-project"
        self.assertEqual(channel.default_socket_path(short), short + "/.ophis/workbench.sock")
        deep = short + "/" + "d" * 100
        got = channel.default_socket_path(deep)
        digest = hashlib.sha256(os.fsencode(deep)).hexdigest()[:16]
        self.assertEqual(got, os.path.join("/tmp/ophis-test-tmp", f"ophis-{os.geteuid()}", digest + ".sock"))
        self.assertLessEqual(len(os.fsencode(got)), channel._MAX_PATH)

    def test_when_the_temp_directory_is_also_too_long_the_last_resort_is_tmp(self):
        import hashlib
        import tempfile
        self.setattr(tempfile, "gettempdir", lambda: "/var/tmp/" + "t" * 100)
        deep = "/tmp/ophis-test-project/" + "d" * 100
        got = channel.default_socket_path(deep)
        digest = hashlib.sha256(os.fsencode(deep)).hexdigest()[:16]
        self.assertEqual(got, f"/tmp/ophis-{os.geteuid()}/{digest}.sock")
        self.assertLessEqual(len(os.fsencode(got)), channel._MAX_PATH)

    def test_an_unserialisable_result_is_an_error_reply(self):
        def circular(self):
            d = {}
            d["me"] = d
            return d
        self.setattr(S.Session, "status", circular)
        box = {}
        t = _park_in_thread(box)
        conn = self.tool.accept()
        self.assertIn("cannot be sent", conn.call("status")["error"])
        self.assertEqual(conn.result("locals", frame_index=0)["n"], "7")      # and the session goes on
        conn.result("finish", action="continue")
        t.join(5)
        conn.close()

    def test_a_child_forked_from_a_workbench_thread_is_not_one_forever(self):
        results = {}

        def fork_from_workbench_thread():
            results["parent_flag"] = channel.on_workbench_thread()
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)
                pid = os.fork()
            if pid == 0:
                os._exit(0 if not channel.on_workbench_thread() else 1)
            _, status = os.waitpid(pid, 0)
            results["child"] = os.waitstatus_to_exitcode(status)

        t = channel.WorkbenchThread(target=fork_from_workbench_thread)
        t.start()
        t.join(10)
        self.assertTrue(results["parent_flag"])
        self.assertEqual(results["child"], 0)

    def test_a_queued_failure_declines_when_its_timeout_runs_out(self):
        first = S.open_session("breakpoint", S.frames_from(sys._getframe(0)))
        self.addCleanup(first.abandon)
        start = time.monotonic()
        queued = S.open_session("failure", S.frames_from(sys._getframe(0)), timeout=0.5)
        self.assertGreaterEqual(time.monotonic() - start, 0.45)
        self.assertLess(time.monotonic() - start, 3)
        self.assertEqual(queued.outcome, ("decline",))
        self.assertIs(S.current(), first)
