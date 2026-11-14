import os
import subprocess
import sys
import unittest
from pathlib import Path

from ophis.brains.model import LocalModel, default_model_path

from test.test_ophis.support import OphisTestCase, requires_models


def _models_dir_in_subprocess(cwd, **env_vars):
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env.update(env_vars)
    result = subprocess.run(
        [sys.executable, "-c",
         "from ophis.brains.model import MODELS_DIR; print(MODELS_DIR)"],
        cwd=cwd, env=env, capture_output=True, text=True, check=True,
    )
    return result.stdout.strip()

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

    def test_default_model_path_env_override(self):
        self.setenv("OPHIS_MODEL", "/tmp/x.gguf")
        self.assertEqual(default_model_path(), Path("/tmp/x.gguf"))

    def test_models_dir_comes_from_the_environment(self):
        out = _models_dir_in_subprocess(self.tmp_path, OPHIS_MODELS_DIR=str(self.tmp_path / "weights"))
        self.assertEqual(out, str((self.tmp_path / "weights").resolve()))

    def test_models_dir_empty_env_means_cwd_models(self):
        out = _models_dir_in_subprocess(self.tmp_path, OPHIS_MODELS_DIR="")
        self.assertEqual(out, str((self.tmp_path / "models").resolve()))

    def test_models_dir_expands_the_home_directory(self):
        out = _models_dir_in_subprocess(
            self.tmp_path, OPHIS_MODELS_DIR="~/w", HOME=str(self.tmp_path)
        )
        self.assertEqual(out, str((self.tmp_path / "w").resolve()))
