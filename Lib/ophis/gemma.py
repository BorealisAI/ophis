# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""The Gemma prompt format, written by hand.

`render_prompt` turns a chat conversation (and, optionally, tool declarations)
into the exact text Gemma-4 is prompted with.  It follows the chat template
stored in the model file, for the message shapes Ophis sends: system, user and
assistant messages, assistant messages carrying `tool_calls`, and `tool`
messages holding their results.  The tests hold it to byte-for-byte equality
with prompts captured from that template.

`render_segments` gives the same prompt as a list of `(text, special)` pairs.
Template markup (`<|turn>`, `<turn|>`, the tool-call markers, ...) is marked
special; everything that came from a caller -- message text, tool names,
descriptions, arguments, tool results -- is not.  `prompt_tokens` turns those
segments into the tokens the engine runs: a prompt whose content spells no
protected marker is sent as one string (exactly the tokens the template would
give), and content that spells a marker (`<turn|>`, `<|tool_call>`) is cut
inside the marker so it stays text and cannot forge the structure of the
conversation.

`GemmaChat` couples the format to the engine: it renders, generates, and
returns the reply.  Replies are parsed by `ophis.harness.model`.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from pathlib import Path

# The text of the end-of-turn token; generation stops on it.
END_OF_TURN = "<turn|>"
BOS = "<bos>"

_Q = '<|"|>'   # Gemma's string-quote token

# Every marker the Gemma format itself uses: what the renderer emits and what
# the reply parser looks for.  Some of them (the tool-call, tool-response,
# channel and quote markers) are "user defined" vocabulary entries that
# llama.cpp matches in plain text whatever the special flag, so they are not
# among the engine's CONTROL entries; this list is the one place they are named.
STRUCTURAL_MARKERS = (
    "<bos>", "<|turn>", "<turn|>", "<|think|>",
    "<|tool>", "<tool|>", "<|tool_call>", "<tool_call|>",
    "<|tool_response>", "<tool_response|>",
    "<|channel>", "<channel|>", '<|"|>',
    "<|image|>", "<|audio|>", "<|video|>",
)
_STANDARD_KEYS = ("description", "type", "properties", "required", "nullable")


class _Out:
    """The prompt as it is built: `m` adds template markup, `c` adds content
    supplied by the caller."""

    def __init__(self) -> None:
        self.parts: list[list] = []   # [text, special]

    def _add(self, text: str, special: bool) -> None:
        if not text:
            return
        if self.parts and self.parts[-1][1] == special:
            self.parts[-1][0] += text
        else:
            self.parts.append([text, special])

    def m(self, text: str) -> None:
        self._add(text, True)

    def c(self, text) -> None:
        self._add(str(text), False)

    def segments(self) -> list[tuple[str, bool]]:
        return [(text, special) for text, special in self.parts]


# -- helpers that mirror what the template's expressions do -------------------

def _get(value, key):
    """value[key] for a mapping, else None (the template's missing value)."""
    return value.get(key) if isinstance(value, Mapping) else None


def _upper(value) -> str:
    return "" if value is None else str(value).upper()


def _is_sequence(value) -> bool:
    return (not isinstance(value, (str, bytes, Mapping))
            and hasattr(value, "__len__") and hasattr(value, "__getitem__"))


def _dictsort(mapping):
    """Items ordered by key, ignoring case (Jinja's dictsort default)."""
    return sorted(mapping.items(),
                  key=lambda kv: kv[0].lower() if isinstance(kv[0], str) else kv[0])


def _quoted_list(o: _Out, items) -> None:
    for i, item in enumerate(items):
        if i:
            o.m(",")
        o.m(_Q)
        o.c(item)
        o.m(_Q)


def _format_argument(o: _Out, argument, escape_keys: bool = True) -> None:
    if argument is None:
        o.m("null")
    elif isinstance(argument, str):
        o.m(_Q)
        o.c(argument)
        o.m(_Q)
    elif isinstance(argument, bool):
        o.m("true" if argument else "false")
    elif isinstance(argument, Mapping):
        o.m("{")
        for i, (key, value) in enumerate(_dictsort(argument)):
            if i:
                o.m(",")
            if escape_keys:
                o.m(_Q)
                o.c(key)
                o.m(_Q)
            else:
                o.c(key)
            o.m(":")
            _format_argument(o, value, escape_keys)
        o.m("}")
    elif _is_sequence(argument):
        o.m("[")
        for i, item in enumerate(argument):
            if i:
                o.m(",")
            _format_argument(o, item, escape_keys)
        o.m("]")
    elif isinstance(argument, (int, float)):
        o.m(str(argument))
    else:
        o.c(str(argument))


