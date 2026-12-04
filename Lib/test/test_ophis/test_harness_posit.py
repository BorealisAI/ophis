# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# LICENSE file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""HarnessPositBrain resolves a posit by running the harness with a scripted
model. Exercises the engine's bind_scope hook and the investigate-then-resolve
path on stock Python via the _resolve_volition seam (no fork, no weights)."""
import sys

from ophis.harness.apps.posit_brain import HarnessPositBrain
from ophis.harness.model import FinalAnswer, ScriptedModel, ToolCall
from ophis.substrate import volition

from test.test_ophis.support import OphisTestCase


class Widget:
    def __init__(self, size):
        self.size = size


def _frame():
    return sys._getframe()


class HarnessPositTests(OphisTestCase):
    def test_harness_posit_brain_investigates_then_resolves(self):
        # The model reads the class source, then writes code to construct it.
        model = ScriptedModel([
            ToolCall("get_source", {"name": "Widget"}),
            FinalAnswer("```python\nresult = Widget(5)\n```"),
        ])
        volition.install(HarnessPositBrain(model))
        try:
            value = volition._resolve_volition("a widget of size 5", _frame(), [], contract=Widget)
        finally:
            volition.uninstall()

        self.assertIsInstance(value, Widget)
        self.assertEqual(value.size, 5)
        # It investigated (a get_source turn plus the answer turn) before resolving.
        self.assertGreaterEqual(len(model.calls), 2)

    def test_get_source_tool_reads_a_class_in_scope(self):
        brain = HarnessPositBrain(ScriptedModel([]))
        brain.bind_scope({"Widget": Widget}, contract=Widget)

        class _Point:  # minimal stand-in for a VolitionPoint
            intent = "x"
            shapes = {"Widget": "class Widget"}
            context = {}

        tools = {t.name: t for t in brain._tools(_Point())}
        result = tools["get_source"].call({"name": "Widget"})
        self.assertTrue(result.ok)
        self.assertIn("class Widget", result.content)
        brain.unbind_scope()

    def test_the_goal_tells_the_model_of_an_earlier_rejected_answer(self):
        from ophis.events import VolitionPoint
        brain = HarnessPositBrain(ScriptedModel([]))
        first = brain._goal(VolitionPoint(intent="a widget", qualname="f"))
        self.assertNotIn("rejected", first.lower())
        again = brain._goal(VolitionPoint(
            intent="a widget", qualname="f",
            rejections=(("Widget(size='big')", "the contract check returned false for it"),)))
        self.assertIn("Widget(size='big')", again)
        self.assertIn("the contract check returned false for it", again)
