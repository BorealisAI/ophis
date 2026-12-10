# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# LICENSE file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""ophis.doctor: every check, the exit code, and the two output forms."""
import io
import json
import os
import sys
import unittest

from ophis import doctor, models
from ophis.models import GiB
from test.test_ophis.support import OphisTestCase

NAMES = ["version", "platform", "memory", "engine", "gpu", "model",
         "workbench", "path", "settings"]


class FakeEngine:
    def __init__(self, devices):
        self._devices = devices

    def devices(self):
        return self._devices

    def system_info(self):
        return "FAKE"


METAL = [{"name": "MTL0", "description": "Apple M5", "type": "gpu"},
         {"name": "CPU", "description": "Apple M5", "type": "cpu"}]


class DoctorTestCase(OphisTestCase):
    def setUp(self):
        super().setUp()
        self.setattr(models, "total_memory", lambda: 24 * GiB)
        self.setattr(doctor, "_load_engine", lambda: FakeEngine(METAL))
        self.setattr(doctor, "_resolve_posit",
                     lambda: self.fail("the model must not be loaded"))
        self.delitem(os.environ, "OPHIS_MODEL", raising=False)

    def check(self, name, **kw):
        checks = doctor.run_checks(**kw)
        return {c.name: c for c in checks}[name]

    def model_file(self, size):
        path = self.tmp_path / "m.gguf"
        path.write_bytes(b"x" * size)
        self.setattr(models, "default_model_path", lambda: path)
        return path


class TestChecks(DoctorTestCase):
    def test_names_in_order_and_no_posit_without_run(self):
        self.assertEqual([c.name for c in doctor.run_checks()], NAMES)

    def test_run_adds_posit_last(self):
        self.setattr(doctor, "_resolve_posit", lambda: "7")
        checks = doctor.run_checks(run=True)
        self.assertEqual([c.name for c in checks], NAMES + ["posit"])
        self.assertEqual(checks[-1].status, "ok")

    def test_failing_posit_is_a_fail(self):
        def boom():
            raise RuntimeError("no model")
        self.setattr(doctor, "_resolve_posit", boom)
        c = self.check("posit", run=True)
        self.assertEqual(c.status, "fail")
        self.assertIn("no model", c.detail)

    def test_version_ok(self):
        self.assertEqual(self.check("version").status, "ok")

    def test_version_names_the_commit_it_was_built_from(self):
        self.setattr(sys, "_git", ("CPython", "heads/x", "abc1234def"))
        detail = self.check("version").detail
        self.assertTrue(detail.endswith(", built from abc1234def"), detail)
        self.setattr(sys, "_git", ("CPython", "", ""))
        self.assertNotIn("built from", self.check("version").detail)

    def test_engine_fail_names_build_script(self):
        def missing():
            raise ImportError("No module named _ophis_llm")
        self.setattr(doctor, "_load_engine", missing)
        c = self.check("engine")
        self.assertEqual(c.status, "fail")
        self.assertIn("Tools/ophis/build.sh", c.fix)
        self.assertEqual(self.check("gpu").status, "warn")

    def test_engine_ok(self):
        self.assertEqual(self.check("engine").status, "ok")

    def test_gpu_ok_with_metal(self):
        self.assertEqual(self.check("gpu").status, "ok")

    def test_gpu_warns_without_metal(self):
        self.setattr(doctor, "_load_engine",
                     lambda: FakeEngine([{"name": "CPU", "description": "x", "type": "cpu"}]))
        self.assertEqual(self.check("gpu").status, "warn")

    def test_memory_warns_under_16_gib(self):
        self.setattr(models, "total_memory", lambda: 8 * GiB)
        self.assertEqual(self.check("memory").status, "warn")

    def test_memory_ok_at_16_gib(self):
        self.setattr(models, "total_memory", lambda: 16 * GiB)
        self.assertEqual(self.check("memory").status, "ok")

    def test_model_absent_is_a_warning_with_setup_fix(self):
        self.setattr(models, "default_model_path", lambda: self.tmp_path / "nope.gguf")
        c = self.check("model")
        self.assertEqual(c.status, "warn")
        self.assertEqual(c.fix, "ophis -m ophis.setup")

    def test_model_wrong_size_fails(self):
        entry = models.CATALOG[models.DEFAULT_MODEL]
        path = self.model_file(10)
        self.setattr(models, "installed_path", lambda e: path)
        self.assertNotEqual(entry.size, 10)
        self.assertEqual(self.check("model").status, "fail")

    def test_model_right_size_is_ok_and_not_checksummed_by_default(self):
        entry = models.CATALOG[models.DEFAULT_MODEL]
        path = self.model_file(10)
        self.setattr(models, "installed_path", lambda e: path)
        fake = models.CatalogEntry(**{**entry.__dict__, "size": 10})
        self.setattr(models, "CATALOG", {models.DEFAULT_MODEL: fake})
        self.setattr(models, "sha256_file",
                     lambda *a, **k: self.fail("checksum without --verify"))
        self.assertEqual(self.check("model").status, "ok")

    def test_model_verify_fails_on_bad_checksum(self):
        entry = models.CATALOG[models.DEFAULT_MODEL]
        path = self.model_file(10)
        self.setattr(models, "installed_path", lambda e: path)
        fake = models.CatalogEntry(**{**entry.__dict__, "size": 10})
        self.setattr(models, "CATALOG", {models.DEFAULT_MODEL: fake})
        self.assertEqual(self.check("model", verify=True).status, "fail")

    def test_path_ok_when_which_is_this_interpreter(self):
        link = self.tmp_path / "ophis"
        link.symlink_to(os.path.realpath(sys.executable))
        self.setattr(doctor.shutil, "which", lambda name: str(link))
        self.assertEqual(self.check("path").status, "ok")

    def test_path_warns_with_export_line(self):
        # An installation: the interpreter is called `ophis`, so its directory
        # on PATH is what is missing.
        ophis = self.tmp_path / "ophis"
        ophis.write_text("")
        self.setattr(doctor.sys, "executable", str(ophis))
        self.setattr(doctor.sys, "base_prefix", str(self.tmp_path / "python"))
        self.setattr(doctor.shutil, "which", lambda name: None)
        c = self.check("path")
        self.assertEqual(c.status, "warn")
        self.assertEqual(c.fix, f'export PATH="{self.tmp_path}:$PATH"')

    def test_path_fix_in_a_build_tree_is_a_link(self):
        # A build tree has `python.exe` or `python` and no `ophis`: putting its
        # directory on PATH would not give the command.
        exe = self.tmp_path / "python.exe"
        exe.write_text("")
        self.setattr(doctor.sys, "executable", str(exe))
        self.setattr(doctor.sys, "base_prefix", str(self.tmp_path / "python"))
        self.setattr(doctor.shutil, "which", lambda name: None)
        c = self.check("path")
        self.assertEqual(c.status, "warn")
        self.assertNotIn("export PATH", c.fix)
        self.assertTrue(c.fix.startswith(f'ln -s "{exe}" '), c.fix)
        self.assertIn("/ophis", c.fix)

    def test_path_warns_when_another_ophis_wins(self):
        other = self.tmp_path / "ophis"
        other.write_text("")
        self.setattr(doctor.shutil, "which", lambda name: str(other))
        self.assertEqual(self.check("path").status, "warn")

    def test_settings_lists_every_ophis_variable(self):
        c = self.check("settings", env={"OPHIS_A": "1", "OPHIS_B": "two", "HOME": "/x"})
        self.assertIn("OPHIS_A=1", c.detail)
        self.assertIn("OPHIS_B=two", c.detail)
        self.assertNotIn("HOME", c.detail)


