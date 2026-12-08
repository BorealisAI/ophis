# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# LICENSE file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
from ophis import runtime

from test.test_ophis.support import OphisTestCase


class RuntimeTests(OphisTestCase):
    def test_use_model_sets_the_runtime_model(self):
        sentinel = object()
        runtime.use_model(sentinel)
        try:
            self.assertIs(runtime.get_model(), sentinel)
        finally:
            runtime.reset_model()

    def test_the_documented_example_of_another_model_runs(self):
        """Doc/ophis/models.md shows a program that puts its own model in place
        of the default; that program is run here as it is printed there."""
        import os, re, subprocess, sys, sysconfig
        from pathlib import Path
        if not sysconfig.is_python_build():
            self.skipTest("needs the source tree")
        page = (Path(sysconfig.get_config_var("srcdir")) / "Doc" / "ophis"
                / "models.md").read_text(encoding="utf-8")
        section = page.split("\n## Another model altogether\n", 1)[1] \
                      .split("\n## ", 1)[0]
        # The block ends at a fence that starts a line; the fence inside the
        # stand-in's answer is in the middle of one.
        block = re.search(r"(?ms)^```python\n(.*?)^```$", section).group(1)
        env = {k: v for k, v in os.environ.items() if not k.startswith("OPHIS_")}
        out = subprocess.run([sys.executable, "-B", "-c", block],
                             capture_output=True, text=True, timeout=120, env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout, "3\n")
        self.assertIn("prints `3`", section)

    def test_flag_reads_env(self):
        self.setenv("OPHIS_THING", "1")
        self.assertIs(runtime.flag("THING"), True)
        self.setenv("OPHIS_THING", "off")
        self.assertIs(runtime.flag("THING"), False)
        self.delenv("OPHIS_THING", raising=False)
        self.assertIs(runtime.flag("THING"), False)
        self.assertIs(runtime.flag("THING", default=True), True)

    def test_overriding_wins_over_env_and_restores(self):
        self.setenv("OPHIS_THING", "0")
        self.assertIs(runtime.flag("THING"), False)
        with runtime.overriding("THING", True):
            self.assertIs(runtime.flag("THING"), True)
        self.assertIs(runtime.flag("THING"), False)  # restored after the block
