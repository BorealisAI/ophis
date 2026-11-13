from ophis.brains.llm import LLMBrain, _safe_eval, _DECLINE
from ophis.brains.rule import RuleBrain
from ophis.events import ResumableFault


class FakeModel:
    name = "fake"

    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts = []

    def chat(self, messages, **kwargs):
        self.prompts.append(messages)
        return self.replies.pop(0)


def _fault(local_vars=None, kind="name", name="MISSING", obj=None) -> ResumableFault:
    return ResumableFault(
        name=name,
        qualname="f",
        kind=kind,
        local_vars=local_vars or {"x": "41"},
        obj=obj,
    )


def test_rule_brain_declines_resumable_fault():
    assert RuleBrain().observe_resumable(_fault()) is None


def test_llm_brain_supplies_literal_value_from_fenced_reply():
    model = FakeModel(["```python\n0.10\n```"])
    value = LLMBrain(model).observe_resumable(_fault())
    assert value == 0.10
    sent = "\n".join(m["content"] for m in model.prompts[0])
    assert "MISSING" in sent and "x = 41" in sent


def test_llm_brain_supplies_value_computed_from_a_fault_local():
    # local_vars are repr() snapshots (strings): x's repr is "41", a literal,
    # so it's usable inside the whitelisted arithmetic.
    model = FakeModel(["Sure:\n```python\nx + 1\n```"])
    value = LLMBrain(model).observe_resumable(_fault(local_vars={"x": "41"}))
    assert value == 42


def test_llm_brain_declines_call_expression():
    model = FakeModel(["```python\nfoo()\n```"])
    assert LLMBrain(model, retries=0).observe_resumable(_fault()) is None


def test_llm_brain_declines_attribute_access_expression():
    model = FakeModel(["```python\nx.bit_length()\n```"])
    assert LLMBrain(model, retries=0).observe_resumable(_fault()) is None


def test_llm_brain_declines_reference_to_unknown_name():
    model = FakeModel(["```python\ny\n```"])
    fault = _fault(local_vars={"x": "41"})
    assert LLMBrain(model, retries=0).observe_resumable(fault) is None


def test_llm_brain_declines_local_with_nonliteral_repr():
    # A local whose repr is not itself a literal (e.g. an object repr) can't
    # be safely resolved from the string snapshot alone.
    model = FakeModel(["```python\nobj\n```"])
    fault = _fault(local_vars={"obj": "<Widget object at 0x7f>"})
    assert LLMBrain(model, retries=0).observe_resumable(fault) is None


def test_llm_brain_retries_then_declines_on_unparseable_reply():
    model = FakeModel(["no code at all", "still chatting"])
    assert LLMBrain(model).observe_resumable(_fault()) is None
    assert len(model.prompts) == 2


def test_llm_brain_resume_prompt_mentions_attr_kind_and_target_object():
    model = FakeModel(["```python\n1\n```"])
    fault = _fault(kind="attr", name="missing_attr", obj=object(), local_vars={})
    LLMBrain(model).observe_resumable(fault)
    sent = "\n".join(m["content"] for m in model.prompts[0])
    assert "attr" in sent and "missing_attr" in sent


def test_safe_eval_unary_minus_over_literal():
    assert _safe_eval("-3", {}) == -3


def test_safe_eval_declines_unparseable_text():
    assert _safe_eval("not python(", {}) is _DECLINE


def test_llm_brain_declines_on_zero_division_in_whitelisted_expression():
    # Syntactically-valid and fully within the whitelist, but raises at
    # runtime -- must be treated as a failed attempt, not propagate out.
    model = FakeModel(["```python\n1 / 0\n```", "```python\n1 / 0\n```"])
    assert LLMBrain(model).observe_resumable(_fault()) is None
    assert len(model.prompts) == 2


def test_llm_brain_declines_on_type_error_in_whitelisted_expression():
    model = FakeModel(['```python\n"a" + 1\n```', '```python\n"a" + 1\n```'])
    assert LLMBrain(model).observe_resumable(_fault()) is None
    assert len(model.prompts) == 2


def test_safe_eval_declines_zero_division():
    assert _safe_eval("1 / 0", {}) is _DECLINE


def test_safe_eval_declines_type_error():
    assert _safe_eval('"a" + 1', {}) is _DECLINE
