"""The install tooling's shell scripts, run as subprocesses.

Each script runs under a minimal environment (PATH made of the test's fake
directories plus /usr/bin:/bin, a temporary HOME), never the developer's, and
with stub executables standing in for brew, git and the like.  Only
`build.sh --print-config` is exercised for the build script: a real run would
reconfigure and rebuild the tree."""
import os
import stat
import subprocess
import sys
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

    def test_without_yes_and_without_a_terminal_it_does_nothing(self):
        prefix = self.make_install()
        out = self.uninstall("--prefix", str(prefix), stdin="y\n")
        self.assertRefused(out, "needs-yes")
        self.assertTrue((prefix / "bin" / "ophis").exists())

    def test_dry_run_lists_and_removes_nothing(self):
        prefix = self.make_install()
        shell = self.tmp_path / "rc"
        shell.write_text(f'export PATH="x:$PATH" {self.TAG}\n')
        out = self.uninstall("--prefix", str(prefix), "--dry-run",
                             "--shell-file", str(shell))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn(os.path.realpath(prefix), out.stdout)
        self.assertIn(str(shell), out.stdout)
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
            b'export PATH="/x/bin:$PATH" # added by ophis-install\n'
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
        zshrc.write_text(f"keep\nPATH=y {self.TAG}\n")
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

    def test_reports_that_virtual_environments_made_from_it_will_stop_working(self):
        prefix = self.make_install()
        out = self.uninstall("--prefix", str(prefix), "--dry-run")
        self.assertRegex(out.stdout, r"(?i)virtual environments.*stop working")


if __name__ == "__main__":
    unittest.main()
