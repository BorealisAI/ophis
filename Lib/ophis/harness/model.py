"""The model seam -- the ONLY module that knows the model's tool encoding.
Everything else depends on ToolCall/FinalAnswer + the Model protocol."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Protocol

_TAG = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.DOTALL)
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)
# Gemma-4 emits calls as `<|tool_call>call:NAME{k:v, k2:v2}<tool_call|>`
# (string values wrapped in the `<|"|>` quote token), which llama-cpp does
# not parse into `tool_calls` -- we parse this format ourselves.
# Gemma is inconsistent about wrappers/separators around the call: seen
# `call:NAME{...}`, `call NAME{...}`, and `call NAME({...})`. Capture the
# name and everything up to the close tag, then strip () / {} wrappers.
_GEMMA_CALL = re.compile(r"<\|tool_call>\s*call[:\s]+(?P<name>\w+)\s*(?P<body>.*?)<tool_call\|>", re.DOTALL)
_GEMMA_KV = re.compile(r'(\w+)\s*:\s*("(?:[^"\\]|\\.)*"|[^,}]+)')
_GEMMA_CHANNEL = re.compile(r"<\|channel>.*?<channel\|>", re.DOTALL)  # Gemma reasoning markers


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
    role -- the shape both SmolLM3's and Gemma's templates expect, so the
    model sees its OWN prior calls and can track progress. Without this,
    prior calls arrive as plain assistant text and a structured-tool model
    loops (the Gemma finding). Paired by call index (the loop is strictly one
    tool per turn)."""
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


def _close_llama_at_exit(llm) -> None:
    """Free a llama.cpp model's Metal resources at interpreter shutdown, before
    the C runtime frees the Metal device (else ggml-metal aborts the process at
    exit, after the work is done). Registered via a weakref so it does NOT keep
    the model alive: a model dropped during the run is gc'd and closed normally,
    and only a still-live one (the cached runtime model) is closed here."""
    import atexit
    import weakref

    ref = weakref.ref(llm)

    def _close():
        m = ref()
        if m is not None:
            try:
                m.close()
            except Exception:
                pass

    atexit.register(_close)


def _llama_counter(llm):
    """A real token counter over the model's own tokenizer, so the loop's
    transcript budget is measured in the tokens the model will actually see
    rather than the four-chars-per-token estimate. Counts against str(s):
    tool results are stored raw (ints, dicts, lists)."""
    def count(s: object) -> int:
        text = str(s)
        if not text:
            return 1
        return max(1, len(llm.tokenize(text.encode("utf-8", "replace"), add_bos=False, special=True)))
    return count


class SmolLM3Model:
    """Real adapter over llama-cpp + SmolLM3-3B.

    SmolLM3's GGUF chat template gates tools on an `xml_tools` variable and
    emits calls as `<tool_call>{...}</tool_call>`. llama-cpp's generic
    `create_chat_completion(tools=...)` passes `tools`, not `xml_tools`, so
    the tools never reach the prompt (verified in Phase 0). We therefore
    render the model's OWN chat template ourselves -- with `xml_tools`, and
    reasoning OFF (`enable_thinking=False`; the loop supplies the multi-turn
    reasoning) -- run a raw completion, and parse the tag. This adapter is
    the only place that knows any of this."""

    def __init__(self, model_path=None, n_ctx: int = 16384) -> None:
        import datetime

        import jinja2
        from llama_cpp import Llama

        from ophis.brains.model import SMOLLM3_3B

        self._llm = Llama(model_path=str(model_path or SMOLLM3_3B),
                          n_ctx=n_ctx, n_gpu_layers=-1, verbose=False)
        self.context_window = n_ctx   # the loop sizes its transcript budget from this
        self.count_tokens = _llama_counter(self._llm)
        _close_llama_at_exit(self._llm)
        env = jinja2.Environment(loader=jinja2.BaseLoader(), trim_blocks=True, lstrip_blocks=True)
        env.filters["tojson"] = lambda x, **kw: json.dumps(x, **kw)
        env.globals["strftime_now"] = lambda fmt: datetime.datetime.now().strftime(fmt)
        env.globals["raise_exception"] = lambda m: (_ for _ in ()).throw(RuntimeError(m))
        self._template = env.from_string(self._llm.metadata["tokenizer.chat_template"])

    @staticmethod
    def _parse_text(text: str) -> ModelStep:
        text = _THINK.sub("", text).strip()   # drop any reasoning block
        m = _TAG.search(text)
        if m:
            try:
                obj = json.loads(m.group(1))
                return ToolCall(obj["name"], obj.get("arguments", {}))
            except (json.JSONDecodeError, KeyError, TypeError):
                return FinalAnswer(text)   # malformed tool call -> treat as text, do not crash the run
        return FinalAnswer(text)

    def step(self, messages: list[dict], tool_specs: list[dict]) -> ModelStep:
        xml_tools = [{"type": "function", "function": s} for s in tool_specs]
        prompt = self._template.render(
            messages=_to_chat_messages(messages), xml_tools=xml_tools, add_generation_prompt=True,
            enable_thinking=False, bos_token="", eos_token="<|im_end|>",
        )
        out = self._llm.create_completion(prompt=prompt, max_tokens=768,
                                          temperature=0.6, top_p=0.95, stop=["<|im_end|>"])
        return self._parse_text(out["choices"][0]["text"])


