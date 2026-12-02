# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
from ophis.harness.context import assemble

from test.test_ophis.support import OphisTestCase


def _len_tokens(s: str) -> int:
    return max(1, len(s) // 4)


class ContextTests(OphisTestCase):
    def test_assemble_puts_goal_and_tools_in_the_system_message(self):
        msgs = assemble("find the cause", [{"name": "walk_stack", "description": "d", "parameters": {}}], [], [])
        self.assertEqual(msgs[0]["role"], "system")
        self.assertIn("find the cause", msgs[0]["content"])
        self.assertIn("walk_stack", msgs[0]["content"])

    def test_assemble_includes_memory_notes(self):
        msgs = assemble("g", [], [], ["seen this before: X"])
        self.assertIn("seen this before: X", msgs[0]["content"])

    def test_assemble_appends_history_after_system(self):
        hist = [{"role": "assistant", "content": "a"}, {"role": "tool", "content": "b"}]
        msgs = assemble("g", [], hist, [])
        self.assertEqual([m["role"] for m in msgs], ["system", "assistant", "tool"])

    def test_assemble_counts_non_string_content_without_crashing(self):
        # Tool results are stored raw (ints, dicts, lists), so the default token
        # counter must handle non-string content -- not len() it directly.
        hist = [{"role": "tool", "content": 42}, {"role": "tool", "content": {"k": [1, 2, 3]}}]
        msgs = assemble("g", [], hist, [])  # must not raise
        self.assertEqual([m["content"] for m in msgs[1:]], [42, {"k": [1, 2, 3]}])

    def test_assemble_evicts_oldest_tool_results_when_over_budget(self):
        hist = [{"role": "tool", "content": "X" * 4000},   # oldest, evictable
                {"role": "assistant", "content": "keep-a"},
                {"role": "tool", "content": "keep-b"}]      # most recent, kept
        msgs = assemble("g", [], hist, [], budget_tokens=200, count_tokens=_len_tokens)
        contents = [m["content"] for m in msgs]
        self.assertNotIn("X" * 4000, contents)  # oldest tool result dropped
        self.assertIn("keep-a", contents)
        self.assertIn("keep-b", contents)
