"""Repo-wide test isolation for the volition engine's module-level state.

`ophis.substrate.volition` keeps its installed engine in a module-level
global (`_default_engine`) and, under the fork, registers a resolver via
`sys._ophis_set_volition_resolver` -- state that persists across tests in
the same process unless explicitly cleaned up. Individual test files already
clean up after themselves (see the autouse fixtures in
test_volition_engine.py / test_brain_config.py), but that only protects
tests running in the SAME file, in file-load order -- selecting a single
test by node id (`pytest tests/test_volition_engine.py::test_x`) or `-k`, or
simply reordering files, previously could see leftover state from whatever
ran (or didn't run) before it.

This autouse, repo-wide fixture makes isolation structural instead of
incidental: reset to a clean slate before AND after every test, regardless
of file, order, or selection. `volition.uninstall()` already does exactly
the reset needed -- clears `_default_engine` to `None` and clears the fork
resolver to `None` (a no-op on stock Python) -- so this fixture is a thin
wrapper making that reset unconditional and universal.
"""
from __future__ import annotations

import pytest

from ophis.substrate import volition


@pytest.fixture(autouse=True)
def _reset_volition_engine():
    volition.uninstall()
    yield
    volition.uninstall()
