# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""smart-errors: on an exception, the harness investigates the live frames
with sensor tools and explains what happened in plain language."""
from __future__ import annotations

import os
import sys
import traceback
from contextlib import contextmanager
from types import TracebackType

from ophis import runtime
from ophis.harness.app import Application, run_app
from ophis.harness.model import Model
from ophis.harness.scope import RunScope
from ophis.harness.sensors import make_sensor_tools
from ophis.harness.tools import ToolRegistry

_GOAL = ("Explain this crash in plain language: what happened and the most likely cause. "
         "Investigate FIRST with the tools (read the failing frame's locals, walk the stack, "
         "read source). Call exactly ONE tool per step and wait for its real result before the "
         "next step -- never write out several tool calls at once, and never imagine or invent a "
         "tool's output. Only once the real tool results show you enough, give your final "
         "plain-language answer. Be concrete; do not speculate beyond what the tools showed.")


def _frames_from_tb(tb: TracebackType | None) -> list:
    frames = []
    while tb is not None:
        frames.append(tb.tb_frame)
        tb = tb.tb_next
    return list(reversed(frames))  # crash frame first


def explain_exception(exc: BaseException, *, model: Model | None = None, memory=None) -> str:
    model = model or runtime.get_model()
    scope = RunScope(_frames_from_tb(exc.__traceback__))
    registry = ToolRegistry()
    for tool in make_sensor_tools(scope):
        registry.register(tool)
    header = f"{type(exc).__name__}: {exc}\n" + "".join(traceback.format_tb(exc.__traceback__))[-1000:]
    app = Application(goal=f"{_GOAL}\n\nThe exception:\n{header}", registry=registry,
                      read_result=lambda result: result.answer or "(no explanation produced)")
    return run_app(app, model, memory)


class SmartError(Exception):
    """An exception enriched with a plain-language explanation from the harness.

    Raised by `smart_boundary`, which wraps any exception that escapes a block.
    You catch it the way you would any exception, and read `.explanation` for
    the plain-language account and `.original` for the underlying exception:

        try:
            with smart_boundary(model):
                risky()
        except SmartError as e:
            print(e.explanation)   # the harness explanation
            print(e.original)      # the original KeyError / TypeError / ...

    The explanation is computed lazily, on first access, from the original
    exception's live frames (kept alive by the reference this holds). Catching a
    SmartError is therefore cheap; you only pay the model cost if you ask for
    the explanation.
    """

    def __init__(self, original: BaseException, model: Model | None = None, memory=None) -> None:
        super().__init__(str(original))
        self.original = original
        self._model = model  # None -> the runtime model, resolved when explanation is read
        self._memory = memory
        self._explanation: str | None = None

    @property
    def explanation(self) -> str:
        if self._explanation is None:
            self._explanation = explain_exception(self.original, model=self._model, memory=self._memory)
        return self._explanation


@contextmanager
def smart_boundary(model: Model | None = None, *, memory=None):
    """Wrap a block so any exception that escapes it is re-raised as a
    SmartError you can catch. Works for any exception type, since it catches
    Exception. A SmartError that is already smart passes through unchanged. The
    model defaults to the runtime model."""
    try:
        yield
    except SmartError:
        raise
    except Exception as e:
        raise SmartError(e, model, memory) from e


def install_excepthook(model: Model | None = None, *, exit_after: bool = True) -> None:
    """Replace sys.excepthook so an uncaught exception is explained by the
    harness. The model defaults to the runtime model, resolved when the hook
    fires. By default the hook exits the process immediately after printing,
    which skips interpreter finalization; this avoids a noisy teardown from the
    model backend's __del__ during shutdown. Pass exit_after=False to keep
    normal termination."""
    def hook(exc_type, exc, tb):
        traceback.print_exception(exc_type, exc, tb)
        print("\n--- ophis smart-error ---")
        print(explain_exception(exc, model=model))
        sys.stdout.flush()
        if exit_after:
            os._exit(1)
    sys.excepthook = hook


def enable_from_env(model: Model | None = None) -> bool:
    """Install the excepthook if the OPHIS_SMART_ERRORS flag is set. Call once
    at startup. Returns whether it was installed."""
    if runtime.flag("SMART_ERRORS"):
        install_excepthook(model)
        return True
    return False
