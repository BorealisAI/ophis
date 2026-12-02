# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
import platform
import subprocess
import sys
import unittest

import ophis


class VersionTests(unittest.TestCase):
    def test_ophis_version_is_on_sys_implementation(self):
        self.assertEqual(sys.implementation.ophis_version, ophis.__version__)
        self.assertEqual(ophis.__version__, "0.7.0")

    def test_sys_version_names_ophis_and_keeps_the_python_version_first(self):
        self.assertTrue(sys.version.startswith("3.14.7 (ophis-0.7.0"), sys.version)

    def test_numeric_version_and_implementation_name_are_unchanged(self):
        self.assertEqual(sys.version_info[:3], (3, 14, 7))
        self.assertEqual(platform.python_version(), "3.14.7")
        self.assertEqual(sys.implementation.name, "cpython")

    def test_cache_tag_is_distinct_from_stock_python(self):
        self.assertEqual(sys.implementation.cache_tag, "cpython-314-ophis")

    def test_dash_V_prints_python_version_then_ophis(self):
        out = subprocess.run([sys.executable, "-V"], capture_output=True, text=True).stdout
        self.assertEqual(out.strip(), "Python 3.14.7 (Ophis 0.7.0)")

    def test_platform_can_still_parse_sys_version(self):
        self.assertEqual(platform.python_implementation(), "CPython")
        self.assertIn("ophis-0.7.0", platform.python_build()[0])


if __name__ == "__main__":
    unittest.main()
