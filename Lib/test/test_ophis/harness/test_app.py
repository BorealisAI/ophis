# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
from ophis.harness.tools import Tool, ToolRegistry
from ophis.harness.model import ScriptedModel, ToolCall, FinalAnswer
from ophis.harness.app import Application, run_app

from test.test_ophis.support import OphisTestCase


class AppTests(OphisTestCase):
    def test_run_app_runs_the_loop_and_applies_the_result_reader(self):
        reg = ToolRegistry()
        reg.register(Tool("noop", "noop", {"type": "object", "properties": {}}, lambda: "ok"))
        app = Application(goal="do it", registry=reg,
                          read_result=lambda result: {"answer": result.answer, "turns": result.turns})
        model = ScriptedModel([ToolCall("noop", {}), FinalAnswer("finished")])
        out = run_app(app, model)
        self.assertEqual(out, {"answer": "finished", "turns": 2})
