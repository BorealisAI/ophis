# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
import sys
import types

from ophis.brains.base import NoAction, ProposePatch
from ophis.supervisor import supervise

from test.test_ophis.support import OphisTestCase

GOOD_PATCH = "def flaky():\n    return 42\n"


def _make_app(name: str) -> types.ModuleType:
    mod = types.ModuleType(name)
    exec(
        compile(
            "def flaky():\n    return 1 + None\n\ndef run():\n    return flaky()\n",
            f"<{name}>",
            "exec",
        ),
        mod.__dict__,
    )
    sys.modules[name] = mod
    return mod


class ScriptedBrain:
    """Returns canned actions; records what it saw."""

    name = "scripted"

    def __init__(self, actions):
        self.actions = list(actions)
        self.seen = []

    def observe(self, event):
        self.seen.append(event)
        return self.actions.pop(0)

    def narrate(self, context):
        return context


class CrashingBrain:
    """observe() raises immediately, every time."""

    name = "crashing"

    def observe(self, event):
        raise RuntimeError("brain blew up")

    def narrate(self, context):
        return context


class PatchThenCrashBrain:
    """First observe() returns a patch that doesn't fix the bug; second observe() raises."""

    name = "patch-then-crash"

    def __init__(self, patch):
        self.patch = patch
        self.calls = 0

    def observe(self, event):
        self.calls += 1
        if self.calls == 1:
            return self.patch
        raise RuntimeError("crashed on second look")

    def narrate(self, context):
        return context


class SupervisorTests(OphisTestCase):
    def test_supervisor_heals_with_good_patch(self):
        mod = _make_app("sup_app1")
        brain = ScriptedBrain([ProposePatch("sup_app1", "flaky", GOOD_PATCH, "scripted")])
        report = supervise(mod.run, brain, app_root="sup_app1")
        self.assertTrue(report.healed)
        self.assertEqual(report.result, 42)
        self.assertEqual(report.attempts, 1)
        self.assertIsNone(report.error)
        self.assertEqual(len(report.patch_ids), 1)
        self.assertEqual(brain.seen[0].exc_type, "TypeError")

    def test_supervisor_rolls_back_after_exhausted_attempts(self):
        mod = _make_app("sup_app2")
        bad = ProposePatch("sup_app2", "flaky", "def flaky():\n    return 1 + None\n", "still broken")
        brain = ScriptedBrain([bad, bad])
        report = supervise(mod.run, brain, app_root="sup_app2", max_attempts=2)
        self.assertFalse(report.healed)
        self.assertIsNotNone(report.error)
        # watch gate: failed patches were rolled back
        self.assertTrue(all(not r.applied for r in report.store.history()))

    def test_supervisor_respects_brain_decline(self):
        mod = _make_app("sup_app3")
        brain = ScriptedBrain([NoAction("out of my depth")])
        report = supervise(mod.run, brain, app_root="sup_app3")
        self.assertFalse(report.healed)
        self.assertIn("declined", report.error)

    def test_supervisor_respects_confirm_veto(self):
        mod = _make_app("sup_app4")
        brain = ScriptedBrain([ProposePatch("sup_app4", "flaky", GOOD_PATCH, "scripted")])
        report = supervise(mod.run, brain, app_root="sup_app4", confirm=lambda a: False)
        self.assertFalse(report.healed)
        self.assertIn("vetoed", report.error)

    def test_gate_failure_burns_attempt_then_heals(self):
        mod = _make_app("sup_app5")
        # First ProposePatch has syntactically invalid new_source
        invalid_patch = ProposePatch("sup_app5", "flaky", "def flaky(:\n", "syntax error")
        brain = ScriptedBrain([invalid_patch, ProposePatch("sup_app5", "flaky", GOOD_PATCH, "scripted")])
        report = supervise(mod.run, brain, app_root="sup_app5")
        self.assertTrue(report.healed)
        self.assertEqual(report.result, 42)
        self.assertEqual(report.gate_failures, 1)
        self.assertEqual(report.attempts, 2)
        self.assertEqual(len(brain.seen), 2)

    def test_patch_error_on_apply_counts_as_gate_failure(self):
        mod = _make_app("sup_app6")
        # First ProposePatch targets a qualname that doesn't exist (passes gates but fails at apply time)
        missing_qualname_patch = ProposePatch("sup_app6", "no_such_fn", "def no_such_fn():\n    return 42\n", "target missing")
        brain = ScriptedBrain([missing_qualname_patch, ProposePatch("sup_app6", "flaky", GOOD_PATCH, "scripted")])
        report = supervise(mod.run, brain, app_root="sup_app6")
        self.assertTrue(report.healed)
        self.assertEqual(report.result, 42)
        self.assertEqual(report.gate_failures, 1)

    def test_supervisor_survives_brain_crash_on_first_observe(self):
        mod = _make_app("sup_app7")
        brain = CrashingBrain()
        report = supervise(mod.run, brain, app_root="sup_app7")
        self.assertFalse(report.healed)
        self.assertEqual(report.error, "brain crashed: RuntimeError: brain blew up")
        self.assertEqual(report.patch_ids, [])
        self.assertTrue(all(not r.applied for r in report.store.history()))

    def test_supervisor_rolls_back_all_patches_when_brain_crashes_after_partial_healing(self):
        mod = _make_app("sup_app8")
        still_broken = ProposePatch("sup_app8", "flaky", "def flaky():\n    return 1 + None\n", "still broken")
        brain = PatchThenCrashBrain(still_broken)
        report = supervise(mod.run, brain, app_root="sup_app8", max_attempts=3)
        self.assertFalse(report.healed)
        self.assertIn("brain crashed", report.error)
        self.assertEqual(len(report.patch_ids), 1)  # the first (non-fixing) patch was applied
        self.assertTrue(all(not r.applied for r in report.store.history()))
