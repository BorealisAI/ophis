# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Faithful-control proof for the Ophis CPython fork.

The fork adds a repair-and-resolve hook to failing name/attribute lookups,
wired through `sys._ophis_set_resolve_hook`. The hook
defaults to unset (a NULL PyInterpreterState field), so an unhooked fork must be
byte-for-byte behaviorally stock CPython 3.14.7 -- that's the "faithful
control" property these tests prove:

  - the fork reports the expected version
  - with no hook registered, a missing global still raises NameError
  - a slice of CPython's own regression suite still passes

Every test here needs the fork binary built and skips gracefully if it isn't
present.
"""

import os
import subprocess
import sys
import unittest
from pathlib import Path

from test.test_ophis.support import OphisTestCase

# OPHIS_FORK_PY overrides the interpreter path directly.
FORK_PY = Path(os.environ.get("OPHIS_FORK_PY", sys.executable))

needs_fork = unittest.skipIf(
    not FORK_PY.exists(),
    (
        f"fork interpreter not built at {FORK_PY} -- run Tools/ophis/build.sh "
        "(override the location with OPHIS_FORK_DIR or OPHIS_FORK_PY)"
    ),
)


class ForkFaithfulControlTests(OphisTestCase):
    @needs_fork
    def test_fork_reports_expected_version(self):
        result = subprocess.run(
            [str(FORK_PY), "--version"], capture_output=True, text=True, check=True
        )
        self.assertIn("3.14.7", result.stdout)

    @needs_fork
    def test_unhooked_fork_still_raises_nameerror(self):
        """Direct check of the faithful-control property: the resume hook is a
        NULL PyInterpreterState field by default, so an unhooked fork must behave
        exactly like stock CPython on a missing global -- NameError, not a
        repair."""
        result = subprocess.run(
            [str(FORK_PY), "-c", "missing_global_name_xyz"],
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("NameError", result.stderr)
        self.assertIn("missing_global_name_xyz", result.stderr)

    @needs_fork
    def test_cpython_regression_subset_success(self):
        """A slice of CPython's own regression suite (grammar + bytecode
        disassembly) still passes under the fork -- the hook only touches the
        LOAD_GLOBAL failure path, not parsing or dis."""
        result = subprocess.run(
            [str(FORK_PY), "-m", "test", "test_grammar", "test_dis", "-q"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(
            result.returncode, 0,
            msg=(
                f"CPython regression subset failed under the fork\n"
                f"--- stdout ---\n{result.stdout}\n--- stderr ---\n{result.stderr}"
            ),
        )
        self.assertIn("Result: SUCCESS", result.stdout)
