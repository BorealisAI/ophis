# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
import os
import subprocess
import sys
from pathlib import Path

import ophis

from test.test_ophis.support import OphisTestCase


class StdlibPackageTests(OphisTestCase):
    def test_ophis_is_the_stdlib_copy(self):
        self.assertTrue(
            Path(ophis.__file__).resolve().is_relative_to(Path(os.__file__).resolve().parent)
        )

    def test_ophis_is_a_stdlib_module_name(self):
        self.assertIn("ophis", sys.stdlib_module_names)

    def test_every_module_imports_without_site_packages(self):
        code = (
            "import importlib, pkgutil, ophis\n"
            "names = [m.name for m in pkgutil.walk_packages(ophis.__path__, 'ophis.')]\n"
            # --without-ophis-workbench leaves a stub that refuses to import.
            "try:\n"
            "    import ophis.workbench\n"
            "except ImportError:\n"
            "    names.remove('ophis.workbench')\n"
            "for n in names:\n"
            "    importlib.import_module(n)\n"
            "print(len(names))\n"
        )
        r = subprocess.run([sys.executable, "-S", "-c", code], cwd=self.tmp_path,
                           env={}, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertGreaterEqual(int(r.stdout.strip().splitlines()[-1]), 40)

    def test_import_from_foreign_cwd_with_clean_env(self):
        env = {"PATH": os.environ.get("PATH", "")}
        r = subprocess.run([sys.executable, "-c", "import ophis; print(ophis.__version__)"],
                           cwd=self.tmp_path, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertEqual(r.stdout.strip(), "0.7.0")