class GemmaModel:
    """Real adapter over llama-cpp + Gemma-4-12B. Gemma's GGUF template keys
    tools on the STANDARD `tools` variable, so llama-cpp's
    `create_chat_completion(tools=...)` injects them into the prompt -- but
    Gemma emits calls as `<|tool_call>call:NAME{...}<tool_call|>`, which
    llama-cpp does not parse. So we use the native tools path and parse that
    format ourselves. Same Model protocol; a pure model.py swap."""

    # 16k is the largest window that fits on a 24 GB Mac with this model:
    # measured 2026-09-09, the KV cache is ~2.9 GB at 8k, ~5.8 GB at 16k (12.4 GB
    # resident in total), and 32k fails with Metal out-of-memory.
    def __init__(self, model_path=None, n_ctx: int = 16384) -> None:
        from pathlib import Path

        from llama_cpp import Llama

        from ophis.brains.model import GEMMA_12B

        path = str(model_path or GEMMA_12B)
        self._llm = Llama(model_path=path, n_ctx=n_ctx, n_gpu_layers=-1, verbose=False)
        self.name = Path(path).stem
        self.context_window = n_ctx   # the loop sizes its transcript budget from this
        self.count_tokens = _llama_counter(self._llm)
        _close_llama_at_exit(self._llm)

    def chat(self, messages: list[dict], max_tokens: int = 1024, temperature: float = 0.4) -> str:
        """One-shot chat completion (no tools) -- the seam `posit`'s LLMBrain
        uses. The SAME instance thus serves BOTH `posit` (.chat) and the
        harness (.step): one set of weights for the whole runtime."""
        out = self._llm.create_chat_completion(
            messages=messages, max_tokens=max_tokens, temperature=temperature)
        return out["choices"][0]["message"].get("content") or ""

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
        out = self._llm.create_chat_completion(
            messages=_to_chat_messages(messages), tools=tools, tool_choice="auto",
            temperature=0.6, max_tokens=768,
        )
        msg = out["choices"][0]["message"]
        # Prefer native tool_calls if a backend version populates them; today
        # llama-cpp does not for Gemma, so we fall back to parsing the content.
        calls = msg.get("tool_calls")
        if calls:
            try:
                fn = calls[0]["function"]
                args = fn.get("arguments")
                args = json.loads(args) if isinstance(args, str) else (args or {})
                return ToolCall(fn["name"], args)
            except (json.JSONDecodeError, KeyError, TypeError):
                pass
        return self._parse_text(msg.get("content") or "")


def _to_anthropic(messages: list[dict]) -> tuple[str, list[dict]]:
    """Render the harness transcript as Anthropic Messages: the system message
    becomes the `system` string; an assistant tool_call becomes a tool_use
    block; a tool result becomes a user tool_result block paired by id."""
    system_parts: list[str] = []
    out: list[dict] = []
    n = 0
    last_id = "tu_0"
    for m in messages:
        role = m.get("role")
        if role == "system":
            system_parts.append(str(m.get("content", "")))
        elif role == "assistant" and "tool_call" in m:
            tc = m["tool_call"]
            n += 1
            last_id = f"tu_{n}"
            out.append({"role": "assistant",
                        "content": [{"type": "tool_use", "id": last_id, "name": tc["name"], "input": tc.get("args") or {}}]})
        elif role == "tool":
            c = m.get("content")
            text = c if isinstance(c, str) else json.dumps(c, default=str)
            out.append({"role": "user",
                        "content": [{"type": "tool_result", "tool_use_id": last_id, "content": text,
                                     **({"is_error": True} if m.get("ok") is False else {})}]})
        else:
            out.append({"role": "assistant" if role == "assistant" else "user", "content": str(m.get("content", ""))})
    # The API requires alternating roles starting with user; merge adjacent same-role text turns.
    merged: list[dict] = []
    for m in out:
        if merged and merged[-1]["role"] == m["role"] and isinstance(merged[-1]["content"], str) and isinstance(m["content"], str):
            merged[-1]["content"] += "\n" + m["content"]
        else:
            merged.append(m)
    if not merged or merged[0]["role"] != "user":
        merged.insert(0, {"role": "user", "content": "Begin."})
    return "\n".join(system_parts), merged