class TestMain(DoctorTestCase):
    def setUp(self):
        super().setUp()
        self.setattr(models, "default_model_path", lambda: self.tmp_path / "nope.gguf")

    def test_json_output_is_one_object_with_every_check(self):
        buf = io.StringIO()
        code = doctor.main(["--json"], out=buf)
        data = json.loads(buf.getvalue())
        self.assertEqual([c["name"] for c in data["checks"]], NAMES)
        self.assertEqual(set(data["checks"][0]), {"name", "status", "detail", "fix"})
        self.assertEqual(data["ok"], code == 0)
        for key in ("ophis_version", "python_version", "prefix"):
            self.assertIsInstance(data[key], str)

    def test_exit_code_is_one_when_a_check_fails(self):
        def missing():
            raise ImportError("x")
        self.setattr(doctor, "_load_engine", missing)
        buf = io.StringIO()
        self.assertEqual(doctor.main(["--json"], out=buf), 1)
        self.assertFalse(json.loads(buf.getvalue())["ok"])

    def test_a_missing_model_is_a_warning_and_exit_zero(self):
        buf = io.StringIO()
        self.assertEqual(doctor.main(["--json"], out=buf), 0)
        model = [c for c in json.loads(buf.getvalue())["checks"] if c["name"] == "model"][0]
        self.assertEqual(model["status"], "warn")

    def test_text_output_ends_with_a_one_line_summary(self):
        buf = io.StringIO()
        doctor.main([], out=buf)
        self.assertRegex(buf.getvalue().splitlines()[-1],
                         r"^ophis doctor: (ok|\d+ warning|\d+ failed)")

    def test_run_flag_reaches_the_posit_check(self):
        self.setattr(doctor, "_resolve_posit", lambda: "7")
        buf = io.StringIO()
        doctor.main(["--run", "--json"], out=buf)
        self.assertEqual(json.loads(buf.getvalue())["checks"][-1]["name"], "posit")


if __name__ == "__main__":
    unittest.main()
