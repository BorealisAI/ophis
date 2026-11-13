"""The resumable substrate — bridges the fork's resume hook to the Brain
(Phase 2, Task 4).

ophis.substrate.interpreter.ResumableSubstrate installs a Python-level hook
via sys._ophis_set_resolve_hook that turns a failing name/attribute lookup
into a ResumableFault, asks the brain, and resumes with the brain's answer --
or declines (returns None), letting the original NameError/AttributeError
raise, when the brain has no opinion, has no `observe_resumable` method, or
itself raises.

Since the hook API only exists on the fork interpreter, the real assertions
below only run for real under `cpython/python.exe`. Same two-tier shape as
tests/test_fork_faithful_control.py:
  - the tests are ordinary unittest methods in this class, gated by
    `needs_hook_api` so they SKIP (not error) under stock CPython
  - `test_runs_under_fork` spawns the fork's own `python.exe -m unittest` over
    this same file so the gated tests actually execute for real; a
    recursion-guard env var stops that inner run from spawning yet another
    subprocess
  - `test_module_imports_cleanly_on_stock_python` and
    `test_install_raises_clear_error_without_hook_api` pin down stock-Python
    behavior: importing this module never explodes, and install() fails
    loudly (not silently) when the fork API is missing

Fork resolution matches tests/test_resume_capi.py / tests/test_resume_sites.py:
the gitignored <repo>/cpython signpost symlink, overridable via
OPHIS_FORK_DIR / OPHIS_FORK_PY.
"""
from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path

from ophis.substrate import volition
from ophis.substrate.interpreter import ResumableSubstrate

from test.test_ophis.support import OphisTestCase

FORK_PY = Path(os.environ.get("OPHIS_FORK_PY", sys.executable))

HAS_HOOK_API = hasattr(sys, "_ophis_set_resolve_hook")
needs_hook_api = unittest.skipIf(
    not HAS_HOOK_API,
    (
        "requires the fork's sys._ophis_set_resolve_hook API -- run under "
        f"{FORK_PY} (see test_runs_under_fork)"
    ),
)
needs_fork = unittest.skipIf(
    not FORK_PY.exists(),
    (
        f"fork interpreter not built at {FORK_PY} -- run Tools/ophis/build.sh "
        "(override the location with OPHIS_FORK_DIR or OPHIS_FORK_PY)"
    ),
)

# Recursion guard: test_runs_under_fork spawns `FORK_PY -m unittest` over THIS
# file. Without the guard, that inner run would hit test_runs_under_fork
# again and spawn another subprocess, forking forever.
_IN_FORK_SUBPROCESS = os.environ.get("_OPHIS_FORK_TEST_SUBPROCESS") == "1"


class ScriptedResumer:
    """Repairs the name 'zzz' with 100, declines everything else, and
    records every ResumableFault it was asked to observe."""

    name = "scripted-resumer"

    def __init__(self):
        self.faults = []

    def observe_resumable(self, fault):
        self.faults.append(fault)
        return 100 if fault.name == "zzz" else None


class BuggyBrain:
    """observe_resumable always raises -- must decline, not crash."""

    name = "buggy"

    def observe_resumable(self, fault):
        raise RuntimeError("brain bug")


class NoOpinionBrain:
    """No observe_resumable at all -- must decline everything."""

    name = "no-opinion"


class BadRepr:
    """A local whose __repr__ raises -- the hook must not let that leak out
    as an unrelated internal exception in place of the expected error."""

    def __repr__(self):
        raise RuntimeError("no repr for you")


