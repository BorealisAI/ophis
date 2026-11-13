import pytest

from ophis.harness.model import ScriptedModel, ToolCall, FinalAnswer
import sys

from ophis.harness.apps.smart_errors import (
    SmartError, enable_from_env, explain_exception, smart_boundary,
)


def _boom():
    secret = 41  # a real local the model can read via a tool
    raise ValueError("kaboom")


def test_explain_exception_investigates_then_explains():
    try:
        _boom()
    except ValueError as e:
        exc = e
    # scripted: read the failing frame's locals, then explain
    model = ScriptedModel([ToolCall("read_locals", {"frame_index": 0}),
                           FinalAnswer("ValueError in _boom; local secret=41 was in scope.")])
    text = explain_exception(exc, model=model)
    assert "ValueError" in text and "secret" in text


def test_smart_boundary_wraps_any_exception_as_smarterror_with_lazy_explanation():
    model = ScriptedModel([FinalAnswer("It failed because the value was None.")])
    with pytest.raises(SmartError) as excinfo:
        with smart_boundary(model):
            raise ValueError("boom")

    err = excinfo.value
    assert isinstance(err.original, ValueError) and str(err.original) == "boom"
    # the model is only consulted when the explanation is accessed
    assert model.calls == []
    assert "value was None" in err.explanation
    assert model.calls  # now it was consulted


def test_smart_boundary_passes_a_clean_block_through():
    model = ScriptedModel([])  # never consulted
    with smart_boundary(model):
        value = 1 + 1
    assert value == 2


def test_enable_from_env_installs_the_hook_only_when_the_flag_is_set(monkeypatch):
    original = sys.excepthook
    try:
        monkeypatch.delenv("OPHIS_SMART_ERRORS", raising=False)
        assert enable_from_env(ScriptedModel([])) is False
        assert sys.excepthook is original

        monkeypatch.setenv("OPHIS_SMART_ERRORS", "1")
        assert enable_from_env(ScriptedModel([])) is True
        assert sys.excepthook is not original
    finally:
        sys.excepthook = original
