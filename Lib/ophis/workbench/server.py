"""The MCP face of the workbench: a streamable-HTTP server on 127.0.0.1 with a
per-process bearer token, run by uvicorn on a daemon thread. It registers the
session's tools by delegation and holds no logic of its own. A discovery file
(.ophis/workbench.json) tells `python -m ophis.workbench connect` how to reach
it. Sync tool functions run on the SDK's worker thread, never on the parked
main thread."""
from __future__ import annotations

import atexit
import hmac
import json
import os
import secrets
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from ophis.workbench import entry
from ophis.workbench import session as S

_server: "WorkbenchServer | None" = None
_lock = threading.Lock()


def discovery_path(cwd=None) -> Path:
    return Path(cwd or os.getcwd()) / ".ophis" / "workbench.json"


def read_discovery(cwd=None) -> dict | None:
    p = discovery_path(cwd)
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def connect_command(info: dict) -> str:
    return (f'claude mcp add --transport http ophis-workbench {info["url"]} '
            f'--header "Authorization: Bearer {info["token"]}"')


def _flag_default(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    return default if v is None else v.strip().lower() in ("1", "true", "yes", "on")


class WorkbenchServer:
    def __init__(self, port: int = 0):
        self.requested_port = port
        self.port = 0
        self.url = ""
        self.token = secrets.token_urlsafe(32)
        self.connected = False
        self._uv = None
        self._thread = None
        self._breakpoint_hook = False
        self._failures_hooked = False
        self._previous_resolve_hook = None
        self._discovery: Path | None = None
        # What this instance was started with (immutable, unlike the
        # `_breakpoint_hook`/`_failures_hooked` teardown flags above, which
        # `stop()` clears once undone) -- consulted by `serve()` to warn when
        # a later idempotent call disagrees about these.
        self._requested_breakpoint_hook: bool | None = None
        self._requested_failures: bool | None = None

    # -- tools ---------------------------------------------------------------

    def _build_app(self):
        from mcp.server.mcpserver import MCPServer
        from starlette.middleware.base import BaseHTTPMiddleware
        from starlette.responses import JSONResponse, PlainTextResponse

        srv = MCPServer("ophis-workbench",
                        instructions="Operate a live Python process parked at a breakpoint or a failing operation. "
                                     "Call status first; finish releases the process.")
        me = self

        def _need():
            sess = S.current()
            if sess is None:
                return None, {"parked": False, "error": "nothing is parked; the process is running"}
            return sess, None

        @srv.tool(description="What is parked: kind, how long, the frame, the failure (op, operands, exception).")
        def status() -> dict:
            sess, err = _need()
            if err:
                return err
            return {"parked": True, **sess.status()}

        @srv.tool(description="The stack from the parked frame outward: index, qualname, file, line.")
        def frames() -> list:
            sess, err = _need()
            return [err] if err else sess.frames()

        @srv.tool(name="locals", description="A frame's locals rendered whole (structure-aware, marked when cut).")
        def locals_(frame_index: int = 0) -> dict:
            sess, err = _need()
            return err or sess.locals(frame_index)

        @srv.tool(description="Source of a function by qualname (module.qual) or of a frame by index.")
        def source(qualname: str | None = None, frame_index: int | None = None) -> dict:
            sess, err = _need()
            return err or sess.source(qualname=qualname, frame_index=frame_index)

        @srv.tool(description="Evaluate a Python expression in a frame. Globals and locals are shallow-copied: rebinding a name is isolated, mutating an object changes live state. Executes code in the process.")
        def evaluate(frame_index: int, expr: str) -> dict:
            sess, err = _need()
            return err or sess.evaluate(frame_index, expr)

        @srv.tool(description="Hot-swap a function in the process from new source (module.qualname), after the safety gates.")
        def swap(qualname: str, new_source: str) -> dict:
            sess, err = _need()
            return err or sess.swap(qualname, new_source)

        @srv.tool(description="Undo the latest swap of this session.")
        def revert() -> dict:
            sess, err = _need()
            return err or sess.revert()

        @srv.tool(description="Call a frame's function again with its current argument values; args maps names to override expressions. A re-run: the function's side effects happen again.")
        def rerun(frame_index: int = 0, args: dict | None = None) -> dict:
            sess, err = _need()
            return err or sess.rerun(frame_index, args)

        @srv.tool(description="Write a function to its source file through the heal path (gates, blast radius, .brk backup, heals.jsonl). Explicit only.")
        def persist(qualname: str, new_source: str) -> dict:
            sess, err = _need()
            return err or sess.persist(qualname, new_source)

        @srv.tool(description="Release the process: continue (breakpoint), or resolve with a value expression / decline (failure).")
        def finish(action: str, value: str | None = None) -> dict:
            sess, err = _need()
            return err or sess.finish(action, value)

        app = srv.streamable_http_app(stateless_http=True, json_response=True)

        async def health(request):
            sess = S.current()
            if sess is None:
                return JSONResponse({"parked": False, "kind": None, "qualname": None, "pid": os.getpid()})
            qualname = sess.scope.frame(0).f_code.co_qualname
            return JSONResponse({"parked": True, "kind": sess.kind, "qualname": qualname, "pid": os.getpid()})

        app.add_route("/health", health, methods=["GET"])

        class Bearer(BaseHTTPMiddleware):
            async def dispatch(self, request, call_next):
                if not hmac.compare_digest(request.headers.get("authorization", ""), f"Bearer {me.token}"):
                    return PlainTextResponse("unauthorized", status_code=401)
                me.connected = True
                return await call_next(request)

        app.add_middleware(Bearer)
        return app

    # -- lifecycle -----------------------------------------------------------

    def start(self, *, breakpoint_hook: bool, failures: bool) -> None:
        import uvicorn
        app = self._build_app()
        config = uvicorn.Config(app, host="127.0.0.1", port=self.requested_port, log_level="error")
        self._uv = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._uv.run, name="ophis-workbench", daemon=True)
        self._thread.start()
        deadline = time.monotonic() + 10
        while not self._uv.started and time.monotonic() < deadline:
            if not self._thread.is_alive():
                raise RuntimeError(f"workbench server failed to start on port {self.requested_port}")
            time.sleep(0.01)
        if not self._uv.started:
            raise RuntimeError("workbench server did not start in time")
        self.port = self._uv.servers[0].sockets[0].getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}/mcp"
        self._write_discovery()
        self._requested_breakpoint_hook = breakpoint_hook
        self._requested_failures = failures
        self._breakpoint_hook = breakpoint_hook
        self._failures_hooked = bool(failures and hasattr(sys, "_ophis_set_resolve_hook"))
        if breakpoint_hook:
            entry.install_breakpointhook()
        if self._failures_hooked:
            from ophis.resolve import _require_fork, chain, set_handler
            _, get_hook = _require_fork()
            self._previous_resolve_hook = get_hook()
            previous = self._previous_resolve_hook
            prev_handler = (lambda ctx: _raw_to_handler(previous, ctx)) if previous is not None else None
            if prev_handler is not None:
                prev_handler = _main_thread_only(prev_handler)
            set_handler(chain(entry.make_handler(connected=lambda: self.connected), prev_handler))

    def stop(self) -> None:
        # Only undo what THIS instance actually installed: a server started
        # with breakpoint_hook=False / failures=False must never clobber a
        # hook some other party (or a later server) owns.
        if self._breakpoint_hook:
            entry.uninstall_breakpointhook()
            self._breakpoint_hook = False
        if self._failures_hooked:
            sys._ophis_set_resolve_hook(self._previous_resolve_hook)
            self._failures_hooked = False
        if self._uv is not None:
            self._uv.should_exit = True
            if self._thread is not None:
                self._thread.join(timeout=5)
            self._uv = None
            self._thread = None
        if self._discovery is not None:
            try:
                self._discovery.unlink()
            except OSError:
                pass
            self._discovery = None

    def _write_discovery(self) -> None:
        # The path is computed and fixed HERE, at write time -- not
        # recomputed (cwd-relative) at stop() time, since a chdir in between
        # (ordinary for `run script.py`, which serves before running the
        # target) would otherwise make stop() unlink the wrong file (or
        # someone else's .ophis/workbench.json in the new cwd) and leave this
        # server's own token file behind.
        p = discovery_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps({"url": self.url, "token": self.token, "pid": os.getpid(), "started": time.time()}).encode()
        # Create with the final 0600 mode atomically -- write_text()+chmod()
        # leaves a window where the file (containing the bearer token) has
        # the umask-default mode.
        fd = os.open(p, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        try:
            # The mode passed to os.open() only takes effect when it CREATES
            # the file; a pre-existing file (left over with a looser mode)
            # keeps its old permissions otherwise. fchmod unconditionally
            # tightens it.
            os.fchmod(fd, 0o600)
            os.write(fd, data)
        finally:
            os.close(fd)
        self._discovery = p


def _main_thread_only(handler):
    """Wrap a resolve handler so it is only ever called on the main thread.
    `start()` uses this on `prev_handler` before chaining it after the
    workbench handler: the workbench declines off the main thread, but
    `chain()` would then call `prev_handler` (e.g. the live-healing model
    handler installed when OPHIS_LIVE_HEAL=1) on that same thread, letting
    h11's control-flow IndexError on uvicorn's event-loop thread become a
    model call that resolves HTTP parsing."""
    def wrapped(ctx):
        if threading.current_thread() is not threading.main_thread():
            return None
        return handler(ctx)
    return wrapped


def _raw_to_handler(raw_hook, ctx):
    """Adapt a previously installed RAW hook (op_id, frame, operands, exception)
    -> (value,) | None into a FailureContext handler for chain()."""
    from ophis.resolve import Resolve
    out = raw_hook(ctx.op, ctx.frame, ctx.operands, ctx.exception)
    if isinstance(out, tuple) and len(out) == 1:
        return Resolve(out[0])
    return None


def serve(port: int | None = None, *, breakpoint_hook: bool | None = None, failures: bool | None = None) -> WorkbenchServer:
    """Start the workbench server (idempotent: returns the running one). An
    explicitly passed `breakpoint_hook` or `failures` that disagrees with the
    already-running instance is ignored (idempotence wins), not raised on --
    but reported, once, to stderr, since silently discarding it would be a
    surprising way to lose a caller's request."""
    global _server
    with _lock:
        if _server is not None:
            ignored = []
            if breakpoint_hook is not None and breakpoint_hook != _server._requested_breakpoint_hook:
                ignored.append(f"breakpoint_hook={breakpoint_hook}")
            if failures is not None and failures != _server._requested_failures:
                ignored.append(f"failures={failures}")
            if ignored:
                print(f"ophis workbench: already serving; ignoring {' / '.join(ignored)}", file=sys.stderr)
            return _server
        if port is None:
            port = int(os.environ.get("OPHIS_WORKBENCH_PORT", "0") or 0)
        if breakpoint_hook is None:
            breakpoint_hook = _flag_default("OPHIS_WORKBENCH_BREAKPOINT", True)
        if failures is None:
            failures = _flag_default("OPHIS_WORKBENCH_FAILURES", True)
        srv = WorkbenchServer(port)
        srv.start(breakpoint_hook=breakpoint_hook, failures=failures)
        _server = srv
        atexit.register(stop)
        print(f"ophis workbench: serving on {srv.url}\n  {connect_command({'url': srv.url, 'token': srv.token})}",
              file=sys.stderr)
        return srv


def ensure_serving() -> WorkbenchServer:
    return _server if _server is not None else serve()


def stop() -> None:
    global _server
    with _lock:
        srv, _server = _server, None
    if srv is not None:
        srv.stop()


@contextmanager
def serving(**kw):
    srv = serve(**kw)
    try:
        yield srv
    finally:
        stop()


entry._ensure_server = ensure_serving
