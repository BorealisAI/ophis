# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Root-cause investigation across frames.

The crash surfaces in one function but originates in another. This app runs
the harness with a goal that asks for the place the bug should be fixed (the
cause), not only the place the error was raised (the symptom). It reuses the
sensor tools: the model walks the live stack, reads the calling frames'
locals, and reads the source of the functions involved.

`diagnose(exc, model)` returns the model's plain-text root-cause report.
"""
from __future__ import annotations

import traceback
from types import TracebackType

from ophis import runtime
from ophis.harness.app import Application, run_app
from ophis.harness.model import Model
from ophis.harness.scope import RunScope
from ophis.harness.sensors import make_sensor_tools
from ophis.harness.tools import ToolRegistry

_GOAL = (
    "A crash occurred. Find the ROOT CAUSE: the place in the code where the bug should "
    "be fixed, which may be a different function than where the error was raised. "
    "Investigate with the tools before answering: read the failing frame's locals, walk "
    "the stack to the calling frames and read their locals, and read the source of the "
    "functions involved. Separate the symptom (where it crashed) from the cause (where a "
    "wrong value first came from). Call one tool per step and wait for its result. Your "
    "final answer must name the function where the fix belongs and explain why."
)


def _frames_from_tb(tb: TracebackType | None) -> list:
    frames = []
    while tb is not None:
        frames.append(tb.tb_frame)
        tb = tb.tb_next
    return list(reversed(frames))  # crash frame first, callers after


def diagnose(exc: BaseException, *, model: Model | None = None) -> str:
    model = model or runtime.get_model()
    scope = RunScope(_frames_from_tb(exc.__traceback__))
    registry = ToolRegistry()
    for tool in make_sensor_tools(scope):
        registry.register(tool)
    header = f"{type(exc).__name__}: {exc}\n" + "".join(traceback.format_tb(exc.__traceback__))[-1200:]
    app = Application(goal=f"{_GOAL}\n\nThe exception and traceback:\n{header}", registry=registry,
                      read_result=lambda result: result.answer or "(no root-cause report produced)")
    return run_app(app, model)
