# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
from ophis.brains.base import ProposePatch
from ophis.substrate.gates import run_gates

from test.test_ophis.support import OphisTestCase


def _patch(source: str, qualname: str = "f", module: str = "json") -> ProposePatch:
    # module="json" — any importable stdlib module works as a globals donor
    return ProposePatch(module=module, qualname=qualname, new_source=source, rationale="t")


class GatesTests(OphisTestCase):
    def test_syntax_gate_rejects_bad_python(self):
        result = run_gates(_patch("def f(:\n"))
        self.assertFalse(result.passed)
        self.assertEqual(result.gate, "syntax")

    def test_shape_gate_rejects_wrong_name(self):
        result = run_gates(_patch("def other():\n    return 1\n"))
        self.assertFalse(result.passed)
        self.assertEqual(result.gate, "shape")
        # also assert good patch still passes
        result = run_gates(_patch("def f():\n    return 1\n"))
        self.assertTrue(result.passed)
        self.assertEqual(result.gate, "")

    def test_shape_gate_rejects_nested_def(self):
        # nested def should not satisfy shape gate even if name matches
        result = run_gates(_patch("def other():\n    def f():\n        return 1\n"))
        self.assertFalse(result.passed)
        self.assertEqual(result.gate, "shape")

    def test_shadow_exec_gate_rejects_definition_errors(self):
        result = run_gates(_patch("@no_such_decorator\ndef f():\n    return 1\n"))
        self.assertFalse(result.passed)
        self.assertEqual(result.gate, "shadow-exec")

    def test_good_patch_passes_all_gates(self):
        result = run_gates(_patch("def f():\n    return 1\n"))
        self.assertTrue(result.passed)
        self.assertEqual(result.gate, "")

    def test_shadow_exec_isolation_prevents_module_pollution(self):
        # patch that rebinds a module-level name should pass gates but not affect live module
        import json
        original_x = getattr(json, "X", None)

        # if json.X doesn't exist, create a test module with X
        if original_x is None:
            import sys
            from types import ModuleType
            test_mod = ModuleType("test_module_with_x")
            test_mod.X = 1
            sys.modules["test_module_with_x"] = test_mod

            result = run_gates(_patch("X = 99\ndef f():\n    return 1\n", module="test_module_with_x"))
            self.assertTrue(result.passed)
            self.assertEqual(test_mod.X, 1)  # live module X not affected
        else:
            # json module has X already, use it
            json.X = 1
            result = run_gates(_patch("X = 99\ndef f():\n    return 1\n"))
            self.assertTrue(result.passed)
            self.assertEqual(json.X, 1)  # live module X not affected