# -- tool declarations --------------------------------------------------------

def _format_parameters(o: _Out, properties, filter_keys: bool = False) -> None:
    found_first = False
    for key, value in _dictsort(properties):
        if filter_keys and key in _STANDARD_KEYS:
            continue
        if found_first:
            o.m(",")
        found_first = True
        o.c(key)
        o.m(":{")
        add_comma = False

        def comma():
            nonlocal add_comma
            if add_comma:
                o.m(",")
            add_comma = True

        if _get(value, "description"):
            o.m("description:" + _Q)
            o.c(value["description"])
            o.m(_Q)
            add_comma = True
        kind = _upper(_get(value, "type"))
        if kind == "STRING":
            if _get(value, "enum"):
                comma()
                o.m("enum:")
                _format_argument(o, value["enum"])
        elif kind == "ARRAY":
            items = _get(value, "items")
            if isinstance(items, Mapping) and items:
                comma()
                o.m("items:{")
                found_item = False
                for item_key, item_value in _dictsort(items):
                    if item_value is None:
                        continue
                    if found_item:
                        o.m(",")
                    found_item = True
                    if item_key == "properties":
                        o.m("properties:{")
                        if isinstance(item_value, Mapping):
                            _format_parameters(o, item_value)
                        o.m("}")
                    elif item_key == "required":
                        o.m("required:[")
                        _quoted_list(o, item_value)
                        o.m("]")
                    elif item_key == "type":
                        o.m("type:")
                        if isinstance(item_value, str):
                            _format_argument(o, item_value.upper())
                        else:
                            _format_argument(o, [_upper(t) for t in item_value])
                    else:
                        o.c(item_key)
                        o.m(":")
                        _format_argument(o, item_value)
                o.m("}")
        if _get(value, "nullable"):
            comma()
            o.m("nullable:true")
        if kind == "OBJECT":
            if isinstance(_get(value, "properties"), Mapping):
                comma()
                o.m("properties:{")
                _format_parameters(o, value["properties"])
                o.m("}")
            elif isinstance(value, Mapping):
                comma()
                o.m("properties:{")
                _format_parameters(o, value, filter_keys=True)
                o.m("}")
            if _get(value, "required"):
                comma()
                o.m("required:[")
                _quoted_list(o, value["required"])
                o.m("]")
        comma()
        o.m("type:" + _Q)
        o.c(_upper(_get(value, "type")))
        o.m(_Q + "}")


def _format_function_declaration(o: _Out, tool) -> None:
    function = tool["function"]
    o.m("declaration:")
    o.c(function["name"])
    o.m("{description:" + _Q)
    o.c(function.get("description", ""))
    o.m(_Q)
    params = function.get("parameters")
    if params:
        o.m(",parameters:{")
        if params.get("properties"):
            o.m("properties:{")
            _format_parameters(o, params["properties"])
            o.m("},")
        if params.get("required"):
            o.m("required:[")
            _quoted_list(o, params["required"])
            o.m("],")
        if params.get("type"):
            o.m("type:" + _Q)
            o.c(_upper(params["type"]))
            o.m(_Q + "}")
    if "response" in function:
        response = function["response"]
        o.m(",response:{")
        if _get(response, "description"):
            o.m("description:" + _Q)
            o.c(response["description"])
            o.m(_Q + ",")
        if _upper(_get(response, "type")) == "OBJECT":
            o.m("type:" + _Q + "OBJECT" + _Q + "}")
    o.m("}")


# -- messages -----------------------------------------------------------------

def _strip_thinking(text: str) -> str:
    result = ""
    for part in text.split("<channel|>"):
        result += part.split("<|channel>")[0] if "<|channel>" in part else part
    return result.strip()