def _anthropic_tools(tool_specs: list[dict]) -> list[dict]:
    return [{"name": s["name"], "description": s.get("description", ""), "input_schema": s["parameters"]}
            for s in tool_specs]


# Claude Fable 5/5.1, Mythos 5/5.1, Opus 5, and Sonnet 5 removed the
# temperature/top_p/top_k sampling parameters -- passing `temperature`
# returns a 400 on these (confirmed against the claude-api skill's
# Thinking & Effort table). ClaudeModel defaults to claude-fable-5-1, so
# `chat` must not send `temperature` for this tier; older/other models
# (Sonnet 4.6, Haiku 4.5, ...) still accept it. An id may carry an optional
# bracketed context-window suffix (e.g. "claude-opus-5[1m]"); that suffix
# does not change the tier, so it is matched but not required.
_NO_SAMPLING_PARAMS = re.compile(r"^claude-(?:fable|mythos|opus|sonnet)-5(?:-1)?(?:\[[^\[\]]+\])?$")

# count_tokens caches by exact string, and the harness calls it on every kept
# message every step -- an unbounded cache would grow for the life of a long
# run. Bound it: once it reaches this size, clear it before inserting (a
# simple reset rather than an LRU -- token counts are cheap enough to
# re-fetch, and the loop re-counts the same recent transcript each step so
# the cache refills quickly).
_COUNT_CACHE_MAX = 4096


class ClaudeModel:
    """The harness Model protocol over the Anthropic Messages API, so the
    in-process applications (root cause, REPL debugger, investigate-then-posit,
    live healing) can run on a frontier model. Native tool use: tool specs go
    as `tools`, the reply's first tool_use block is the ToolCall, text is the
    FinalAnswer. `chat` is the one-shot completion posit and live healing use.
    `count_tokens` uses the API's counting endpoint (cached per string)."""

    def __init__(self, model: str | None = None, *, client=None, max_tokens: int = 1024,
                 context_window: int = 200_000) -> None:
        import os
        self.name = model or os.environ.get("OPHIS_CLAUDE_MODEL", "claude-fable-5-1")
        self.max_tokens = max_tokens
        self.context_window = context_window
        self._counts: dict[str, int] = {}
        if client is None:
            if not os.environ.get("ANTHROPIC_API_KEY"):
                raise RuntimeError("ClaudeModel needs ANTHROPIC_API_KEY in the environment")
            try:
                import anthropic
            except ImportError as e:
                raise RuntimeError("ClaudeModel needs the `anthropic` package: pip install anthropic (see Tools/ophis/requirements.txt)") from e
            client = anthropic.Anthropic()
        self._client = client

    def step(self, messages: list[dict], tool_specs: list[dict]) -> ModelStep:
        system, msgs = _to_anthropic(messages)
        kwargs = {"model": self.name, "max_tokens": self.max_tokens, "messages": msgs}
        if system:
            kwargs["system"] = system
        if tool_specs:
            kwargs["tools"] = _anthropic_tools(tool_specs)
        reply = self._client.messages.create(**kwargs)
        texts = []
        for block in reply.content:
            if getattr(block, "type", None) == "tool_use":
                return ToolCall(block.name, dict(block.input or {}))
            if getattr(block, "type", None) == "text":
                texts.append(block.text)
        return FinalAnswer("\n".join(texts).strip())

    def chat(self, messages: list[dict], max_tokens: int = 1024, temperature: float = 0.4) -> str:
        system, msgs = _to_anthropic(messages)
        kwargs = {"model": self.name, "max_tokens": max_tokens, "messages": msgs}
        if system:
            kwargs["system"] = system
        if not _NO_SAMPLING_PARAMS.match(self.name):
            kwargs["temperature"] = temperature
        reply = self._client.messages.create(**kwargs)
        return "".join(getattr(b, "text", "") for b in reply.content if getattr(b, "type", None) == "text").strip()

    def count_tokens(self, s: object) -> int:
        text = str(s)
        if text in self._counts:
            return self._counts[text]
        try:
            n = int(self._client.messages.count_tokens(model=self.name,
                                                       messages=[{"role": "user", "content": text or " "}]).input_tokens)
        except Exception:
            n = max(1, len(text) // 4)
        if len(self._counts) >= _COUNT_CACHE_MAX:
            self._counts.clear()
        self._counts[text] = n
        return n