class SubstrateTests(OphisTestCase):
    @needs_hook_api
    def test_name_fault_resumes_with_brain_supplied_value(self):
        brain = ScriptedResumer()
        with ResumableSubstrate(brain):
            value = (lambda: zzz + 5)()  # noqa: F821 -- intentionally missing
        self.assertEqual(value, 105)

    @needs_hook_api
    def test_name_fault_shape_qualname_kind_and_local_vars(self):
        brain = ScriptedResumer()

        def outer():
            def inner():
                x = 10
                label = "at-fault"
                items = [1, 2, 3]  # noqa: F841 -- present to prove repr(), not live object
                return zzz + x  # noqa: F821 -- intentionally missing

            return inner()

        with ResumableSubstrate(brain):
            value = outer()

        self.assertEqual(value, 110)
        self.assertEqual(len(brain.faults), 1)
        fault = brain.faults[0]
        self.assertEqual(fault.name, "zzz")
        self.assertEqual(fault.kind, "name")
        self.assertIsNone(fault.obj)
        self.assertTrue(fault.qualname.endswith("outer.<locals>.inner"))
        self.assertEqual(fault.local_vars["x"], "10")
        self.assertEqual(fault.local_vars["label"], "'at-fault'")
        self.assertEqual(fault.local_vars["items"], "[1, 2, 3]")

        # The brain-facing surface is strings-only, never the live PEP 667
        # f_locals proxy: in 3.13 a RAW hook (sys._ophis_set_resolve_hook)
        # receives a writable proxy onto the live fast-locals, but
        # ResumableSubstrate hands the brain only repr() snapshots
        # (ResumableFault.local_vars: dict[str, str]). Mutating what the brain
        # got can never reach back into the frame -- these are plain str values,
        # not views onto anything live. Assert that invariant holds for every
        # value, not just the ones asserted above by content.
        self.assertTrue(fault.local_vars, msg="expected at least one captured local")
        self.assertTrue(all(type(v) is str for v in fault.local_vars.values()))

    @needs_hook_api
    def test_attr_fault_has_kind_attr_and_carries_obj(self):
        class Widget:
            pass

        w = Widget()

        class AttrResumer:
            name = "attr-resumer"

            def __init__(self):
                self.faults = []

            def observe_resumable(self, fault):
                self.faults.append(fault)
                return 7 if fault.name == "missing_attr" else None

        brain = AttrResumer()

        def compute(o):
            base = 100
            return base + o.missing_attr

        with ResumableSubstrate(brain):
            value = compute(w)

        self.assertEqual(value, 107)
        self.assertEqual(len(brain.faults), 1)
        fault = brain.faults[0]
        self.assertEqual(fault.name, "missing_attr")
        self.assertEqual(fault.kind, "attr")
        self.assertIs(fault.obj, w)
        self.assertTrue(fault.qualname.endswith("compute"))

    @needs_hook_api
    def test_unhandled_name_still_raises_nameerror(self):
        brain = ScriptedResumer()
        with ResumableSubstrate(brain):
            with self.assertRaises(NameError):
                (lambda: totally_unhandled_name_xyz)()  # noqa: F821

    @needs_hook_api
    def test_brain_without_observe_resumable_declines_everything(self):
        with ResumableSubstrate(NoOpinionBrain()):
            with self.assertRaises(NameError):
                (lambda: some_name_nobody_handles)()  # noqa: F821

    @needs_hook_api
    def test_brain_exception_declines_instead_of_crashing(self):
        with ResumableSubstrate(BuggyBrain()):
            with self.assertRaises(NameError):
                (lambda: buggy_brain_wont_help)()  # noqa: F821

    @needs_hook_api
    def test_repr_raising_local_still_raises_normal_error_not_repr_exception(self):
        brain = ScriptedResumer()

        def faulty():
            bad = BadRepr()  # noqa: F841 -- present in locals so its repr is attempted
            return totally_unhandled_name_for_repr_test  # noqa: F821

        with ResumableSubstrate(brain):
            with self.assertRaises(NameError):
                faulty()

    @needs_hook_api
    def test_uninstall_restores_previously_registered_hook(self):
        def sentinel_hook(op_id, frame, operands, exception):
            return (999,)

        sys._ophis_set_resolve_hook(sentinel_hook)
        try:
            brain = ScriptedResumer()
            substrate = ResumableSubstrate(brain)
            substrate.install()
            substrate.uninstall()
            self.assertIs(sys._ophis_get_resolve_hook(), sentinel_hook)
        finally:
            sys._ophis_set_resolve_hook(None)

    @needs_hook_api
    def test_install_uninstall_round_trip_restores_stock_behavior(self):
        brain = ScriptedResumer()
        substrate = ResumableSubstrate(brain)

        substrate.install()
        value = (lambda: zzz + 1)()  # noqa: F821
        self.assertEqual(value, 101)

        substrate.uninstall()
        with self.assertRaises(NameError):
            (lambda: zzz)()  # noqa: F821

        # uninstall() is idempotent
        substrate.uninstall()

    @needs_hook_api
    def test_eval_code_restores_resume_hook_after_eval(self):
        """Finding 2, focused guard check: volition._eval_code suspends whatever
        resume hook is installed for the duration of its eval() and restores it
        afterward -- whether the eval succeeds or fails the gate."""
        sentinel_calls = []

        def sentinel_hook(op_id, frame, operands, exception):
            sentinel_calls.append(operands[-1])
            return None  # decline everything

        sys._ophis_set_resolve_hook(sentinel_hook)
        try:
            gate, value = volition._eval_code("1 + 1", {})
            self.assertTrue(gate.passed)
            self.assertEqual(value, 2)
            self.assertIs(sys._ophis_get_resolve_hook(), sentinel_hook)
            self.assertEqual(sentinel_calls, [])  # hook was suspended, never consulted

            # Code that fails with a NameError must not consult the hook either
            # (that's the whole point of suspending it) and must still restore
            # it afterward.
            gate2, _ = volition._eval_code("undefined_xyz + 1", {})
            self.assertFalse(gate2.passed)
            self.assertEqual(sentinel_calls, [])
            self.assertIs(sys._ophis_get_resolve_hook(), sentinel_hook)
        finally:
            sys._ophis_set_resolve_hook(None)

    @needs_hook_api
    def test_resume_hook_does_not_fire_inside_volition_gated_eval(self):
        """Finding 2, composed-substrates regression: with a ResumableSubstrate
        installed AND the volition engine resolving a posit whose synthesized
        code references an unknown name, the eval must gate-reject (VolitionError
        after bounded retries) rather than have the resume brain silently repair
        the missing name -- which would quietly change the gate's semantics.

        ScriptedResumer (defined above) repairs the name 'zzz' with 100 if asked;
        if the resume hook were NOT suspended during _eval_code's eval, this
        posit's synthesized code ('zzz + 1') would resolve to 101 instead of
        being gate-rejected, and resume_brain.faults would be non-empty.
        """
        resume_brain = ScriptedResumer()

        class BadCodeBrain:
            name = "bad-code"

            def decide(self, point):
                return "zzz + 1"  # references a name that doesn't exist here

        with ResumableSubstrate(resume_brain):
            volition.install(BadCodeBrain(), max_attempts=2)
            try:
                frame = sys._getframe(0)
                with self.assertRaises(volition.VolitionError):
                    volition._resolve_volition("anything", frame, [])
            finally:
                volition.uninstall()

        self.assertEqual(resume_brain.faults, [])

    def test_module_imports_cleanly_on_stock_python(self):
        """Importing ophis.substrate.interpreter must never explode, even off
        the fork -- it's imported unconditionally at module load, above."""
        import ophis.substrate.interpreter as mod

        self.assertTrue(hasattr(mod, "ResumableSubstrate"))

    @unittest.skipIf(HAS_HOOK_API, "only meaningful without the fork's hook API")
    def test_install_raises_clear_error_without_hook_api(self):
        substrate = ResumableSubstrate(NoOpinionBrain())
        with self.assertRaisesRegex(RuntimeError, "fork"):
            substrate.install()

    @unittest.skipIf(
        _IN_FORK_SUBPROCESS,
        "recursion guard: this file is already running inside a fork subprocess",
    )
    @needs_fork
    def test_runs_under_fork(self):
        """Actually exercises the @needs_hook_api tests above by re-running this
        file under the fork's own unittest -- the hook API only exists there."""
        env = dict(os.environ, _OPHIS_FORK_TEST_SUBPROCESS="1")
        result = subprocess.run(
            [str(FORK_PY), "-m", "unittest", "-q", Path(__file__).name],
            cwd=Path(__file__).resolve().parent,
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(
            result.returncode,
            0,
            "substrate suite did not pass under the fork\n"
            f"--- stdout ---\n{result.stdout}\n--- stderr ---\n{result.stderr}",
        )
