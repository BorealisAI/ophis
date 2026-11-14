from ophis.harness.model import (
    ToolCall, FinalAnswer, ScriptedModel, GemmaModel, _to_chat_messages,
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
