# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""python -m ophis.workbench run, and what `import ophis` does with and without the flag."""
import os
import subprocess
import sys

from test.test_ophis.support import OphisTestCase


class MainTests(OphisTestCase):
    def _env(self, **extra):
        env = {**os.environ, **extra}
        for name in ("OPHIS_WORKBENCH", "OPHIS_DISABLE_WORKBENCH", "OPHIS_WORKBENCH_SOCKET"):
            if name not in extra:
                env.pop(name, None)
        return env

    def _python(self, *args, env=None, cwd=None, timeout=60):
        return subprocess.run([sys.executable, *args], cwd=cwd or self.tmp_path, capture_output=True, text=True,
                              env=env if env is not None else self._env(), timeout=timeout, stdin=subprocess.DEVNULL)

    def test_a_bare_invocation_prints_usage(self):
        r = self._python("-m", "ophis.workbench")
        self.assertEqual(r.returncode, 2)
        self.assertIn("run script.py", r.stderr)

    def test_the_old_subcommands_are_gone(self):
        for cmd in ("connect", "status"):
            r = self._python("-m", "ophis.workbench", cmd)
            self.assertEqual(r.returncode, 2, cmd)

    def test_run_installs_the_hooks_and_runs_the_script(self):
        script = self.tmp_path / "app.py"
        script.write_text("import sys\n"
                          "print('HOOK', sys.breakpointhook.__module__, sys.argv[1:])\n")
        r = self._python("-m", "ophis.workbench", "run", str(script), "a", "b")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("HOOK ophis.workbench.entry ['a', 'b']", r.stdout)

    def test_run_fixes_the_socket_path_before_the_script_changes_directory(self):
        script = self.tmp_path / "app.py"
        script.write_text("import os, ophis.workbench.channel as c\n"
                          "os.chdir('/')\n"
                          "print('PATH', c.socket_path())\n")
        r = self._python("-m", "ophis.workbench", "run", str(script))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"PATH {self.tmp_path / '.ophis' / 'workbench.sock'}", r.stdout)

    def test_run_puts_the_scripts_directory_first_on_sys_path(self):
        script_dir = self.tmp_path / "proj"
        script_dir.mkdir()
        (script_dir / "helper.py").write_text("VALUE = 7\n")
        (script_dir / "app.py").write_text("import helper\nprint('HELPER', helper.VALUE)\n")
        other_cwd = self.tmp_path / "elsewhere"
        other_cwd.mkdir()
        r = self._python("-m", "ophis.workbench", "run", str(script_dir / "app.py"), cwd=other_cwd)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("HELPER 7", r.stdout)

    def test_importing_ophis_without_the_flag_never_imports_the_workbench(self):
        r = self._python("-c", "import ophis, sys; print('ophis.workbench' in sys.modules)")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "False")

    def test_importing_ophis_with_the_flag_installs_the_hooks_and_starts_nothing(self):
        r = self._python("-c",
                         "import ophis, sys, threading, os\n"
                         "print(sys.breakpointhook.__module__, threading.active_count(), os.listdir('.'))\n",
                         env=self._env(OPHIS_WORKBENCH="1"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.startswith("ophis.workbench.entry 1 "), r.stdout)
        self.assertNotIn(".ophis", r.stdout)       # no directory, no discovery file, no socket
