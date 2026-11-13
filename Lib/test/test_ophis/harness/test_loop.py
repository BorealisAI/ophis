from ophis.harness.tools import Tool, ToolRegistry
from ophis.harness.model import ScriptedModel, ToolCall, FinalAnswer
from ophis.harness.loop import run, Result


def _reg():
    reg = ToolRegistry()
    reg.register(Tool("double", "double n", {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]},
                      lambda n: n * 2))
    return reg


def test_loop_executes_a_tool_call_then_returns_the_final_answer():
    model = ScriptedModel([ToolCall("double", {"n": 21}), FinalAnswer("the answer is 42")])
    result = run("compute", _reg(), model)
    assert result.answer == "the answer is 42"
    assert result.stopped_reason == "final" and result.turns == 2
    # the tool result (42) was fed back into the transcript
    assert any(m.get("role") == "tool" and m.get("content") == 42 for m in result.transcript)


def test_loop_feeds_tool_errors_back_and_keeps_going():
    model = ScriptedModel([ToolCall("double", {}),        # missing n -> tool error
                           ToolCall("double", {"n": 5}),  # recovers
                           FinalAnswer("done: 10")])
    result = run("compute", _reg(), model)
    assert result.answer == "done: 10" and result.turns == 3
    assert any(m.get("role") == "tool" and m.get("ok") is False for m in result.transcript)


def test_loop_max_turns_still_returns_a_non_none_answer():
    # The model only ever tool-calls, even on the forced no-tools turn. The run
    # records "max_turns" but the answer is a non-None note, never None.
    model = ScriptedModel([ToolCall("double", {"n": 1})] * 10)
    result = run("loop forever", _reg(), model, max_turns=3)
    assert result.stopped_reason == "max_turns" and result.turns == 3
    assert result.answer is not None and "double" in result.answer


def test_loop_forces_a_conclusion_when_out_of_turns():
    # The model never volunteers a final answer within the budget; the loop
    # makes a final no-tools turn to force one out (no silent timeout).
    model = ScriptedModel([ToolCall("double", {"n": 1})] * 3 + [FinalAnswer("final: 2")])
    result = run("compute", _reg(), model, max_turns=3)
    assert result.answer == "final: 2"
    assert result.stopped_reason == "concluded" and result.turns == 3


def test_loop_forced_conclusion_turn_offers_no_tools():
    # The forced-conclusion turn must pass EMPTY tool specs so the model can
    # only answer in text.
    model = ScriptedModel([ToolCall("double", {"n": 1})] * 2 + [FinalAnswer("done")])
    run("compute", _reg(), model, max_turns=2)
    _messages, last_tool_specs = model.calls[-1]  # the forced-conclusion call
    assert last_tool_specs == []


def test_loop_passes_the_tool_specs_to_the_model():
    model = ScriptedModel([FinalAnswer("ok")])
    run("g", _reg(), model)
    _messages, tool_specs = model.calls[0]
    assert [s["name"] for s in tool_specs] == ["double"]
