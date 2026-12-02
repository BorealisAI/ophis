# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
from ophis.harness.model import ScriptedModel, ToolCall, FinalAnswer
import sys

from ophis import runtime

from ophis.harness.apps.smart_errors import (
    SmartError, enable_from_env, explain_exception, smart_boundary,
)

from test.test_ophis.support import OphisTestCase


def _boom():
    secret = 41  # a real local the model can read via a tool
    raise ValueError("kaboom")


class SmartErrorsTests(OphisTestCase):
    def test_explain_exception_investigates_then_explains(self):
        try:
            _boom()
        except ValueError as e:
            exc = e
        # scripted: read the failing frame's locals, then explain
        model = ScriptedModel([ToolCall("read_locals", {"frame_index": 0}),
                               FinalAnswer("ValueError in _boom; local secret=41 was in scope.")])
        text = explain_exception(exc, model=model)
        self.assertIn("ValueError", text)
        self.assertIn("secret", text)

    def test_smart_boundary_wraps_any_exception_as_smarterror_with_lazy_explanation(self):
        model = ScriptedModel([FinalAnswer("It failed because the value was None.")])
        with self.assertRaises(SmartError) as cm:
            with smart_boundary(model):
                raise ValueError("boom")

        err = cm.exception
        self.assertIsInstance(err.original, ValueError)
        self.assertEqual(str(err.original), "boom")
        # the model is only consulted when the explanation is accessed
        self.assertEqual(model.calls, [])
        self.assertIn("value was None", err.explanation)
        self.assertTrue(model.calls)  # now it was consulted

    def test_smart_boundary_passes_a_clean_block_through(self):
        model = ScriptedModel([])  # never consulted
        with smart_boundary(model):
            value = 1 + 1
        self.assertEqual(value, 2)

    def test_enable_from_env_installs_the_hook_only_when_the_flag_is_set(self):
        # The flag is the interpreter's startup switch (sys._ophis_config); a
        # scoped override stands in for it here.
        original = sys.excepthook
        try:
            with runtime.overriding("SMART_ERRORS", False):
                self.assertIs(enable_from_env(ScriptedModel([])), False)
            self.assertIs(sys.excepthook, original)

            with runtime.overriding("SMART_ERRORS", True):
                self.assertIs(enable_from_env(ScriptedModel([])), True)
            self.assertIsNot(sys.excepthook, original)
        finally:
            sys.excepthook = original
