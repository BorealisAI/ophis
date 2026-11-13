import pytest
from ophis.harness.tools import Tool, ToolRegistry, ToolResult


def _echo(text: str) -> str:
    return text.upper()


def _make_tool():
    return Tool(
        name="echo",
        description="Uppercase the text.",
        parameters={"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
        fn=_echo,
    )


def test_tool_call_runs_fn_and_wraps_result():
    r = _make_tool().call({"text": "hi"})
    assert r == ToolResult(ok=True, content="HI", error=None)


def test_tool_call_missing_required_arg_is_a_clean_error_not_a_raise():
    r = _make_tool().call({})  # missing "text"
    assert r.ok is False and "text" in r.error


def test_tool_call_missing_arg_error_restates_the_signature():
    tool = Tool("read_locals", "read locals",
                {"type": "object", "properties": {"frame_index": {"type": "integer"}}, "required": ["frame_index"]},
                lambda frame_index: frame_index)
    r = tool.call({})
    assert r.ok is False
    assert "frame_index" in r.error and "integer" in r.error  # signature restated for retry


def test_tool_call_fn_exception_becomes_a_clean_error():
    boom = Tool("boom", "boom", {"type": "object", "properties": {}}, lambda: (_ for _ in ()).throw(ValueError("nope")))
    r = boom.call({})
    assert r.ok is False and "nope" in r.error


def test_tool_spec_is_model_ready():
    assert _make_tool().spec() == {
        "name": "echo",
        "description": "Uppercase the text.",
        "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
    }


def test_registry_registers_lists_and_calls():
    reg = ToolRegistry()
    reg.register(_make_tool())
    assert [s["name"] for s in reg.specs()] == ["echo"]
    assert reg.call("echo", {"text": "hi"}).content == "HI"


def test_registry_unknown_tool_is_a_clean_error():
    r = ToolRegistry().call("ghost", {})
    assert r.ok is False and "ghost" in r.error
