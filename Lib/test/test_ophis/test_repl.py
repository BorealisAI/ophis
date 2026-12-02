# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
from ophis.brains.rule import RuleBrain
from ophis.repl import ReplContext, dispatch
from ophis.substrate.mutation import PatchStore
from ophis.substrate.sensing import Sensor
from test.test_ophis import _pipeline as pipeline

from test.test_ophis.support import OphisTestCase


class EchoBrain:
    name = "echo"

    def observe(self, event):
        from ophis.brains.base import NoAction

        return NoAction("echo brain never patches")

    def narrate(self, context):
        return f"NARRATED<{len(context)} chars>"


def _ctx(brain=None):
    return ReplContext(
        module=pipeline, entry="main", brain=brain or EchoBrain(),
        sensor=Sensor(app_root="test_ophis"), store=PatchStore(), last_report=None,
    )


class ReplTests(OphisTestCase):
    def test_run_executes_entry_and_reports(self):
        out = dispatch("run", _ctx())
        self.assertIn("144.5", out)

    def test_stats_shows_call_counts(self):
        ctx = _ctx()
        dispatch("run", ctx)
        out = dispatch("stats", ctx)
        self.assertIn("total", out)
        self.assertIn("Call counts", out)

    def test_why_narrates_through_brain(self):
        ctx = _ctx()
        dispatch("run", ctx)
        self.assertTrue(dispatch("why", ctx).startswith("NARRATED<"))

    def test_ask_passes_question_to_brain(self):
        ctx = _ctx()
        out = dispatch("ask what is going on?", ctx)
        self.assertTrue(out.startswith("NARRATED<"))

    def test_unknown_command_shows_help(self):
        self.assertIn("commands", dispatch("wat", _ctx()).lower())

    def test_history_and_rollback_roundtrip(self):
        ctx = _ctx()
        rec = ctx.store.apply("test.test_ophis._pipeline", "total", "def total(order):\n    return 0.0\n")
        self.assertIn("total", dispatch("history", ctx))
        self.assertIn("rolled back", dispatch(f"rollback {rec.patch_id}", ctx))
        self.assertEqual(pipeline.main(), 144.5)  # behavior restored

    def test_rollback_invalid_id_returns_friendly_message(self):
        ctx = _ctx()
        out = dispatch("rollback 999", ctx)
        self.assertTrue("no such patch" in out.lower() or "invalid" in out.lower())

    def test_rollback_non_integer_arg_returns_friendly_message(self):
        ctx = _ctx()
        out = dispatch("rollback abc", ctx)
        self.assertTrue("invalid" in out.lower() or "not a valid" in out.lower())

        out_missing = dispatch("rollback", ctx)
        self.assertTrue("usage" in out_missing.lower() or "invalid" in out_missing.lower())
