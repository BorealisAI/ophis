"""In-process GGUF inference. The model weights live in this process's memory."""
from __future__ import annotations

import os
from pathlib import Path

MODELS_DIR = Path(os.environ.get("OPHIS_MODELS_DIR") or Path.cwd() / "models").expanduser().resolve()
DEFAULT_7B = MODELS_DIR / "qwen2.5-coder-7b-instruct-q4_k_m.gguf"
SMOLLM3_3B = MODELS_DIR / "SmolLM3-3B-Q4_K_M.gguf"  # the harness's tool-calling model
GEMMA_12B = MODELS_DIR / "gemma-4-12b-it-Q4_K_M.gguf"  # larger tool-calling swap


def default_model_path() -> Path:
    override = os.environ.get("OPHIS_MODEL")
    return Path(override) if override else DEFAULT_7B


def _close_llama_at_exit(llm) -> None:
    """Free the model's Metal resources at shutdown before the C runtime frees
    the device (else ggml-metal aborts at exit). Weakref, so it does not keep the
    model alive; see ophis/harness/model.py for the same helper."""
    import atexit
    import weakref

    ref = weakref.ref(llm)

    def _close():
        m = ref()
        if m is not None:
            try:
                m.close()
            except Exception:
                pass

    atexit.register(_close)


class LocalModel:
    def __init__(self, path: str | Path, n_ctx: int = 8192):
        from llama_cpp import Llama  # deferred: heavy import

        self._llm = Llama(
            model_path=str(path), n_ctx=n_ctx, n_gpu_layers=-1, verbose=False
        )
        self.name = Path(path).stem
        self.context_window = n_ctx
        _close_llama_at_exit(self._llm)

    def chat(
        self,
        messages: list[dict],
        max_tokens: int = 1024,
        temperature: float = 0.2,
    ) -> str:
        out = self._llm.create_chat_completion(
            messages=messages, max_tokens=max_tokens, temperature=temperature
        )
        return out["choices"][0]["message"]["content"]
