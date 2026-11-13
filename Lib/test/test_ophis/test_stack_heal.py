"""Stack-aware healing with a scripted model: the crash is in one function but
the fix is applied to the causing function, and the heal is verified by re-run.
No weights, no source persistence (persist=False)."""
import pytest

from ophis.harness.apps.stack_heal import stack_aware_heal
from ophis.harness.model import FinalAnswer, ScriptedModel, ToolCall


def _compute_rate(region):
    return {"US": 0.07}.get(region)  # None for an unknown region


@pytest.fixture(autouse=True)
def _restore_compute_rate():
    # A successful heal hot-swaps _compute_rate's code in memory; undo it so
    # tests do not leak the patch into one another.
    original = _compute_rate.__code__
    yield
    _compute_rate.__code__ = original


def _finalize(subtotal, rate):
    return subtotal * (1 + rate)  # crashes on None


def _process(order):
    return _finalize(order["subtotal"], _compute_rate(order["region"]))


def test_stack_aware_heal_fixes_the_causing_function_not_the_crash_site():
    # Phase 1 investigation names _compute_rate; phase 2 (.chat) returns the fix.
    model = ScriptedModel(
        [ToolCall("walk_stack", {}),
         FinalAnswer("The symptom is in _finalize, but the fix belongs in _compute_rate, "
                     "which returns None for an unknown region.")],
        chat_reply="```python\ndef _compute_rate(region):\n    return {'US': 0.07}.get(region, 0.0)\n```",
    )

    report = stack_aware_heal(
        lambda: _process({"region": "APAC", "subtotal": 100}),
        model=model, persist=False,
    )

    assert report.healed
    assert report.target.endswith("_compute_rate")   # the cause, not _finalize (the crash site)
    assert report.result == 100.0                     # 100 * (1 + 0.0)
    assert _compute_rate("APAC") == 0.0               # the fix is live


def test_stack_aware_heal_reports_when_no_function_is_identified():
    model = ScriptedModel([FinalAnswer("I could not determine anything.")], chat_reply="")
    report = stack_aware_heal(
        lambda: _process({"region": "APAC", "subtotal": 100}),
        model=model, persist=False,
    )
    assert not report.healed and "could not identify" in report.error
