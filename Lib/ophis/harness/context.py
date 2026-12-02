# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Assemble each turn's messages within a token budget. The system message
(goal + tools + memory) and the newest turn are inviolable; the oldest
TOOL-result messages are dropped first when the transcript is too long."""
from __future__ import annotations

from typing import Callable


def _default_count(s: object) -> int:
    # Message content is not always a string -- tool results are stored raw
    # (ints, dicts, lists), so count against str(s), never len(s) directly.
    return max(1, len(str(s)) // 4)


def _system(goal: str, tool_specs: list[dict], memory_notes: list[str]) -> str:
    lines = [f"Goal: {goal}", "", "You investigate by calling tools, one at a time, then give a final answer.",
             "Available tools:"]
    for s in tool_specs:
        lines.append(f"- {s['name']}: {s.get('description', '')}")
    if memory_notes:
        lines += ["", "Relevant memory:"] + [f"- {n}" for n in memory_notes]
    return "\n".join(lines)


def assemble(goal, tool_specs, history, memory_notes, *,
             budget_tokens: int = 32000, count_tokens: Callable[[str], int] | None = None) -> list[dict]:
    count = count_tokens or _default_count
    system = {"role": "system", "content": _system(goal, tool_specs, memory_notes)}

    kept = list(history)

    def _payload(m: dict):
        content = m.get("content")
        return content if content is not None else (m.get("tool_call") or "")

    def total() -> int:
        return count(system["content"]) + sum(count(_payload(m)) for m in kept)

    # Evict the oldest tool result until under budget (never the last
    # message), dropping the assistant tool-call that produced it too, so no
    # orphaned tool_call is left for the model adapters to render.
    while total() > budget_tokens and len(kept) > 1:
        idx = next((i for i, m in enumerate(kept[:-1]) if m.get("role") == "tool"), None)
        if idx is None:
            break
        kept.pop(idx)
        if idx - 1 >= 0 and kept[idx - 1].get("role") == "assistant" and "tool_call" in kept[idx - 1]:
            kept.pop(idx - 1)
    return [system, *kept]
