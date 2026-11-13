from dataclasses import dataclass

from ophis.brains.base import NoAction, ProposePatch
from ophis.brains.llm import LLMBrain, extract_code_block
from ophis.events import ExceptionEvent, FrameSnapshot, VolitionPoint
from ophis.introspect import describe_shape


class FakeModel:
    name = "fake"

    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts = []

    def chat(self, messages, **kwargs):
        self.prompts.append(messages)
        return self.replies.pop(0)


def _event() -> ExceptionEvent:
    return ExceptionEvent(
        exc_type="TypeError",
        exc_message="unsupported operand",
        traceback_str="Traceback (most recent call last): ...",
        frame=FrameSnapshot(
            "lookup", "lab.faults.f_none_return", "f.py", 3,
            'def lookup(key):\n    """Missing keys count as 0."""\n    return TABLE.get(key)\n',
            {"key": "'zz'"},
        ),
    )


def test_extract_code_block():
    assert extract_code_block("x\n```python\ndef f():\n    pass\n```\ny") == "def f():\n    pass\n"
    assert extract_code_block("no fence here") is None


def test_llm_brain_proposes_patch_from_fenced_reply():
    model = FakeModel(["Sure:\n```python\ndef lookup(key):\n    return TABLE.get(key, 0)\n```"])
    action = LLMBrain(model).observe(_event())
    assert isinstance(action, ProposePatch)
    assert action.qualname == "lookup" and action.module == "lab.faults.f_none_return"
    assert "TABLE.get(key, 0)" in action.new_source
    sent = "\n".join(m["content"] for m in model.prompts[0])
    assert "TypeError" in sent and "def lookup" in sent and "'zz'" in sent


def test_llm_brain_retries_then_declines():
    model = FakeModel(["no code at all", "still chatting"])
    action = LLMBrain(model).observe(_event())
    assert isinstance(action, NoAction)
    assert len(model.prompts) == 2


def test_llm_brain_narrates_via_model():
    model = FakeModel(["The process is fine."])
    assert LLMBrain(model).narrate("Call counts: ...") == "The process is fine."


def test_llm_brain_decide_returns_code_from_fenced_reply():
    model = FakeModel(["Sure:\n```python\n0.10\n```"])
    point = VolitionPoint(
        intent="a fair loyalty discount", qualname="checkout", context={"customer": "Customer(tier='gold')"},
    )
    code = LLMBrain(model).decide(point)
    assert code == "0.10"
    sent = "\n".join(m["content"] for m in model.prompts[0])
    assert "a fair loyalty discount" in sent and "Customer(tier='gold')" in sent


def test_llm_brain_decide_retries_then_declines():
    model = FakeModel(["no code at all", "still chatting"])
    point = VolitionPoint(intent="a rate", qualname="f", context={})
    assert LLMBrain(model).decide(point) is None
    assert len(model.prompts) == 2


@dataclass
class Hero:
    name: str
    hp: int


def test_llm_brain_decide_prompt_shows_shapes_not_function_prohibition():
    # The motivating bug: the old prompt forbade a function definition AND
    # only ever showed the model an opaque repr of an artifact's current
    # value, so it hallucinated methods that were never defined (see
    # ophis/brains/llm.py's POSIT_SYSTEM). The new prompt must show the
    # artifact's real SHAPE (dataclass fields, here) and must not tell the
    # model to avoid writing a function.
    hero = Hero(name="Rin", hp=10)
    model = FakeModel(["```python\nresult = 1\n```"])
    point = VolitionPoint(
        intent="a function of the hero that applies a hazard, tense but survivable",
        qualname="play",
        context={"hero": repr(hero)},
        contract=callable,
        shapes={"hero": describe_shape(hero)},
    )
    LLMBrain(model).decide(point)
    sent = "\n".join(m["content"] for m in model.prompts[0])

    # The dataclass's real fields are visible -- what stops a model from
    # hallucinating a `hero.take_damage(...)` method that was never defined.
    assert "Hero" in sent and "name" in sent and "hp" in sent

    # No more "not a function definition" -- the model is free to write one.
    assert "not a function definition" not in sent
    assert "not a statement" not in sent

    # The contract is stated meaningfully, not as a raw builtin repr.
    assert "a callable" in sent
    assert "<built-in function callable>" not in sent

    # The intent itself is still present, phrased as an ask.
    assert "a function of the hero" in sent
