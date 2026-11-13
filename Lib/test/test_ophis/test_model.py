import os
import subprocess
import sys
from pathlib import Path

import pytest

from ophis.brains.model import LocalModel, default_model_path


def _models_dir_in_subprocess(cwd, **env_vars):
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env.update(env_vars)
    result = subprocess.run(
        [sys.executable, "-c",
         "from ophis.brains.model import MODELS_DIR; print(MODELS_DIR)"],
        cwd=cwd, env=env, capture_output=True, text=True, check=True,
    )
    return result.stdout.strip()

needs_model = pytest.mark.skipif(
    not default_model_path().exists(), reason="no model downloaded"
)


@pytest.mark.model
@needs_model
def test_local_model_chats():
    model = LocalModel(default_model_path())
    reply = model.chat(
        [{"role": "user", "content": "Reply with exactly one word: pong"}],
        max_tokens=10,
    )
    assert "pong" in reply.lower()


def test_default_model_path_env_override(monkeypatch):
    monkeypatch.setenv("OPHIS_MODEL", "/tmp/x.gguf")
    assert default_model_path() == Path("/tmp/x.gguf")


def test_models_dir_comes_from_the_environment(tmp_path):
    out = _models_dir_in_subprocess(tmp_path, OPHIS_MODELS_DIR=str(tmp_path / "weights"))
    assert out == str((tmp_path / "weights").resolve())


def test_models_dir_empty_env_means_cwd_models(tmp_path):
    out = _models_dir_in_subprocess(tmp_path, OPHIS_MODELS_DIR="")
    assert out == str((tmp_path / "models").resolve())


def test_models_dir_expands_the_home_directory(tmp_path):
    out = _models_dir_in_subprocess(
        tmp_path, OPHIS_MODELS_DIR="~/w", HOME=str(tmp_path)
    )
    assert out == str((tmp_path / "w").resolve())
