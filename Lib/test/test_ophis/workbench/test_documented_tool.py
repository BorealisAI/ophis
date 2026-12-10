# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# LICENSE file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""The operator's tool printed in Tools/ophis/README.md, run as a reader would
run it: copied out of the page, started in one process, with the `app.py` of
the top-level README started under -X ophis_workbench in another."""
import os
import subprocess
import sys
import sysconfig
import textwrap
import time
import unittest
from pathlib import Path

from test.test_ophis.support import OphisTestCase, requires_workbench

needs_fork = unittest.skipUnless(hasattr(sys, "_ophis_set_resolve_hook"), "requires the Ophis fork")


def block(text, first_line):
    """The indented block of a page that starts with `first_line`, dedented."""
    lines = text.split("\n")
    start = next(i for i, line in enumerate(lines) if line.strip() == first_line)
    indent = len(lines[start]) - len(lines[start].lstrip())
    end = start
    while end < len(lines) and (not lines[end].strip() or len(lines[end]) - len(lines[end].lstrip()) >= indent):
        end += 1
    return textwrap.dedent("\n".join(lines[start:end])).strip() + "\n"


@needs_fork
@requires_workbench
class DocumentedToolTests(OphisTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        fork = Path(sysconfig.get_config_var("srcdir")).resolve()
        cls.tool = block((fork / "Tools/ophis/README.md").read_text(encoding="utf-8"), "# tool.py")
        readme = (fork / "README.rst").read_text(encoding="utf-8")
        workbench = readme.split("\nThe workbench\n~~~", 1)[1]
        cls.app = block(workbench, "# app.py")
        # What the README says the tool printed.
        cls.printed = block(workbench.split("the tool printed::", 1)[1],
                            "parked: failure in total line 7").splitlines()

    def run_pair(self, directory):
        from ophis.workbench.channel import default_socket_path
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "tool.py").write_text(self.tool)
        (directory / "app.py").write_text(self.app)
        env = {k: v for k, v in os.environ.items() if not k.startswith("OPHIS_")}
        tool = subprocess.Popen([sys.executable, "tool.py"], cwd=directory, env=env, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
        self.addCleanup(tool.kill)
        sock = default_socket_path(os.path.realpath(directory))
        self.addCleanup(lambda: os.path.exists(sock) and os.unlink(sock))
        deadline = time.monotonic() + 30
        while not os.path.exists(sock) and tool.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        app = subprocess.run([sys.executable, "-X", "ophis_workbench", "app.py"], cwd=directory, env=env,
                             capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        try:
            out, err = tool.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            tool.kill()
            out, err = tool.communicate()
        return app, out, err

    def check(self, directory):
        app, out, err = self.run_pair(directory)
        self.assertEqual(app.stdout.strip(), "9", app.stderr + err)
        self.assertEqual(app.returncode, 0, app.stderr)
        self.assertEqual(out.splitlines(), self.printed, err)
        self.assertEqual(self.printed[1:], ["item is 'kiwi'", "amount is 3"])

    def test_the_tool_answers_for_the_readme_program(self):
        self.check(self.tmp_path / "p")

    def test_it_also_meets_the_program_when_the_folder_path_is_long(self):
        # `.ophis/workbench.sock` under this folder is too long for a Unix
        # socket, so the program looks in the temporary directory instead.
        deep = self.tmp_path / ("d" * 60) / ("e" * 60)
        self.assertGreater(len(os.fsencode(str(deep / ".ophis" / "workbench.sock"))), 107)
        self.check(deep)
