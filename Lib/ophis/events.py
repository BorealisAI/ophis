# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# LICENSE file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""What the brain sees: structured snapshots of failures in the live process."""
from __future__ import annotations

import inspect
import traceback
from dataclasses import dataclass, field

MAX_REPR = 200


@dataclass
class FrameSnapshot:
    qualname: str
    module: str
    filename: str
    lineno: int
    source: str
    local_vars: dict[str, str]


@dataclass
class ExceptionEvent:
    exc_type: str
    exc_message: str
    traceback_str: str
    frame: FrameSnapshot


@dataclass
class ResumableFault:
    """A failing name/attribute lookup caught live by the fork's resume hook,
    before it becomes a NameError/AttributeError. `kind` is "attr"
    when `obj` is not None (a LOAD_ATTR miss) else "name" (LOAD_NAME/LOAD_GLOBAL)."""

    name: str
    qualname: str
    kind: str
    local_vars: dict[str, str]
    obj: object | None = None

    def __post_init__(self) -> None:
        if (self.kind == "attr") != (self.obj is not None):
            raise ValueError(
                f"ResumableFault invariant violated: kind={self.kind!r} but obj={self.obj!r} "
                '(kind must be "attr" iff obj is not None)'
            )


@dataclass
class VolitionPoint:
    """A `posit` site: the proactive sibling of a `ResumableFault`. The
    author marks a hole with an `intent`; the brain decides it by
    synthesizing code, run in a namespace built from the live frame plus the
    `given` context, whose result is the value (a literal is the trivial
    case). Unlike `ResumableFault`, this is *intentional* -- nothing broke;
    the program asked the brain to fill a hole it can't derive on its own.

    `context` and `local_vars` are repr() snapshots (like `FrameSnapshot`),
    not live objects -- provenance/observability only. The live namespace
    used to actually evaluate the brain's code is built separately by the
    engine (`ophis/substrate/volition.py`), from the real frame + context.

    `shapes` is different in kind from `context`/`local_vars`: not a repr()
    of a VALUE but a rendering of that value's programmatic SHAPE (a
    dataclass's fields+types, a class's `__init__` signature, a callable's
    `inspect.signature` -- see `ophis/introspect.py`), one entry per
    `given` context name. The engine computes it from the live context
    (which it still has -- this module never does) at the same moment it
    computes `context`'s reprs, so a brain deciding this point can see the
    real API surface (what fields/methods actually exist) instead of only a
    truncated repr of current values -- the fix for a model hallucinating a
    method that was never defined (see `ophis/brains/llm.py`'s
    `POSIT_SYSTEM`). `contract`, unlike `context`, is passed through here
    LIVE (not reprd) -- see below -- so its shape is instead described
    on-demand by whoever reads `point.contract` (`LLMBrain.decide`), not
    precomputed into a field.

    `rejections` is the history of this one resolution: one `(code, reason)`
    pair for each earlier attempt whose code the engine refused, oldest first.
    It is empty on the first attempt. The engine asks the same brain again
    after a rejection, and without this the brain would be asked the same
    question with nothing to tell it what was wrong with its last answer.

    Field order matches the brief's `VolitionPoint(intent, qualname, context,
    contract=None)` exactly -- `contract` is positional slot 4. `local_vars`,
    `shapes` and `rejections` are appended last (also defaulted), in ADDITION
    order, so a positional 4th/5th/6th argument can never silently bind to the
    wrong field.
    """

    intent: str
    qualname: str
    context: dict[str, str] = field(default_factory=dict)
    contract: object = None  # a type, a predicate callable, or None
    local_vars: dict[str, str] = field(default_factory=dict)
    shapes: dict[str, str] = field(default_factory=dict)  # name -> its programmatic shape
    rejections: tuple[tuple[str, str], ...] = ()  # (code, why it was refused), oldest first


def capture_exception(exc: BaseException, app_root: str) -> ExceptionEvent:
    tb = exc.__traceback__
    target = tb
    while tb is not None:  # keep the innermost frame whose file matches app_root
        if app_root in tb.tb_frame.f_code.co_filename:
            target = tb
        tb = tb.tb_next
    frame, code, lineno = target.tb_frame, target.tb_frame.f_code, target.tb_lineno
    try:
        source = inspect.getsource(code)
    except OSError:
        source = "<source unavailable>"
    return ExceptionEvent(
        exc_type=type(exc).__name__,
        exc_message=str(exc),
        traceback_str="".join(traceback.format_exception(exc)),
        frame=FrameSnapshot(
            qualname=code.co_qualname,
            module=frame.f_globals.get("__name__", "?"),
            filename=code.co_filename,
            lineno=lineno,
            source=source,
            local_vars={k: repr(v)[:MAX_REPR] for k, v in frame.f_locals.items()},
        ),
    )