def _tool_response_block(o: _Out, tool_name, response) -> None:
    o.m("<|tool_response>response:")
    o.c(tool_name)
    if isinstance(response, Mapping):
        o.m("{")
        for i, (key, value) in enumerate(_dictsort(response)):
            if i:
                o.m(",")
            o.c(key)
            o.m(":")
            _format_argument(o, value, False)
        o.m("}")
    else:
        o.m("{value:")
        _format_argument(o, response, False)
        o.m("}")
    o.m("<tool_response|>")


def _media(item) -> str:
    kind = item.get("type")
    if kind in ("image", "image_url"):
        return "<|image|>"
    if kind in ("audio", "input_audio"):
        return "<|audio|>"
    if kind == "video":
        return "<|video|>"
    return ""


def _render_tool_call(o: _Out, tool_call) -> None:
    function = tool_call["function"]
    arguments = function.get("arguments")
    o.m("<|tool_call>call:")
    o.c(function["name"])
    o.m("{")
    if isinstance(arguments, Mapping):
        for i, (key, value) in enumerate(_dictsort(arguments)):
            if i:
                o.m(",")
            o.c(key)
            o.m(":")
            _format_argument(o, value, False)
    elif isinstance(arguments, str):
        # Arguments already serialized as JSON: drop the outer braces so they
        # compose with the call's own.
        text = arguments.strip()
        o.c(text[1:-1] if text[:1] == "{" and text[-1:] == "}" else arguments)
    o.m("}<tool_call|>")


def _tool_results_after(o: _Out, messages, index, tool_calls) -> bool:
    """Write the result blocks for the `tool` messages that directly follow
    messages[index], which holds `tool_calls`.  True if there were any."""
    found = False
    for follow in messages[index + 1:]:
        if follow["role"] != "tool":
            break
        found = True
        name = follow.get("name") or "unknown"
        for tool_call in tool_calls:
            if tool_call.get("id") == follow.get("tool_call_id"):
                name = tool_call["function"]["name"]
        body = follow.get("content")
        if isinstance(body, str):
            _tool_response_block(o, name, body)
        elif _is_sequence(body):
            text = "".join((part.get("text") or "") for part in body
                           if part.get("type") == "text")
            _tool_response_block(o, name, text)
            o.m("".join(_media(part) for part in body))
        else:
            _tool_response_block(o, name, body)
    return found


def _emit_content(o: _Out, message, role: str) -> bool:
    """Write the message's text; True if it has any (media markers count)."""
    content = message.get("content")
    clean = _strip_thinking if role == "model" else str.strip
    if isinstance(content, str):
        text = clean(content)
        o.c(text)
        return len(text.strip()) > 0
    if _is_sequence(content):
        seen = ""
        for item in content:
            if item.get("type") == "text":
                text = clean(item.get("text"))
                o.c(text)
                seen += text
            else:
                media = _media(item)
                o.m(media)
                seen += media
        return len(seen.strip()) > 0
    return False


