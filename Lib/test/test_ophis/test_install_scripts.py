# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""The install tooling's shell scripts, run as subprocesses.

Each script runs under a minimal environment (PATH made of the test's fake
directories plus /usr/bin:/bin, a temporary HOME), never the developer's, and
with stub executables standing in for brew, git and the like.  Only
`build.sh --print-config` is exercised for the build script: a real run would
reconfigure and rebuild the tree."""
import os
import re
import shlex
import signal
import stat
import subprocess
import sys
import sysconfig
import time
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

    def run_script(self, script_name, *args, env=None, path_dirs=(), stdin=None,
                   cwd=None):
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
            timeout=60, cwd=cwd)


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

    def test_build_keeps_pips_cache_out_of_the_home_directory(self):
        source = (self.scripts_dir() / "build.sh").read_text()
        installs = re.findall(r"(?m)^.*pip\S* install .*$", source)
        self.assertTrue(installs)
        for line in installs:
            with self.subTest(line=line.strip()):
                self.assertIn("--no-cache-dir", line)

    def test_a_version_bump_rebuilds_the_objects_that_include_the_version(self):
        makefile = (self.fork / "Makefile.pre.in").read_text()
        headers = re.search(r"(?ms)^PYTHON_HEADERS= \\\n(.*?)\n\n", makefile).group(1)
        self.assertIn("$(srcdir)/Include/ophis_version.h", headers)

    def test_build_rejects_a_bad_job_count(self):
        out = self.run_script("build.sh", "--jobs", "many", "--print-config",
                              env=self.overrides)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("--jobs", out.stderr)


class UninstallScriptTests(ScriptTestCase):
    TAG = "# added by ophis-install"

    def make_install(self, name="ophis", state="complete"):
        """A fake installation under tmp_path; returns its prefix."""
        prefix = self.tmp_path / name
        (prefix / "bin").mkdir(parents=True)
        (prefix / "python" / "share" / "ophis" / "models").mkdir(parents=True)
        (prefix / ".ophis-install").write_text(f"state={state}\n")
        (prefix / "bin" / "ophis").write_text("#!/bin/sh\n")
        (prefix / "bin" / "ophis-uninstall").write_text("#!/bin/sh\n")
        (prefix / "install.log").write_text("log\n")
        return prefix

    def models(self, prefix):
        return prefix / "python" / "share" / "ophis" / "models"

    def uninstall(self, *args, **kwargs):
        return self.run_script("uninstall.sh", *args, **kwargs)

    def assertRefused(self, out, reason):
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertEqual(out.stdout.splitlines()[-1],
                         f"OPHIS-UNINSTALL REFUSED reason={reason}")

    def test_refuses_a_directory_without_the_marker(self):
        prefix = self.make_install()
        (prefix / ".ophis-install").unlink()
        out = self.uninstall("--prefix", str(prefix), "--yes")
        self.assertRefused(out, "no-marker")
        self.assertTrue((prefix / "bin" / "ophis").exists())

    def test_refuses_a_marker_that_is_not_ours(self):
        prefix = self.make_install()
        (prefix / ".ophis-install").write_text("something else\n")
        out = self.uninstall("--prefix", str(prefix), "--yes")
        self.assertRefused(out, "no-marker")
        self.assertTrue((prefix / "bin" / "ophis").exists())

    def test_accepts_a_marker_left_by_an_interrupted_install(self):
        prefix = self.make_install(state="installing")
        out = self.uninstall("--prefix", str(prefix), "--yes")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertFalse(prefix.exists())

    def test_refuses_root_home_empty_and_whitespace_prefixes(self):
        home = self.tmp_path / "home"
        home.mkdir(exist_ok=True)
        (home / ".ophis-install").write_text("state=complete\n")  # even so
        (home / "keep").write_text("x")
        spaced = self.tmp_path / "a b"
        spaced.mkdir()
        (spaced / ".ophis-install").write_text("state=complete\n")
        # Prefixes outside tmp_path are only ever given with --dry-run, so a
        # refusal bug could not delete anything real.
        for bad in ("/", str(home), ""):
            with self.subTest(prefix=bad):
                out = self.uninstall("--prefix", bad, "--dry-run")
                self.assertRefused(out, "unsafe-prefix")
        for bad in (str(spaced), str(self.tmp_path / "does-not-exist")):
            with self.subTest(prefix=bad):
                out = self.uninstall("--prefix", bad, "--yes")
                self.assertRefused(out, "unsafe-prefix")
        self.assertTrue((home / "keep").exists())
        self.assertTrue(spaced.exists())

    def test_refuses_a_prefix_that_contains_the_home_directory(self):
        (self.tmp_path / ".ophis-install").write_text("state=complete\n")
        (self.tmp_path / "home").mkdir(exist_ok=True)
        out = self.uninstall("--prefix", str(self.tmp_path), "--yes")
        self.assertRefused(out, "unsafe-prefix")
        self.assertTrue((self.tmp_path / "home").exists())

    def test_refuses_the_home_directory_given_through_a_link(self):
        home = self.tmp_path / "home"
        home.mkdir(exist_ok=True)
        (home / ".ophis-install").write_text("state=complete\n")
        link = self.tmp_path / "homelink"
        link.symlink_to(home)
        out = self.uninstall("--prefix", str(link), "--yes")
        self.assertRefused(out, "unsafe-prefix")
        self.assertTrue((home / ".ophis-install").exists())

    def test_refuses_an_unknown_option(self):
        prefix = self.make_install()
        out = self.uninstall("--prefix", str(prefix), "--yes", "--wipe")
        self.assertRefused(out, "bad-usage")
        self.assertTrue(prefix.exists())

    def test_help_lists_every_option_and_removes_nothing(self):
        prefix = self.make_install()
        out = self.uninstall("--prefix", str(prefix), "--yes", "--help")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        source = (self.scripts_dir() / "uninstall.sh").read_text()
        options = set(re.findall(r"(?m)^\s*(--[a-z][a-z-]*)[ )]", source))
        self.assertGreaterEqual(len(options), 7)
        for option in options:
            with self.subTest(option=option):
                self.assertIn(option, out.stdout)
        self.assertIn("OPHIS-UNINSTALL OK prefix=<dir>", out.stdout)
        self.assertIn("OPHIS-UNINSTALL DRY-RUN prefix=<dir>", out.stdout)
        self.assertIn("OPHIS-UNINSTALL REFUSED reason=<short>", out.stdout)
        self.assertIn("OPHIS-UNINSTALL FAILED reason=<short>", out.stdout)
        self.assertTrue((prefix / "bin" / "ophis").exists())
        self.assertTrue((prefix / ".ophis-install").exists())

    def test_without_yes_and_without_a_terminal_it_does_nothing(self):
        prefix = self.make_install()
        out = self.uninstall("--prefix", str(prefix), stdin="y\n")
        self.assertRefused(out, "needs-yes")
        self.assertTrue((prefix / "bin" / "ophis").exists())

    def path_line(self, prefix):
        return f'export PATH="{prefix}/bin:$PATH" {self.TAG}'

    def test_dry_run_lists_and_removes_nothing(self):
        prefix = self.make_install()
        shell = self.tmp_path / "rc"
        shell.write_text(self.path_line(prefix) + "\n")
        out = self.uninstall("--prefix", str(prefix), "--dry-run",
                             "--shell-file", str(shell))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn(os.path.realpath(prefix), out.stdout)
        self.assertIn(str(shell), out.stdout)
        self.assertEqual(out.stdout.splitlines()[-1],
                         f"OPHIS-UNINSTALL DRY-RUN prefix={os.path.realpath(prefix)}")
        self.assertNotIn("OPHIS-UNINSTALL OK", out.stdout)
        self.assertTrue((prefix / "bin" / "ophis").exists())
        self.assertIn(self.TAG, shell.read_text())

    def test_yes_removes_the_whole_directory(self):
        prefix = self.make_install()
        out = self.uninstall("--prefix", str(prefix), "--yes")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(out.stdout.splitlines()[-1],
                         f"OPHIS-UNINSTALL OK prefix={os.path.realpath(prefix)}")
        self.assertFalse(prefix.exists())

    def test_the_prefix_defaults_to_ophis_home(self):
        prefix = self.make_install()
        out = self.uninstall("--yes", env={"OPHIS_HOME": str(prefix)})
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertFalse(prefix.exists())

    def test_the_prefix_defaults_to_the_parent_of_its_own_bin(self):
        prefix = self.make_install()
        script = prefix / "bin" / "ophis-uninstall"
        script.write_text((self.scripts_dir() / "uninstall.sh").read_text())
        home = self.tmp_path / "home"
        home.mkdir(exist_ok=True)
        out = subprocess.run(
            ["sh", str(script), "--yes"], capture_output=True, text=True,
            env={"PATH": "/usr/bin:/bin", "HOME": str(home),
                 "OPHIS_HOME": str(self.tmp_path / "elsewhere")}, timeout=60)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertFalse(prefix.exists())

    def test_a_linked_model_loses_its_link_but_the_file_stays(self):
        prefix = self.make_install()
        outside = self.tmp_path / "outside"
        outside.mkdir()
        weights = outside / "big.gguf"
        weights.write_text("weights")
        (self.models(prefix) / "big.gguf").symlink_to(weights)
        out = self.uninstall("--prefix", str(prefix), "--yes")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn(str(weights), out.stdout)
        self.assertFalse(prefix.exists())
        self.assertEqual(weights.read_text(), "weights")

    def test_a_linked_model_stays_even_when_the_link_is_the_prefix_models_dir(self):
        prefix = self.make_install()
        outside = self.tmp_path / "outside"
        outside.mkdir()
        (outside / "big.gguf").write_text("weights")
        shutil_models = self.models(prefix)
        shutil_models.rmdir()
        shutil_models.symlink_to(outside)
        out = self.uninstall("--prefix", str(prefix), "--yes", "--keep-model")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertFalse(prefix.exists())
        self.assertEqual((outside / "big.gguf").read_text(), "weights")

    def test_keep_model_moves_a_real_model_file_beside_the_prefix_and_says_where(self):
        prefix = self.make_install()
        (self.models(prefix) / "real.gguf").write_text("real")
        outside = self.tmp_path / "outside.gguf"
        outside.write_text("linked")
        (self.models(prefix) / "link.gguf").symlink_to(outside)
        out = self.uninstall("--prefix", str(prefix), "--yes", "--keep-model")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        kept = Path(os.path.realpath(prefix) + "-models-kept")
        self.assertIn(str(kept), out.stdout)
        self.assertEqual((kept / "real.gguf").read_text(), "real")
        self.assertFalse((kept / "link.gguf").exists())
        self.assertFalse(prefix.exists())
        self.assertEqual(outside.read_text(), "linked")

    def test_keep_model_refuses_rather_than_overwrite_a_kept_file(self):
        prefix = self.make_install()
        (self.models(prefix) / "real.gguf").write_text("new")
        kept = Path(os.path.realpath(prefix) + "-models-kept")
        kept.mkdir()
        (kept / "real.gguf").write_text("old")
        out = self.uninstall("--prefix", str(prefix), "--yes", "--keep-model")
        self.assertRefused(out, "keep-conflict")
        self.assertEqual((kept / "real.gguf").read_text(), "old")
        self.assertEqual((self.models(prefix) / "real.gguf").read_text(), "new")

    def test_removes_only_the_tagged_path_line_from_the_shell_file(self):
        prefix = self.make_install()
        shell = self.tmp_path / "rc"
        shell.write_bytes(
            b"# my rc\n"
            b'export PATH="$HOME/.ophis/bin:$PATH"\n'
            + self.path_line(prefix).encode() + b"\n"
            b"  indented  \t\n"
            b"# added by ophis-install is mentioned here but not at the end\n"
            b"last line without newline")
        shell.chmod(0o640)
        out = self.uninstall("--prefix", str(prefix), "--yes",
                             "--shell-file", str(shell))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(
            shell.read_bytes(),
            b"# my rc\n"
            b'export PATH="$HOME/.ophis/bin:$PATH"\n'
            b"  indented  \t\n"
            b"# added by ophis-install is mentioned here but not at the end\n"
            b"last line without newline")
        self.assertEqual(stat.S_IMODE(shell.stat().st_mode), 0o640)
        self.assertEqual([p.name for p in self.tmp_path.iterdir()
                          if "rc" in p.name], ["rc"])

    def test_the_shell_file_defaults_to_zshrc_in_home_and_may_be_missing(self):
        prefix = self.make_install()
        zshrc = self.tmp_path / "home" / ".zshrc"
        out = self.uninstall("--prefix", str(prefix), "--yes")   # no file yet
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertFalse(zshrc.exists())
        prefix = self.make_install()
        zshrc.write_text(f"keep\n{self.path_line(prefix)}\n")
        out = self.uninstall("--prefix", str(prefix), "--yes")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(zshrc.read_text(), "keep\n")

    def make_outside_models(self, directory):
        directory.mkdir(parents=True)
        (directory / "m.gguf").write_text("w")
        (directory / "m.gguf.verified").write_text("{}")
        (directory / "notes.txt").write_text("mine")
        return directory

    def test_names_but_keeps_a_model_in_OPHIS_MODELS_DIR_without_purge(self):
        prefix = self.make_install()
        models = self.make_outside_models(self.tmp_path / "elsewhere")
        out = self.uninstall("--prefix", str(prefix), "--yes",
                             env={"OPHIS_MODELS_DIR": str(models)})
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn(str(models), out.stdout)
        self.assertTrue((models / "m.gguf").exists())
        self.assertTrue((models / "m.gguf.verified").exists())

    def test_purge_removes_the_model_in_OPHIS_MODELS_DIR(self):
        prefix = self.make_install()
        models = self.make_outside_models(self.tmp_path / "elsewhere")
        out = self.uninstall("--prefix", str(prefix), "--yes", "--purge",
                             env={"OPHIS_MODELS_DIR": str(models)})
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertFalse((models / "m.gguf").exists())
        self.assertFalse((models / "m.gguf.verified").exists())
        self.assertEqual((models / "notes.txt").read_text(), "mine")
        self.assertEqual(out.stdout.splitlines()[-1],
                         f"OPHIS-UNINSTALL OK prefix={os.path.realpath(prefix)}")

    def test_purge_dry_run_removes_nothing(self):
        prefix = self.make_install()
        models = self.make_outside_models(self.tmp_path / "elsewhere")
        out = self.uninstall("--prefix", str(prefix), "--dry-run", "--purge",
                             env={"OPHIS_MODELS_DIR": str(models)})
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertTrue((models / "m.gguf").exists())

    def test_purge_also_covers_the_per_user_models_directory(self):
        home = self.tmp_path / "home"
        if sys.platform == "darwin":
            base = home / "Library" / "Application Support" / "ophis"
        else:
            base = home / ".local" / "share" / "ophis"
        user_models = self.make_outside_models(base / "models")
        prefix = self.make_install()
        out = self.uninstall("--prefix", str(prefix), "--yes")
        self.assertIn(str(user_models), out.stdout)
        self.assertTrue((user_models / "m.gguf").exists())
        prefix = self.make_install()
        out = self.uninstall("--prefix", str(prefix), "--yes", "--purge")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertFalse((user_models / "m.gguf").exists())
        self.assertFalse((user_models / "m.gguf.verified").exists())
        self.assertEqual((user_models / "notes.txt").read_text(), "mine")

    def test_a_record_less_gguf_is_named_and_survives_purge(self):
        prefix = self.make_install()
        models = self.make_outside_models(self.tmp_path / "elsewhere")
        (models / "other-tool.gguf").write_text("not ours")
        out = self.uninstall("--prefix", str(prefix), "--yes", "--purge",
                             env={"OPHIS_MODELS_DIR": str(models)})
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual((models / "other-tool.gguf").read_text(), "not ours")
        self.assertFalse((models / "m.gguf").exists())
        self.assertRegex(out.stdout, r"other-tool\.gguf.*not removed \(no Ophis record\)")

    def test_purge_does_not_split_a_file_name_that_has_a_newline(self):
        prefix = self.make_install()
        models = self.make_outside_models(self.tmp_path / "elsewhere")
        (models / "notes\nx.gguf").write_text("w")
        (models / "notes\nx.gguf.verified").write_text("{}")
        out = self.uninstall("--prefix", str(prefix), "--yes", "--purge",
                             env={"OPHIS_MODELS_DIR": str(models)})
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertFalse((models / "notes\nx.gguf").exists())
        self.assertEqual((models / "notes.txt").read_text(), "mine")
        (models / "notes").write_text("user file")      # same for a bare name
        (models / "notes\ny.gguf").write_text("w")
        (models / "notes\ny.gguf.verified").write_text("{}")
        prefix = self.make_install()
        out = self.uninstall("--prefix", str(prefix), "--yes", "--purge",
                             env={"OPHIS_MODELS_DIR": str(models)})
        self.assertEqual((models / "notes").read_text(), "user file")
        self.assertFalse((models / "notes\ny.gguf").exists())

    def test_keep_model_does_not_split_a_file_name_that_has_a_newline(self):
        prefix = self.make_install()
        models = self.models(prefix)
        (models / "a").write_text("a")
        (models / "a\nvictim.gguf").write_text("model")
        cwd = self.tmp_path / "cwd"
        cwd.mkdir()
        (cwd / "victim.gguf").write_text("users")
        out = self.uninstall("--prefix", str(prefix), "--yes", "--keep-model",
                             cwd=cwd)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual((cwd / "victim.gguf").read_text(), "users")
        kept = Path(os.path.realpath(prefix) + "-models-kept")
        self.assertEqual((kept / "a\nvictim.gguf").read_text(), "model")
        self.assertFalse(prefix.exists())

    def test_a_relative_prefix_is_resolved_before_anything_is_moved(self):
        prefix = self.make_install()
        (self.models(prefix) / "real.gguf").write_text("real")
        out = self.uninstall("--prefix", "ophis", "--yes", "--keep-model",
                             cwd=self.tmp_path)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        kept = Path(os.path.realpath(prefix) + "-models-kept")
        self.assertEqual((kept / "real.gguf").read_text(), "real")

    def test_removes_only_the_path_line_of_this_prefix(self):
        prefix = self.make_install()
        other = self.make_install("ophis2")
        shell = self.tmp_path / "rc"
        shell.write_text(f"{self.path_line(other)}\n{self.path_line(prefix)}\n")
        out = self.uninstall("--prefix", str(prefix), "--yes",
                             "--shell-file", str(shell))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(shell.read_text(), self.path_line(other) + "\n")
        self.assertTrue(other.exists())

    def test_the_path_line_is_found_under_the_given_or_the_physical_spelling(self):
        link = self.tmp_path / "linked"
        link.symlink_to(self.tmp_path / "ophis")
        for written in ("linked", "ophis"):
            with self.subTest(given="linked", written=written):
                self.make_install()
                shell = self.tmp_path / "rc"
                shell.write_text(f"keep\n{self.path_line(self.tmp_path / written)}\n")
                out = self.uninstall("--prefix", str(link), "--yes",
                                     "--shell-file", str(shell))
                self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
                self.assertIn(f"from: {shell}", out.stdout)
                self.assertEqual(shell.read_text(), "keep\n")

    def test_a_relative_prefix_is_not_resolved_through_CDPATH(self):
        decoy = self.tmp_path / "decoy"
        self.make_install("decoy/ophis")
        cwd = self.tmp_path / "cwd"
        cwd.mkdir()
        real = self.make_install("cwd/ophis")
        out = self.uninstall("--prefix", "ophis", "--dry-run", cwd=cwd,
                             env={"CDPATH": str(decoy)})
        self.assertEqual(out.stdout.splitlines()[-1],
                         f"OPHIS-UNINSTALL DRY-RUN prefix={os.path.realpath(real)}")

    def test_accepts_prefix_equals_and_dash_h(self):
        prefix = self.make_install()
        out = self.uninstall(f"--prefix={prefix}", "--dry-run")
        self.assertEqual(out.stdout.splitlines()[-1],
                         f"OPHIS-UNINSTALL DRY-RUN prefix={os.path.realpath(prefix)}")
        out = self.uninstall("-h")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("--keep-model", out.stdout)

    def assertFailedLine(self, out, reason):
        self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        self.assertEqual(out.stdout.splitlines()[-1],
                         f"OPHIS-UNINSTALL FAILED reason={reason}")

    def read_only(self, directory):
        directory.chmod(0o555)
        self.addCleanup(directory.chmod, 0o755)

    def test_a_shell_file_that_cannot_be_rewritten_ends_with_the_failed_line(self):
        prefix = self.make_install()
        rcdir = self.tmp_path / "rcdir"
        rcdir.mkdir()
        shell = rcdir / "rc"
        shell.write_text(self.path_line(prefix) + "\n")
        self.read_only(rcdir)
        out = self.uninstall("--prefix", str(prefix), "--yes",
                             "--shell-file", str(shell))
        self.assertFailedLine(out, "shell-file-failed")
        self.assertTrue(prefix.exists())

    def test_a_prefix_that_cannot_be_removed_ends_with_the_failed_line(self):
        prefix = self.make_install()
        stuck = prefix / "python" / "stuck"
        stuck.mkdir()
        (stuck / "f").write_text("x")
        self.read_only(stuck)
        out = self.uninstall("--prefix", str(prefix), "--yes")
        self.assertFailedLine(out, "remove-failed")

    def test_a_model_that_cannot_be_moved_ends_with_the_failed_line(self):
        prefix = self.make_install()
        (self.models(prefix) / "real.gguf").write_text("real")
        self.read_only(self.models(prefix))
        out = self.uninstall("--prefix", str(prefix), "--yes", "--keep-model")
        self.assertFailedLine(out, "keep-model-failed")
        self.assertTrue(prefix.exists())

    def test_keep_model_refuses_when_the_kept_name_is_a_file(self):
        prefix = self.make_install()
        (self.models(prefix) / "real.gguf").write_text("real")
        kept = Path(os.path.realpath(prefix) + "-models-kept")
        kept.write_text("mine")
        out = self.uninstall("--prefix", str(prefix), "--yes", "--keep-model")
        self.assertRefused(out, "keep-conflict")
        self.assertEqual(kept.read_text(), "mine")
        self.assertTrue((self.models(prefix) / "real.gguf").exists())

    def test_purge_skips_and_names_a_directory_called_gguf(self):
        prefix = self.make_install()
        models = self.make_outside_models(self.tmp_path / "elsewhere")
        (models / "x.gguf").mkdir()
        (models / "x.gguf.verified").write_text("{}")
        out = self.uninstall("--prefix", str(prefix), "--yes", "--purge",
                             env={"OPHIS_MODELS_DIR": str(models)})
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertRegex(out.stdout, r"x\.gguf \(not removed \(not a file\)\)")
        self.assertTrue((models / "x.gguf").is_dir())
        self.assertFalse((models / "m.gguf").exists())
        self.assertEqual(out.stdout.splitlines()[-1],
                         f"OPHIS-UNINSTALL OK prefix={os.path.realpath(prefix)}")

    def test_a_purge_that_cannot_remove_ends_with_the_failed_line(self):
        prefix = self.make_install()
        models = self.make_outside_models(self.tmp_path / "elsewhere")
        self.read_only(models)
        out = self.uninstall("--prefix", str(prefix), "--yes", "--purge",
                             env={"OPHIS_MODELS_DIR": str(models)})
        self.assertFailedLine(out, "purge-failed")
        self.assertTrue((models / "m.gguf").exists())

    def test_reports_that_virtual_environments_made_from_it_will_stop_working(self):
        prefix = self.make_install()
        out = self.uninstall("--prefix", str(prefix), "--dry-run")
        self.assertRegex(out.stdout, r"(?i)virtual environments.*stop working")


class InstallScriptTests(ScriptTestCase):
    """install.sh with every outside tool and both heavy steps stubbed.  Every
    run names an explicit --prefix under tmp_path."""

    def setUp(self):
        super().setUp()
        self.prefix = self.tmp_path / "ophis"
        self.calls = self.tmp_path / "python-calls"
        self.build_flag = self.tmp_path / "build-fails"
        self.setup_flag = self.tmp_path / "setup-fails"
        self.build_log = self.tmp_path / "build-calls"
        self.make_log = self.tmp_path / "make-calls"
        self.cellar = self.tmp_path / "cellar"
        (self.cellar / "openssl@3").mkdir(parents=True)
        (self.cellar / "xz").mkdir()
        self.seen_env = self.tmp_path / "ophis-env-seen"
        self.build_cmd = self.fake_bin("fake-build", f"""#!/bin/sh
