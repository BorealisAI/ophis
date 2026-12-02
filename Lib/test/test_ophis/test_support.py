# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""The OphisTestCase helpers restore what they change."""
import os
import sys
import types
import unittest

from test.support.os_helper import EnvironmentVarGuard

from ophis.substrate import volition

from test.test_ophis.support import OphisTestCase, requires_models


class SupportTests(OphisTestCase):
    def make_case(self, body):
        class Inner(OphisTestCase):
            def runTest(self):
                body(self)
        return Inner

    def run_body(self, body):
        result = unittest.TestResult()
        self.make_case(body)().run(result)
        self.assertEqual(result.errors, [])
        self.assertEqual(result.failures, [])

    def test_volition_is_reset_before_and_after(self):
        calls = []
        self.setattr(volition, "uninstall", lambda: calls.append(1))
        self.run_body(lambda case: None)
        self.assertEqual(len(calls), 2)

    def test_tmp_path_exists_then_is_removed(self):
        seen = []
        def body(case):
            seen.append(case.tmp_path)
            self.assertIs(case.tmp_path, seen[0])
            self.assertTrue(case.tmp_path.is_dir())
        self.run_body(body)
        self.assertFalse(seen[0].exists())

    def test_setattr_object_and_dotted_restore(self):
        ns = types.SimpleNamespace(a=1)
        def body(case):
            case.setattr(ns, "a", 2)
            case.setattr(ns, "b", 3, raising=False)
            case.setattr("os.sep_for_test", 5, raising=False)
            self.assertEqual((ns.a, ns.b, os.sep_for_test), (2, 3, 5))
        self.run_body(body)
        self.assertEqual(ns.a, 1)
        self.assertFalse(hasattr(ns, "b"))
        self.assertFalse(hasattr(os, "sep_for_test"))

    def test_setattr_missing_attribute_raises(self):
        ns = types.SimpleNamespace()
        with self.assertRaises(AttributeError):
            self.setattr(ns, "nope", 1)

    def test_delattr_restores(self):
        ns = types.SimpleNamespace(a=1)
        def body(case):
            case.delattr(ns, "a")
            case.delattr(ns, "gone", raising=False)
            self.assertFalse(hasattr(ns, "a"))
        self.run_body(body)
        self.assertEqual(ns.a, 1)
        with self.assertRaises(AttributeError):
            self.delattr(ns, "gone")

    def test_setitem_and_delitem_restore(self):
        d = {"a": 1}
        def body(case):
            case.setitem(d, "a", 2)
            case.setitem(d, "b", 3)
            self.assertEqual(d, {"a": 2, "b": 3})
            case.delitem(d, "a")
            case.delitem(d, "zzz", raising=False)
            self.assertEqual(d, {"b": 3})
        self.run_body(body)
        self.assertEqual(d, {"a": 1})
        with self.assertRaises(KeyError):
            self.delitem(d, "zzz")

    def test_setenv_and_delenv_restore(self):
        with EnvironmentVarGuard() as env:
            env["OPHIS_T_KEEP"] = "keep"
            env.unset("OPHIS_T_NEW")
            def body(case):
                case.setenv("OPHIS_T_KEEP", "changed")
                case.setenv("OPHIS_T_NEW", 7)
                self.assertEqual(os.environ["OPHIS_T_NEW"], "7")
                case.delenv("OPHIS_T_KEEP")
                self.assertNotIn("OPHIS_T_KEEP", os.environ)
                case.delenv("OPHIS_T_NEVER_SET", raising=False)
            self.run_body(body)
            self.assertEqual(os.environ["OPHIS_T_KEEP"], "keep")
            self.assertNotIn("OPHIS_T_NEW", os.environ)
            with self.assertRaises(KeyError):
                self.delenv("OPHIS_T_NEVER_SET")

    def test_chdir_restores(self):
        before = os.getcwd()
        def body(case):
            case.chdir(case.tmp_path)
            self.assertEqual(os.path.realpath(os.getcwd()), str(case.tmp_path))
        self.run_body(body)
        self.assertEqual(os.getcwd(), before)

    def test_syspath_prepend_restores(self):
        before = sys.path[:]
        def body(case):
            case.syspath_prepend(case.tmp_path)
            self.assertEqual(sys.path[0], str(case.tmp_path))
        self.run_body(body)
        self.assertEqual(sys.path, before)

    def test_requires_models_follows_the_environment(self):
        def skipped():
            def probe(): pass
            return getattr(requires_models(probe), "__unittest_skip__", False)
        with EnvironmentVarGuard() as env:
            env.unset("OPHIS_TEST_MODELS")
            self.assertTrue(skipped())
            env["OPHIS_TEST_MODELS"] = "0"
            self.assertTrue(skipped())
            env["OPHIS_TEST_MODELS"] = "1"
            self.assertFalse(skipped())


if __name__ == "__main__":
    unittest.main()
