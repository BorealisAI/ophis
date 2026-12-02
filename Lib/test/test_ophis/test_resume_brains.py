# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
from ophis.brains.llm import LLMBrain, _safe_eval, _DECLINE
from ophis.brains.rule import RuleBrain
from ophis.events import ResumableFault

from test.test_ophis.support import OphisTestCase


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


class ResumeBrainsTests(OphisTestCase):

    def test_rule_brain_declines_resumable_fault(self):
        self.assertIsNone(RuleBrain().observe_resumable(_fault()))

    def test_llm_brain_supplies_literal_value_from_fenced_reply(self):
        model = FakeModel(["```python\n0.10\n```"])
        value = LLMBrain(model).observe_resumable(_fault())
        self.assertEqual(value, 0.10)
        sent = "\n".join(m["content"] for m in model.prompts[0])
        self.assertIn("MISSING", sent)
        self.assertIn("x = 41", sent)

    def test_llm_brain_supplies_value_computed_from_a_fault_local(self):
        # local_vars are repr() snapshots (strings): x's repr is "41", a literal,
        # so it's usable inside the whitelisted arithmetic.
        model = FakeModel(["Sure:\n```python\nx + 1\n```"])
        value = LLMBrain(model).observe_resumable(_fault(local_vars={"x": "41"}))
        self.assertEqual(value, 42)

    def test_llm_brain_declines_call_expression(self):
        model = FakeModel(["```python\nfoo()\n```"])
        self.assertIsNone(LLMBrain(model, retries=0).observe_resumable(_fault()))

    def test_llm_brain_declines_attribute_access_expression(self):
        model = FakeModel(["```python\nx.bit_length()\n```"])
        self.assertIsNone(LLMBrain(model, retries=0).observe_resumable(_fault()))

    def test_llm_brain_declines_reference_to_unknown_name(self):
        model = FakeModel(["```python\ny\n```"])
        fault = _fault(local_vars={"x": "41"})
        self.assertIsNone(LLMBrain(model, retries=0).observe_resumable(fault))

    def test_llm_brain_declines_local_with_nonliteral_repr(self):
        # A local whose repr is not itself a literal (e.g. an object repr) can't
        # be safely resolved from the string snapshot alone.
        model = FakeModel(["```python\nobj\n```"])
        fault = _fault(local_vars={"obj": "<Widget object at 0x7f>"})
        self.assertIsNone(LLMBrain(model, retries=0).observe_resumable(fault))

    def test_llm_brain_retries_then_declines_on_unparseable_reply(self):
        model = FakeModel(["no code at all", "still chatting"])
        self.assertIsNone(LLMBrain(model).observe_resumable(_fault()))
        self.assertEqual(len(model.prompts), 2)

    def test_llm_brain_resume_prompt_mentions_attr_kind_and_target_object(self):
        model = FakeModel(["```python\n1\n```"])
        fault = _fault(kind="attr", name="missing_attr", obj=object(), local_vars={})
        LLMBrain(model).observe_resumable(fault)
        sent = "\n".join(m["content"] for m in model.prompts[0])
        self.assertIn("attr", sent)
        self.assertIn("missing_attr", sent)

    def test_safe_eval_unary_minus_over_literal(self):
        self.assertEqual(_safe_eval("-3", {}), -3)

    def test_safe_eval_declines_unparseable_text(self):
        self.assertIs(_safe_eval("not python(", {}), _DECLINE)

    def test_llm_brain_declines_on_zero_division_in_whitelisted_expression(self):
        # Syntactically-valid and fully within the whitelist, but raises at
        # runtime -- must be treated as a failed attempt, not propagate out.
        model = FakeModel(["```python\n1 / 0\n```", "```python\n1 / 0\n```"])
        self.assertIsNone(LLMBrain(model).observe_resumable(_fault()))
        self.assertEqual(len(model.prompts), 2)

    def test_llm_brain_declines_on_type_error_in_whitelisted_expression(self):
        model = FakeModel(['```python\n"a" + 1\n```', '```python\n"a" + 1\n```'])
        self.assertIsNone(LLMBrain(model).observe_resumable(_fault()))
        self.assertEqual(len(model.prompts), 2)

    def test_safe_eval_declines_zero_division(self):
        self.assertIs(_safe_eval("1 / 0", {}), _DECLINE)

    def test_safe_eval_declines_type_error(self):
        self.assertIs(_safe_eval('"a" + 1', {}), _DECLINE)