echo "$@" >> {self.build_log}
env | grep '^OPHIS_' >> {self.seen_env} || :
if [ -e {self.build_flag} ]; then exit 1; fi
exit 0
""") / "fake-build"
        self.make_cmd = self.fake_bin("fake-make", f"""#!/bin/sh
echo "$@ prefix=$OPHIS_INSTALL_PYTHON_PREFIX" >> {self.make_log}
mkdir -p "$OPHIS_INSTALL_PYTHON_PREFIX/bin"
cat > "$OPHIS_INSTALL_PYTHON_PREFIX/bin/python3.14" <<'PY'
#!/bin/sh
echo "$@" >> {self.calls}
env | grep '^OPHIS_' >> {self.seen_env} || :
case "$*" in
  "-m ophis.doctor --json") echo '{{"ok": true}}' ;;
  "-m ophis.setup"*) if [ -e {self.setup_flag} ]; then exit 1; fi ;;
esac
exit 0
PY
chmod 755 "$OPHIS_INSTALL_PYTHON_PREFIX/bin/python3.14"
""") / "fake-make"

    def machine(self, *, arch="arm64", mem=32 * 2**30, free_kb=100 * 2**20,
                brew=True):
        """A PATH directory of stubs describing a Mac, and a second one
        holding brew (if wanted)."""
        d = self.fake_bin("uname", f"""#!/bin/sh
