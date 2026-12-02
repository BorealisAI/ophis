# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
import ast

from ophis.brains.base import NoAction, ProposePatch
from ophis.brains.rule import RuleBrain
from ophis.events import ExceptionEvent, FrameSnapshot, VolitionPoint

from test.test_ophis.support import OphisTestCase


def _event(source: str, qualname: str = "f", module: str = "m") -> ExceptionEvent:
    return ExceptionEvent(
        exc_type="ValueError",
        exc_message="boom",
        traceback_str="Traceback...",
        frame=FrameSnapshot(qualname, module, "f.py", 2, source, {"x": "1"}),
    )


class RuleBrainTests(OphisTestCase):
    def test_rule_brain_declines_every_posit(self):
        point = VolitionPoint(intent="a fair rate", qualname="f", context={}, local_vars={"x": "1"})
        self.assertIsNone(RuleBrain().decide(point))

    def test_rule_brain_wraps_body_in_fallback(self):
        action = RuleBrain().observe(_event("def f(x):\n    return 1 / x\n"))
        self.assertIsInstance(action, ProposePatch)
        self.assertEqual(action.qualname, "f")
        self.assertEqual(action.module, "m")
        tree = ast.parse(action.new_source)  # patch must be valid Python
        self.assertIsInstance(tree.body[0].body[0], ast.Try)

    def test_rule_brain_declines_unparseable_source(self):
        action = RuleBrain().observe(_event("<source unavailable>"))
        self.assertIsInstance(action, NoAction)

    def test_rule_brain_narrates_deterministically(self):
        text = RuleBrain().narrate("calls: 3")
        self.assertIn("calls: 3", text)

    def test_rule_brain_preserves_docstring(self):
        source = 'def f(x):\n    """keep me"""\n    return 1 / x\n'
        action = RuleBrain().observe(_event(source))
        self.assertIsInstance(action, ProposePatch)

        # Execute the patched source and verify __doc__ is preserved
        namespace = {}
        exec(action.new_source, namespace)
        self.assertEqual(namespace["f"].__doc__, "keep me")

        # Verify the Try wrap is still present
        tree = ast.parse(action.new_source)
        self.assertIsInstance(tree.body[0].body[1], ast.Try)
