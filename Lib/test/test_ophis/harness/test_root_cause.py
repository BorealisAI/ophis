# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
from ophis.harness.apps.root_cause import diagnose
from ophis.harness.model import ScriptedModel, ToolCall, FinalAnswer

from test.test_ophis.support import OphisTestCase


def compute_tax_rate(region):
    return {"US": 0.07}.get(region)  # None for unknown region


def finalize(subtotal, tax_rate):
    return subtotal * (1 + tax_rate)


def process_order(order):
    return finalize(order["subtotal"], compute_tax_rate(order["region"]))


class RootCauseTests(OphisTestCase):
    def test_diagnose_investigates_frames_then_reports_root_cause(self):
        try:
            process_order({"region": "APAC", "subtotal": 100})
        except Exception as e:
            exc = e

        model = ScriptedModel([
            ToolCall("walk_stack", {}),
            ToolCall("get_source", {"qualname": "compute_tax_rate"}),
            FinalAnswer("Root cause: compute_tax_rate returns None for unknown regions."),
        ])
        report = diagnose(exc, model=model)
        self.assertIn("compute_tax_rate", report)
        # the scripted investigation actually ran the tools
        self.assertEqual(len(model.calls), 3)