def render_segments(messages, tools=None, *, add_generation_prompt: bool = True,
                    enable_thinking: bool = False) -> list[tuple[str, bool]]:
    """The prompt as `(text, special)` pairs: template markup is special, the
    caller's content is not.  Joining the texts gives `render_prompt`."""
    o = _Out()
    o.m(BOS)
    previous = None            # what the last message produced
    loop_messages = list(messages)
    if enable_thinking or tools or (messages and messages[0]["role"] in ("system", "developer")):
        o.m("<|turn>system\n")
        if enable_thinking:
            o.m("<|think|>\n")
            previous = "think"
        if messages and messages[0]["role"] in ("system", "developer"):
            content = messages[0].get("content")
            if isinstance(content, str):
                o.c(content.strip())
            elif _is_sequence(content):
                for item in content:
                    o.c(item["text"].strip() + " ")
            loop_messages = loop_messages[1:]
        if tools:
            for tool in tools:
                o.m("<|tool>")
                _format_function_declaration(o, tool)
                o.m("<tool|>")
            previous = "tool"
        o.m("<turn|>\n")

    last_user = -1
    for i, message in enumerate(loop_messages):
        if message["role"] == "user":
            last_user = i

    previous_role = None       # role of the previous non-tool message
    for i, message in enumerate(loop_messages):
        if message["role"] == "tool":
            continue
        previous = None
        role = "model" if message["role"] == "assistant" else message["role"]
        if not (role == "model" and previous_role == "assistant"):
            o.m("<|turn>")
            o.c(role)
            o.m("\n")

        thinking = message.get("reasoning") or message.get("reasoning_content")
        if thinking and i > last_user:
            o.m("<|channel>thought\n")
            o.c(thinking)
            o.m("\n<channel|>")

        tool_calls = message.get("tool_calls")
        if tool_calls:
            for tool_call in tool_calls:
                _render_tool_call(o, tool_call)
            previous = "tool_call"

        had_results = False
        if message.get("tool_responses"):
            for response in message["tool_responses"]:
                _tool_response_block(o, response.get("name") or "unknown",
                                     response["response"])
                had_results = True
                previous = "tool_response"
        elif tool_calls:
            if _tool_results_after(o, loop_messages, i, tool_calls):
                had_results = True
                previous = "tool_response"

        has_content = _emit_content(o, message, role)

        next_role = None
        for later in loop_messages[i + 1:]:
            if later["role"] != "tool":
                next_role = later["role"]
                break
        continues = (role == "model" and next_role == "assistant"
                     and (not tool_calls or had_results))
        if previous == "tool_call" and not had_results:
            o.m("<|tool_response>")
        elif continues:
            pass
        elif not (had_results and not has_content and next_role is None):
            o.m("<turn|>\n")
        previous_role = message["role"]

    if add_generation_prompt:
        if previous not in ("tool_response", "tool_call"):
            o.m("<|turn>model\n")
            if not enable_thinking:
                o.m("<|channel>thought\n<channel|>")
        elif previous == "tool_response" and enable_thinking:
            o.m("<|channel>thought\n")
    return o.segments()


def render_prompt(messages, tools=None, *, add_generation_prompt: bool = True,
                  enable_thinking: bool = False) -> str:
    """The prompt string for a conversation.

    `messages` are chat-format dicts (`role` of system, user, assistant or
    tool).  `tools` is a list of `{"type": "function", "function": {...}}`
    declarations.  The result begins with the `<bos>` token and, by default,
    ends with the opening of the model's turn.  To run a model use
    `render_segments`, which keeps content apart from control tokens."""
    return "".join(text for text, _ in render_segments(
        messages, tools, add_generation_prompt=add_generation_prompt,
        enable_thinking=enable_thinking))


# -- keeping content from forging markers -------------------------------------

class ControlTokenInjection(Exception):
    """Content would have become a protected token (a forged turn or tool
    call), or a marker in it could not be defused.  The prompt is not sent."""


class MarkerGuard:
    """The protected markers of one model: every CONTROL entry of its
    vocabulary plus `STRUCTURAL_MARKERS`, with the token id each one is."""

    def __init__(self, model) -> None:
        ids: dict[str, int] = {}
        for token_id, text in model.control_tokens():
            ids[text] = token_id
        for text in STRUCTURAL_MARKERS:
            tokens = model.tokenize(text, add_bos=False, special=True)
            if len(tokens) != 1:
                raise RuntimeError(
                    f"the marker {text!r} is not a single token in this model")
            ids[text] = tokens[0]
        self.ids = ids
        self.texts = tuple(sorted(ids))
        self.token_ids = frozenset(ids.values())

    def is_protected(self, token_id: int) -> bool:
        return token_id in self.token_ids


def marker_occurrences(text: str, markers) -> list[tuple[int, int]]:
    """Every `(start, end)` where a marker occurs in `text`, overlapping
    occurrences included, in order of start."""
    found = []
    for marker in markers:
        start = text.find(marker)
        while start != -1:
            found.append((start, start + len(marker)))
            start = text.find(marker, start + 1)
    return sorted(found)


def classify_markers(segments, markers):
    """`(joined, safe, touched)`: the joined prompt, the marker occurrences
    wholly inside template markup, and those that touch content (wholly inside
    it, or straddling a boundary between content and markup)."""
    joined = "".join(text for text, _ in segments)
    is_content = []
    for text, special in segments:
        is_content.extend([not special] * len(text))
    safe, touched = [], []
    for start, end in marker_occurrences(joined, markers):
        (touched if any(is_content[start:end]) else safe).append((start, end))
    return joined, safe, touched


