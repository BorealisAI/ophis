# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""The parked session: what the workbench operates on.

An entry point (breakpoint() or a would-be-uncaught failure) opens a Session
over the live frames and parks its thread in wait(). Requests arrive from the
channel's threads (channel.py) while that thread is blocked, so reading and
evaluating in its frames is safe by construction: nothing else runs there. Only
one session is open at a time; a second opener waits for the first to finish.

Every operation is a plain method returning JSON-serializable data. The channel
is a thin wrapper over these, so this module is tested without any socket.
`evaluate` and `finish(value=...)` execute code in the process: the file
permissions of the channel's socket are the boundary, not this module.
"""
from __future__ import annotations

import inspect
import sys
import threading
import time
import traceback
from types import FrameType

from ophis.brains.base import ProposePatch
from ophis.harness.scope import RunScope
from ophis.heal import persist_source_fix
from ophis.introspect import describe_value
from ophis.substrate.gates import run_gates
from ophis.substrate.mutation import PatchError, PatchStore

_cond = threading.Condition()
_current: Session | None = None


def current_frame() -> FrameType:
    """The caller's frame (skips this helper)."""
    return sys._getframe(1)


def frames_from(frame: FrameType) -> list[FrameType]:
    """The stack from `frame` outward: index 0 is the parked frame."""
    out = []
    while frame is not None:
        out.append(frame)
        frame = frame.f_back
    return out


def function_for(frame: FrameType):
    """The function object a frame is executing, resolved by co_qualname from
    the frame's module (module-level functions and plain methods), or None when
    it cannot be found (nested functions, lambdas, comprehensions -- any
    qualname containing '<'). Also returns the module name.

    No code-identity check: the resolved function is returned even if its
    __code__ no longer matches this frame's (e.g. the module was reloaded
    after this frame started running)."""
    code = frame.f_code
    modname = frame.f_globals.get("__name__", "?")
    if "<" in code.co_qualname:
        return None, modname
    mod = sys.modules.get(modname)
    if mod is None:
        return None, modname
    obj = mod
    try:
        for part in code.co_qualname.split("."):
            obj = getattr(obj, part)
    except AttributeError:
        return None, modname
    func = inspect.unwrap(obj) if callable(obj) else None
    return func, modname


def _frame_info(frame: FrameType, index: int) -> dict:
    code = frame.f_code
    return {"index": index, "qualname": code.co_qualname, "file": code.co_filename,
            "line": frame.f_lineno}


def _source_line(frame: FrameType) -> str:
    import linecache
    return linecache.getline(frame.f_code.co_filename, frame.f_lineno).rstrip()


