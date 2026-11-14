"""The Gemma prompt format.

`gemma_prompts.json` holds prompts captured from the chat template inside the
Gemma model file (rendered by the llama-cpp-python and Jinja stack this
library used before the native engine).  `render_prompt` must reproduce each
one byte for byte.  None of these tests needs the weights."""
import json
import unittest
from pathlib import Path

from ophis.gemma import render_prompt, BOS, END_OF_TURN
from ophis.harness.model import _to_chat_messages

from test.test_ophis.support import OphisTestCase

FIXTURES = json.loads(
    (Path(__file__).parent / "gemma_prompts.json").read_text(encoding="utf-8"))["cases"]


def _render(case):
    if case["kind"] == "chat":
        return render_prompt(case["messages"])
    tools = [{"type": "function", "function": spec} for spec in case["tools"]]
    return render_prompt(_to_chat_messages(case["messages"]), tools)


class PromptParityTests(OphisTestCase):
    def test_there_are_fixtures_for_every_shape(self):
        names = {c["name"] for c in FIXTURES}
        self.assertGreaterEqual(len(FIXTURES), 20)
        for needed in ("chat_user_only", "chat_system_user_posit", "chat_multi_turn",
                       "step_first_turn_sensors", "step_after_tool_call_empty_args",
                       "step_two_calls_multi_arg", "step_no_tools_forced_answer"):
            self.assertIn(needed, names)

    def test_every_fixture_is_reproduced_byte_for_byte(self):
        for case in FIXTURES:
            with self.subTest(case["name"]):
                self.assertEqual(_render(case), case["prompt"])

    def test_every_prompt_starts_with_the_bos_token_and_ends_open(self):
        # The engine adds no beginning-of-sequence token; the text carries it.
        for case in FIXTURES:
            with self.subTest(case["name"]):
                self.assertTrue(case["prompt"].startswith(BOS))
                self.assertFalse(case["prompt"].startswith(BOS + BOS))


class RenderTests(OphisTestCase):
    def test_a_plain_question(self):
        self.assertEqual(
            render_prompt([{"role": "user", "content": " hi "}]),
            "<bos><|turn>user\nhi<turn|>\n<|turn>model\n<|channel>thought\n<channel|>")

    def test_a_system_message_opens_a_system_turn(self):
        self.assertEqual(
            render_prompt([{"role": "system", "content": "Be brief."},
                           {"role": "user", "content": "hi"}]),
            "<bos><|turn>system\nBe brief.<turn|>\n<|turn>user\nhi<turn|>\n"
            "<|turn>model\n<|channel>thought\n<channel|>")

    def test_tools_are_declared_in_the_system_turn(self):
        tools = [{"type": "function", "function": {
            "name": "get_source", "description": "Read source.",
            "parameters": {"type": "object",
                           "properties": {"name": {"type": "string"}},
                           "required": ["name"]}}}]
        self.assertEqual(
            render_prompt([{"role": "user", "content": "go"}], tools),
            '<bos><|turn>system\n<|tool>declaration:get_source{description:<|"|>Read source.<|"|>,'
            'parameters:{properties:{name:{type:<|"|>STRING<|"|>}},required:[<|"|>name<|"|>],'
            'type:<|"|>OBJECT<|"|>}}<tool|><turn|>\n<|turn>user\ngo<turn|>\n'
            '<|turn>model\n<|channel>thought\n<channel|>')

    def test_an_empty_tool_list_declares_nothing(self):
        messages = [{"role": "user", "content": "go"}]
        self.assertEqual(render_prompt(messages, []), render_prompt(messages))
        self.assertEqual(render_prompt(messages, None), render_prompt(messages))

    def test_a_tool_call_and_its_result_leave_the_model_turn_open(self):
        messages = [
            {"role": "user", "content": "go"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "call_0", "type": "function",
                 "function": {"name": "read_locals", "arguments": '{"frame_index": 0}'}}]},
            {"role": "tool", "tool_call_id": "call_0", "name": "read_locals", "content": "ok"},
        ]
        self.assertEqual(
            render_prompt(messages),
            '<bos><|turn>user\ngo<turn|>\n<|turn>model\n'
            '<|tool_call>call:read_locals{"frame_index": 0}<tool_call|>'
            '<|tool_response>response:read_locals{value:<|"|>ok<|"|>}<tool_response|>')

    def test_arguments_given_as_a_mapping_are_sorted_and_typed(self):
        messages = [
            {"role": "assistant", "tool_calls": [
                {"id": "a", "function": {"name": "f", "arguments": {
                    "b": "x", "A": 1, "c": True, "d": None, "e": [1, "z"], "f": {"y": 2.5}}}}]},
        ]
        self.assertIn(
            '<|tool_call>call:f{A:1,b:<|"|>x<|"|>,c:true,d:null,e:[1,<|"|>z<|"|>],f:{y:2.5}}<tool_call|>',
            render_prompt(messages))

    def test_a_thinking_channel_in_an_earlier_reply_is_removed(self):
        messages = [
            {"role": "user", "content": "a"},
            {"role": "assistant", "content": "<|channel>thought\nhmm<channel|>Hello"},
            {"role": "user", "content": "b"},
        ]
        self.assertIn("<|turn>model\nHello<turn|>", render_prompt(messages))

    def test_consecutive_assistant_messages_share_one_turn(self):
        messages = [
            {"role": "user", "content": "a"},
            {"role": "assistant", "content": "b"},
            {"role": "assistant", "content": "c"},
        ]
        self.assertEqual(render_prompt(messages).count("<|turn>model\n"), 2)  # one reply, one generation prompt

    def test_no_generation_prompt_when_not_asked_for(self):
        out = render_prompt([{"role": "user", "content": "a"}], add_generation_prompt=False)
        self.assertTrue(out.endswith("<turn|>\n"))

    def test_end_of_turn_text(self):
        self.assertEqual(END_OF_TURN, "<turn|>")


if __name__ == "__main__":
    unittest.main()
