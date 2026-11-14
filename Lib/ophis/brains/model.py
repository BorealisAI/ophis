"""In-process GGUF inference. The model weights live in this process's memory."""
from __future__ import annotations

import os
from pathlib import Path

MODELS_DIR = Path(os.environ.get("OPHIS_MODELS_DIR") or Path.cwd() / "models").expanduser().resolve()
GEMMA_12B = MODELS_DIR / "gemma-4-12b-it-Q4_K_M.gguf"


def default_model_path() -> Path:
    override = os.environ.get("OPHIS_MODEL")
    return Path(override) if override else GEMMA_12B


class LocalModel:
    """The model behind `LLMBrain`: Gemma, run by the engine inside this
    process. Prompts use the Gemma format (`ophis.gemma`)."""

    def __init__(self, path: str | Path, n_ctx: int = 8192):
        from ophis.gemma import GemmaChat

        self._chat = GemmaChat(path, n_ctx)
        self.name = self._chat.name
        self.context_window = n_ctx

    def chat(
        self,
        messages: list[dict],
        max_tokens: int = 1024,
        temperature: float = 0.2,
    ) -> str:
        return self._chat.complete(messages, max_tokens=max_tokens, temperature=temperature)

    def close(self) -> None:
        self._chat.close()
