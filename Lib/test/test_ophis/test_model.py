from pathlib import Path

import pytest

from ophis.brains.model import LocalModel, default_model_path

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
