# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""In-process GGUF inference. The model weights live in this process's memory."""
from __future__ import annotations

from pathlib import Path

from ophis.models import CATALOG, DEFAULT_MODEL, default_model_path, installed_path, models_dir

__all__ = ["LocalModel", "default_model_path", "models_dir", "MODELS_DIR", "GEMMA_12B"]


def __getattr__(name: str):
    # Looked up when asked for, because the directory depends on the
    # environment at that moment (OPHIS_MODELS_DIR) and on the installation.
    if name == "MODELS_DIR":
        return models_dir()
    if name == "GEMMA_12B":
        return installed_path(CATALOG[DEFAULT_MODEL])
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class LocalModel:
    """The model behind `LLMBrain`: Gemma, run by the engine inside this
    process. Prompts use the Gemma format (`ophis.gemma`)."""

    def __init__(self, path: str | Path, n_ctx: int = 8192):
        from ophis.gemma import GemmaChat

        self._chat = GemmaChat(path, n_ctx)
        self.name = self._chat.name
        self.context_window = self._chat.context_window   # what the engine allocated

    def chat(
        self,
        messages: list[dict],
        max_tokens: int = 1024,
        temperature: float = 0.2,
    ) -> str:
        return self._chat.complete(messages, max_tokens=max_tokens, temperature=temperature)

    def close(self) -> None:
        self._chat.close()
