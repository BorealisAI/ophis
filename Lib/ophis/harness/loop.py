# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""The agent controller: a bounded, code-governed turn loop. The loop owns
control flow; the model supplies one judgment per turn (a tool call or the
final answer)."""
from __future__ import annotations

from dataclasses import dataclass

from ophis.harness.context import assemble
from ophis.harness.memory import Memory
from ophis.harness.model import FinalAnswer, Model, ToolCall
from ophis.harness.tools import ToolRegistry


@dataclass
class Result:
    answer: str | None
    turns: int
    transcript: list[dict]
    stopped_reason: str  # "final" | "concluded" | "max_turns"


DEFAULT_BUDGET_TOKENS = 32000


REPLY_HEADROOM_TOKENS = 1024   # the reply (up to 768 tokens) plus chat-template framing


def _counter_for(model: Model):
    """The model's own token counter (`count_tokens`, from its tokenizer) when
    it has one; None selects the context assembler's four-chars-per-token
    estimate."""
    return getattr(model, "count_tokens", None)


def _budget_for(model: Model, budget_tokens: int | None) -> int:
    """The transcript budget. An explicit value wins. Otherwise a model that
    declares its `context_window` (tokens) gets a budget derived from it: with
    a real token counter, the window minus reply headroom (never below half the
    window); with only the four-chars-per-token estimate, five eighths of the
    window, since the estimate under-counts JSON. A model with no declared
    window keeps the historical default."""
    if budget_tokens is not None:
        return budget_tokens
    window = getattr(model, "context_window", None)
    if window:
        window = int(window)
        if _counter_for(model) is not None:
            return max(window // 2, window - REPLY_HEADROOM_TOKENS)
        return window * 5 // 8
    return DEFAULT_BUDGET_TOKENS


def run(goal: str, registry: ToolRegistry, model: Model, memory: Memory | None = None, *,
        max_turns: int = 12, budget_tokens: int | None = None) -> Result:
    budget_tokens = _budget_for(model, budget_tokens)
    # Recall recent notes (not filtered by the full goal string, which never
    # matches a stored note as a substring).
    memory_notes = memory.recall() if memory is not None else []
    transcript: list[dict] = []

    turn = 0
    for turn in range(1, max_turns + 1):
        messages = assemble(goal, registry.specs(), transcript, memory_notes,
                            budget_tokens=budget_tokens, count_tokens=_counter_for(model))
        step = model.step(messages, registry.specs())

        if isinstance(step, FinalAnswer):
            return Result(step.text, turn, transcript, "final")

        assert isinstance(step, ToolCall)
        result = registry.call(step.name, step.args)
        # Structured turns (not pre-formatted strings): each Model adapter
        # renders this history in its OWN native format, so a structured-tool
        # model sees its prior calls and doesn't loop (see model._to_chat_messages).
        transcript.append({"role": "assistant", "tool_call": {"name": step.name, "args": step.args}})
        transcript.append({"role": "tool", "name": step.name, "ok": result.ok,
                           "content": result.content if result.ok else result.error})

    # Out of turns without a final answer -> force one from what was gathered,
    # so the run always produces something instead of silently timing out.
    step = _forced_step(goal, transcript, memory_notes, model, budget_tokens)
    if isinstance(step, FinalAnswer):
        return Result(step.text, turn, transcript, "concluded")
    # The model still tried a tool call on the no-tools turn. The answer is a
    # non-None note rather than nothing, and the reason records the timeout.
    note = f"(no direct answer produced; the investigation ended trying to call {step.name})"
    return Result(note, turn, transcript, "max_turns")


def _forced_step(goal: str, transcript: list[dict], memory_notes: list[str],
                 model: Model, budget_tokens: int):
    """One final NO-TOOLS turn: the model is asked to answer from what it
    already gathered. Returns the raw ModelStep for run() to interpret."""
    wrap = (goal + "\n\nYou are out of investigation steps. Do NOT call any tool. "
            "Give your best final answer NOW, based only on what the tool results above showed.")
    messages = assemble(wrap, [], transcript, memory_notes,
                        budget_tokens=budget_tokens, count_tokens=_counter_for(model))
    return model.step(messages, [])   # empty tool_specs -> no tools -> answer in text
