"""How a process gets parked.

Breakpoint: sys.breakpointhook -> breakpointhook(), so a plain breakpoint()
opens a session over the caller's stack and parks until finish("continue").
No timeout, like pdb. Stock Python.

Failure (fork): make_handler() is a resolve handler that parks a would-be-
uncaught failing operation until finish("resolve", value) or "decline", or
until the timeout declines for it so the original exception raises. It never
parks a failure the program's own try/except would catch (the same rule as
global live healing), and it declines immediately when no client has connected
(nothing to wait for) unless OPHIS_WORKBENCH_WAIT=always.

Failures park only on the process MAIN thread. The resolve hook is
process-wide: the interpreter calls it at a failing operation on *any* thread,
including the workbench's own uvicorn/asyncio thread and the MCP SDK's tool
worker threads. Those threads run plenty of EAFP failures whose try/except
lives in a *caller* frame (h11's `Headers.__getitem__` raising IndexError for
`Sequence.__iter__`, say), which the would-be-caught check of the time, reading
the failing frame only, could not see (it now walks the chain and asks the
fork about C callers). Parking one of them freezes the event loop
that serves the workbench: the client's next request never gets an answer, so
nobody can ever release it. A program's own worker threads have the same
problem in a milder form (the agent could release them, but it sees only one
session at a time). So: park the main thread, decline everywhere else. The
breakpoint path is unaffected -- `breakpoint()` is explicit, and parks
whichever thread calls it.
"""
from __future__ import annotations

import os
import sys
import threading
from typing import Callable

from ophis.resolve import FailureContext, Resolve, caught_by_c_caller, would_be_caught
from ophis.workbench import session as S

_previous_breakpointhook = None
_ensure_server = None          # set by server.py: a zero-arg callable that starts the server if needed


def failure_timeout() -> float:
    try:
        return float(os.environ.get("OPHIS_WORKBENCH_TIMEOUT", "300"))
    except ValueError:
        return 300.0


def breakpointhook(*args, **kwargs) -> None:
    """Park the caller of breakpoint() until the workbench continues it."""
    if _ensure_server is not None:
        try:
            _ensure_server()
        except Exception as e:   # no mcp extra, port taken: say so and fall back to pdb rather than park.
            print(f"ophis workbench: server unavailable ({e}); falling back to pdb", file=sys.stderr)
            import pdb
            pdb.set_trace()
            return
    frame = sys._getframe(1)
    sess = S.open_session("breakpoint", S.frames_from(frame))
    sess.wait()


def install_breakpointhook() -> None:
    global _previous_breakpointhook
    if sys.breakpointhook is not breakpointhook:
        _previous_breakpointhook = sys.breakpointhook
        sys.breakpointhook = breakpointhook


def uninstall_breakpointhook() -> None:
    global _previous_breakpointhook
    if sys.breakpointhook is breakpointhook:
        sys.breakpointhook = _previous_breakpointhook or sys.__breakpointhook__
        _previous_breakpointhook = None


def make_handler(*, timeout: float | None = None, wait: str | None = None,
                  connected: Callable[[], bool] = lambda: True, boundary=None):
    """A resolve handler that parks a would-be-uncaught failure for the
    workbench. `connected` reports whether a client has ever connected; `wait`
    is OPHIS_WORKBENCH_WAIT ("always" parks even with no client). When `wait`
    is not given, the env var is read fresh on every call -- Task 5 installs
    one long-lived handler for the process, so a later change to
    OPHIS_WORKBENCH_WAIT must take effect without reinstalling the handler.
    `boundary` bounds the catch-chain walk (see resolve.would_be_caught); the
    process-wide install leaves it None, so a failure parks only if nothing
    on the whole stack would catch it."""

    def handler(ctx: FailureContext):
        # Main thread only (see the module docstring): parking the server's
        # own event-loop thread on one of its internal EAFP failures wedges
        # the workbench permanently. Checked first -- it is the cheapest gate
        # and keeps the dis-based introspection off other threads' hot paths.
        if threading.current_thread() is not threading.main_thread():
            return None
        policy = wait if wait is not None else os.environ.get("OPHIS_WORKBENCH_WAIT", "connected")
        if ctx.frame is not None and caught_by_c_caller(ctx.frame, ctx.exception, boundary=boundary):
            return None               # hasattr / getattr default / iteration end: never park
        if ctx.frame is not None and would_be_caught(ctx.frame, boundary=boundary):
            return None
        if policy != "always" and not connected():
            return None
        sess = S.open_session("failure", S.frames_from(ctx.frame), failure=ctx,
                              timeout=failure_timeout() if timeout is None else timeout)
        outcome = sess.wait()
        if outcome and outcome[0] == "resolve":
            return Resolve(outcome[1])
        return None

    return handler