class Session:
    def __init__(self, kind: str, frames: list[FrameType], failure=None, timeout: float | None = None):
        if kind not in ("breakpoint", "failure"):
            raise ValueError(f"unknown session kind {kind!r}")
        self.kind = kind
        self.opened = time.monotonic()
        self.scope = RunScope(frames)
        self.failure = failure
        self.timeout = timeout
        self.outcome: tuple | None = None
        self.patches: list = []          # PatchRecords applied by swap
        self.store = PatchStore()

    # -- parking -----------------------------------------------------------

    def wait(self) -> tuple:
        """Block the parked thread until finish() sets an outcome. A failure
        session that times out is declined so the original exception raises."""
        global _current
        with _cond:
            deadline = self.deadline()
            while self.outcome is None:
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    self.outcome = ("decline",)
                    break
                _cond.wait(remaining)
            if _current is self:
                _current = None
            _cond.notify_all()
            return self.outcome

    def deadline(self) -> float | None:
        """The monotonic time at which a failure session is declined: its
        timeout counted from the moment the session opened (time spent finding
        a listener counts). None for a session without a timeout."""
        return None if self.timeout is None else self.opened + self.timeout

    def abandon(self) -> None:
        """Release the parked thread without anyone's say-so, as the channel
        does when the tool goes away or never answers: a breakpoint continues,
        a failure is declined. Does nothing to a session already finished."""
        global _current
        with _cond:
            if self.outcome is None:
                self.outcome = ("continue",) if self.kind == "breakpoint" else ("decline",)
            if _current is self:
                _current = None
            _cond.notify_all()

    def pause(self, seconds: float) -> None:
        """Sleep up to `seconds`, waking early when the session is released."""
        with _cond:
            if self.outcome is None:
                _cond.wait(seconds)

    # -- read-only tools -----------------------------------------------------

    def status(self) -> dict:
        frame = self.scope.frame(0)
        out = {"kind": self.kind, "parked_seconds": round(time.monotonic() - self.opened, 3),
               "frame": _frame_info(frame, 0), "source_line": _source_line(frame),
               "failure": None}
        if self.failure is not None:
            f = self.failure
            out["failure"] = {
                "op": f.op,
                "operands": [describe_value(o, 300) for o in f.operands],
                "exception": f"{type(f.exception).__name__}: {f.exception}" if f.exception else None,
            }
        return out

    def frames(self) -> list[dict]:
        return [_frame_info(f, i) for i, f in enumerate(self.scope.frames)]

    def _bad_frame_index(self, frame_index: int) -> dict | None:
        n = len(self.scope.frames)
        if not (0 <= frame_index < n):
            return {"ok": False, "error": f"frame_index {frame_index} out of range (0..{n - 1})"}
        return None

    def locals(self, frame_index: int = 0) -> dict[str, str]:
        err = self._bad_frame_index(frame_index)
        if err is not None:
            return err
        frame = self.scope.frame(frame_index)
        return {k: describe_value(v) for k, v in frame.f_locals.items()}

    def source(self, qualname: str | None = None, frame_index: int | None = None) -> dict:
        if frame_index is None and qualname is None:
            frame_index = 0
        func = None
        if frame_index is not None:
            err = self._bad_frame_index(frame_index)
            if err is not None:
                return err
            frame = self.scope.frame(frame_index)
            func, _ = function_for(frame)
            if func is None:
                # Fall back to the code object's location.
                lines, first = inspect.getsourcelines(frame.f_code)
                return {"qualname": frame.f_code.co_qualname, "file": frame.f_code.co_filename,
                        "firstlineno": first, "source": "".join(lines)}
        else:
            name = qualname.split(".")
            for frame in self.scope.frames:
                obj = frame.f_globals.get(name[0])
                try:
                    for part in name[1:]:
                        obj = getattr(obj, part)
                except AttributeError:
                    obj = None
                if obj is not None:
                    func = inspect.unwrap(obj)
                    break
            if func is None:
                return {"ok": False, "error": f"could not resolve {qualname!r} from the parked frames"}
        lines, first = inspect.getsourcelines(func)
        return {"qualname": getattr(func, "__qualname__", qualname), "file": inspect.getsourcefile(func),
                "firstlineno": first, "source": "".join(lines)}

    def _eval(self, frame_index: int, expr: str):
        frame = self.scope.frame(frame_index)
        ns = dict(frame.f_globals)
        return eval(compile(expr, "<workbench>", "eval"), ns, dict(frame.f_locals))

    def evaluate(self, frame_index: int, expr: str) -> dict:
        err = self._bad_frame_index(frame_index)
        if err is not None:
            return err
        try:
            return {"ok": True, "value": describe_value(self._eval(frame_index, expr))}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    # -- finishing -----------------------------------------------------------

    def finish(self, action: str, value: str | None = None) -> dict:
        allowed = {"breakpoint": ("continue",), "failure": ("resolve", "decline")}[self.kind]
        if action not in allowed:
            return {"ok": False, "error": f"{action!r} is not valid for a {self.kind} session; use one of {list(allowed)}"}
        outcome: tuple
        if action == "resolve":
            try:
                outcome = ("resolve", self._eval(0, value if value is not None else "None"))
            except Exception as e:
                return {"ok": False, "error": f"value expression failed: {type(e).__name__}: {e}"}
        else:
            outcome = (action,)
        with _cond:
            if self.outcome is not None:
                return {"ok": False, "error": "session already finished"}
            self.outcome = outcome
            _cond.notify_all()
        return {"ok": True, "action": action}

    # -- mutating tools -------------------------------------------------------

    @staticmethod
    def _split(qualname: str) -> tuple[str, str]:
        """'pkg.mod.Class.method' -> ('pkg.mod', 'Class.method'), choosing the
        longest importable module prefix."""
        parts = qualname.split(".")
        for i in range(len(parts) - 1, 0, -1):
            modname = ".".join(parts[:i])
            if modname in sys.modules:
                return modname, ".".join(parts[i:])
        return ".".join(parts[:-1]), parts[-1]

    def swap(self, qualname: str, new_source: str) -> dict:
        module, qual = self._split(qualname)
        gate = run_gates(ProposePatch(module=module, qualname=qual, new_source=new_source, rationale="workbench swap"))
        if not gate.passed:
            return {"ok": False, "gate": gate.gate, "error": gate.detail}
        try:
            record = self.store.apply(module, qual, new_source)
        except PatchError as e:
            return {"ok": False, "gate": "apply", "error": str(e)}
        self.patches.append(record)
        return {"ok": True, "patch_id": record.patch_id, "module": module, "qualname": qual}

    def revert(self) -> dict:
        applied = [r for r in self.patches if r.applied]
        if not applied:
            return {"ok": False, "error": "nothing to revert in this session"}
        record = applied[-1]
        try:
            self.store.rollback(record.patch_id)
        except PatchError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "reverted": record.qualname, "patch_id": record.patch_id}

    _RERUN_WARNING = ("rerun calls the function again: any side effects it has run "
                      "once already run again")

    def rerun(self, frame_index: int = 0, args: dict[str, str] | None = None) -> dict:
        """Call the frame's function again with the frame's CURRENT argument
        values (they may have been reassigned since the call), optionally
        overriding some by expression. Runs on the calling (server) thread.
        This is a re-run: the function's side effects happen again, which is
        the very loss inline resolution exists to avoid, so every result
        carries a warning saying so."""
        err = self._bad_frame_index(frame_index)
        if err is not None:
            return err
        frame = self.scope.frame(frame_index)
        func, _ = function_for(frame)
        if func is None:
            return {"ok": False, "error": f"cannot resolve a function object for {frame.f_code.co_qualname!r} "
                                          "(nested functions, lambdas, and comprehensions cannot be re-run)"}
        code = frame.f_code
        names = code.co_varnames
        npos = code.co_argcount
        nkw = code.co_kwonlyargcount
        loc = frame.f_locals
        overrides = {}
        for k, expr in (args or {}).items():
            try:
                overrides[k] = self._eval(frame_index, expr)
            except Exception as e:
                return {"ok": False, "error": f"override {k!r} failed: {type(e).__name__}: {e}"}
        def val(n):
            return overrides[n] if n in overrides else loc[n]
        try:
            positional = [val(n) for n in names[:npos]]
            keywords = {n: val(n) for n in names[npos:npos + nkw]}
            i = npos + nkw
            if code.co_flags & inspect.CO_VARARGS:
                positional.extend(val(names[i])); i += 1
            if code.co_flags & inspect.CO_VARKEYWORDS:
                keywords.update(val(names[i]))
        except KeyError as e:
            return {"ok": False, "error": f"argument {e} is no longer bound in the frame"}
        try:
            result = func(*positional, **keywords)
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}",
                    "traceback": traceback.format_exc(limit=8), "warning": self._RERUN_WARNING}
        return {"ok": True, "result": describe_value(result),
                "note": "called with the frame's current argument values" + (" and overrides" if overrides else ""),
                "warning": self._RERUN_WARNING}

    def persist(self, qualname: str, new_source: str) -> dict:
        """Write a function to its source file through the heal path: the same
        shape/shadow-exec gates swap() runs (run_gates), then blast radius,
        .brk rotation, .ophis/heals.jsonl. Explicit only."""
        module, qual = self._split(qualname)
        gate = run_gates(ProposePatch(module=module, qualname=qual, new_source=new_source, rationale="workbench persist"))
        if not gate.passed:
            return {"status": "rejected", "gate": gate.gate, "error": gate.detail}
        mod = sys.modules.get(module)
        if mod is None:
            return {"status": "skipped", "error": f"module {module!r} is not imported"}
        try:
            obj = mod
            for part in qual.split("."):
                obj = getattr(obj, part)
            func = inspect.unwrap(obj)
        except AttributeError as e:
            return {"status": "skipped", "error": f"cannot locate source for {qualname!r}: {e}"}
        # The most recent record's old_code may itself be a previous synthetic
        # patch (co_filename "<ophis-patch:...>") after two or more swaps of the
        # same qualname; walk oldest-to-newest for the first record whose
        # old_code is still file-backed -- that is the true original.
        qual_records = [r for r in self.patches if r.module == module and r.qualname == qual]
        record = next((r for r in qual_records if not r.old_code.co_filename.startswith("<")), None)
        live_filename = getattr(getattr(func, "__code__", None), "co_filename", "")
        try:
            if record is not None:
                orig_source = inspect.getsource(record.old_code)
                filename = record.old_code.co_filename
            elif qual_records or live_filename.startswith("<"):
                return {"status": "skipped",
                        "error": f"{qualname!r} was hot-swapped outside this session; source location unknown"}
            else:
                orig_source = inspect.getsource(func)
                filename = inspect.getsourcefile(func)
        except (AttributeError, OSError, TypeError) as e:
            return {"status": "skipped", "error": f"cannot locate source for {qualname!r}: {e}"}
        exc = self.failure.exception if self.failure is not None else None
        status = persist_source_fix(filename, qual, new_source, orig_source=orig_source,
                                    exc_type=type(exc).__name__ if exc else "workbench",
                                    exc_message=str(exc) if exc else "operator edit",
                                    module=module, root=".", enabled=True)
        return {"status": status, "file": filename, "qualname": qual}


