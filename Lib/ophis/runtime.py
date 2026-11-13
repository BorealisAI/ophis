"""Central control surface for the runtime.

Every capability is controlled the same way:

- One model for the whole runtime, set once. `use_model(m)` in code, or the
  `OPHIS_MODEL` env var (a GGUF path). Both are read by `get_model()`, which
  builds the default (Gemma-4-12B) lazily on first use. Capabilities take an
  optional `model=` that falls back to this.
- A flag for global on/off, read with `flag("NAME")` from `OPHIS_<NAME>`, off
  by default.
- A context manager for scoped on/off, provided by each capability.

This keeps the control ergonomics symmetric across posit, self-healing, smart
errors, and the harness apps.
"""
from __future__ import annotations

import os
from contextlib import contextmanager

_model = None
_overrides: dict[str, bool] = {}


def use_model(model) -> None:
    """Set the one model the whole runtime uses by default (code path)."""
    global _model
    _model = model


def get_model():
    """The runtime model. Set via `use_model`, else built from `OPHIS_MODEL`,
    else the default (Gemma-4-12B). Built lazily on first use."""
    global _model
    if _model is None:
        from ophis.harness.model import GemmaModel
        path = os.environ.get("OPHIS_MODEL")
        _model = GemmaModel(model_path=path) if path else GemmaModel()
    return _model


def reset_model() -> None:
    """Clear the set model. Mainly for tests."""
    global _model
    _model = None


def flag(name: str, default: bool = False) -> bool:
    """Read an `OPHIS_<NAME>` boolean flag. A scoped override (see
    `overriding`) wins over the env var. Truthy env values: 1, true, yes, on."""
    if name in _overrides:
        return _overrides[name]
    value = os.environ.get(f"OPHIS_{name}")
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


@contextmanager
def overriding(name: str, value: bool = True):
    """Force a flag on or off for a region. Capabilities build their scoped
    context managers on this (for example `heal.persisting()`)."""
    had = name in _overrides
    previous = _overrides.get(name)
    _overrides[name] = value
    try:
        yield
    finally:
        if had:
            _overrides[name] = previous
        else:
            _overrides.pop(name, None)
