# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Central control surface for the runtime.

Every capability is controlled the same way:

- One model for the whole runtime, set once. `use_model(m)` in code, or the
  `OPHIS_MODEL` env var (a GGUF path). Both are read by `get_model()`, which
  builds the default (Gemma-4-12B) lazily on first use. Capabilities take an
  optional `model=` that falls back to this.
- A flag for global on/off, read with `flag("NAME")`, off by default, and
  other options read with `option("NAME")`. Both read, in this order: a scoped
  override made in code (`overriding`); the `-X ophis_<name>` option; the
  variable `OPHIS_<NAME>`, unless the interpreter was started with -E or -I;
  the default. The four startup switches (SMART_ERRORS, LIVE_HEAL, WORKBENCH,
  DISABLE_WORKBENCH) are fields of the interpreter's configuration, fixed at
  startup (`sys._ophis_config`): for them `flag()` reads a scoped override and
  then that field, and never the environment.
- A context manager for scoped on/off, provided by each capability.

This keeps the control ergonomics symmetric across posit, self-healing, smart
errors, and the harness apps.
"""
from __future__ import annotations

import os
import sys
from contextlib import contextmanager

_model = None
_overrides: dict = {}

# Switches the interpreter reads at startup into sys._ophis_config.
_STARTUP_FIELDS = {
    "SMART_ERRORS": "smart_errors",
    "LIVE_HEAL": "live_heal",
    "WORKBENCH": "workbench",
    "DISABLE_WORKBENCH": "disable_workbench",
}
_TRUE = ("1", "true", "yes", "on")

# Options that fail safe: their variable is read even when the interpreter was
# started with -E or -I, because ignoring it would silently run with less
# protection than the operator asked for. SEALED stops posit calling a brain;
# the only other such switch, OPHIS_DISABLE_WORKBENCH, is read by the
# interpreter itself (Python/initconfig.c). No other variable belongs here.
FAIL_SAFE_OPTIONS = frozenset({"SEALED"})


class OptionError(RuntimeError):
    """An option was given in a form that makes no sense for it."""


def _environment_applies(name: str) -> bool:
    return name in FAIL_SAFE_OPTIONS or not sys.flags.ignore_environment


def _xoption(name: str):
    """The -X ophis_<name> option: its string value, True when given bare, or
    None when absent."""
    return sys._xoptions.get("ophis_" + name.lower())


def option(name: str, default: str | None = None) -> str | None:
    """Read the library option `OPHIS_<NAME>` as a string: a scoped override
    made with `overriding`, else `-X ophis_<name>=VALUE`, else the variable
    unless the interpreter was started with -E or -I (except the fail-safe
    options, FAIL_SAFE_OPTIONS), else `default`. A bare `-X ophis_<name>` has
    no value, which is meaningless for a string option: it raises OptionError
    naming the option. (Boolean options are read with `flag`, where a bare -X
    means on.)"""
    if name in _overrides:
        value = _overrides[name]
        return default if value is None else value      # None: made unset
    x = _xoption(name)
    if x is not None:
        if x is True:
            raise OptionError(f"-X ophis_{name.lower()} needs a value: -X ophis_{name.lower()}=...")
        return str(x)
    if _environment_applies(name):
        value = os.environ.get("OPHIS_" + name)
        if value is not None:
            return value
    return default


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
        path = option("MODEL")
        _model = GemmaModel(model_path=path) if path else GemmaModel()
    return _model


def reset_model() -> None:
    """Clear the set model. Mainly for tests."""
    global _model
    _model = None


def flag(name: str, default: bool = False) -> bool:
    """Read the boolean `OPHIS_<NAME>`. A scoped override (see `overriding`)
    wins. For the four startup switches the next source is the interpreter's
    startup configuration (`sys._ophis_config`), which does not follow later
    changes to `os.environ`. For every other flag: `-X ophis_<name>` (bare
    means on, else 1/true/yes/on is on), then the variable unless -E or -I
    (except the fail-safe options, FAIL_SAFE_OPTIONS), then `default`. Truthy
    values: 1, true, yes, on."""
    if name in _overrides:
        value = _overrides[name]
        if value is None:                                # made unset
            return default
        if isinstance(value, str):                       # the way a variable is read
            return value.strip().lower() in _TRUE
        return bool(value)
    field = _STARTUP_FIELDS.get(name)
    if field is not None:
        return bool(getattr(sys._ophis_config, field))
    x = _xoption(name)
    if x is not None:
        return True if x is True else str(x).strip().lower() in _TRUE
    if _environment_applies(name):
        value = os.environ.get("OPHIS_" + name)
        if value is not None:
            return value.strip().lower() in _TRUE
    return default


@contextmanager
def overriding(name: str, value=True):
    """Force a flag on or off (or an option to a value) for a region. Capabilities build their scoped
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
