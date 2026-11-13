import sys
from ophis.harness.model import ScriptedModel, ToolCall, FinalAnswer
from ophis.harness.apps.repl_debugger import answer_question, stack_from


def _scene():
    balance = -5  # the thing we'll ask about
    return sys._getframe()


def test_stack_from_captures_frame_and_its_callers_innermost_first():
    def inner():
        return sys._getframe()

    def outer():
        return inner()

    frames = stack_from(outer())
    assert [f.f_code.co_name for f in frames[:2]] == ["inner", "outer"]


def test_answer_question_investigates_live_frames():
    frame = _scene()
    model = ScriptedModel([ToolCall("read_locals", {"frame_index": 0}),
                           FinalAnswer("balance is -5, which is negative.")])
    text = answer_question("is the balance negative?", [frame], model=model)
    assert "-5" in text and "negative" in text
