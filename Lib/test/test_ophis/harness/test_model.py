# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
from ophis.harness.model import (
    ToolCall, FinalAnswer, ScriptedModel, GemmaModel, ReplyTruncated, _to_chat_messages,
)

from test.test_ophis.support import OphisTestCase, requires_models


class ModelTests(OphisTestCase):
    def test_to_chat_messages_renders_structured_history_natively(self):
        harness = [
            {"role": "system", "content": "goal"},
            {"role": "assistant", "tool_call": {"name": "walk_stack", "args": {}}},
            {"role": "tool", "name": "walk_stack", "ok": True, "content": [{"qualname": "f"}]},
        ]
        chat = _to_chat_messages(harness)
        self.assertEqual(chat[0], {"role": "system", "content": "goal"})
        self.assertEqual(chat[1]["role"], "assistant")
        self.assertEqual(chat[1]["tool_calls"][0]["function"]["name"], "walk_stack")
        self.assertEqual(chat[1]["tool_calls"][0]["id"], "call_0")
        self.assertEqual(chat[2]["role"], "tool")
        self.assertEqual(chat[2]["tool_call_id"], "call_0")
        self.assertEqual(chat[2]["content"], '[{"qualname": "f"}]')  # non-string content JSON-encoded

    def test_scripted_model_returns_steps_in_order_and_records_calls(self):
        m = ScriptedModel([ToolCall("walk_stack", {}), FinalAnswer("done")])
        s1 = m.step([{"role": "user", "content": "go"}], [{"name": "walk_stack"}])
        s2 = m.step([], [])
        self.assertEqual(s1, ToolCall("walk_stack", {}))
        self.assertEqual(s2, FinalAnswer("done"))
        self.assertEqual(len(m.calls), 2)

    def test_gemma_parse_tool_call_with_int_arg(self):
        text = "<|tool_call>call:read_locals{frame_index:0}<tool_call|>"
        self.assertEqual(GemmaModel._parse_text(text), ToolCall("read_locals", {"frame_index": 0}))

    def test_gemma_parse_string_arg_with_quote_token(self):
        text = '<|tool_call>call:get_source{qualname:<|"|>m.f<|"|>}<tool_call|>'
        self.assertEqual(GemmaModel._parse_text(text), ToolCall("get_source", {"qualname": "m.f"}))

    def test_a_reply_cut_inside_a_tool_call_is_an_error(self):
        check = GemmaModel._check_not_truncated
        for reason in ("length", "context"):
            with self.subTest(reason), self.assertRaisesRegex(ReplyTruncated, "tool call"):
                check("<|tool_call>call:get_source{qualname:<|\"|>m.", reason)
        with self.assertRaisesRegex(ReplyTruncated, "reasoning block"):
            check("<|channel>thought\nI should", "length")
        with self.assertRaises(ReplyTruncated):    # an earlier, closed call does not excuse a later open one
            check("<|tool_call>call:a{}<tool_call|><|tool_call>call:b{", "length")

    def test_complete_and_plain_replies_are_untouched_by_the_truncation_check(self):
        check = GemmaModel._check_not_truncated
        check("<|tool_call>call:a{}<tool_call|>", "length")          # closed, even at the limit
        check("<|tool_call>call:a{x:1", "eos")                       # not truncated: parsed as before
        check("<|tool_call>call:a{x:1", "stop")
        check("a long answer that was cut off in the middle of", "length")   # plain text
        check("<|channel>thought\nx<channel|>answer", "context")
        self.assertEqual(GemmaModel._parse_text("<|tool_call>call:a{x:1}<tool_call|>"),
                         ToolCall("a", {"x": 1}))

    def test_a_truncated_step_reaches_the_loop_as_a_failed_run(self):
        from types import SimpleNamespace
        from ophis.harness.loop import run
        from ophis.harness.tools import ToolRegistry

        model = GemmaModel.__new__(GemmaModel)      # no weights: stub the engine call
        model._chat = SimpleNamespace(generate=lambda *a, **k: SimpleNamespace(
            text="<|tool_call>call:walk_stack{", stop_reason="length"))
        with self.assertRaises(ReplyTruncated):
            run("goal", ToolRegistry(), model)

    def test_gemma_parse_plain_text_is_a_final_answer(self):
        self.assertEqual(
            GemmaModel._parse_text("The cause is the undefined discount_rate."),
            FinalAnswer("The cause is the undefined discount_rate."),
        )

    @requires_models
    def test_gemma_chat_seam_returns_text(self):
        # The .chat() seam is what posit's LLMBrain uses -- one instance, both jobs.
        m = GemmaModel(n_ctx=2048)
        self.addCleanup(m.close)
        out = m.chat([{"role": "user", "content": "Reply with the single word: ready"}])
        self.assertIsInstance(out, str)
        self.assertNotEqual(out.strip(), "")

    @requires_models
    def test_gemma_adapter_drives_one_real_tool_call(self):
        m = GemmaModel(n_ctx=2048)
        self.addCleanup(m.close)
        step = m.step(
            [{"role": "user", "content": "Call walk_stack."}],
            [{"name": "walk_stack", "description": "list frames", "parameters": {"type": "object", "properties": {}}}],
        )
        self.assertEqual(step, ToolCall("walk_stack", {}))

    @requires_models
    def test_gemma_counts_tokens_with_its_own_tokenizer(self):
        m = GemmaModel(n_ctx=2048)
        self.addCleanup(m.close)
        self.assertEqual(m.count_tokens(""), 1)
        self.assertGreater(m.count_tokens("def f(x):\n    return x + 1\n"), 5)
        self.assertEqual(m.count_tokens(12345), m.count_tokens("12345"))

    def test_gemma_without_weights_names_the_setup_command(self):
        from ophis.models import ModelNotInstalled
        with self.assertRaisesRegex(ModelNotInstalled, "python -m ophis.setup"):
            GemmaModel(self.tmp_path / "missing.gguf")
