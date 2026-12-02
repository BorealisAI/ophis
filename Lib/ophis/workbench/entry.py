# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""How a process gets parked, and how the workbench is switched on.

Breakpoint: sys.breakpointhook -> breakpointhook(), so a plain breakpoint()
opens a session over the caller's stack and parks until finish("continue").
No timeout, like pdb. Stock Python.

Failure (fork): make_handler() is a resolve handler that parks a would-be-
uncaught failing operation until finish("resolve", value) or "decline", or
until the timeout declines for it so the original exception raises. It never
parks a failure the program's own try/except would catch (the same rule as
global live healing).

Failures park only on the process MAIN thread. The resolve hook is
process-wide: the interpreter calls it at a failing operation on *any* thread,
and parking a thread that is not the one the program is running on freezes
whatever that thread was doing. The workbench's own threads (the channel's
reader and the request threads, which run an operator's `evaluate` or `rerun`)
are the sharpest case: a failure inside an operation is the operator's to read
in the reply, and parking it would leave the operation's request unanswered. So:
park the main thread, decline everywhere else. The breakpoint path is explicit
and parks whichever thread calls it, except a workbench thread: a breakpoint()
reached inside an operation returns at once (it used to deadlock).

Nobody listening. The process connects out when it parks (channel.py). With no
tool on the socket, a failure is declined at once, and a breakpoint falls back
to ordinary pdb when standard input is a terminal and otherwise prints one line
and continues. OPHIS_WORKBENCH_WAIT=always makes the process keep looking for a
tool instead: until OPHIS_WORKBENCH_TIMEOUT for a failure, without limit for a
breakpoint.

The guard. One function, disabled_reason(), decides whether the workbench may
be used at all, and require() raises WorkbenchDisabled when it may not. Every way
into parking passes through it: the breakpoint hook and the failure handler (via
_park(), the only place that parks), and enable(), which `import ophis` with
the startup activation (OPHIS_WORKBENCH=1 or -X ophis_workbench) and `python -m
ophis.workbench run` both call. It is checked
each time the process is about to park, not once at import. The off switches:

  OPHIS_DISABLE_WORKBENCH=1      (honoured even under -E and -I: it fails safe)
  python -X ophis_disable_workbench
  a build made with ./configure --without-ophis-workbench (this package is
  then absent, and importing it raises ImportError saying so)