[ "$1" = "-s" ] && echo Darwin && exit 0
[ "$1" = "-m" ] && echo {arch} && exit 0
echo Darwin
""")
        for name, body in {
            "xcode-select": "echo /Library/Developer/CommandLineTools",
            "sysctl": f"echo {mem}",
            "df": f"echo Filesystem 1024-blocks Used Available Capacity Mounted; "
                  f"echo /dev/x 1 1 {free_kb} 1% /",
        }.items():
            stub = d / name
            stub.write_text(f"#!/bin/sh\n{body}\n")
            stub.chmod(0o755)
        dirs = [d]
        if brew:
            dirs.append(self.fake_bin(
                "brew", f'#!/bin/sh\n[ "$1" = "--prefix" ] && echo "{self.cellar}/$2" '
                        '&& exit 0\nexit 1\n'))
        return dirs

    def install(self, *args, machine=None, env=None, prefix=True, **kw):
        full_env = {"OPHIS_INSTALL_BUILD_CMD": str(self.build_cmd),
                    "OPHIS_INSTALL_MAKE_CMD": str(self.make_cmd)}
        full_env.update(env or {})
        argv = (["--prefix", str(self.prefix)] if prefix else []) + list(args)
        return self.run_script("install.sh", *argv, env=full_env,
                               path_dirs=machine if machine is not None
                               else self.machine(), **kw)

    def last_line(self, out):
        return out.stdout.rstrip("\n").splitlines()[-1]

    def assertFailed(self, out, stage, code, reason=None):
        self.assertEqual(out.returncode, code, out.stdout + out.stderr)
        pattern = (rf'^OPHIS-INSTALL FAILED stage={stage} reason='
                   rf'{reason or "[a-z0-9-]+"} fix="[^"]+"$')
        self.assertRegex(self.last_line(out), pattern)
        self.assertEqual(out.stdout.count("OPHIS-INSTALL FAILED"), 1)

    def python_calls(self):
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def test_preflight_only_passes_on_a_good_machine_and_builds_nothing(self):
        out = self.install("--preflight-only")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertFalse(self.prefix.exists())
        self.assertFalse(self.build_log.exists())

    def test_preflight_lists_every_missing_item_at_once_with_fixes(self):
        out = self.install("--preflight-only",
                           machine=self.machine(arch="x86_64", brew=False))
        self.assertFailed(out, "preflight", 10, "preflight-failed")
        self.assertIn("Apple silicon", out.stdout)
        self.assertIn("brew install openssl@3 xz", out.stdout)
        self.assertFalse(self.prefix.exists())

    def test_a_single_problem_names_its_own_reason(self):
        out = self.install("--preflight-only",
                           machine=self.machine(free_kb=1024))
        self.assertFailed(out, "preflight", 10, "low-disk")

    def test_no_model_needs_less_disk(self):
        machine = self.machine(free_kb=4 * 2**20)
        self.assertFailed(self.install("--preflight-only", machine=machine),
                          "preflight", 10, "low-disk")
        out = self.install("--preflight-only", "--no-model", machine=machine)
        self.assertEqual(out.returncode, 0, out.stdout)

    def test_refuses_an_existing_directory_that_is_not_an_ophis_install(self):
        self.prefix.mkdir()
        (self.prefix / "precious").write_text("x")
        out = self.install()
        self.assertFailed(out, "preflight", 10, "not-an-ophis-directory")
        self.assertEqual([p.name for p in self.prefix.iterdir()], ["precious"])

    def test_accepts_an_empty_directory_and_one_holding_only_src(self):
        self.prefix.mkdir()
        out = self.install("--preflight-only")
        self.assertEqual(out.returncode, 0, out.stdout)
        # A `src` is the bootstrap's checkout only if it holds the installer.
        (self.prefix / "src").mkdir()
        (self.prefix / "src" / "notes.txt").write_text("mine")
        out = self.install("--preflight-only")
        self.assertFailed(out, "preflight", 10, "not-an-ophis-directory")
        installer = self.prefix / "src" / "Tools" / "ophis" / "install.sh"
        installer.parent.mkdir(parents=True)
        installer.write_text("#!/bin/sh\n")
        out = self.install("--preflight-only")
        self.assertEqual(out.returncode, 0, out.stdout)

    def test_refuses_dangerous_prefixes(self):
        spaced = str(self.tmp_path / "a b")
        for bad in ("/", str(self.tmp_path / "home"), "", spaced):
            with self.subTest(prefix=bad):
                out = self.install("--prefix", bad, prefix=False)
                self.assertFailed(out, "preflight", 10, "unsafe-prefix")
        self.assertFalse(Path(spaced).exists())

    def full_run(self, *args, **kw):
        out = self.install(*args, **kw)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        return out

    def test_full_run_creates_the_layout(self):
        self.full_run()
        ophis = self.prefix / "bin" / "ophis"
        self.assertTrue(ophis.is_symlink())
        self.assertEqual(ophis.resolve(),
                         (self.prefix / "python/bin/python3.14").resolve())
        self.assertEqual(sorted(p.name for p in (self.prefix / "bin").iterdir()),
                         ["ophis", "ophis-uninstall"])
        uninstall = self.prefix / "bin" / "ophis-uninstall"
        self.assertFalse(uninstall.is_symlink())
        self.assertEqual(uninstall.stat().st_mode & 0o777, 0o755)
        marker = (self.prefix / ".ophis-install").read_text().splitlines()
        self.assertIn("version=0.7.0", marker)
        self.assertIn("state=complete", marker)
        self.assertTrue(any(l.startswith("commit=") for l in marker))
        self.assertTrue(any(l.startswith("date=") for l in marker))
        self.assertTrue((self.prefix / "install.log").read_text())
        self.assertEqual(sorted(p.name for p in (self.prefix / ".stamps").iterdir()),
                         ["build", "install", "model", "verify"])

    def test_build_gets_the_prefix_and_the_options(self):
        self.full_run("--jobs", "3", "--without-workbench")
        self.assertEqual(self.build_log.read_text().strip(),
                         f"--prefix {self.prefix}/python --jobs 3 --without-workbench")
        self.assertEqual(self.make_log.read_text().strip(),
                         f"install prefix={self.prefix}/python")

    def test_success_line(self):
        out = self.full_run()
        self.assertEqual(self.last_line(out),
                         f"OPHIS-INSTALL OK prefix={self.prefix} version=0.7.0 "
                         "model=installed")
        self.assertIn("-m ophis.doctor --json", self.python_calls())
        self.assertIn("-m ophis.doctor --run", self.python_calls())

    def test_build_failure_reports_stage_build_and_exit_20(self):
        self.build_flag.write_text("")
        out = self.install()
        self.assertFailed(out, "build", 20, "build-failed")
        self.assertFalse((self.prefix / ".stamps" / "build").exists())

    def test_rerun_after_a_build_failure_resumes_and_succeeds(self):
        self.build_flag.write_text("")
        self.assertEqual(self.install().returncode, 20)
        self.build_flag.unlink()
        out = self.full_run()
        self.assertIn("OPHIS-INSTALL OK", self.last_line(out))
        self.assertTrue((self.prefix / "python/bin/python3.14").exists())

    def test_rerun_of_a_finished_install_skips_every_stage(self):
        self.full_run()
        builds = self.build_log.read_text()
        out = self.full_run()
        for n, name in enumerate(("build", "install", "model", "verify"), 2):
            self.assertIn(f"==> [{n}/6] {name}: already done", out.stdout)
        self.assertEqual(self.build_log.read_text(), builds)
        self.assertIn("model=installed", self.last_line(out))
        self.assertIn("state=complete", (self.prefix / ".ophis-install").read_text())

    def test_no_model_skips_the_model_stage(self):
        out = self.full_run("--no-model")
        self.assertIn("model=skipped", self.last_line(out))
        self.assertFalse(any("ophis.setup" in c for c in self.python_calls()))
        self.assertFalse((self.prefix / ".stamps" / "model").exists())
        self.assertNotIn("-m ophis.doctor --run", self.python_calls())

    def test_under_16gb_skips_the_model_and_still_succeeds(self):
        out = self.full_run(machine=self.machine(mem=8 * 2**30))
        self.assertIn("model=skipped", self.last_line(out))
        self.assertIn("--force-model", out.stdout)
        self.assertFalse(any("ophis.setup" in c for c in self.python_calls()))

    def test_force_model_names_the_default_model_under_16gb(self):
        out = self.full_run("--force-model", machine=self.machine(mem=8 * 2**30))
        self.assertIn("model=installed", self.last_line(out))
        self.assertIn("-m ophis.setup gemma-4-12b", self.python_calls())

    def test_a_later_run_with_force_model_does_the_skipped_model(self):
        low = self.machine(mem=8 * 2**30)
        self.full_run(machine=low)
        self.assertNotIn("-m ophis.doctor --run", self.python_calls())
        out = self.full_run("--force-model", machine=low)
        self.assertIn("model=installed", self.last_line(out))
        self.assertIn("==> [3/6] install: already done", out.stdout)
        self.assertNotIn("verify: already done", out.stdout)
        self.assertIn("-m ophis.doctor --run", self.python_calls())

    def test_model_file_is_passed_to_setup_as_from_and_link(self):
        gguf = self.tmp_path / "m.gguf"
        gguf.write_text("x")
        self.full_run("--model", str(gguf))
        self.assertIn(f"-m ophis.setup --from {gguf} --link", self.python_calls())

    def test_model_failure_reports_stage_model_exit_40_and_says_rerun_resumes(self):
        self.setup_flag.write_text("")
        out = self.install()
        self.assertFailed(out, "model", 40, "model-download-failed")
        self.assertRegex(out.stdout, r"(?i)rerunning the same command resumes")
        self.assertTrue((self.prefix / ".stamps" / "install").exists())
        self.setup_flag.unlink()
        self.assertIn("OPHIS-INSTALL OK", self.last_line(self.full_run()))

    def test_does_not_touch_the_shell_file_without_add_to_path(self):
        self.full_run()
        self.assertFalse((self.tmp_path / "home" / ".zshrc").exists())

    def test_add_to_path_appends_one_tagged_line_once(self):
        shell = self.tmp_path / "rc"
        shell.write_text("alias a=b")        # no trailing newline
        self.full_run("--add-to-path", "--shell-file", str(shell))
        self.full_run("--add-to-path", "--shell-file", str(shell))
        line = f'export PATH="{self.prefix}/bin:$PATH" # added by ophis-install'
        self.assertEqual(shell.read_text(), f"alias a=b\n{line}\n")

    def test_add_to_path_defaults_to_zshrc_in_home_and_creates_it(self):
        self.full_run("--add-to-path")
        text = (self.tmp_path / "home" / ".zshrc").read_text()
        self.assertEqual(text.count("# added by ophis-install"), 1)

    def test_never_reads_stdin(self):
        out = self.install(stdin="")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)

    def test_help_lists_every_option(self):
        out = self.run_script("install.sh", "--help")
        self.assertEqual(out.returncode, 0)
        for option in ("--prefix", "--model", "--no-model", "--force-model",
                       "--add-to-path", "--shell-file", "--without-workbench",
                       "--jobs", "--preflight-only", "--help"):
            self.assertIn(option, out.stdout)

    def test_an_unknown_option_ends_with_the_failure_line(self):
        out = self.install("--bogus")
        self.assertFailed(out, "preflight", 10, "bad-arguments")


    def test_a_stamp_that_cannot_be_written_ends_with_the_failure_line(self):
        stamps = self.prefix / ".stamps"
        self.build_cmd.write_text(f"""#!/bin/sh
