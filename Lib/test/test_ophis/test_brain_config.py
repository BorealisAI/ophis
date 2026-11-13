"""`breakpoint()`-style brain configuration for `posit` (Task: brain-config).

Mirrors Python's own `breakpoint()` / `sys.breakpointhook` / `PYTHONBREAKPOINT`
machinery, adapted to Ophis's `OPHIS_BRAIN` env var and `module:callable`
spec syntax (the entry-points convention, not PYTHONBREAKPOINT's dotted
form): `resolve_default_brain()` is the lazy resolver, `LazyLocalBrain` is
the "ships with a brain" default that defers loading a real model until the
first `decide()` call, `using()` is the scoped runtime override, and
`ensure_default_installed()` (called at import time) is what makes a bare
`posit` work under the fork with zero explicit setup.

STOCK-safe unit tests (fast, no fork, no model) live at the top. FORK tests
(skip if the fork isn't built) are below, resolved exactly like
tests/test_posit_keyword.py: the gitignored <repo>/cpython signpost symlink,
overridable via OPHIS_FORK_DIR / OPHIS_FORK_PY.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from ophis.substrate import volition
from ophis.substrate.volition import BRAIN_ENV_VAR, SealedVolitionError, VolitionError


# ---------------------------------------------------------------------------
# Shared test doubles / helpers (stock-safe section)
# ---------------------------------------------------------------------------


class ScriptedBrain:
    """Deterministic test double: `decide` returns the next scripted code
    string (or None once exhausted)."""

    name = "scripted"

    def __init__(self, codes):
        self.codes = list(codes)
        self.calls = 0

    def decide(self, point):
        self.calls += 1
        return self.codes.pop(0) if self.codes else None


def _frame():
    return sys._getframe(1)  # the caller's frame, not this helper's


@pytest.fixture(autouse=True)
def _clean_engine():
    # Clean BEFORE too, not just after: ensure_default_installed() runs at
    # this module's import time (collection time, before any test), so
    # under the fork -- where sys._ophis_set_volition_resolver exists --
    # _default_engine can already be non-None the first time any test in
    # this file runs. Resetting before guarantees every test here starts
    # from a known-clean slate regardless of interpreter or file/test order.
    volition.uninstall()
    yield
    volition.uninstall()


# ---------------------------------------------------------------------------
# resolve_default_brain()
# ---------------------------------------------------------------------------


def test_default_env_unset_returns_lazy_local_brain(monkeypatch):
    monkeypatch.delenv(BRAIN_ENV_VAR, raising=False)

    brain = volition.resolve_default_brain()

    assert isinstance(brain, volition.LazyLocalBrain)
    assert brain.name == "lazy-local"


def test_default_env_empty_string_also_returns_lazy_local_brain(monkeypatch):
    monkeypatch.setenv(BRAIN_ENV_VAR, "")

    brain = volition.resolve_default_brain()

    assert isinstance(brain, volition.LazyLocalBrain)


def test_default_resolution_never_constructs_a_real_local_model(monkeypatch):
    # Proves resolve_default_brain() is lazy: if it eagerly built
    # LLMBrain(LocalModel(...)), this monkeypatched LocalModel.__init__
    # would blow up. It doesn't -- construction is deferred to first decide().
    monkeypatch.delenv(BRAIN_ENV_VAR, raising=False)

    def _boom(*args, **kwargs):
        raise AssertionError("LocalModel must not be constructed resolving the default brain")

    monkeypatch.setattr("ophis.brains.model.LocalModel.__init__", _boom)

    brain = volition.resolve_default_brain()

    assert isinstance(brain, volition.LazyLocalBrain)
    assert brain._brain is None


def test_env_zero_signals_off(monkeypatch):
    monkeypatch.setenv(BRAIN_ENV_VAR, "0")

    assert volition.resolve_default_brain() is None


def test_module_colon_callable_spec_imports_and_calls_factory(monkeypatch, tmp_path):
    mod_path = tmp_path / "brain_config_fixture_good.py"
    mod_path.write_text(
        "class _Brain:\n"
        "    name = 'fixture-brain'\n"
        "    def decide(self, point):\n"
        "        return '1'\n"
        "\n"
        "def factory():\n"
        "    return _Brain()\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setenv(BRAIN_ENV_VAR, "brain_config_fixture_good:factory")

    brain = volition.resolve_default_brain()

    assert brain.name == "fixture-brain"
    assert brain.decide(None) == "1"


def test_malformed_spec_without_colon_raises(monkeypatch):
    monkeypatch.setenv(BRAIN_ENV_VAR, "not-a-valid-spec")

    with pytest.raises(VolitionError):
        volition.resolve_default_brain()


def test_spec_with_unimportable_module_raises(monkeypatch):
    monkeypatch.setenv(BRAIN_ENV_VAR, "no_such_module_xyz_123:factory")

    with pytest.raises(VolitionError):
        volition.resolve_default_brain()


def test_spec_with_missing_attribute_raises(monkeypatch):
    monkeypatch.setenv(BRAIN_ENV_VAR, "os:no_such_attr_xyz_123")

    with pytest.raises(VolitionError):
        volition.resolve_default_brain()


def test_spec_whose_factory_raises_wraps_in_volition_error(monkeypatch, tmp_path):
    mod_path = tmp_path / "brain_config_fixture_crash.py"
    mod_path.write_text(
        "def factory():\n"
        "    raise RuntimeError('boom')\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setenv(BRAIN_ENV_VAR, "brain_config_fixture_crash:factory")

    with pytest.raises(VolitionError):
        volition.resolve_default_brain()


def test_spec_returning_non_brain_raises(monkeypatch, tmp_path):
    mod_path = tmp_path / "brain_config_fixture_bad.py"
    mod_path.write_text(
        "def factory():\n"
        "    return object()\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setenv(BRAIN_ENV_VAR, "brain_config_fixture_bad:factory")

    with pytest.raises(VolitionError):
        volition.resolve_default_brain()


# ---------------------------------------------------------------------------
# LazyLocalBrain
# ---------------------------------------------------------------------------


def test_lazy_local_brain_construction_does_not_import_heavy_deps():
    # Constructing it directly must be cheap -- no model, no llama_cpp.
    brain = volition.LazyLocalBrain()
    assert brain.name == "lazy-local"
    assert brain._brain is None


def test_lazy_local_brain_loads_and_caches_on_first_decide(monkeypatch):
    get_model_calls = []

    class FakeModel:
        name = "fake-model"

    class FakeLLMBrain:
        def __init__(self, model):
            self.model = model
            self.name = f"llm:{model.name}"

        def decide(self, point):
            return "'decided'"

    def fake_get_model():
        get_model_calls.append(1)
        return FakeModel()

    # The default posit brain now wraps the one runtime model.
    monkeypatch.setattr("ophis.runtime.get_model", fake_get_model)
    monkeypatch.setattr("ophis.brains.llm.LLMBrain", FakeLLMBrain)

    brain = volition.LazyLocalBrain()
    assert brain.name == "lazy-local"  # unloaded name, per spec

    first = brain.decide(point="a point")
    second = brain.decide(point="another point")

    assert (first, second) == ("'decided'", "'decided'")
    assert len(get_model_calls) == 1  # runtime model fetched once, brain cached thereafter
    assert brain.name == "llm:fake-model"  # name updates once loaded


# ---------------------------------------------------------------------------
# using()
# ---------------------------------------------------------------------------


def test_using_installs_brain_for_the_block_and_resolves_posits():
    brain = ScriptedBrain(["7"])
    with volition.using(brain) as engine:
        assert engine.brain is brain
        value = volition._resolve_volition("a number", _frame(), [])
        assert value == 7


def test_using_restores_previously_installed_engine_after_block():
    original = ScriptedBrain(["1"])
    volition.install(original)
    original_engine = volition._default_engine

    override = ScriptedBrain(["2"])
    with volition.using(override):
        assert volition._default_engine is not original_engine
        assert volition._resolve_volition("x", _frame(), []) == 2

    assert volition._default_engine is original_engine
    assert volition._resolve_volition("x", _frame(), []) == 1


def test_using_restores_to_none_when_nothing_was_installed_before():
    assert volition._default_engine is None
    brain = ScriptedBrain(["3"])

    with volition.using(brain):
        assert volition._default_engine is not None

    assert volition._default_engine is None


def test_using_restores_previous_engine_even_on_exception():
    original = ScriptedBrain(["1"])
    volition.install(original)
    original_engine = volition._default_engine

    with pytest.raises(RuntimeError):
        with volition.using(ScriptedBrain(["2"])):
            raise RuntimeError("boom")

    assert volition._default_engine is original_engine


def test_using_with_no_brain_argument_resolves_the_default(monkeypatch):
    monkeypatch.delenv(BRAIN_ENV_VAR, raising=False)

    with volition.using() as engine:
        assert isinstance(engine.brain, volition.LazyLocalBrain)
        assert engine.sealed is False


def test_using_with_env_zero_installs_sealed_engine(monkeypatch):
    monkeypatch.setenv(BRAIN_ENV_VAR, "0")

    with volition.using() as engine:
        assert engine.sealed is True
        with pytest.raises(SealedVolitionError):
            volition._resolve_volition("x", _frame(), [])


# ---------------------------------------------------------------------------
# ensure_default_installed()
# ---------------------------------------------------------------------------


def test_ensure_default_installed_is_noop_when_fork_api_absent(monkeypatch):
    # Simulated via monkeypatch rather than relying on the ambient
    # interpreter: this file's own tests get run BOTH by plain stock pytest
    # AND (via test_fork_faithful_control.py's whole-suite-under-the-fork
    # check) by the fork interpreter itself, where the real attribute DOES
    # exist. Removing it here -- regardless of which interpreter is actually
    # running -- pins down the "absent -> no-op" half of the guard
    # deterministically. Must never install anything, preserving the
    # "direct seam raises if nothing installed" contract
    # test_volition_engine.py pins down.
    monkeypatch.delattr(sys, "_ophis_set_volition_resolver", raising=False)
    assert volition._default_engine is None

    volition.ensure_default_installed()

    assert volition._default_engine is None


def test_ensure_default_installed_installs_default_when_fork_api_present(monkeypatch):
    # The other half of the guard: simulate "fork API present" on whatever
    # interpreter is actually running this test, so the assertion doesn't
    # depend on being run under the real fork.
    registered = []
    monkeypatch.setattr(
        sys, "_ophis_set_volition_resolver", registered.append, raising=False
    )
    monkeypatch.delenv(BRAIN_ENV_VAR, raising=False)
    assert volition._default_engine is None

    volition.ensure_default_installed()

    assert volition._default_engine is not None
    assert isinstance(volition._default_engine.brain, volition.LazyLocalBrain)
    assert registered  # the resolver was registered via the (faked) API


def test_ensure_default_installed_does_not_clobber_an_existing_engine():
    brain = ScriptedBrain(["9"])
    volition.install(brain)
    engine = volition._default_engine

    volition.ensure_default_installed()

    assert volition._default_engine is engine  # unchanged, even hypothetically


# ---------------------------------------------------------------------------
# FORK tests: prove the fork actually ships with a brain, end to end.
# ---------------------------------------------------------------------------

FORK_PY = Path(os.environ.get("OPHIS_FORK_PY", sys.executable))

needs_fork = pytest.mark.skipif(
    not FORK_PY.exists(),
    reason=(
        f"fork interpreter not built at {FORK_PY} -- run Tools/ophis/build.sh "
        "(override the location with OPHIS_FORK_DIR or OPHIS_FORK_PY)"
    ),
)


def run_under_fork(script: str, *, extra_pythonpath: str = "", extra_env: dict | None = None):
    env = dict(os.environ)
    pythonpath_parts = []
    if extra_pythonpath:
        pythonpath_parts.insert(0, extra_pythonpath)
        env["PYTHONPATH"] = os.pathsep.join(pythonpath_parts) + os.pathsep + env.get("PYTHONPATH", "")
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [str(FORK_PY), "-c", textwrap.dedent(script)],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=60,
        env=env,
    )


def payload(result: subprocess.CompletedProcess) -> dict:
    assert result.returncode == 0, (
        f"fork subprocess failed (rc={result.returncode})\n"
        f"stdout: {result.stdout}\nstderr: {result.stderr}"
    )
    return json.loads(result.stdout.strip().splitlines()[-1])


SCRIPTED_FIXTURE_SOURCE = """\
class ScriptedBrain:
    name = "scripted-default"
    def __init__(self):
        self.points = []
    def decide(self, point):
        self.points.append(point)
        return "42"

