# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# LICENSE file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Live healing on the resolve hook: a model-backed handler that, at a
failing operation, asks the model for the value the operation should have
produced and continues the current call inline. No re-run, no replayed side
effects, in-flight state intact -- the gap the library-level re-run cannot close.

The failing source is left unchanged (this heals the instance, not the cause);
persisting a source fix so the bug is gone next time is a separate concern
(ophis.heal). Requires the Ophis fork, since it drives sys._ophis_set_resolve_hook.
"""
from __future__ import annotations

import ast
import inspect
import sys
import threading
from contextlib import contextmanager

from ophis import runtime
from ophis.heal import persist_source_fix, persistence_enabled
from ophis.resolve import (
    FailureContext, Resolve, caught_by_c_caller, chain_to, using, would_be_caught,
)

_NO_VALUE = object()

_INSTRUCTION = (
    "Reply with ONLY a single Python literal (a number, string, list, tuple, "
    "dict, True or False) that this operation should have produced so the "
    "program can continue. No explanation and no code fence. If the context "
    "does not determine the value, reply with exactly DECLINE. A guessed value "
    "is worse than a crash, and None is not an answer."
)


def _describe(ctx: FailureContext) -> str:
    ops = ctx.operands
    if ctx.op in ("load_name", "load_global"):
        return f"The name {ops[0]!r} is not defined."
    if ctx.op == "load_attr":
        return f"Attribute {ops[1]!r} is missing on object {ops[0]!r}."
    if ctx.op == "subscript":
        return f"Key or index {ops[1]!r} is missing in {ops[0]!r}."
    if ctx.op == "binary_op":
        if len(ops) >= 3:
            return f"The operation {ops[0]!r} {ops[2]} {ops[1]!r} failed."
        return f"A binary operation on {ops[0]!r} and {ops[1]!r} failed."
    if ctx.op == "call":
        kwargs = ops[2] if len(ops) >= 3 else {}
        if kwargs:
            return (f"Calling {ops[0]!r} with arguments {ops[1]!r} and keyword "
                    f"arguments {kwargs!r} failed.")
        return f"Calling {ops[0]!r} with arguments {ops[1]!r} failed."
    return f"Operation {ctx.op} on {ops!r} failed."


def _locals_snippet(frame, limit: int = 12, width: int = 200) -> str:
    """The first `limit` locals as reprs, each cut to `width` characters: a
    local with a huge repr must not become a huge prompt (and user __repr__
    code runs here, inside the hook, so it is also kept to a bounded call)."""
    items = []
    for k, v in list(frame.f_locals.items())[:limit]:
        try:
            r = repr(v)
        except Exception:
            r = "<unreprable>"
        if len(r) > width:
            r = r[:width] + f"...<{len(r)} chars>"
        items.append(f"{k}={r}")
    return ", ".join(items) or "(none)"


def expected_type(ctx: FailureContext) -> type | None:
    """The type a resolving value must have, when the live operands determine
    one: a subscript on a dict whose values share one type (or a list/tuple
    whose items do), or a binary op on two operands of the same type. None when
    the operands say nothing (a missing name, a mixed container). bool never
    stands in for int."""
    ops = ctx.operands
    if ctx.op == "subscript" and len(ops) >= 1:
        container = ops[0]
        if isinstance(container, dict):
            values = list(container.values())
        elif isinstance(container, (list, tuple)):
            values = list(container)
        else:
            return None
        types = {type(v) for v in values}
        if len(types) == 1 and bool not in types:
            return types.pop()
        return None
    if ctx.op == "binary_op" and len(ops) >= 2:
        lhs, rhs = ops[0], ops[1]
        if type(lhs) is type(rhs) and type(lhs) is not bool:
            return type(lhs)
    return None


def satisfies(value, expected: type | None) -> bool:
    """Does a model-supplied literal fit the expected type? An int satisfies an
    expected float; a bool never satisfies a numeric expectation."""
    if expected is None:
        return True
    if isinstance(value, bool):
        return expected is bool
    if expected is float and isinstance(value, int):
        return True
    return isinstance(value, expected)


def _prompt(ctx: FailureContext) -> list[dict]:
    exc = ctx.exception
    frame = ctx.frame
    expected = expected_type(ctx)
    body = (
        "A Python operation failed at runtime.\n\n"
        f"{_describe(ctx)}\n"
        f"Exception: {type(exc).__name__ if exc else 'none'}: {exc}\n"
        f"In function: {frame.f_code.co_qualname}\n"
        f"Locals: {_locals_snippet(frame)}\n"
        + (f"Expected type: {expected.__name__}\n" if expected is not None else "")
        + f"\n{_INSTRUCTION}"
    )
    return [{"role": "user", "content": body}]


def parse_value(text: str) -> object:
    """Extract a Python literal from the model's answer, or _NO_VALUE to decline.
    Tolerates a surrounding ``` fence and trailing prose (tries the last line).
    A reply containing the word DECLINE (any case, quoted or not, anywhere) is
    a decline whatever else it says, and so is a bare None: a missing name or attribute "resolved" to
    None is a non-answer that fails one operation later, with the model asked
    again (measured in docs/findings/model-eval.md)."""
    text = (text or "").strip()
    if text.startswith("```"):
        text = "\n".join(
            ln for ln in text.splitlines() if not ln.strip().startswith("```")
        ).strip()
    if any(w.strip(".,:;!'\"`*_()").upper() == "DECLINE" for w in text.split()):
        return _NO_VALUE              # DECLINE anywhere, quoted or not, wins over any literal
    candidates = [text]
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if lines:
        candidates.append(lines[-1])
    for c in candidates:
        try:
            value = ast.literal_eval(c)
        except Exception:
            continue
        return _NO_VALUE if value is None else value
    return _NO_VALUE


