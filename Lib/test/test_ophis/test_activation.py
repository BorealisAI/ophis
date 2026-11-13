"""Interpreter/env-driven activation on the fork: posit self-bootstraps its
resolver (no import), OPHIS_SMART_ERRORS installs the excepthook at startup
(no code), and OPHIS_LIVE_HEAL installs a process-wide resolve handler that heals
only would-be-uncaught failures (see docs/findings/live-healing-global.md)."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

needs_fork = pytest.mark.skipif(
    not hasattr(sys, "_ophis_set_resolve_hook"), reason="requires the Ophis fork"
)
FORK_PY = Path(sys.executable)


def _run(code, **env_extra):
    env = dict(os.environ, **env_extra)
    return subprocess.run([str(FORK_PY), "-c", code], capture_output=True,
                          text=True, cwd=tempfile.gettempdir(), env=env, timeout=60)


@needs_fork
def test_posit_self_bootstraps_with_no_import():
    # A bare posit, no imports at all. The interpreter imports ophis on first use
    # to register the resolver (OPHIS_BRAIN=0 -> no brain -> fast VolitionError,
    # no model load), which proves the bootstrap happened.
    code = (
        "import sys\n"
        "def ok(x):\n"
        "    'y'\n"
        "    return True\n"
        "msg = ''\n"
        "try:\n"
        "    v: ok = posit 'x' given 'q'\n"
        "except Exception as e:\n"
        "    msg = str(e)\n"
        "print('REGISTERED', sys._ophis_get_volition_resolver() is not None)\n"
        "print('NOT_MISSING', 'no volition resolver is registered' not in msg)\n"
    )
    r = _run(code, OPHIS_BRAIN="0")
    assert r.returncode == 0, r.stderr
    assert "REGISTERED True" in r.stdout
    assert "NOT_MISSING True" in r.stdout


@needs_fork
def test_smart_errors_activates_from_env_flag():
    r = _run("import sys; print('HOOK', sys.excepthook.__module__)",
             OPHIS_SMART_ERRORS="1")
    assert r.returncode == 0, r.stderr
    assert "HOOK ophis.harness.apps.smart_errors" in r.stdout


@needs_fork
def test_no_flags_leaves_the_excepthook_default():
    r = _run("import sys; print('HOOK', getattr(sys.excepthook, '__module__', '?'))")
    assert r.returncode == 0, r.stderr
    assert "ophis" not in r.stdout


@needs_fork
def test_live_heal_activates_globally_from_env():
    # OPHIS_LIVE_HEAL installs a process-wide handler at startup; a scripted model
    # is swapped in so the test does not load Gemma. An uncaught failure heals.
    code = (
        "import sys\n"
        "assert sys._ophis_get_resolve_hook() is not None\n"
        "from ophis.resolve import set_handler\n"
        "from ophis.harness.apps.live_heal import make_handler\n"
        "from ophis.harness.model import ScriptedModel\n"
        "set_handler(make_handler(ScriptedModel([], chat_reply='0.0')))\n"
        "d = {'US': 1.0}\n"
        "print('HEALED', d['APAC'])\n"
    )
    r = _run(code, OPHIS_LIVE_HEAL="1")
    assert r.returncode == 0, r.stderr
    assert "HEALED 0.0" in r.stdout
