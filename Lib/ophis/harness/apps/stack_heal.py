# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Stack-aware, harness-based self-healing.

On a crash, this runs in two phases. First the harness investigates across
frames to identify the function where the bug should be fixed, which may differ
from where the error was raised. Then a one-shot call rewrites that function.
The fix is applied in memory, verified by re-running the entry point, and, if
OPHIS_PERSIST is on, persisted to source.

The two phases play to what the model is good at: multi-turn tool investigation
for finding the cause, and one-shot code generation for writing the fix.
Combining both in a single loop made the model exhaust its turns investigating
without producing code.

`stack_aware_heal(entry, model=...)` returns a HealReport.
"""
from __future__ import annotations

import inspect
import traceback
from dataclasses import dataclass, field

from ophis import runtime
from ophis.brains.llm import extract_code_block
from ophis.harness.app import Application, run_app
from ophis.harness.model import Model
from ophis.harness.scope import RunScope
from ophis.harness.sensors import make_sensor_tools
from ophis.harness.tools import ToolRegistry
from ophis.heal.persist import persist_heals
from ophis.substrate.mutation import PatchError, PatchStore

_INVESTIGATE_GOAL = (
    "A crash occurred. Identify the single function where the bug should be FIXED, which may "
    "be a different function than where the error was raised. Investigate with the tools: read "
    "the failing frame's locals, walk the stack, and read the source of the functions involved. "
    "Call one tool per step. Your final answer must name that one function and explain briefly "
    "why the fix belongs there."
)

_FIX_SYSTEM = (
    "You fix Python functions. Reply with ONLY one fenced ```python code block containing the "
    "complete corrected function definition. No prose, no explanation."
)


@dataclass
class HealReport:
    healed: bool
    result: object = None
    target: str | None = None
    new_source: str | None = None
    persisted: list = field(default_factory=list)
    error: str | None = None
    diagnosis: str = ""


@dataclass
class _Frame:
    qualname: str
    module: str
    filename: str
    lineno: int
    source: str


@dataclass
class _Event:
    frame: _Frame
    exc_type: str
    exc_message: str


@dataclass
class _PersistReport:
    healed: bool
    events: list
    store: object


def _frames_from_tb(tb) -> list:
    frames = []
    while tb is not None:
        frames.append(tb.tb_frame)
        tb = tb.tb_next
    return list(reversed(frames))  # crash frame first, callers after


def _candidate_functions(frames) -> dict:
    """Module-level functions reachable from the crash frame's globals, keyed by
    name. These are the functions the fix could belong to."""
    out = {}
    for f in frames:
        for name, obj in f.f_globals.items():
            if inspect.isfunction(obj) and getattr(obj, "__module__", None):
                out.setdefault(name, obj)
    return out


def _investigate(exc, model, frames) -> str:
    scope = RunScope(frames)
    registry = ToolRegistry()
    for tool in make_sensor_tools(scope):
        registry.register(tool)
    header = f"{type(exc).__name__}: {exc}\n" + "".join(traceback.format_tb(exc.__traceback__))[-1200:]
    app = Application(goal=f"{_INVESTIGATE_GOAL}\n\nThe exception and traceback:\n{header}",
                      registry=registry, read_result=lambda result: result.answer or "")
    return run_app(app, model)


def _pick_target(diagnosis: str, candidates: dict) -> str | None:
    """Pick the candidate function named latest in the diagnosis. Diagnoses tend
    to conclude with where the fix belongs, so the last-mentioned candidate is
    the target."""
    best, best_idx = None, -1
    for name in candidates:
        idx = diagnosis.rfind(name)
        if idx > best_idx:
            best, best_idx = name, idx
    return best


def _propose_fix(model, exc, funcname, source, diagnosis) -> str | None:
    user = (
        f"A crash occurred: {type(exc).__name__}: {exc}\n\n"
        f"Diagnosis:\n{diagnosis}\n\n"
        f"The function to fix is `{funcname}`. Its current source:\n"
        f"```python\n{source}\n```\n\n"
        f"Rewrite `{funcname}` to fix the bug. Reply with only the fenced code block."
    )
    reply = model.chat([{"role": "system", "content": _FIX_SYSTEM},
                        {"role": "user", "content": user}])
    return extract_code_block(reply)


def stack_aware_heal(entry, *, model: Model | None = None, root: str = ".", persist: bool | None = None) -> HealReport:
    model = model or runtime.get_model()
    try:
        return HealReport(healed=False, result=entry(), error="no exception raised")
    except Exception as e:
        exc = e

    frames = _frames_from_tb(exc.__traceback__)
    candidates = _candidate_functions(frames)

    # Phase 1: investigate and identify the causing function.
    diagnosis = _investigate(exc, model, frames)
    funcname = _pick_target(diagnosis, candidates)
    if funcname is None:
        return HealReport(healed=False, error="could not identify a target function", diagnosis=diagnosis)

    func_obj = candidates[funcname]
    module = func_obj.__module__
    try:
        original_source = inspect.getsource(func_obj)
        filename = inspect.getfile(func_obj)
    except (OSError, TypeError):
        original_source, filename = "", None

    # Phase 2: one-shot rewrite of that function.
    code = _propose_fix(model, exc, funcname, original_source, diagnosis)
    if not code:
        return HealReport(healed=False, target=f"{module}.{funcname}",
                          error="no fix code produced", diagnosis=diagnosis)

    store = PatchStore()
    try:
        store.apply(module, funcname, code)
    except PatchError as pe:
        return HealReport(healed=False, target=f"{module}.{funcname}",
                          error=f"patch failed: {pe}", diagnosis=diagnosis)

    try:
        result = entry()  # verify by re-run
    except Exception as e2:
        return HealReport(healed=False, target=f"{module}.{funcname}",
                          error=f"re-run still failed: {type(e2).__name__}: {e2}", diagnosis=diagnosis)

    persist_report = _PersistReport(
        healed=True,
        events=[_Event(_Frame(funcname, module, filename or "", 0, original_source),
                       type(exc).__name__, str(exc))],
        store=store,
    )
    persist_result = persist_heals(persist_report, root=root, enabled=persist)
    return HealReport(healed=True, result=result, target=f"{module}.{funcname}",
                      new_source=code, persisted=persist_result.persisted, diagnosis=diagnosis)