def cut_points(safe, touched) -> list[int]:
    """Positions at which to split the joined prompt so that no touched
    occurrence survives: one inside each, after its first character where that
    does not split a safe occurrence.  Raises ControlTokenInjection if an
    occurrence has no such position."""
    cuts: list[int] = []
    for start, end in touched:
        if any(start < cut < end for cut in cuts):
            continue
        for cut in range(start + 1, end):
            if not any(a < cut < b for a, b in safe):
                cuts.append(cut)
                break
        else:
            raise ControlTokenInjection(
                "a marker in the content cannot be cut without cutting a marker "
                "of the template")
    return sorted(cuts)


def prompt_tokens(model, segments, guard: MarkerGuard):
    """What to give `model.generate` for these `(text, special)` segments.

    If every occurrence of a protected marker lies inside template markup, the
    joined string (the tokens the template gives).  Otherwise a list of token
    ids: the text, byte for byte, split inside each marker that touches
    content and tokenized in runs, so the marker's characters stay text.  The
    result is checked: a protected token that the template did not put there
    raises ControlTokenInjection."""
    joined, safe, touched = classify_markers(segments, guard.texts)
    if not touched:
        return joined
    cuts = cut_points(safe, touched)
    bounds = [0, *cuts, len(joined)]
    tokens: list[int] = []
    for lo, hi in zip(bounds, bounds[1:]):
        run = model.tokenize(joined[lo:hi], add_bos=False, special=True)
        expected = Counter(guard.ids[joined[a:b]] for a, b in safe if lo <= a and b <= hi)
        found = Counter(t for t in run if guard.is_protected(t))
        if found != expected:
            raise ControlTokenInjection(
                "content in the prompt would be read as a control token")
        tokens.extend(run)
    return tokens


class GemmaChat:
    """A Gemma model loaded into this process, driven through chat messages.

    The engine (`_ophis_llm`) is imported when the first instance is made, so
    `import ophis` never needs it.  Weights that are not installed raise
    `ophis.models.ModelNotInstalled`, which names the setup command.

    Prompts are tokenized by `prompt_tokens`, so message and tool-result text
    that spells a Gemma marker is never read as the marker."""

    def __init__(self, path, n_ctx: int) -> None:
        from ophis.models import require_installed
        path = require_installed(path)
        try:
            import _ophis_llm
        except ImportError as e:
            raise ImportError(
                "This Python was built without the model engine (the extension "
                "module _ophis_llm). Build it with Tools/ophis/build.sh.") from e
        self._model = _ophis_llm.Model(path, n_ctx=n_ctx, n_gpu_layers=-1)
        self._guard = MarkerGuard(self._model)
        self.name = Path(path).stem
        # The window the engine actually allocated (it may round the request up).
        self.context_window = self._model.n_ctx

    def generate(self, messages, *, tools=None, max_tokens: int, temperature: float):
        """Run the conversation and return the engine's result: `.text`, and
        `.stop_reason` ('eos', 'stop', 'length' or 'context').  Message content
        is passed as plain text, never as control tokens."""
        prompt = prompt_tokens(self._model, render_segments(messages, tools),
                               self._guard)
        return self._model.generate(
            prompt, max_tokens=max_tokens,
            temperature=temperature, top_p=0.95, top_k=40, min_p=0.05,
            stop=[END_OF_TURN])

    def complete(self, messages, *, tools=None, max_tokens: int, temperature: float) -> str:
        """The model's reply to the conversation, as raw text (tool-call and
        channel markers included)."""
        return self.generate(messages, tools=tools, max_tokens=max_tokens,
                             temperature=temperature).text

    def count_tokens(self, s: object) -> int:
        """Tokens in str(s), as the model counts them (never less than 1)."""
        text = str(s)
        if not text:
            return 1
        return max(1, len(self._model.tokenize(text.encode("utf-8", "replace"),
                                               add_bos=False, special=False)))

    def close(self) -> None:
        self._model.close()