channel.py, which does the socket work, never decides whether to park, and
session.py, which holds the operations, never parks.
"""
from __future__ import annotations

import sys
import threading

from ophis import runtime
from ophis.resolve import FailureContext, Resolve, caught_by_c_caller, would_be_caught
from ophis.workbench import channel
from ophis.workbench import session as S

_previous_breakpointhook = None


# -- the guard --------------------------------------------------------------------------

class WorkbenchDisabled(RuntimeError):
    """The workbench has been ruled out (see the module docstring) and the call
    would have switched it on or parked the process."""


def _startup_disabled() -> bool:
    """Whether the interpreter was started with OPHIS_DISABLE_WORKBENCH or -X
    ophis_disable_workbench. The one private reading function the guard uses
    (tests patch it): the value is the interpreter's startup configuration,
    which code in the process cannot change by editing os.environ."""
    return bool(sys._ophis_config.disable_workbench)


def disabled_reason() -> str | None:
    """Why the workbench may not be used right now, or None when it may. The one
    place that decides. Read afresh on every call, from the interpreter's
    startup configuration and never from os.environ."""
    if _startup_disabled():
        return "OPHIS_DISABLE_WORKBENCH is set or -X ophis_disable_workbench was given"
    return None


def require() -> None:
    """Raise WorkbenchDisabled unless the workbench may be used."""
    reason = disabled_reason()
    if reason is not None:
        raise WorkbenchDisabled(f"the workbench is disabled: {reason}")


def _park(kind, frames, **kw):
    """Park through the channel. The only call to channel.park in the library,
    and it passes the guard first."""
    require()
    return channel.park(kind, frames, **kw)


# -- settings ---------------------------------------------------------------------------

def failure_timeout() -> float:
    try:
        return float(channel.workbench_env("OPHIS_WORKBENCH_TIMEOUT", "300"))
    except ValueError:
        return 300.0


def wait_policy() -> str:
    return channel.workbench_env("OPHIS_WORKBENCH_WAIT", "connected")


def _stock_breakpoint(args, kwargs) -> None:
    """breakpoint() as if the workbench were not installed."""
    previous = _previous_breakpointhook
    if previous is not None and previous is not sys.__breakpointhook__:
        previous(*args, **kwargs)
    else:
        sys.__breakpointhook__(*args, **kwargs)


def _ordinary_breakpoint(frame, args, kwargs) -> None:
    """What breakpoint() does when nobody is operating the process: whatever hook
    was installed before ours, else pdb on the terminal, else one line and on."""
    previous = _previous_breakpointhook
    if previous is not None and previous is not sys.__breakpointhook__:
        previous(*args, **kwargs)
        return
    stdin = sys.stdin
    if stdin is not None and stdin.isatty():
        import pdb
        pdb.Pdb().set_trace(frame)
        return
    print(f"ophis workbench: no tool is listening on {channel.socket_path()}; breakpoint() continues",
          file=sys.stderr)


def breakpointhook(*args, **kwargs) -> None:
    """Park the caller of breakpoint() until the workbench continues it."""
    frame = sys._getframe(1)
    if channel.on_workbench_thread():
        print("ophis workbench: breakpoint() reached inside a workbench operation; not parking", file=sys.stderr)
        return
    try:
        outcome = _park("breakpoint", S.frames_from(frame), wait=wait_policy())
    except WorkbenchDisabled:
        _stock_breakpoint(args, kwargs)       # ruled out since it was installed: an ordinary breakpoint
        return
    except channel.WorkbenchError as e:
        print(f"ophis workbench: {e}", file=sys.stderr)
        outcome = None
    if outcome is None:
        _ordinary_breakpoint(frame, args, kwargs)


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


def make_handler(*, timeout: float | None = None, wait: str | None = None, boundary=None):
    """A resolve handler that parks a would-be-uncaught failure for the
    workbench. `wait` is OPHIS_WORKBENCH_WAIT ("always" keeps looking for a
    tool). When `wait` is not given, the env var is read fresh on every call --
    one long-lived handler is installed for the process, so a later change to
    OPHIS_WORKBENCH_WAIT must take effect without reinstalling it. `boundary`
    bounds the catch-chain walk (see resolve.would_be_caught); the process-wide
    install leaves it None, so a failure parks only if nothing on the whole
    stack would catch it."""

    def handler(ctx: FailureContext):
        # Main thread only (see the module docstring). Checked first: it is the
        # cheapest gate and keeps the dis-based introspection off other
        # threads' hot paths.
        if threading.current_thread() is not threading.main_thread():
            return None
        if ctx.frame is not None and caught_by_c_caller(ctx.frame, ctx.exception, boundary=boundary):
            return None               # hasattr / getattr default / iteration end: never park
        if ctx.frame is not None and would_be_caught(ctx.frame, boundary=boundary):
            return None
        try:
            outcome = _park("failure", S.frames_from(ctx.frame), failure=ctx,
                            timeout=failure_timeout() if timeout is None else timeout,
                            wait=wait if wait is not None else wait_policy())
        except WorkbenchDisabled:
            return None
        except channel.WorkbenchError as e:
            channel.log_once(str(e))
            return None
        if outcome and outcome[0] == "resolve":
            return Resolve(outcome[1])
        return None

    return handler


# -- switching the workbench on -------------------------------------------------------

_lock = threading.Lock()
_installed: "_Installed | None" = None


class _Installed:
    def __init__(self, breakpoint_hook: bool, failures: bool):
        self.breakpoint_hook = breakpoint_hook
        self.failures = failures
        self.failures_hooked = False
        self.previous_resolve_hook = None


def _flag_default(name: str, default: bool) -> bool:
    # A boolean option: a bare `-X ophis_workbench_failures` means on.
    return runtime.flag(name[len("OPHIS_"):], default)


def _main_thread_only(handler):
    """Wrap a resolve handler so it is only ever called on the main thread.
    `enable()` uses this on the previously installed handler before chaining it
    after the workbench's: the workbench declines off the main thread, but
    `chain()` would then call the previous handler (the live-healing model
    handler installed when OPHIS_LIVE_HEAL=1, say) on that same thread."""
    def wrapped(ctx):
        if threading.current_thread() is not threading.main_thread():
            return None
        return handler(ctx)
    return wrapped


def _raw_to_handler(raw_hook, ctx):
    """Adapt a previously installed RAW hook (op_id, frame, operands, exception)
    -> (value,) | None into a FailureContext handler for chain()."""
    out = raw_hook(ctx.op, ctx.frame, ctx.operands, ctx.exception)
    if isinstance(out, tuple) and len(out) == 1:
        return Resolve(out[0])
    return None


def enable(*, breakpoint_hook: bool | None = None, failures: bool | None = None) -> None:
    """Switch the workbench on: install the breakpoint hook and the failure
    handler. Nothing listens and nothing starts: the process connects to the
    tool only when it parks. Idempotent. A later call that disagrees about
    `breakpoint_hook` or `failures` is ignored, and said so once on stderr.
    `breakpoint_hook` and `failures` default to OPHIS_WORKBENCH_BREAKPOINT and
    OPHIS_WORKBENCH_FAILURES (on). Raises WorkbenchDisabled when the workbench
    has been ruled out."""
    global _installed
    require()
    with _lock:
        if _installed is not None:
            ignored = []
            if breakpoint_hook is not None and breakpoint_hook != _installed.breakpoint_hook:
                ignored.append(f"breakpoint_hook={breakpoint_hook}")
            if failures is not None and failures != _installed.failures:
                ignored.append(f"failures={failures}")
            if ignored:
                print(f"ophis workbench: already enabled; ignoring {' / '.join(ignored)}", file=sys.stderr)
            return
        if breakpoint_hook is None:
            breakpoint_hook = _flag_default("OPHIS_WORKBENCH_BREAKPOINT", True)
        if failures is None:
            failures = _flag_default("OPHIS_WORKBENCH_FAILURES", True)
        channel.remember_default_path()
        state = _Installed(breakpoint_hook, failures)
        state.failures_hooked = bool(failures and hasattr(sys, "_ophis_set_resolve_hook"))
        if breakpoint_hook:
            install_breakpointhook()
        if state.failures_hooked:
            from ophis.resolve import _require_fork, chain, set_handler
            _, get_hook = _require_fork()
            state.previous_resolve_hook = get_hook()
            previous = state.previous_resolve_hook
            prev_handler = None
            if previous is not None:
                prev_handler = _main_thread_only(lambda ctx: _raw_to_handler(previous, ctx))
            set_handler(chain(make_handler(), prev_handler))
        _installed = state


def disable() -> None:
    """Undo `enable()`: only what it installed, so a hook some other party owns
    is never clobbered. Releases nothing that is parked."""
    global _installed
    with _lock:
        state, _installed = _installed, None
    if state is None:
        return
    if state.breakpoint_hook:
        uninstall_breakpointhook()
    if state.failures_hooked:
        sys._ophis_set_resolve_hook(state.previous_resolve_hook)
    channel.forget_default_path()


def enabled() -> bool:
    return _installed is not None
