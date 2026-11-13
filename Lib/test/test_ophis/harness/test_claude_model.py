"""ClaudeModel: the harness Model protocol over the Anthropic API, driven here
by a fake client that records requests and returns canned responses."""
import os
from types import SimpleNamespace as NS

from ophis.harness import model as model_module
from ophis.harness.model import (
    ClaudeModel,
    FinalAnswer,
    ToolCall,
    _anthropic_tools,
    _NO_SAMPLING_PARAMS,
    _to_anthropic,
)

from test.test_ophis.support import OphisTestCase, requires_models


class FakeMessages:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def create(self, **kw):
        self.requests.append(kw)
        return self.responses.pop(0)

    def count_tokens(self, **kw):
        self.requests.append(("count", kw))
        text = kw["messages"][0]["content"]
        return NS(input_tokens=len(text.split()))


class FakeClient:
    def __init__(self, responses):
        self.messages = FakeMessages(responses)


def _text(t):
    return NS(content=[NS(type="text", text=t)], stop_reason="end_turn")


def _tool_use(name, args):
    return NS(content=[NS(type="text", text="thinking"), NS(type="tool_use", id="tu_1", name=name, input=args)],
              stop_reason="tool_use")


TRANSCRIPT = [
    {"role": "system", "content": "Goal: find the bug"},
    {"role": "assistant", "tool_call": {"name": "read_locals", "args": {"frame_index": 0}}},
    {"role": "tool", "name": "read_locals", "ok": True, "content": {"x": "1"}},
]
SPECS = [{"name": "read_locals", "description": "Read locals", "parameters": {"type": "object", "properties": {"frame_index": {"type": "integer"}}, "required": ["frame_index"]}}]


class ClaudeModelTests(OphisTestCase):
    def test_transcript_renders_as_native_tool_use_and_tool_result(self):
        system, msgs = _to_anthropic(TRANSCRIPT)
        self.assertEqual(system, "Goal: find the bug")
        # The Anthropic Messages API requires the first message to have role
        # "user" (confirmed in the claude-api skill's Multi-Turn Conversations
        # rules); this TRANSCRIPT starts with an assistant tool_call, so a
        # synthetic leading user turn is required for the request to be valid.
        self.assertEqual(msgs[0], {"role": "user", "content": "Begin."})
        self.assertEqual(msgs[1]["role"], "assistant")
        block = msgs[1]["content"][0]
        self.assertEqual(block["type"], "tool_use")
        self.assertEqual(block["name"], "read_locals")
        self.assertEqual(block["input"], {"frame_index": 0})
        self.assertEqual(msgs[2]["role"], "user")
        result = msgs[2]["content"][0]
        self.assertEqual(result["type"], "tool_result")
        self.assertEqual(result["tool_use_id"], block["id"])
        self.assertIn('"x": "1"', result["content"])

    def test_tool_specs_use_input_schema(self):
        tools = _anthropic_tools(SPECS)
        self.assertEqual(tools, [{"name": "read_locals", "description": "Read locals", "input_schema": SPECS[0]["parameters"]}])

    def test_step_returns_a_tool_call_from_a_tool_use_block(self):
        client = FakeClient([_tool_use("read_locals", {"frame_index": 0})])
        m = ClaudeModel("claude-test", client=client)
        step = m.step(TRANSCRIPT, SPECS)
        self.assertEqual(step, ToolCall("read_locals", {"frame_index": 0}))
        req = client.messages.requests[0]
        self.assertEqual(req["model"], "claude-test")
        self.assertEqual(req["system"], "Goal: find the bug")
        self.assertEqual(req["tools"][0]["input_schema"], SPECS[0]["parameters"])

    def test_step_returns_final_answer_from_text(self):
        client = FakeClient([_text("The bug is in rate_for.")])
        m = ClaudeModel("claude-test", client=client)
        self.assertEqual(m.step(TRANSCRIPT, []), FinalAnswer("The bug is in rate_for."))
        self.assertTrue("tools" not in client.messages.requests[0] or not client.messages.requests[0]["tools"])

    def test_chat_is_a_plain_completion(self):
        client = FakeClient([_text("scissors")])
        m = ClaudeModel("claude-test", client=client)
        self.assertEqual(m.chat([{"role": "system", "content": "be brief"}, {"role": "user", "content": "beat paper"}]), "scissors")
        req = client.messages.requests[0]
        self.assertEqual(req["system"], "be brief")
        self.assertEqual(req["messages"], [{"role": "user", "content": "beat paper"}])

    def test_count_tokens_uses_the_api_and_caches(self):
        client = FakeClient([])
        m = ClaudeModel("claude-test", client=client)
        self.assertEqual(m.count_tokens("one two three"), 3)
        self.assertEqual(m.count_tokens("one two three"), 3)
        self.assertEqual(len(client.messages.requests), 1)
        self.assertEqual(m.context_window, 200_000)

    def test_model_id_from_env_and_missing_key_is_a_clear_error(self):
        self.setenv("OPHIS_CLAUDE_MODEL", "claude-from-env")
        m = ClaudeModel(client=FakeClient([]))
        self.assertEqual(m.name, "claude-from-env")
        self.delenv("ANTHROPIC_API_KEY", raising=False)
        with self.assertRaisesRegex(RuntimeError, "ANTHROPIC_API_KEY"):
            ClaudeModel("claude-test")

    def test_chat_omits_temperature_for_claude_5_tier_models(self):
        self.delenv("OPHIS_CLAUDE_MODEL", raising=False)
        client = FakeClient([_text("x")])
        m = ClaudeModel(client=client)  # defaults to claude-fable-5-1
        m.chat([{"role": "user", "content": "hi"}])
        self.assertNotIn("temperature", client.messages.requests[0])

        client2 = FakeClient([_text("x")])
        m2 = ClaudeModel("claude-sonnet-4-6", client=client2)
        m2.chat([{"role": "user", "content": "hi"}])
        req = client2.messages.requests[0]
        self.assertEqual(req["temperature"], 0.4)

    def test_no_sampling_params_regex_matches_exactly_the_claude_5_tier(self):
        for name in ("claude-fable-5", "claude-fable-5-1", "claude-mythos-5",
                     "claude-mythos-5-1", "claude-opus-5", "claude-sonnet-5"):
            self.assertTrue(_NO_SAMPLING_PARAMS.match(name), msg=name)
        for name in ("claude-opus-4-8", "claude-haiku-4-5", "claude-test"):
            self.assertFalse(_NO_SAMPLING_PARAMS.match(name), msg=name)

    def test_no_sampling_params_regex_accepts_a_bracketed_context_suffix(self):
        self.assertTrue(_NO_SAMPLING_PARAMS.match("claude-opus-5[1m]"))
        self.assertFalse(_NO_SAMPLING_PARAMS.match("claude-opus-4-8[1m]"))

    def test_count_tokens_cache_is_bounded(self):
        self.setattr(model_module, "_COUNT_CACHE_MAX", 3)
        client = FakeClient([])
        m = ClaudeModel("claude-test", client=client)
        for s in ["a", "b b", "c c c", "d d d d"]:
            m.count_tokens(s)
        self.assertLessEqual(len(m._counts), 3)

    @requires_models
    def test_live_claude_answers_when_a_key_is_present(self):
        if not os.environ.get("ANTHROPIC_API_KEY"):
            self.skipTest("no ANTHROPIC_API_KEY")
        m = ClaudeModel()
        out = m.chat([{"role": "user", "content": "Reply with exactly one word: the move that beats paper."}], max_tokens=10)
        self.assertIn("scissors", out.lower())