def factory():
    return ScriptedBrain()
"""


@needs_fork
def test_bare_posit_resolves_via_the_default_with_no_explicit_install(tmp_path):
    """Merely IMPORTING ophis.substrate.volition, with OPHIS_BRAIN pointed
    at a scripted-brain factory, is enough to make a bare `posit "x"`
    resolve -- no explicit install() call anywhere in the posit-bearing
    code. This is the "ships with a brain" proof."""
    fixture = tmp_path / "brain_config_fixture_default.py"
    fixture.write_text(SCRIPTED_FIXTURE_SOURCE)

    result = run_under_fork(
        """
        import json
        from ophis.substrate import volition  # import-time side effect only

        value = posit "x"
        print(json.dumps({"value": value, "sealed": volition._default_engine.sealed}))
        """,
        extra_pythonpath=str(tmp_path),
        extra_env={"OPHIS_BRAIN": "brain_config_fixture_default:factory"},
    )
    data = payload(result)
    assert data["value"] == 42
    assert data["sealed"] is False


@needs_fork
def test_using_overrides_inside_block_and_restores_after(tmp_path):
    fixture = tmp_path / "brain_config_fixture_override.py"
    fixture.write_text(SCRIPTED_FIXTURE_SOURCE)

    result = run_under_fork(
        """
        import json
        from ophis.substrate import volition

        class OtherBrain:
            name = "other"
            def decide(self, point):
                return "99"

        before_engine = volition._default_engine
        with volition.using(OtherBrain()):
            inside = posit "y"
            mid_engine = volition._default_engine
        after_engine = volition._default_engine

        print(json.dumps({
            "inside": inside,
            "changed_during": mid_engine is not before_engine,
            "restored": after_engine is before_engine,
        }))
        """,
        extra_pythonpath=str(tmp_path),
        extra_env={"OPHIS_BRAIN": "brain_config_fixture_override:factory"},
    )
    data = payload(result)
    assert data["inside"] == 99
    assert data["changed_during"] is True
    assert data["restored"] is True


@needs_fork
def test_ophis_brain_zero_makes_bare_posit_raise_sealed_volition_error():
    result = run_under_fork(
        """
        import json
        from ophis.substrate import volition

        try:
            posit "z"
        except volition.SealedVolitionError as e:
            print(json.dumps({"type": type(e).__name__, "msg": str(e)}))
        else:
            print(json.dumps({"type": "no-error", "msg": ""}))
        """,
        extra_env={"OPHIS_BRAIN": "0"},
    )
    data = payload(result)
    assert data["type"] == "SealedVolitionError"