def open_session(kind: str, frames: list[FrameType], failure=None, timeout: float | None = None) -> Session:
    """Create a session and publish it as current, waiting first for any open
    session to finish (one at a time). A session with a timeout counts it from
    the moment it started queuing: if it is still waiting for its turn when the
    time is up, it is returned already declined and is not published."""
    global _current
    sess = Session(kind, frames, failure=failure, timeout=timeout)
    queued = sess.opened
    with _cond:
        while _current is not None and _current.outcome is None:
            remaining = None if timeout is None else queued + timeout - time.monotonic()
            if remaining is not None and remaining <= 0:
                sess.outcome = ("decline",)
                return sess
            _cond.wait(0.1 if remaining is None else min(0.1, remaining))
        _current = sess
        if timeout is None:
            sess.opened = time.monotonic()    # a breakpoint's clock starts when it is published
        _cond.notify_all()
    return sess


def current() -> Session | None:
    return _current


def close_current() -> None:
    """Force-finish whatever is parked (tests, shutdown)."""
    global _current
    with _cond:
        sess = _current
        if sess is not None and sess.outcome is None:
            sess.outcome = ("continue",) if sess.kind == "breakpoint" else ("decline",)
        _current = None
        _cond.notify_all()


def reset_after_fork() -> None:
    """Called in a forked child: the parent's session, and a lock another
    thread of the parent may have held at the moment of the fork, are not the
    child's. It starts unparked."""
    global _cond, _current
    _cond = threading.Condition()
    _current = None
