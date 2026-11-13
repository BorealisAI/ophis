from ophis.harness.context import assemble


def _len_tokens(s: str) -> int:
    return max(1, len(s) // 4)


def test_assemble_puts_goal_and_tools_in_the_system_message():
    msgs = assemble("find the cause", [{"name": "walk_stack", "description": "d", "parameters": {}}], [], [])
    assert msgs[0]["role"] == "system"
    assert "find the cause" in msgs[0]["content"] and "walk_stack" in msgs[0]["content"]


def test_assemble_includes_memory_notes():
    msgs = assemble("g", [], [], ["seen this before: X"])
    assert "seen this before: X" in msgs[0]["content"]


def test_assemble_appends_history_after_system():
    hist = [{"role": "assistant", "content": "a"}, {"role": "tool", "content": "b"}]
    msgs = assemble("g", [], hist, [])
    assert [m["role"] for m in msgs] == ["system", "assistant", "tool"]


def test_assemble_counts_non_string_content_without_crashing():
    # Tool results are stored raw (ints, dicts, lists), so the default token
    # counter must handle non-string content -- not len() it directly.
    hist = [{"role": "tool", "content": 42}, {"role": "tool", "content": {"k": [1, 2, 3]}}]
    msgs = assemble("g", [], hist, [])  # must not raise
    assert [m["content"] for m in msgs[1:]] == [42, {"k": [1, 2, 3]}]


def test_assemble_evicts_oldest_tool_results_when_over_budget():
    hist = [{"role": "tool", "content": "X" * 4000},   # oldest, evictable
            {"role": "assistant", "content": "keep-a"},
            {"role": "tool", "content": "keep-b"}]      # most recent, kept
    msgs = assemble("g", [], hist, [], budget_tokens=200, count_tokens=_len_tokens)
    contents = [m["content"] for m in msgs]
    assert "X" * 4000 not in contents           # oldest tool result dropped
    assert "keep-a" in contents and "keep-b" in contents