def _rewrite_prompt(ctx: FailureContext, source: str) -> list[dict]:
    exc = ctx.exception
    body = (
        "A Python function failed at runtime. Rewrite it so it handles the "
        "failure and does not raise next time.\n\n"
        f"{_describe(ctx)}\n"
        f"Exception: {type(exc).__name__ if exc else 'none'}: {exc}\n\n"
        f"Current function:\n{source}\n\n"
        "Reply with ONLY the rewritten function as a complete def block. "
        "No explanation and no code fence."
    )
    return [{"role": "user", "content": body}]


def parse_function(text: str) -> str | None:
    """Extract a single `def` block from the model's answer, or None. Tolerates a
    surrounding ``` fence and leading prose; the result must parse."""
    text = (text or "").strip()
    if text.startswith("```"):
        text = "\n".join(
            ln for ln in text.splitlines() if not ln.strip().startswith("```")
        ).strip()
    idx = text.find("def ")
    if idx == -1:
        return None
    src = text[idx:]
    try:
        ast.parse(src)
    except SyntaxError:
        return None
    return src


def proposal_is_well_formed(source: str, qualname: str) -> bool:
    """A proposal is exactly one top-level `def <qualname>` and nothing else.
    Checked by parsing only: the propose path never executes the rewrite (a
    shadow exec would run any trailing statement against the live module)."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return False
    return (len(tree.body) == 1 and isinstance(tree.body[0], ast.FunctionDef)
            and tree.body[0].name == qualname)


def _maybe_persist(ctx, model, persist, root, persisted):
    """When persistence is on, ask the model to rewrite the enclosing
    module-level function and PROPOSE that rewrite (ophis.heal, mode="propose"):
    the gates run, the diff is logged to .ophis/heals.jsonl, the file is left
    alone. Nobody has run this rewrite, so it is never written to source by this
    path; `python -m ophis.heal.review proposals` shows it. Best-effort; never
    disturbs the inline resolution."""
    if not persistence_enabled(persist):
        return
    frame = ctx.frame
    qualname = frame.f_code.co_qualname
    if "." in qualname:                 # module-level functions only (rewrite_function's scope)
        return
    filename = frame.f_code.co_filename
    key = (filename, qualname)
    if key in persisted:                # persist a given function once per session
        return
    try:
        source = inspect.getsource(frame)
    except (OSError, TypeError):
        return
    persisted.add(key)                  # one rewrite ask per function per session, whatever comes of it
    new_source = parse_function(model.chat(_rewrite_prompt(ctx, source)))
    if new_source is None:
        return
    module = frame.f_globals.get("__name__", "?")
    if not proposal_is_well_formed(new_source, qualname):
        return                          # not a single def of this function: not a proposal
    status = persist_source_fix(
        filename, qualname, new_source, orig_source=source,
        exc_type=type(ctx.exception).__name__ if ctx.exception else "",
        exc_message=str(ctx.exception) if ctx.exception else "",
        module=module, root=root, enabled=persist, mode="propose",
    )
    return status


def make_handler(model=None, *, persist=None, root=".", boundary=None):
    """A resolve handler that asks the model to propose a value to stand in for
    the result of a failing operation (heals the instance inline). Declines when the model
    gives no parseable literal. When persistence is on (persist=True or
    OPHIS_PERSIST), it also asks for a rewrite of the enclosing function and
    proposes it (logged diff, source untouched). The model is resolved lazily
    on the first failure, so installing this handler (e.g. at startup) costs
    nothing.

    `boundary` is the frame where healing stops being active: `would_be_caught`
    walks the call chain up to it. None (process-wide `OPHIS_LIVE_HEAL`) walks
    to the top; `live_healing()` passes the frame that entered the `with`."""
    persisted = set()
    # The offset of the `with` in the boundary frame, read now (the frame is
    # at that instruction while __enter__ runs): handlers in the boundary
    # frame count only if they start after it.
    boundary_offset = getattr(boundary, "f_lasti", None) if boundary is not None else None

    def handler(ctx: FailureContext):
        # Heal only a failure whose whole catch chain is visible and empty, and
        # decide that before touching the model:
        #  1. in the region: process-wide (no boundary) means the main thread
        #     only, a worker thread's failure (a server's event loop, a pool)
        #     is never a would-be crash of the program; scoped means the
        #     boundary frame is on the failing frame's own chain;
        #  2. no C caller on the chain that swallows protocol exceptions
        #     (hasattr, getattr with a default, the iteration protocol) --
        #     the cheap fork probe runs first;
        #  3. no try/except on the Python chain up to the boundary (EAFP
        #     control flow, the stdlib's dict.get, a caller's handler, a try
        #     inside the with block).
        # See docs/findings/live-healing-global.md.
        if boundary is None:
            if threading.current_thread() is not threading.main_thread():
                return None
        elif chain_to(ctx.frame, boundary) is None:
            return None
        if caught_by_c_caller(ctx.frame, ctx.exception, boundary=boundary):
            return None
        if would_be_caught(ctx.frame, boundary=boundary, boundary_offset=boundary_offset):
            return None
        m = model or runtime.get_model()   # lazy: model loads only for a would-be-uncaught failure
        value = parse_value(m.chat(_prompt(ctx)))
        if value is _NO_VALUE:
            return None
        if not satisfies(value, expected_type(ctx)):
            return None                 # a literal of the wrong shape is a guess
        _maybe_persist(ctx, m, persist, root, persisted)
        return Resolve(value)

    return handler


@contextmanager
def live_healing(model=None, *, persist=None, root=".", log=None):
    """Install model-backed live healing for a region: a failing operation is
    resolved inline with a model-supplied value and the current call continues.
    With persistence on, a rewrite of the enclosing function is proposed to
    .ophis/heals.jsonl for review (never written to source by this path).
    Yields the resolution log (a list of
    Resolution records), so `with live_healing() as log: ...` is an audit trail
    of every value the model supplied during the run."""
    # Frame 0 is this generator, 1 is contextlib's __enter__, 2 is the frame
    # that holds the `with`: healing is active for failures that would escape
    # that block, whatever catches them further out.
    boundary = sys._getframe(2)
    handler = make_handler(model, persist=persist, root=root, boundary=boundary)
    with using(handler, log=log) as log:
        yield log
