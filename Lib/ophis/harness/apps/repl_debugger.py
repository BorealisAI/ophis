# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""repl-debugger: ask a question about the running process; the harness
investigates the given live frames with sensor tools and answers. A debugger
you talk to."""
from __future__ import annotations

import sys

from ophis import runtime
from ophis.harness.app import Application, run_app
from ophis.harness.memory import Memory
from ophis.harness.model import Model
from ophis.harness.scope import RunScope
from ophis.harness.sensors import make_sensor_tools
from ophis.harness.tools import ToolRegistry

_GOAL = ("Answer the user's question about the running program by investigating live state "
         "with the tools before answering. Be concrete and cite what you read.")


def answer_question(question: str, frames: list, *, model: Model | None = None, memory: Memory | None = None) -> str:
    model = model or runtime.get_model()
    scope = RunScope(frames)
    registry = ToolRegistry()
    for tool in make_sensor_tools(scope):
        registry.register(tool)
    app = Application(goal=f"{_GOAL}\n\nQuestion: {question}", registry=registry,
                      read_result=lambda result: result.answer or "(no answer produced)")
    return run_app(app, model, memory)


def stack_from(frame) -> list:
    """The live frame and all its callers, innermost first."""
    frames = []
    while frame is not None:
        frames.append(frame)
        frame = frame.f_back
    return frames


def repl(*, model: Model | None = None, memory: Memory | None = None) -> None:
    """Interactive conversational debugger. Captures the caller's live stack at
    the point `repl()` is called, then answers questions about it with the
    sensor tools until the user types 'exit'. One memory is reused across
    questions so earlier answers can inform later ones. The model defaults to
    the runtime model."""
    model = model or runtime.get_model()
    frames = stack_from(sys._getframe(1))  # the caller of repl()
    memory = memory or Memory()
    print("ophis repl: ask about the running process. Type 'exit' to leave.")
    while True:
        try:
            question = input("(ophis) ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if question in ("exit", "quit"):
            return
        if not question:
            continue
        answer = answer_question(question, frames, model=model, memory=memory)
        print(answer)
        memory.add(f"q:{question[:40]}", f"Asked '{question}'. Answered: {answer[:200]}")
