# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""The loop's transcript budget must fit the model's real context window.

Motivating gap: the default budget was 32,000 tokens while Gemma was loaded
with an 8,192-token window, so eviction could never fire before the window
overflowed. A model that declares `context_window` gets a budget derived from
it; an explicit `budget_tokens` still wins.
"""
from ophis.harness.loop import run
from ophis.harness.model import FinalAnswer, ScriptedModel, ToolCall
from ophis.harness.tools import Tool, ToolRegistry

from test.test_ophis.support import OphisTestCase


class WindowedModel(ScriptedModel):
    context_window = 800   # tokens; ~4 chars per token in the loop's counter

    def __init__(self, steps):
        super().__init__(steps)
        self.seen = []

    def step(self, messages, tool_specs):
        self.seen.append(messages)
        return super().step(messages, tool_specs)


def _reg():
    reg = ToolRegistry()
    reg.register(Tool("blob", "a big result", {"type": "object", "properties": {}}, lambda: "x" * 1200))
    return reg


def _steps():
    return [ToolCall("blob", {})] * 4 + [FinalAnswer("done")]


def _tool_messages(messages):
    return [m for m in messages if m.get("role") == "tool"]


class CountingModel(WindowedModel):
    """A model that counts its own tokens (as the real model adapter does).
    Everything is one token here, so nothing can ever exceed the budget."""

    def count_tokens(self, s):
        return 1


class LoopBudgetTests(OphisTestCase):
    def test_budget_follows_the_model_context_window(self):
        # Four 1200-char tool results (~300 tokens each) cannot all fit in a budget
        # derived from an 800-token window, so the final step sees fewer than four.
        model = WindowedModel(_steps())
        result = run("investigate", _reg(), model)
        self.assertEqual(result.answer, "done")
        self.assertLess(len(_tool_messages(model.seen[-1])), 4)

    def test_explicit_budget_still_wins_over_the_window(self):
        model = WindowedModel(_steps())
        run("investigate", _reg(), model, budget_tokens=32000)
        self.assertEqual(len(_tool_messages(model.seen[-1])), 4)

    def test_a_model_with_its_own_counter_is_measured_by_it(self):
        # Under the four-chars-per-token estimate these four results would be evicted
        # (see the test above); measured by the model's counter they all fit.
        model = CountingModel(_steps())
        run("investigate", _reg(), model)
        self.assertEqual(len(_tool_messages(model.seen[-1])), 4)

    def test_a_real_counter_earns_a_larger_budget_than_the_estimate(self):
        from ophis.harness.loop import _budget_for
        estimated = _budget_for(WindowedModel([]), None)
        counted = _budget_for(CountingModel([]), None)
        self.assertEqual(estimated, 800 * 5 // 8)
        self.assertEqual(counted, 800 // 2)          # the floor: half the window, above the estimate
        class Big(CountingModel):
            context_window = 16384
        self.assertEqual(_budget_for(Big([]), None), 16384 - 1024)
