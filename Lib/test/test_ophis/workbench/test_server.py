"""The MCP server: token required, tools delegate to the current session, a
client connection flips `connected`, discovery file written and removed."""
import asyncio
import json
import logging
import os
import stat
import sys
import threading
import time
import urllib.error
import urllib.request

from test.support import captured_stderr, captured_stdout
from test.support.import_helper import import_module

mcp = import_module("mcp")
from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from ophis.resolve import FailureContext
from ophis.workbench import server as W, session as S

from test.test_ophis.support import OphisTestCase


def _logging_state():
    """Snapshot handlers/levels of root and every named logger. uvicorn's
    Config() applies a global logging config each time a server is built, and
    that config outlives the server, so each test puts it back."""
    state = {
        "": (list(logging.root.handlers), logging.root.level),
        # dictConfig() also clears these module-level registries.
        "<handlerList>": list(logging._handlerList),
        "<handlers>": dict(logging._handlers),
    }
    for name, lg in list(logging.root.manager.loggerDict.items()):
        if isinstance(lg, logging.Logger):
            state[name] = (list(lg.handlers), lg.level, lg.propagate, lg.disabled)
    return state


def _restore_logging(state):
    for name, lg in list(logging.root.manager.loggerDict.items()):
        if isinstance(lg, logging.Logger) and name not in state:
            lg.handlers[:] = []
            lg.setLevel(logging.NOTSET)
            lg.propagate, lg.disabled = True, False
    logging.root.handlers[:] = state[""][0]
    logging.root.setLevel(state[""][1])
    logging._handlerList[:] = state["<handlerList>"]
    logging._handlers.clear()
    logging._handlers.update(state["<handlers>"])
    for name, entry in state.items():
        if name and not name.startswith("<"):
            handlers, level, propagate, disabled = entry
            lg = logging.getLogger(name)
            lg.handlers[:] = handlers
            lg.setLevel(level)
            lg.propagate, lg.disabled = propagate, disabled


def _call(srv, name, args=None, token=None):
    headers = {"Authorization": f"Bearer {token if token is not None else srv.token}"}

    async def go():
        async with streamable_http_client(srv.url, http_client=create_mcp_http_client(headers=headers)) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                res = await s.call_tool(name, args or {})
                return json.loads(res.content[0].text)
    return asyncio.run(go())


def _list(srv):
    async def go():
        headers = {"Authorization": f"Bearer {srv.token}"}
        async with streamable_http_client(srv.url, http_client=create_mcp_http_client(headers=headers)) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                return sorted(t.name for t in (await s.list_tools()).tools)
    return asyncio.run(go())


def _health_url(srv):
    return srv.url.removesuffix("/mcp") + "/health"


def _health(srv, token=None):
    headers = {"Authorization": f"Bearer {token if token is not None else srv.token}"}
    req = urllib.request.Request(_health_url(srv), headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read())


