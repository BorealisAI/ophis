# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""The model seam -- the ONLY module that knows the model's tool encoding.
Everything else depends on ToolCall/FinalAnswer + the Model protocol."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Protocol

# Gemma-4 emits calls as `<|tool_call>call:NAME{k:v, k2:v2}<tool_call|>`
# (string values wrapped in the `<|"|>` quote token); we parse that format.
# Gemma is inconsistent about wrappers/separators around the call: seen
# `call:NAME{...}`, `call NAME{...}`, and `call NAME({...})`. Capture the
# name and everything up to the close tag, then strip () / {} wrappers.
_GEMMA_CALL = re.compile(r"<\|tool_call>\s*call[:\s]+(?P<name>\w+)\s*(?P<body>.*?)<tool_call\|>", re.DOTALL)
_GEMMA_KV = re.compile(r'(\w+)\s*:\s*("(?:[^"\\]|\\.)*"|[^,}]+)')
_GEMMA_CHANNEL = re.compile(r"<\|channel>.*?<channel\|>", re.DOTALL)  # Gemma reasoning markers


class ReplyTruncated(RuntimeError):
    """The model's reply was cut off (token limit or full context) inside a
    tool call or reasoning block, so it cannot be acted on.  The agent loop
    does not catch model errors: raised from `step`, this ends the run as a
    failed step, which is what a half-written call deserves -- running it, or
    handing its raw text on as the final answer, would be worse."""


@dataclass
class ToolCall:
    name: str
    args: dict


@dataclass
class FinalAnswer:
    text: str


ModelStep = ToolCall | FinalAnswer


class Model(Protocol):
    def step(self, messages: list[dict], tool_specs: list[dict]) -> ModelStep: ...


def _to_chat_messages(messages: list[dict]) -> list[dict]:
    """Translate the harness's structured transcript into standard chat-format
    messages -- assistant turns carry REAL `tool_calls`, results are `tool`
    role -- the shape Gemma's prompt format expects, so the model sees its OWN
    prior calls and can track progress. Without this, prior calls arrive as
    plain assistant text and a structured-tool model loops (the Gemma finding).
    Paired by call index (the loop is strictly one tool per turn)."""
    out: list[dict] = []
    n = 0
    last_id = None
    for m in messages:
        role = m.get("role")
        if role == "assistant" and "tool_call" in m:
            tc = m["tool_call"]
            last_id = f"call_{n}"
            n += 1
            out.append({"role": "assistant", "content": "",
                        "tool_calls": [{"id": last_id, "type": "function",
                                        "function": {"name": tc["name"],
                                                     "arguments": json.dumps(tc["args"])}}]})
        elif role == "tool":
            c = m.get("content")
            out.append({"role": "tool", "tool_call_id": last_id, "name": m.get("name"),
                        "content": c if isinstance(c, str) else json.dumps(c, default=str)})
        else:
            out.append({"role": role, "content": m.get("content", "")})
    return out


class ScriptedModel:
    """Deterministic test double: replays a fixed sequence of ModelStep, and
    returns a fixed `chat_reply` for one-shot `.chat()` calls."""

    def __init__(self, steps: list[ModelStep], chat_reply: str = "") -> None:
        self._steps = list(steps)
        self.calls: list[tuple[list[dict], list[dict]]] = []
        self.chat_reply = chat_reply

    def step(self, messages: list[dict], tool_specs: list[dict]) -> ModelStep:
        self.calls.append((messages, tool_specs))
        if not self._steps:
            raise AssertionError("ScriptedModel exhausted -- test scripted too few steps")
        return self._steps.pop(0)

    def chat(self, messages: list[dict], **kwargs) -> str:
        return self.chat_reply


class GemmaModel:
    """Gemma-4-12B, run by the engine inside this process. The prompt is
    rendered by `ophis.gemma` (tools declared in Gemma's own format); Gemma
    answers a tool call as `<|tool_call>call:NAME{...}<tool_call|>`, which we
    parse ourselves. This adapter is the only place that knows any of this."""

    # 16k is the largest window that fits on a 24 GB Mac with this model:
    # measured 2026-09-09, the KV cache is ~2.9 GB at 8k, ~5.8 GB at 16k (12.4 GB
    # resident in total), and 32k fails with Metal out-of-memory.
    def __init__(self, model_path=None, n_ctx: int = 16384) -> None:
        from ophis.brains.model import default_model_path
        from ophis.gemma import GemmaChat

        self._chat = GemmaChat(model_path or default_model_path(), n_ctx)
        self.name = self._chat.name
        self.context_window = self._chat.context_window   # what the engine allocated; the loop sizes its budget from this
        self.count_tokens = self._chat.count_tokens

    def chat(self, messages: list[dict], max_tokens: int = 1024, temperature: float = 0.4) -> str:
        """One-shot chat completion (no tools) -- the seam `posit`'s LLMBrain
        uses. The SAME instance thus serves BOTH `posit` (.chat) and the
        harness (.step): one set of weights for the whole runtime."""
        return self._chat.complete(messages, max_tokens=max_tokens, temperature=temperature)

    def close(self) -> None:
        self._chat.close()

    @staticmethod
    def _coerce(v: str) -> object:
        v = v.strip()
        if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
            return v[1:-1]
        if v.lower() in ("true", "false"):
            return v.lower() == "true"
        try:
            return int(v)
        except ValueError:
            try:
                return float(v)
            except ValueError:
                return v

    @classmethod
    def _parse_text(cls, text: str) -> ModelStep:
        text = _GEMMA_CHANNEL.sub("", text.replace('<|"|>', '"')).strip()  # drop channel markers + quote token
        m = _GEMMA_CALL.search(text)
        if m:
            body = m.group("body").strip().strip("(){}").strip()  # drop () / {} wrappers
            args = {k: cls._coerce(v) for k, v in _GEMMA_KV.findall(body)}
            return ToolCall(m.group("name"), args)
        return FinalAnswer(text.strip())

    def step(self, messages: list[dict], tool_specs: list[dict]) -> ModelStep:
        tools = [{"type": "function", "function": s} for s in tool_specs]
        reply = self._chat.generate(_to_chat_messages(messages), tools=tools,
                                    max_tokens=768, temperature=0.6)
        self._check_not_truncated(reply.text, reply.stop_reason)
        return self._parse_text(reply.text)

    @staticmethod
    def _check_not_truncated(text: str, stop_reason: str) -> None:
        """Raise ReplyTruncated if the reply hit the token or context limit
        with a tool call or reasoning block still open. Complete replies, and
        truncated plain text, pass through unchanged."""
        if stop_reason not in ("length", "context"):
            return
        for open_tag, close_tag, what in (("<|tool_call>", "<tool_call|>", "tool call"),
                                          ("<|channel>", "<channel|>", "reasoning block")):
            if text.rfind(open_tag) > text.rfind(close_tag):
                raise ReplyTruncated(
                    f"the reply was cut off ({stop_reason} limit) inside a {what}: "
                    f"{text[-80:]!r}")
