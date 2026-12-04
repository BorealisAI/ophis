# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# LICENSE file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""The generalized resolve hook: register one handler that the fork calls
at a failing operation, with a FailureContext, and that can resolve the failure
inline by supplying a value to stand in for the operation's result.

Only meaningful under the Ophis fork (cpython/python.exe), whose
sys._ophis_set_resolve_hook API this wraps. Importing on stock CPython is safe;
only set_handler/using touch the fork API and raise a clear error there.

The fork calls the raw hook as hook(op_id, frame, operands, exception) and reads
the return with a trivial convention: a 1-tuple (value,) resolves (value becomes
the operation's result and execution continues); None declines (the failure
stands). This module wraps that in an ergonomic FailureContext / Resolve API.
"""
from __future__ import annotations

import dis
import functools
import json
import sys
from contextlib import contextmanager
from dataclasses import asdict, dataclass


@functools.lru_cache(maxsize=2048)
def _exception_entries(code) -> tuple:
    """The parsed exception table of a code object, cached: the handler reads
    every frame on the chain at every failing operation, and `dis` parsing is
    the expensive part."""
    try:
        return tuple(dis._parse_exception_table(code))
    except Exception:
        return ()   # cannot introspect (e.g. a synthetic frame) -> nothing covers


def _entry_covering(code, offset):
    for e in _exception_entries(code):
        if e.start <= offset < e.end:
            return e
    return None


def _region_start(code, target) -> int:
    """Where the try (or with) whose handler is at `target` begins: the earliest
    of the exception-table fragments that share that handler. One statement's
    protected region is split into several fragments (around nested handlers,
    and the handler's own cleanup), so a single fragment's start says nothing
    about where the statement starts."""
    return min((e.start for e in _exception_entries(code) if e.target == target), default=-1)


@functools.lru_cache(maxsize=4096)
def _handler_catches(code, target, after=None) -> bool:
    """Does the exception handler at `target` catch (a try/except that can
    swallow), or only clean up and re-raise (with/finally)? A typed except
    reaches CHECK_EXC_MATCH (CHECK_EG_MATCH for `except*`); a bare `except:`
    has no test to reach, and is known by how it starts: it drops the
    exception at once (PUSH_EXC_INFO, POP_TOP), which a `finally` or a `with`
    never does. A cleanup handler ends in RERAISE. The RERAISE is
    itself covered by the enclosing try's table entry, so a cleanup handler is
    followed outward until a handler catches or nothing covers the re-raise:
    `try: with lock: d[k]` / `except KeyError` catches. `after` bounds that
    chase to entries starting after an offset (the `with` that scoped healing);
    an enclosing try that started before it is outside the region.
    The type an except clause names is not compared with the failure: any
    except clause counts as catching."""
    seen = set()
    while target not in seen:
        seen.add(target)
        reraise_at = None
        previous = None
        for ins in dis.get_instructions(code):
            if ins.offset < target:
                continue
            if (previous is not None and previous.offset == target
                    and previous.opname == "PUSH_EXC_INFO"
                    and ins.opname == "POP_TOP"):
                return True               # a bare `except:`
            previous = ins
            if ins.opname in ("CHECK_EXC_MATCH", "CHECK_EG_MATCH"):
                return True
            if ins.opname == "RERAISE":
                reraise_at = ins.offset
                break
        if reraise_at is None:
            return False
        outer = _entry_covering(code, reraise_at)
        if outer is None or (after is not None and _region_start(code, outer.target) <= after):
            return False
        target = outer.target
    return False


def _frame_catches(frame, after=None) -> bool:
    """Does `frame`'s own exception table cover its current instruction with a
    handler that catches? With `after`, only entries starting after that
    offset count (handlers inside a `with` at that offset)."""
    code = getattr(frame, "f_code", None)
    lasti = getattr(frame, "f_lasti", -1)
    if code is None or lasti is None or lasti < 0:
        return False
    try:
        entry = _entry_covering(code, lasti)
    except TypeError:
        return False   # an unhashable synthetic code object
    if entry is None or (after is not None and _region_start(code, entry.target) <= after):
        return False
    return _handler_catches(code, entry.target, after)


def chain_to(frame, boundary):
    """The frames from `frame` outward up to, not including, `boundary`; the
    whole chain when `boundary` is None. None when `boundary` is set and is
    not on this chain at all (the failure is outside the region: another
    thread, or a frame the region's `with` never entered)."""
    out = []
    f = frame
    while f is not None and f is not boundary:
        out.append(f)
        f = getattr(f, "f_back", None)
    if boundary is not None and f is not boundary:
        return None
    return out


def would_be_caught(frame, *, boundary=None, boundary_offset=None) -> bool:
    """True if the failing operation in `frame` sits inside a try/except that
    could catch it, anywhere on the Python call chain from `frame` outward up
    to `boundary` -- i.e. the program is about to handle this exception itself
    before it escapes the region where healing is active.

    `boundary=None` walks to the top of the stack: "uncaught" then means what
    it means to the interpreter, and a framework try (a web server's request
    handler, pytest) counts as the program handling it. A scoped
    `live_healing()` passes the frame that holds the `with` as the boundary and
    the offset of that `with` as `boundary_offset`: the boundary frame is
    checked too, but only for handlers that start after the `with` (a try
    inside the block counts, a try around the block does not). A boundary that
    is not on the chain walks the whole chain.

    Only Python frames are visible here; a C caller between two Python frames
    (hasattr, the iteration protocol) is covered by `caught_by_c_caller`."""
    frames = chain_to(frame, boundary)
    if frames is None:
        frames = chain_to(frame, None)
        boundary = None
    for f in frames:
        if _frame_catches(f):
            return True
    if boundary is not None and _frame_catches(boundary, boundary_offset):
        return True
    return False


# Exception types that C callers routinely raise-and-swallow as protocol
# signals: hasattr/getattr-with-default (AttributeError), the legacy iteration
# protocol and `in` (IndexError/KeyError, i.e. LookupError), next() with a
# default (StopIteration).
PROTOCOL_EXCEPTIONS = (AttributeError, LookupError, StopIteration)

_CO_OPTIMIZED = 0x0001   # inspect.CO_OPTIMIZED: set on function bodies only


def caught_by_c_caller(frame, exception, *, boundary=None) -> bool:
    """True if a C caller sits between any frame on the chain (from `frame` up
    to `boundary`) and its Python caller -- the fork's
    `sys._ophis_frame_entered_from_c` -- AND the exception is one a C caller
    may be using as a protocol signal (PROTOCOL_EXCEPTIONS). Such a catcher is
    invisible to the exception tables `would_be_caught` reads, so a resolve
    handler must decline rather than guess. The whole chain is probed because a
    protocol method may delegate to a helper before failing. Module and class
    bodies on the chain are not counted (see below). False on stock Python (no
    fork function) and for other exception types."""
    probe = getattr(sys, "_ophis_frame_entered_from_c", None)
    if probe is None or not isinstance(exception, PROTOCOL_EXCEPTIONS):
        return False
    frames = chain_to(frame, boundary)
    if frames is None:
        frames = chain_to(frame, None)
    for f in frames:
        # Only a function body can be a protocol method. A module body or a
        # class body is also entered from C (exec(), runpy under `python -m`,
        # __build_class__), but none of those callers swallows an exception as
        # a protocol signal, and counting them would make every failure in a
        # program run with `python -m` look C-caught, since its whole call
        # chain sits under the `__main__` module frame.
        flags = getattr(getattr(f, "f_code", None), "co_flags", _CO_OPTIMIZED)
        if not flags & _CO_OPTIMIZED:
            continue
        try:
            if probe(f):
                return True
        except TypeError:
            return False   # a synthetic frame in tests
    return False


@dataclass(frozen=True)
class FailureContext:
    """What a resolve handler receives at a failing operation."""
    op: str                            # "load_name" | "load_global" | "load_attr" | ...
    frame: object                      # the live frame object (borrowed for the call)
    operands: tuple                    # op-specific live operands (see the design doc)
    exception: BaseException | None    # already-formed exc at post-raise sites, else None


class Resolve:
    """Return Resolve(value) from a handler to resolve the failure: value becomes
    the operation's result and execution continues. value may be None."""
    __slots__ = ("value",)

    def __init__(self, value):
        self.value = value


class _Decline:
    __slots__ = ()

    def __repr__(self):
        return "Decline"


Decline = _Decline()   # return Decline (or None) to let the failure stand


@dataclass(frozen=True)
class Resolution:
    """A record of one inline resolution: the model (or a handler) supplied a
    value at a failing operation and execution continued. This is the audit trail
    for inline healing, the counterpart to the .brk/heals.jsonl record that
    persisted source fixes leave and the provenance log that posit leaves."""
    op: str
    qualname: str
    filename: str
    lineno: int
    exception: str    # "TypeName: message" of the failure that was resolved, or ""
    value: str        # repr of the supplied value, truncated


def _make_resolution(ctx, value) -> Resolution:
    code = getattr(ctx.frame, "f_code", None)
    exc = ctx.exception
    return Resolution(
        op=ctx.op,
        qualname=getattr(code, "co_qualname", "?"),
        filename=getattr(code, "co_filename", "?"),
        lineno=getattr(ctx.frame, "f_lineno", 0),
        exception=f"{type(exc).__name__}: {exc}" if exc is not None else "",
        value=repr(value)[:200],
    )


def resolutions_to_jsonl(log, path) -> None:
    """Append Resolution records to a jsonl file (a durable governance record)."""
    import os
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "a") as f:
        for r in log:
            f.write(json.dumps(asdict(r)) + "\n")


def _require_fork():
    set_hook = getattr(sys, "_ophis_set_resolve_hook", None)
    get_hook = getattr(sys, "_ophis_get_resolve_hook", None)
    if set_hook is None or get_hook is None:
        raise RuntimeError(
            "sys._ophis_set_resolve_hook is unavailable -- the resolve hook "
            "requires the Ophis CPython fork (cpython/python.exe), not stock Python"
        )
    return set_hook, get_hook


def _trampoline(handler, log=None):
    """Adapt a FailureContext handler to the raw C convention. A handler that
    fails (raises, or returns something unexpected) declines: a handler bug must
    never replace the program's failure with an unrelated one. When `log` is a
    list, each resolution appends a Resolution record to it."""
    def raw(op_id, frame, operands, exception):
        try:
            ctx = FailureContext(op=op_id, frame=frame, operands=operands,
                                 exception=exception)
            outcome = handler(ctx)
            if isinstance(outcome, Resolve):
                if log is not None:
                    log.append(_make_resolution(ctx, outcome.value))
                return (outcome.value,)   # resolve
            return None                    # None / Decline / anything else -> decline
        except Exception:
            return None
    return raw


def set_handler(handler, *, log=None):
    """Install a FailureContext handler as the resolve hook (None clears it).
    If `log` is a list, inline resolutions are recorded to it. Returns the
    previous raw hook, for restoration."""
    set_hook, get_hook = _require_fork()
    previous = get_hook()
    set_hook(_trampoline(handler, log) if handler is not None else None)
    return previous


@contextmanager
def using(handler, *, log=None):
    """Scoped resolve handler: install on enter, restore the previous on exit.
    Yields the resolution log (the `log` you passed, or a fresh list), so
    `with using(handler) as log: ...` gives an audit trail of what was resolved."""
    if log is None:
        log = []
    set_hook, get_hook = _require_fork()
    previous = get_hook()
    set_hook(_trampoline(handler, log) if handler is not None else None)
    try:
        yield log
    finally:
        set_hook(previous)


def chain(*handlers):
    """Compose resolve handlers: try each in order and return the first
    Resolve; a decline (None) or a raising handler falls through to the next.
    None entries are skipped, so `chain(workbench, previous)` is safe when
    there was no previous handler. The workbench uses this to run ahead of a
    model handler."""
    active = [h for h in handlers if h is not None]

    def handler(ctx):
        for h in active:
            try:
                outcome = h(ctx)
            except Exception:
                continue
            if isinstance(outcome, Resolve):
                return outcome
        return None

    return handler
