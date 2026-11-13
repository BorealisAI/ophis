"""Faithful-control proof for the Ophis CPython fork (Phase 2, Task 1).

The fork (`cpython/`, see scripts/build_fork.sh) adds a repair-and-resolve
hook to failing name/attribute lookups, wired through
`sys._ophis_set_resolve_hook`. The hook
defaults to unset (a NULL PyInterpreterState field), so an unhooked fork must be
byte-for-byte behaviorally stock CPython 3.14.7 -- that's the "faithful
control" property these tests prove:

  - the fork reports the expected version
  - with no hook registered, a missing global still raises NameError, and
    the whole Phase 1 self-heal suite -- which predates and knows nothing
    about the fork -- passes unmodified when run *under* the fork
  - a slice of CPython's own regression suite still passes

Every test here needs the fork binary built (`scripts/build_fork.sh`) and
skips gracefully if it isn't present, the same way tests/test_model.py skips
without a downloaded model -- so plain `uv run python -m pytest` on a
fork-less machine stays green.
"""

import functools
import os
import subprocess
import sys
from pathlib import Path

import pytest

# Default resolution: <repo>/cpython is a gitignored signpost symlink at the
# repo root pointing at the local pinned fork checkout (see .gitignore,
# scripts/build_fork.sh). OPHIS_FORK_DIR overrides the directory (consistent
# with build_fork.sh); OPHIS_FORK_PY overrides the interpreter path directly
# and wins if both are set.
FORK_PY = Path(os.environ.get("OPHIS_FORK_PY", sys.executable))

needs_fork = pytest.mark.skipif(
    not FORK_PY.exists(),
    reason=(
        f"fork interpreter not built at {FORK_PY} -- run Tools/ophis/build.sh "
        "(override the location with OPHIS_FORK_DIR or OPHIS_FORK_PY)"
    ),
)


@functools.lru_cache(maxsize=1)
def _fork_has_pytest() -> bool:
    """Whether pytest is importable in the fork interpreter. Spawns a fork
    subprocess, so this is called lazily from inside a test body (never at
    collection time, unlike a module-level skipif) and cached -- plain
    collection (including unrelated -k runs) pays nothing for it."""
    if not FORK_PY.exists():
        return False
    result = subprocess.run([str(FORK_PY), "-c", "import pytest"], capture_output=True)
    return result.returncode == 0


# Recursion guard: test_phase1_suite_green_under_unhooked_fork below spawns
# `FORK_PY -m pytest -q` over this whole repo, which would otherwise collect
# THIS file and spawn another such subprocess, forking forever. The
# subprocess call excludes this file via --ignore as the primary defense;
# this env var is a second, independent guard in case that file is ever
# collected some other way (e.g. an unqualified `pytest` invocation).
_IN_FORK_SUBPROCESS = os.environ.get("_OPHIS_FORK_TEST_SUBPROCESS") == "1"


@needs_fork
def test_fork_reports_expected_version():
    result = subprocess.run(
        [str(FORK_PY), "--version"], capture_output=True, text=True, check=True
    )
    assert "3.14.7" in result.stdout


@needs_fork
def test_unhooked_fork_still_raises_nameerror():
    """Direct check of the faithful-control property: the resume hook is a
    NULL PyInterpreterState field by default, so an unhooked fork must behave
    exactly like stock CPython on a missing global -- NameError, not a
    repair."""
    result = subprocess.run(
        [str(FORK_PY), "-c", "missing_global_name_xyz"],
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "NameError" in result.stderr
    assert "missing_global_name_xyz" in result.stderr


@pytest.mark.skipif(
    _IN_FORK_SUBPROCESS,
    reason="recursion guard: this file is already running inside a fork subprocess",
)
@needs_fork
def test_phase1_suite_green_under_unhooked_fork():
    """The faithful-control proof: run the entire Phase 1 self-heal suite
    under the fork with the resume hook unset. If the fork is a faithful
    control, this is indistinguishable from running the suite under stock
    CPython 3.13 -- same pass/deselect counts as `uv run python -m pytest`.

    Excludes this file itself from the inner run (--ignore) and sets a
    recursion-guard env var as a second line of defense -- without it, the
    fork's `pytest -q` would collect THIS test, spawning another fork
    subprocess that does the same, forking forever.
    """
    if not _fork_has_pytest():
        pytest.skip(
            f"pytest not installed in the fork interpreter -- run: "
            f"{FORK_PY} -m ensurepip --upgrade && {FORK_PY} -m pip install pytest"
        )
    env = dict(os.environ, _OPHIS_FORK_TEST_SUBPROCESS="1")
    result = subprocess.run(
        [
            str(FORK_PY),
            "-m",
            "pytest",
            "-q",
            "--ignore=test_fork_faithful_control.py",
        ],
        cwd=Path(__file__).resolve().parent,
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, (
        "Phase 1 suite did not pass under the fork "
        "(hook unset should mean stock behavior)\n"
        f"--- stdout ---\n{result.stdout}\n--- stderr ---\n{result.stderr}"
    )


@needs_fork
def test_cpython_regression_subset_success():
    """A slice of CPython's own regression suite (grammar + bytecode
    disassembly) still passes under the fork -- the hook only touches the
    LOAD_GLOBAL failure path, not parsing or dis."""
    result = subprocess.run(
        [str(FORK_PY), "-m", "test", "test_grammar", "test_dis", "-q"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (
        f"CPython regression subset failed under the fork\n"
        f"--- stdout ---\n{result.stdout}\n--- stderr ---\n{result.stderr}"
    )
    assert "Result: SUCCESS" in result.stdout
