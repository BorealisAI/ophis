# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
import sys
from ophis.harness.scope import RunScope
from ophis.harness.sensors import make_sensor_tools

from test.test_ophis.support import OphisTestCase


def _sample(a, b):
    x = a + b            # a real frame we can introspect
    return sys._getframe()


def _tools_by_name(scope):
    return {t.name: t for t in make_sensor_tools(scope)}


class SensorsTests(OphisTestCase):
    def test_walk_stack_lists_frames_top_first(self):
        frame = _sample(2, 3)
        scope = RunScope([frame])
        tools = _tools_by_name(scope)
        r = tools["walk_stack"].call({})
        self.assertTrue(r.ok)
        self.assertTrue(r.content[0]["qualname"].endswith("_sample"))
        self.assertIn("file", r.content[0])
        self.assertIn("lineno", r.content[0])

    def test_read_locals_returns_frame_locals_as_reprs(self):
        frame = _sample(2, 3)
        scope = RunScope([frame])
        tools = _tools_by_name(scope)
        r = tools["read_locals"].call({"frame_index": 0})
        self.assertTrue(r.ok)
        self.assertEqual(r.content["a"], "2")
        self.assertEqual(r.content["b"], "3")
        self.assertEqual(r.content["x"], "5")

    def test_get_source_returns_a_functions_source(self):
        scope = RunScope([_sample(1, 1)])
        r = _tools_by_name(scope)["get_source"].call({"qualname": "test_sensors._sample"})
        self.assertTrue(r.ok)
        self.assertIn("def _sample", r.content)

    def test_inspect_object_reports_type_and_fields(self):
        scope = RunScope([_sample(1, 1)])
        oid = scope.register_object({"k": 1})
        r = _tools_by_name(scope)["inspect_object"].call({"object_id": oid})
        self.assertTrue(r.ok)
        self.assertEqual(r.content["type"], "dict")

    def test_run_check_evaluates_a_readonly_expression_against_a_frame(self):
        frame = _sample(4, 5)
        scope = RunScope([frame])
        r = _tools_by_name(scope)["run_check"].call({"frame_index": 0, "expr": "a * b"})
        self.assertTrue(r.ok)
        self.assertEqual(r.content, "20")

    def test_run_check_rejects_dunder_access(self):
        scope = RunScope([_sample(1, 1)])
        r = _tools_by_name(scope)["run_check"].call({"frame_index": 0, "expr": "().__class__"})
        self.assertIs(r.ok, False)