chmod 555 {stamps}
exit 0
""")
        self.addCleanup(lambda: stamps.chmod(0o755))
        out = self.install()
        self.assertFailed(out, "build", 20, "stamp-failed")

    def test_a_shell_file_that_cannot_be_written_is_the_report_stage(self):
        shell = self.tmp_path / "no-such-dir" / "rc"
        out = self.install("--add-to-path", "--shell-file", str(shell))
        self.assertFailed(out, "report", 60, "shell-file-unwritable")

    def test_a_failing_log_append_does_not_hide_the_failure_line(self):
        # the log is a directory, so appending to it fails
        self.prefix.mkdir()
        (self.prefix / ".ophis-install").write_text("state=installing\n")
        (self.prefix / "install.log").mkdir()
        self.build_flag.write_text("")
        out = self.install("--no-model")
        self.assertFailed(out, "build", 20, "build-failed")

    def test_prefixes_with_shell_metacharacters_are_refused(self):
        for bad in (str(self.tmp_path / "a$(id)"), str(self.tmp_path / 'a"b'),
                    str(self.tmp_path / "a`id`b"), str(self.tmp_path / "a;b")):
            with self.subTest(prefix=bad):
                out = self.install("--prefix", bad, prefix=False)
                self.assertFailed(out, "preflight", 10, "unsafe-prefix")
                self.assertFalse(Path(bad).exists())

    def test_a_shell_file_with_metacharacters_is_refused(self):
        for bad in ('a"b', "a$(id)", "a`b`"):
            with self.subTest(shell_file=bad):
                out = self.install("--add-to-path", "--shell-file",
                                   str(self.tmp_path / bad))
                self.assertFailed(out, "preflight", 10, "unsafe-shell-file")
                self.assertFalse(self.prefix.exists())

    def test_the_uv_check_keeps_its_cache_and_config_inside_the_temp_dir(self):
        record = self.tmp_path / "uv-env"
        uv = self.fake_bin("uv", f"""#!/bin/sh
