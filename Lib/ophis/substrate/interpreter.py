# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Bridges the fork's resume hook to the Brain: a failing name/attribute
lookup becomes a ResumableFault, the brain answers or declines, and the
interpreter resumes with the answer (or raises the original error).

Only meaningful under the Ophis CPython fork (cpython/python.exe), whose
sys._ophis_set_resolve_hook API this wraps -- see tests/test_resume_capi.py
and tests/test_resume_sites.py for the raw hook contract. Importing this
module on stock CPython is always safe; only install() touches the fork-only
API, and raises a clear error there instead of silently no-op'ing.
"""
from __future__ import annotations

import sys

from ophis.events import MAX_REPR, ResumableFault


def _safe_repr(value: object) -> str:
    """repr() truncated like the rest of the codebase's local_vars snapshots,
    but tolerant of a __repr__ that itself raises -- a bad repr must not
    become the caller's exception in place of the actual fault."""
    try:
        return repr(value)[:MAX_REPR]
    except Exception:
        return "<unreprable>"


class ResumableSubstrate:
    """Installs/uninstalls the resume hook, context-manager friendly.

    A brain lacking `observe_resumable` (or one whose call raises, or whose
    fault can't even be built -- e.g. an unreprable local) declines every
    fault -- decline (return None, letting the original error raise) is
    always the safety default, never a crash of the interpreter.
    """

    def __init__(self, brain) -> None:
        self.brain = brain
        self._installed = False
        self._previous_hook = None

    def install(self) -> None:
        set_hook = getattr(sys, "_ophis_set_resolve_hook", None)
        get_hook = getattr(sys, "_ophis_get_resolve_hook", None)
        if set_hook is None or get_hook is None:
            raise RuntimeError(
                "sys._ophis_set_resolve_hook is unavailable -- ResumableSubstrate "
                "requires the Ophis CPython fork (cpython/python.exe), not stock Python"
            )
        self._previous_hook = get_hook()
        set_hook(self._hook)
        self._installed = True

    def uninstall(self) -> None:
        if not self._installed:
            return
        sys._ophis_set_resolve_hook(self._previous_hook)
        self._previous_hook = None
        self._installed = False

    def __enter__(self) -> "ResumableSubstrate":
        self.install()
        return self

    def __exit__(self, *exc_info) -> None:
        self.uninstall()

    def _hook(self, op_id, frame, operands, exception):
        # Everything here -- building the fault AND calling the brain -- is
        # one decline-on-error unit: any failure (an unreprable local, a
        # brain bug, whatever) must fall through to None so the original
        # NameError/AttributeError raises, never an unrelated internal one.
        try:
            # ResumableSubstrate resumes name/attribute lookups only. The
            # generalized hook also fires for subscript/binary_op/call misses
            # (e.g. os.environ.get()'s internal KeyError); decline those so a
            # name/attr resumer never intercepts unrelated control-flow errors.
            if op_id not in ("load_name", "load_global", "load_attr"):
                return None
            if op_id == "load_attr":
                obj, name = operands[0], operands[1]
                kind = "attr"
            else:
                name, obj, kind = operands[0], None, "name"
            fault = ResumableFault(
                name=name,
                qualname=frame.f_code.co_qualname,
                kind=kind,
                local_vars={k: _safe_repr(v) for k, v in frame.f_locals.items()},
                obj=obj,
            )
            observe = getattr(self.brain, "observe_resumable", None)
            if observe is None:
                return None
            answer = observe(fault)
            # New convention: a 1-tuple (value,) resolves; None declines.
            return (answer,) if answer is not None else None
        except Exception:
            return None
