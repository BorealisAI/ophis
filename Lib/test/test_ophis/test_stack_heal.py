# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Stack-aware healing with a scripted model: the crash is in one function but
the fix is applied to the causing function, and the heal is verified by re-run.
No weights, no source persistence (persist=False)."""
from ophis.harness.apps.stack_heal import stack_aware_heal
from ophis.harness.model import FinalAnswer, ScriptedModel, ToolCall

from test.test_ophis.support import OphisTestCase


def _compute_rate(region):
    return {"US": 0.07}.get(region)  # None for an unknown region


def _finalize(subtotal, rate):
    return subtotal * (1 + rate)  # crashes on None


def _process(order):
    return _finalize(order["subtotal"], _compute_rate(order["region"]))


class StackHealTests(OphisTestCase):
    def setUp(self):
        super().setUp()
        # A successful heal hot-swaps _compute_rate's code in memory; undo it so
        # tests do not leak the patch into one another.
        original = _compute_rate.__code__
        self.addCleanup(setattr, _compute_rate, "__code__", original)

    def test_stack_aware_heal_fixes_the_causing_function_not_the_crash_site(self):
        # Phase 1 investigation names _compute_rate; phase 2 (.chat) returns the fix.
        model = ScriptedModel(
            [ToolCall("walk_stack", {}),
             FinalAnswer("The symptom is in _finalize, but the fix belongs in _compute_rate, "
                         "which returns None for an unknown region.")],
            chat_reply="```python\ndef _compute_rate(region):\n    return {'US': 0.07}.get(region, 0.0)\n```",
        )

        report = stack_aware_heal(
            lambda: _process({"region": "APAC", "subtotal": 100}),
            model=model, persist=False,
        )

        self.assertTrue(report.healed)
        self.assertTrue(report.target.endswith("_compute_rate"))   # the cause, not _finalize (the crash site)
        self.assertEqual(report.result, 100.0)                     # 100 * (1 + 0.0)
        self.assertEqual(_compute_rate("APAC"), 0.0)               # the fix is live

    def test_stack_aware_heal_reports_when_no_function_is_identified(self):
        model = ScriptedModel([FinalAnswer("I could not determine anything.")], chat_reply="")
        report = stack_aware_heal(
            lambda: _process({"region": "APAC", "subtotal": 100}),
            model=model, persist=False,
        )
        self.assertFalse(report.healed)
        self.assertIn("could not identify", report.error)
