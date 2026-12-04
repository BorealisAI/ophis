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

    def test_the_readme_example_of_another_model_runs(self):
        """The README shows a program that puts its own model in place of the
        default; that program is run here as it is printed there."""
        import os, re, subprocess, sys, sysconfig, textwrap
        from pathlib import Path
        if not sysconfig.is_python_build():
            self.skipTest("needs the source tree")
        readme = (Path(sysconfig.get_config_var("srcdir")) / "README.rst").read_text(encoding="utf-8")
        section = readme.split("\nUsing another model\n---", 1)[1].split("\n\nInstall\n---", 1)[0]
        block = re.search(r"\.\. code-block:: python\n\n((?:   .*\n|\n)+)", section).group(1)
        env = {k: v for k, v in os.environ.items() if not k.startswith("OPHIS_")}
        out = subprocess.run([sys.executable, "-B", "-c", textwrap.dedent(block)],
                             capture_output=True, text=True, timeout=120, env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout, "3\n")
        self.assertIn("prints ``3``", section)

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