env > {record}
for last; do :; done
mkdir -p "$last/bin"
printf '#!/bin/sh\\nexit 0\\n' > "$last/bin/python"
chmod 755 "$last/bin/python"
""")
        self.full_run(machine=[*self.machine(), uv])
        env = dict(l.split("=", 1) for l in record.read_text().splitlines()
                   if "=" in l)
        self.assertEqual(env["UV_NO_CONFIG"], "1")
        cache = Path(env["UV_CACHE_DIR"])
        self.assertEqual(cache.parent.parent, self.prefix)
        self.assertFalse(cache.parent.exists())      # removed afterwards

    def test_an_empty_home_without_a_prefix_is_refused(self):
        for env in ({"HOME": ""}, {"HOME": "", "OPHIS_HOME": ""}):
            with self.subTest(env=env):
                out = self.install("--preflight-only", prefix=False, env=env)
                self.assertFailed(out, "preflight", 10, "unsafe-prefix")

    def test_an_empty_home_is_fine_with_an_explicit_prefix(self):
        out = self.install("--preflight-only", env={"HOME": ""})
        self.assertEqual(out.returncode, 0, out.stdout)

    def test_add_to_path_needs_a_shell_file_or_a_home(self):
        out = self.install("--preflight-only", "--add-to-path", env={"HOME": ""})
        self.assertFailed(out, "preflight", 10, "bad-arguments")
        out = self.install("--preflight-only", "--add-to-path", "--shell-file",
                           str(self.tmp_path / "rc"), env={"HOME": ""})
        self.assertEqual(out.returncode, 0, out.stdout)

    def test_a_second_install_elsewhere_appends_its_own_path_line(self):
        shell = self.tmp_path / "rc"
        self.full_run("--add-to-path", "--shell-file", str(shell))
        other = self.tmp_path / "ophis2"
        out = self.install("--prefix", str(other), "--add-to-path",
                           "--shell-file", str(shell), prefix=False)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        lines = shell.read_text().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn(str(other), lines[1])

    def test_help_documents_the_report_stage(self):
        out = self.run_script("install.sh", "--help")
        self.assertRegex(out.stdout, r"report.*60")

    def test_install_then_uninstall_leaves_home_as_it_was(self):
        home = self.tmp_path / "home"
        home.mkdir(exist_ok=True)
        zshrc = home / ".zshrc"
        zshrc.write_bytes(b"# mine\nalias ll='ls -l'\n")

        def snapshot():
            return {str(p.relative_to(home)): p.read_bytes() if p.is_file() else None
                    for p in sorted(home.rglob("*"))}
        before = snapshot()
        self.full_run("--add-to-path")
        self.assertIn(f"{self.prefix}/bin", zshrc.read_text())
        out = subprocess.run(
            ["sh", str(self.prefix / "bin" / "ophis-uninstall"), "--yes"],
            capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
            env={"PATH": "/usr/bin:/bin", "HOME": str(home)})
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(out.stdout.splitlines()[-1],
                         f"OPHIS-UNINSTALL OK prefix={os.path.realpath(self.prefix)}")
        self.assertFalse(self.prefix.exists())
        self.assertEqual(snapshot(), before)

    # ------------------------------------------- resume command, signals

    def fix_of(self, out):
        return re.search(r'fix="([^"]*)"$', self.last_line(out)).group(1)

    def test_the_fix_after_a_failure_repeats_the_options_given(self):
        self.build_flag.write_text("")
        out = self.install("--no-model", "--jobs", "3", "--without-workbench")
        self.assertFailed(out, "build", 20, "build-failed")
        self.assertEqual(self.fix_of(out),
                         f"sh {self.scripts_dir()}/install.sh --prefix {self.prefix} "
                         "--no-model --without-workbench --jobs 3")

    def test_the_fix_after_a_failure_keeps_the_model_file_and_the_path_line(self):
        gguf = self.tmp_path / "m.gguf"
        gguf.write_text("x")
        shell = self.tmp_path / "rc"
        self.build_flag.write_text("")
        out = self.install("--model", str(gguf), "--add-to-path",
                           "--shell-file", str(shell))
        self.assertFailed(out, "build", 20, "build-failed")
        fix = self.fix_of(out)
        self.assertEqual(fix, f"sh {self.scripts_dir()}/install.sh --prefix {self.prefix} "
                              f"--model {gguf} --add-to-path --shell-file {shell}")
        # Running the fix, from another directory, finishes the same install.
        self.build_flag.unlink()
        elsewhere = self.tmp_path / "elsewhere"
        elsewhere.mkdir()
        argv = shlex.split(fix)
        self.assertEqual(argv[0], "sh")
        out = self.run_script(argv[1], *argv[2:], cwd=elsewhere,
                              env={"OPHIS_INSTALL_BUILD_CMD": str(self.build_cmd),
                                   "OPHIS_INSTALL_MAKE_CMD": str(self.make_cmd)},
                              path_dirs=self.machine())
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn(f"-m ophis.setup --from {gguf} --link", self.python_calls())
        self.assertIn(f'export PATH="{self.prefix}/bin:$PATH"', shell.read_text())

    def test_the_fix_names_the_installer_by_its_absolute_path_whatever_CDPATH_says(self):
        decoy = self.tmp_path / "decoy"
        (decoy / "Tools" / "ophis").mkdir(parents=True)
        self.build_flag.write_text("")
        home = self.tmp_path / "home"
        home.mkdir(exist_ok=True)
        out = subprocess.run(
            ["sh", "Tools/ophis/install.sh", "--prefix", str(self.prefix)],
            cwd=self.fork, capture_output=True, text=True, timeout=60,
            env={"PATH": os.pathsep.join([*map(str, self.machine()), "/usr/bin", "/bin"]),
                 "HOME": str(home), "CDPATH": str(decoy),
                 "OPHIS_INSTALL_BUILD_CMD": str(self.build_cmd),
                 "OPHIS_INSTALL_MAKE_CMD": str(self.make_cmd)})
        self.assertFailed(out, "build", 20, "build-failed")
        self.assertEqual(self.fix_of(out),
                         f"sh {self.fork}/Tools/ophis/install.sh --prefix {self.prefix}")

    def test_a_model_path_with_unsafe_characters_is_refused(self):
        gguf = self.tmp_path / "my model.gguf"
        gguf.write_text("x")
        out = self.install("--preflight-only", "--model", str(gguf))
        self.assertFailed(out, "preflight", 10, "unsafe-model-path")

    def test_an_interrupted_run_ends_with_the_failure_line_of_its_stage(self):
        started = self.tmp_path / "build-started"
        self.build_cmd.write_text(f"#!/bin/sh\n: > {started}\nsleep 30\n")
        home = self.tmp_path / "home"
        home.mkdir(exist_ok=True)
        proc = subprocess.Popen(
            ["sh", str(self.scripts_dir() / "install.sh"), "--prefix",
             str(self.prefix), "--no-model"],
            env={"PATH": os.pathsep.join([*map(str, self.machine()), "/usr/bin", "/bin"]),
                 "HOME": str(home),
                 "OPHIS_INSTALL_BUILD_CMD": str(self.build_cmd),
                 "OPHIS_INSTALL_MAKE_CMD": str(self.make_cmd)},
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, start_new_session=True)
        self.addCleanup(lambda: proc.poll() is not None
                        or os.killpg(proc.pid, signal.SIGKILL))
        deadline = time.monotonic() + 30
        while not started.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(started.exists())
        os.killpg(proc.pid, signal.SIGTERM)
        stdout, stderr = proc.communicate(timeout=30)
        out = subprocess.CompletedProcess(proc.args, proc.returncode, stdout, stderr)
        self.assertFailed(out, "build", 20, "interrupted")
        self.assertEqual(self.fix_of(out),
                         f"sh {self.scripts_dir()}/install.sh --prefix {self.prefix} "
                         "--no-model")
        self.assertFalse((self.prefix / ".stamps" / "build").exists())
        self.assertIn("reason=interrupted", (self.prefix / "install.log").read_text())

    def test_inherited_ophis_runtime_variables_are_ignored_and_named(self):
        runtime = {"OPHIS_MODELS_DIR": str(self.tmp_path / "models-elsewhere"),
                   "OPHIS_SEALED": "1", "OPHIS_MODEL": str(self.tmp_path / "nope.gguf"),
                   "OPHIS_LIVE_HEAL": "1", "OPHIS_SMART_ERRORS": "1",
                   "OPHIS_WORKBENCH": "1", "OPHIS_DISABLE_WORKBENCH": "1",
                   "OPHIS_PERSIST": "1", "OPHIS_BRAIN": "0"}
        o, x = self.tmp_path / "o", self.tmp_path / "x"
        o.mkdir()
        x.mkdir()
        kept = {"OPHIS_OPENSSL_PREFIX": str(o), "OPHIS_XZ_PREFIX": str(x)}
        out = self.full_run(env={**runtime, **kept})
        seen = self.seen_env.read_text()
        notes = [l for l in out.stdout.splitlines() if "ignored" in l]
        self.assertEqual(len(notes), 1, out.stdout)
        for name in runtime:
            with self.subTest(name=name):
                self.assertNotIn(name + "=", seen)
                self.assertIn(name, notes[0])
        for name, value in kept.items():
            self.assertIn(f"{name}={value}", seen)

    def test_a_rejected_model_file_has_its_own_reason(self):
        gguf = self.tmp_path / "m.gguf"
        gguf.write_text("x")
        self.setup_flag.write_text("")
        out = self.install("--model", str(gguf))
        self.assertFailed(out, "model", 40, "model-file-rejected")

    def test_the_uv_fix_does_not_name_a_shared_temporary_directory(self):
        uv = self.fake_bin("uv", "#!/bin/sh\nexit 1\n")
        out = self.install(machine=[*self.machine(), uv])
        self.assertFailed(out, "verify", 50, "uv-venv-failed")
        self.assertEqual(self.fix_of(out),
                         f"uv venv --python {self.prefix}/bin/ophis "
                         f"{self.tmp_path}/ophis-venv")


if __name__ == "__main__":
    unittest.main()
