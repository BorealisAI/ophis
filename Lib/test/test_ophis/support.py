# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Shared base class and helpers for the Ophis tests.

`OphisTestCase` gives each test a clean volition engine, a temporary
directory (`tmp_path`), reversible patching helpers (`setattr`, `setenv`,
`chdir`, ...), and `requires_models` gates the tests that need the model
weights.
"""
import importlib
import os
import pathlib
import shutil
import sys
import tempfile
import unittest

from test.support import os_helper

from ophis.substrate import volition


_MISSING = object()

MODELS_ENV = "OPHIS_TEST_MODELS"


def gemma_path():
    """The Gemma weights the model-gated tests load: OPHIS_MODEL if set,
    else the file `python -m ophis.setup` installs."""
    from ophis.brains.model import default_model_path
    return default_model_path()


def workbench_built():
    """False for a Python configured --without-ophis-workbench, where
    `ophis.workbench` is a stub that refuses to import."""
    try:
        import ophis.workbench.entry  # noqa: F401
    except ImportError:
        return False
    return True


requires_workbench = unittest.skipUnless(
    workbench_built(), "this Python was built --without-ophis-workbench")


def requires_models(test):
    """Skip unless OPHIS_TEST_MODELS=1 (these tests need the model weights,
    installed by `python -m ophis.setup`; see Tools/ophis/README.md).  Works
    on a test method or on a whole test class."""
    return unittest.skipUnless(
        os.environ.get(MODELS_ENV) == "1",
        f"needs the model weights: run python -m ophis.setup, then set {MODELS_ENV}=1",
    )(test)


def _resolve_target(target):
    """Turn "pkg.mod.Class.attr" into (object, "attr"), like monkeypatch."""
    path, _, name = target.rpartition(".")
    if not path:
        raise TypeError(f"must be a dotted path, got {target!r}")
    parts = path.split(".")
    obj = importlib.import_module(parts[0])
    for i, part in enumerate(parts[1:], 1):
        try:
            obj = getattr(obj, part)
        except AttributeError:
            obj = importlib.import_module(".".join(parts[: i + 1]))
    return obj, name


class OphisTestCase(unittest.TestCase):
    def setUp(self):
        # The volition engine keeps module-level state (the installed engine
        # and, under the fork, a resolver registered through
        # sys._ophis_set_volition_resolver) that outlives a test. Reset it
        # before and after every test so isolation does not depend on file
        # order or on which tests were selected.
        super().setUp()
        volition.uninstall()
        self.addCleanup(volition.uninstall)

    # -- temporary directory (per-test temp dir) ---------------------------

    @property
    def tmp_path(self):
        path = self.__dict__.get("_tmp_path")
        if path is None:
            # Short on purpose: a Unix socket path is limited to about 100
            # bytes, and a parallel regrtest worker's own temporary directory
            # can be longer than that.
            base = tempfile.gettempdir()
            if len(base) > 30 and os.path.isdir("/tmp"):
                base = "/tmp"
            path = pathlib.Path(tempfile.mkdtemp(prefix="oph_", dir=base)).resolve()
            self.addCleanup(shutil.rmtree, path, ignore_errors=True)
            self._tmp_path = path
        return path

    # -- monkeypatch replacements -----------------------------------------

    def setattr(self, target, name=_MISSING, value=_MISSING, *, raising=True):
        """setattr(obj, "name", value) or setattr("pkg.mod.attr", value)."""
        if value is _MISSING:
            if name is _MISSING:
                raise TypeError("setattr needs a value")
            target, name, value = (*_resolve_target(target), name)
        old = getattr(target, name, _MISSING)
        if old is _MISSING and raising:
            raise AttributeError(f"{target!r} has no attribute {name!r}")
        self._restore_attr_later(target, name, old)
        setattr(target, name, value)

    def delattr(self, target, name, *, raising=True):
        old = getattr(target, name, _MISSING)
        if old is _MISSING:
            if raising:
                raise AttributeError(f"{target!r} has no attribute {name!r}")
            return
        self._restore_attr_later(target, name, old)
        delattr(target, name)

    def _restore_attr_later(self, target, name, old):
        def restore():
            if old is _MISSING:
                if hasattr(target, name):
                    delattr(target, name)
            else:
                setattr(target, name, old)
        self.addCleanup(restore)

    def setitem(self, mapping, key, value):
        old = mapping.get(key, _MISSING)
        self._restore_item_later(mapping, key, old)
        mapping[key] = value

    def delitem(self, mapping, key, *, raising=True):
        if key not in mapping:
            if raising:
                raise KeyError(key)
            return
        self._restore_item_later(mapping, key, mapping[key])
        del mapping[key]

    def _restore_item_later(self, mapping, key, old):
        def restore():
            if old is _MISSING:
                mapping.pop(key, None)
            else:
                mapping[key] = old
        self.addCleanup(restore)

    def _env(self):
        env = self.__dict__.get("_env_guard")
        if env is None:
            env = self.enterContext(os_helper.EnvironmentVarGuard())
            self._env_guard = env
        return env

    # OPHIS_* library options are not read from the environment when the test
    # suite itself runs under -E (as `make test` and --fast-ci do), so setenv and
    # delenv on one also make a scoped runtime override with the same value.
    # The four startup switches are not options (they are fixed at startup).
    _STARTUP_SWITCHES = ("SMART_ERRORS", "LIVE_HEAL", "WORKBENCH", "DISABLE_WORKBENCH")

    def _option_name(self, name):
        if name.startswith("OPHIS_") and name[6:] not in self._STARTUP_SWITCHES:
            return name[6:]
        return None

    def _override_option(self, option, value):
        from ophis import runtime
        self.enterContext(runtime.overriding(option, value))

    def _raw_setenv(self, name, value):
        self._env().set(name, str(value))

    def _raw_delenv(self, name, *, raising=True):
        if name not in os.environ:
            if raising:
                raise KeyError(name)
            return
        self._env().unset(name)

    def setenv(self, name, value):
        self._raw_setenv(name, value)
        option = self._option_name(name)
        if option:
            self._override_option(option, str(value))

    def delenv(self, name, *, raising=True):
        self._raw_delenv(name, raising=raising)
        option = self._option_name(name)
        if option:
            self._override_option(option, None)        # None: unset, so the default

    def set_workbench_disabled(self, disabled=True):
        """Make the workbench guard see the startup switch OPHIS_DISABLE_WORKBENCH
        as `disabled` for the rest of the test. The real switch is interpreter
        configuration fixed at startup, so a test that needs it either runs a
        subprocess or patches the guard's one private reading function, as
        this does."""
        from ophis.workbench import entry
        self.setattr(entry, "_startup_disabled", lambda: bool(disabled))

    def chdir(self, path):
        self.enterContext(os_helper.change_cwd(os.fspath(path)))

    def syspath_prepend(self, path):
        saved = sys.path[:]
        def restore():
            sys.path[:] = saved
            importlib.invalidate_caches()
        self.addCleanup(restore)
        sys.path.insert(0, os.fspath(path))
        importlib.invalidate_caches()