class ServerTests(OphisTestCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(_restore_logging, _logging_state())

    def _srv(self):
        """Serve on an ephemeral port from a fresh cwd (the old `srv` fixture);
        stop the server and the parked session afterwards."""
        self.chdir(self.tmp_path)
        S.close_current()
        s = W.serve(port=0, breakpoint_hook=False, failures=False)
        self.addCleanup(S.close_current)
        self.addCleanup(W.stop)
        return s

    def test_lists_the_ten_tools(self):
        srv = self._srv()
        self.assertEqual(_list(srv), sorted(["status", "frames", "locals", "source", "evaluate",
                                             "swap", "revert", "rerun", "persist", "finish"]))

    def test_rejects_a_wrong_token(self):
        srv = self._srv()
        with self.assertRaises(Exception):
            _call(srv, "status", token="nope")
        self.assertIs(srv.connected, False)
        # The MCP client wraps the transport failure in an ExceptionGroup whose
        # leaves are a generic MCPError with no HTTP status attached (verified:
        # it never carries an httpx status error), so check the actual boundary
        # directly -- the Bearer middleware itself must answer 401.
        req = urllib.request.Request(srv.url, data=b"{}", headers={"Authorization": "Bearer nope"}, method="POST")
        try:
            urllib.request.urlopen(req, timeout=5)
            self.fail("expected HTTPError")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 401)

    def test_status_with_nothing_parked_says_so_and_marks_connected(self):
        srv = self._srv()
        out = _call(srv, "status")
        self.assertIs(out.get("parked"), False)
        self.assertIs(srv.connected, True)

    def test_tools_operate_on_the_parked_session(self):
        srv = self._srv()
        box, ready = {}, threading.Event()

        def work():
            n = 7
            sess = S.open_session("breakpoint", S.frames_from(S.current_frame()))
            ready.set()
            box["outcome"] = sess.wait()

        t = threading.Thread(target=work, daemon=True)
        t.start()
        self.assertTrue(ready.wait(5))
        self.assertEqual(_call(srv, "status")["kind"], "breakpoint")
        self.assertEqual(_call(srv, "locals", {"frame_index": 0})["n"], "7")
        self.assertEqual(_call(srv, "evaluate", {"frame_index": 0, "expr": "n + 1"}), {"ok": True, "value": "8"})
        self.assertIs(_call(srv, "finish", {"action": "continue"})["ok"], True)
        t.join(5)
        self.assertEqual(box["outcome"], ("continue",))

    def test_discovery_file_written_and_removed(self):
        self.chdir(self.tmp_path)
        s = W.serve(port=0, breakpoint_hook=False, failures=False)
        info = W.read_discovery()
        self.assertEqual(info["url"], s.url)
        self.assertEqual(info["token"], s.token)
        self.assertTrue(info["pid"])
        self.assertIn("claude mcp add --transport http ophis-workbench", W.connect_command(info))
        self.assertIn(s.token, W.connect_command(info))
        mode = stat.S_IMODE(W.discovery_path().stat().st_mode)
        self.assertEqual(mode, 0o600)
        W.stop()
        self.assertIsNone(W.read_discovery())

    def test_write_discovery_tightens_a_pre_existing_looser_mode_file(self):
        # os.open(..., O_CREAT, 0o600) only sets the mode when it CREATES the
        # file -- an existing file (e.g. left over with a looser umask-default
        # mode) keeps its old mode unless _write_discovery fchmod()s it.
        self.chdir(self.tmp_path)
        S.close_current()
        discovery = W.discovery_path()
        discovery.parent.mkdir(parents=True, exist_ok=True)
        discovery.write_text("{}")
        discovery.chmod(0o644)
        self.assertEqual(stat.S_IMODE(discovery.stat().st_mode), 0o644)

        W.serve(port=0, breakpoint_hook=False, failures=False)
        try:
            self.assertEqual(stat.S_IMODE(discovery.stat().st_mode), 0o600)
        finally:
            W.stop()
            S.close_current()

    def test_serve_is_idempotent(self):
        srv = self._srv()
        self.assertIs(W.serve(port=0), srv)

    def test_stop_removes_the_file_it_wrote_even_after_a_chdir(self):
        # discovery_path() is cwd-relative; stop() must unlink the path it wrote
        # at start(), not whatever discovery_path() resolves to NOW -- otherwise
        # a chdir between serve() and stop() (ordinary for `run script.py`, which
        # serves before running the target) leaves this server's own token file
        # behind and can delete an unrelated directory's discovery file instead.
        started_dir, other_dir = self.tmp_path / "started", self.tmp_path / "other"
        started_dir.mkdir()
        other_dir.mkdir()
        self.chdir(started_dir)
        S.close_current()
        W.serve(port=0, breakpoint_hook=False, failures=False)
        written = started_dir / ".ophis" / "workbench.json"
        self.assertTrue(written.exists())

        self.chdir(other_dir)
        W.stop()

        self.assertFalse(written.exists(), msg="stop() must remove the file it actually wrote")
        self.assertFalse((other_dir / ".ophis").exists(), msg="stop() must not touch the new cwd's .ophis at all")
        S.close_current()

    def test_serve_idempotent_warns_when_flags_disagree(self):
        self.chdir(self.tmp_path)
        S.close_current()
        with captured_stdout() as out, captured_stderr() as err:
            s = W.serve(port=0, breakpoint_hook=False, failures=False)
            # discard the "serving on ..." startup line
            out.seek(0)
            out.truncate()
            err.seek(0)
            err.truncate()

            s2 = W.serve(port=0, breakpoint_hook=True, failures=True)
            text = err.getvalue()

        self.assertIs(s2, s, "idempotence wins: the running server is returned regardless")
        self.assertIn("already serving; ignoring", text)
        self.assertIn("breakpoint_hook=True", text)
        self.assertIn("failures=True", text)
        W.stop()
        S.close_current()

    def test_main_thread_only_declines_off_the_main_thread_but_calls_on_it(self):
        """start() wraps prev_handler (the live-healing model handler, say) with
        this helper before chaining it after the workbench handler -- otherwise a
        workbench decline off the main thread (h11's control-flow IndexError on
        uvicorn's event-loop thread, for instance) would fall through to
        prev_handler on that same thread and let it resolve HTTP parsing."""
        calls = []

        def prev(ctx):
            calls.append(ctx)
            return None

        wrapped = W._main_thread_only(prev)
        box = {}

        def off_main():
            ctx = FailureContext(op="subscript", frame=sys._getframe(0), operands=({}, "k"), exception=KeyError("k"))
            box["out"] = wrapped(ctx)

        t = threading.Thread(target=off_main, daemon=True)
        t.start()
        t.join(5)
        self.assertFalse(t.is_alive())
        self.assertIsNone(box["out"])
        self.assertEqual(calls, [], "prev_handler must not be called off the main thread")

        main_ctx = FailureContext(op="subscript", frame=sys._getframe(0), operands=({}, "k"), exception=KeyError("k"))
        wrapped(main_ctx)
        self.assertEqual(calls, [main_ctx], "prev_handler must still be called on the main thread")

    def test_health_requires_a_token(self):
        srv = self._srv()
        req = urllib.request.Request(_health_url(srv), headers={"Authorization": "Bearer nope"}, method="GET")
        try:
            urllib.request.urlopen(req, timeout=5)
            self.fail("expected HTTPError")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 401)

    def test_health_reports_whether_something_is_parked(self):
        srv = self._srv()
        out = _health(srv)
        self.assertEqual(out, {"parked": False, "kind": None, "qualname": None, "pid": os.getpid()})

        ready = threading.Event()

        def work():
            n = 7
            sess = S.open_session("breakpoint", S.frames_from(S.current_frame()))
            ready.set()
            sess.wait()

        t = threading.Thread(target=work, daemon=True)
        t.start()
        self.assertTrue(ready.wait(5))
        try:
            out = _health(srv)
            self.assertIs(out["parked"], True)
            self.assertEqual(out["kind"], "breakpoint")
            self.assertTrue(out["qualname"].endswith("work"))
            self.assertEqual(out["pid"], os.getpid())
        finally:
            S.close_current()
            t.join(5)
