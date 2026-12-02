# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
import sys
import unittest
import unittest.mock
from pathlib import Path

from ophis.brains.model import LocalModel, default_model_path
from ophis.models import models_dir

from test.test_ophis.support import OphisTestCase, requires_models


class ModelTests(OphisTestCase):
    @requires_models
    def test_local_model_chats(self):
        model = LocalModel(default_model_path(), n_ctx=2048)
        self.addCleanup(model.close)
        reply = model.chat(
            [{"role": "user", "content": "Reply with exactly one word: pong"}],
            max_tokens=10,
        )
        self.assertIn("pong", reply.lower())

    def test_the_default_model_is_gemma(self):
        self.setenv("OPHIS_MODEL", "")
        self.assertEqual(default_model_path().name, "gemma-4-12b-it-Q4_K_M.gguf")

    def test_local_model_without_weights_names_the_setup_command(self):
        from ophis.models import ModelNotInstalled
        with self.assertRaisesRegex(ModelNotInstalled, "python -m ophis.setup"):
            LocalModel(self.tmp_path / "missing.gguf")

    def test_a_python_built_without_the_engine_says_so(self):
        weights = self.tmp_path / "w.gguf"
        weights.write_bytes(b"GGUF")
        with unittest.mock.patch.dict(sys.modules, {"_ophis_llm": None}), \
                self.assertRaisesRegex(ImportError, "built without the model engine"):
            LocalModel(weights)

    def test_default_model_path_env_override(self):
        self.setenv("OPHIS_MODEL", "/tmp/x.gguf")
        self.assertEqual(default_model_path(), Path("/tmp/x.gguf"))

    def test_models_dir_comes_from_the_environment(self):
        self.setenv("OPHIS_MODELS_DIR", str(self.tmp_path / "weights"))
        self.assertEqual(models_dir(), (self.tmp_path / "weights").resolve())

    def test_models_dir_expands_the_home_directory(self):
        self.setenv("HOME", str(self.tmp_path))
        self.setenv("OPHIS_MODELS_DIR", "~/w")
        self.assertEqual(models_dir(), (self.tmp_path / "w").resolve())

    def test_models_dir_defaults_to_the_shared_install_directory(self):
        self.setenv("OPHIS_MODELS_DIR", "")
        self.setattr("sys.base_prefix", str(self.tmp_path))
        self.assertEqual(models_dir(), self.tmp_path / "share" / "ophis" / "models")

    def test_models_dir_is_not_the_working_directory(self):
        self.setenv("OPHIS_MODELS_DIR", "")
        self.setattr("sys.base_prefix", str(self.tmp_path / "prefix"))
        self.chdir(self.tmp_path)
        self.assertNotEqual(models_dir(), self.tmp_path / "models")

    def test_models_dir_falls_back_to_a_per_user_directory(self):
        self.setenv("OPHIS_MODELS_DIR", "")
        self.setenv("HOME", str(self.tmp_path / "home"))
        self.setenv("XDG_DATA_HOME", "")
        self.setattr("sys.base_prefix", str(self.tmp_path / "readonly"))
        self.setattr("ophis.models._writable_or_creatable", lambda path: False)
        got = models_dir()
        self.assertEqual(got.name, "models")
        self.assertEqual(got.parent.name, "ophis")
        self.assertTrue(str(got).startswith(str(self.tmp_path / "home")), got)

    def test_an_existing_shared_directory_wins_even_if_not_writable(self):
        shared = self.tmp_path / "share" / "ophis" / "models"
        shared.mkdir(parents=True)
        self.setenv("OPHIS_MODELS_DIR", "")
        self.setattr("sys.base_prefix", str(self.tmp_path))
        self.setattr("ophis.models._writable_or_creatable", lambda path: False)
        self.assertEqual(models_dir(), shared)

    def test_the_old_module_attributes_are_computed_when_asked_for(self):
        import ophis.brains.model as brains_model
        self.setenv("OPHIS_MODELS_DIR", str(self.tmp_path / "a"))
        self.assertEqual(brains_model.MODELS_DIR, (self.tmp_path / "a").resolve())
        self.assertEqual(brains_model.GEMMA_12B.parent, (self.tmp_path / "a").resolve())
        with self.assertRaises(AttributeError):
            brains_model.NOT_THERE

    def test_default_model_path_follows_the_models_directory(self):
        self.setenv("OPHIS_MODEL", "")
        self.setenv("OPHIS_MODELS_DIR", str(self.tmp_path))
        self.assertEqual(default_model_path(),
                         self.tmp_path.resolve() / "gemma-4-12b-it-Q4_K_M.gguf")


if __name__ == "__main__":
    unittest.main()
