# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
from ophis.harness.tools import Tool, ToolRegistry, ToolResult

from test.test_ophis.support import OphisTestCase


def _echo(text: str) -> str:
    return text.upper()


def _make_tool():
    return Tool(
        name="echo",
        description="Uppercase the text.",
        parameters={"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
        fn=_echo,
    )


class ToolsTests(OphisTestCase):

    def test_tool_call_runs_fn_and_wraps_result(self):
        r = _make_tool().call({"text": "hi"})
        self.assertEqual(r, ToolResult(ok=True, content="HI", error=None))

    def test_tool_call_missing_required_arg_is_a_clean_error_not_a_raise(self):
        r = _make_tool().call({})  # missing "text"
        self.assertIs(r.ok, False)
        self.assertIn("text", r.error)

    def test_tool_call_missing_arg_error_restates_the_signature(self):
        tool = Tool("read_locals", "read locals",
                    {"type": "object", "properties": {"frame_index": {"type": "integer"}}, "required": ["frame_index"]},
                    lambda frame_index: frame_index)
        r = tool.call({})
        self.assertIs(r.ok, False)
        self.assertIn("frame_index", r.error)  # signature restated for retry
        self.assertIn("integer", r.error)

    def test_tool_call_fn_exception_becomes_a_clean_error(self):
        boom = Tool("boom", "boom", {"type": "object", "properties": {}}, lambda: (_ for _ in ()).throw(ValueError("nope")))
        r = boom.call({})
        self.assertIs(r.ok, False)
        self.assertIn("nope", r.error)

    def test_tool_spec_is_model_ready(self):
        self.assertEqual(_make_tool().spec(), {
            "name": "echo",
            "description": "Uppercase the text.",
            "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
        })

    def test_registry_registers_lists_and_calls(self):
        reg = ToolRegistry()
        reg.register(_make_tool())
        self.assertEqual([s["name"] for s in reg.specs()], ["echo"])
        self.assertEqual(reg.call("echo", {"text": "hi"}).content, "HI")

    def test_registry_unknown_tool_is_a_clean_error(self):
        r = ToolRegistry().call("ghost", {})
        self.assertIs(r.ok, False)
        self.assertIn("ghost", r.error)
