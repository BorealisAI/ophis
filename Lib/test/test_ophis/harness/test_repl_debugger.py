# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
import sys
from ophis.harness.model import ScriptedModel, ToolCall, FinalAnswer
from ophis.harness.apps.repl_debugger import answer_question, stack_from

from test.test_ophis.support import OphisTestCase


def _scene():
    balance = -5  # the thing we'll ask about
    return sys._getframe()


class ReplDebuggerTests(OphisTestCase):
    def test_stack_from_captures_frame_and_its_callers_innermost_first(self):
        def inner():
            return sys._getframe()

        def outer():
            return inner()

        frames = stack_from(outer())
        self.assertEqual([f.f_code.co_name for f in frames[:2]], ["inner", "outer"])

    def test_answer_question_investigates_live_frames(self):
        frame = _scene()
        model = ScriptedModel([ToolCall("read_locals", {"frame_index": 0}),
                               FinalAnswer("balance is -5, which is negative.")])
        text = answer_question("is the balance negative?", [frame], model=model)
        self.assertIn("-5", text)
        self.assertIn("negative", text)
