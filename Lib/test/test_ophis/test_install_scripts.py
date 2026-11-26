"""The install tooling's shell scripts, run as subprocesses.

Each script runs under a minimal environment (PATH made of the test's fake
directories plus /usr/bin:/bin, a temporary HOME), never the developer's, and
with stub executables standing in for brew, git and the like.  Only
`build.sh --print-config` is exercised for the build script: a real run would
reconfigure and rebuild the tree."""
import os
import stat
import subprocess
import sysconfig
import unittest
from pathlib import Path

from test.test_ophis.support import OphisTestCase


@unittest.skipUnless(sysconfig.is_python_build(),
                     "the install scripts are only in a source tree, "
                     "and this Python is not running from one")
class ScriptTestCase(OphisTestCase):
    def setUp(self):
        super().setUp()
        self.fork = Path(sysconfig.get_config_var("srcdir")).resolve()
        self._fake_count = 0

    def scripts_dir(self):
        return self.fork / "Tools" / "ophis"

    def fake_bin(self, name, script):
        """Write an executable stub `name` containing `script` into a fresh
        per-test directory and return that directory (for `path_dirs`)."""
        self._fake_count += 1
        directory = self.tmp_path / f"fakebin{self._fake_count}"
        directory.mkdir()
        stub = directory / name
        stub.write_text(script)
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        return directory

    def run_script(self, script_name, *args, env=None, path_dirs=(), stdin=None):
        home = self.tmp_path / "home"
        home.mkdir(exist_ok=True)
        full_env = {
            "PATH": os.pathsep.join([*map(str, path_dirs), "/usr/bin", "/bin"]),
            "HOME": str(home),
        }
        full_env.update(env or {})
        return subprocess.run(
            ["sh", str(self.scripts_dir() / script_name), *args],
            env=full_env, input=stdin, capture_output=True, text=True,
            timeout=60)


class BuildScriptTests(ScriptTestCase):
    @property
    def overrides(self):
        """Environment naming openssl and xz at directories that exist."""
        o, x = self.tmp_path / "o", self.tmp_path / "x"
        o.mkdir(exist_ok=True)
        x.mkdir(exist_ok=True)
        return {"OPHIS_OPENSSL_PREFIX": str(o), "OPHIS_XZ_PREFIX": str(x)}

    def test_build_print_config_defaults(self):
        out = self.run_script("build.sh", "--print-config", env=self.overrides)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn(f"prefix={self.fork}/_install", out.stdout)
        self.assertIn(f"openssl={self.tmp_path}/o", out.stdout)
        self.assertIn(f"xz={self.tmp_path}/x", out.stdout)
        self.assertRegex(out.stdout, r"(?m)^jobs=[1-9][0-9]*$")

    def test_build_print_config_takes_prefix_and_jobs(self):
        out = self.run_script("build.sh", "--prefix", "/tmp/p", "--jobs", "3",
                              "--print-config", env=self.overrides)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("prefix=/tmp/p", out.stdout)
        self.assertIn("jobs=3", out.stdout)

    def test_build_asks_brew_for_the_library_locations(self):
        root = self.tmp_path / "cellar"
        (root / "openssl@3").mkdir(parents=True)
        (root / "xz").mkdir()
        brew = self.fake_bin("brew", '#!/bin/sh\n'
                             f'[ "$1" = "--prefix" ] && echo "{root}/$2" && exit 0\n'
                             'exit 1\n')
        out = self.run_script("build.sh", "--print-config", path_dirs=[brew])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn(f"openssl={root}/openssl@3", out.stdout)
        self.assertIn(f"xz={root}/xz", out.stdout)

    def test_build_rejects_a_brew_answer_that_is_not_installed(self):
        # `brew --prefix` prints the would-be path even for a missing formula.
        brew = self.fake_bin("brew", '#!/bin/sh\n'
                             f'echo "{self.tmp_path}/missing/$2"\n')
        out = self.run_script("build.sh", "--print-config", path_dirs=[brew])
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("brew install openssl@3 xz", out.stderr)

    def test_build_rejects_an_override_that_does_not_exist(self):
        env = {"OPHIS_OPENSSL_PREFIX": str(self.tmp_path / "nope"),
               "OPHIS_XZ_PREFIX": str(self.tmp_path)}
        out = self.run_script("build.sh", "--print-config", env=env)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("brew install openssl@3 xz", out.stderr)

    def test_build_without_brew_or_overrides_names_the_fix(self):
        out = self.run_script("build.sh", "--print-config")
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("brew install openssl@3 xz", out.stderr)

    def test_build_print_config_writes_nothing(self):
        before = sorted(p.name for p in self.fork.iterdir())
        self.run_script("build.sh", "--print-config", env=self.overrides)
        self.assertEqual(sorted(p.name for p in self.fork.iterdir()), before)

    def test_build_rejects_a_bad_job_count(self):
        out = self.run_script("build.sh", "--jobs", "many", "--print-config",
                              env=self.overrides)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("--jobs", out.stderr)


if __name__ == "__main__":
    unittest.main()
