"""The Gemma prompt format, written by hand.

`render_prompt` turns a chat conversation (and, optionally, tool declarations)
into the exact text Gemma-4 is prompted with.  It follows the chat template
stored in the model file, for the message shapes Ophis sends: system, user and
assistant messages, assistant messages carrying `tool_calls`, and `tool`
messages holding their results.  The tests hold it to byte-for-byte equality
with prompts captured from that template.

`GemmaChat` couples the format to the engine: it renders, generates, and
returns the reply text.  Replies are parsed by `ophis.harness.model`.
"""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

# The text of the end-of-turn token; generation stops on it.
END_OF_TURN = "<turn|>"
BOS = "<bos>"

_Q = '<|"|>'   # Gemma's string-quote token
_STANDARD_KEYS = ("description", "type", "properties", "required", "nullable")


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


def _quoted_list(items) -> str:
    return ",".join(f"{_Q}{item}{_Q}" for item in items)


def _format_argument(argument, escape_keys: bool = True) -> str:
    if argument is None:
        return "null"
    if isinstance(argument, str):
        return _Q + argument + _Q
    if isinstance(argument, bool):
        return "true" if argument else "false"
    if isinstance(argument, Mapping):
        parts = []
        for key, value in _dictsort(argument):
            name = _Q + key + _Q if escape_keys else str(key)
            parts.append(name + ":" + _format_argument(value, escape_keys))
        return "{" + ",".join(parts) + "}"
    if _is_sequence(argument):
        return "[" + ",".join(_format_argument(item, escape_keys) for item in argument) + "]"
    return str(argument)


# -- tool declarations --------------------------------------------------------

def _format_parameters(properties, filter_keys: bool = False) -> str:
    out = []
    found_first = False
    for key, value in _dictsort(properties):
        if filter_keys and key in _STANDARD_KEYS:
            continue
        if found_first:
            out.append(",")
        found_first = True
        out.append(f"{key}:{{")
        add_comma = False

        def comma():
            nonlocal add_comma
            if add_comma:
                out.append(",")
            add_comma = True

        if _get(value, "description"):
            out.append(f"description:{_Q}{value['description']}{_Q}")
            add_comma = True
        kind = _upper(_get(value, "type"))
        if kind == "STRING":
            if _get(value, "enum"):
                comma()
                out.append("enum:" + _format_argument(value["enum"]))
        elif kind == "ARRAY":
            items = _get(value, "items")
            if isinstance(items, Mapping) and items:
                comma()
                out.append("items:{")
                found_item = False
                for item_key, item_value in _dictsort(items):
                    if item_value is None:
                        continue
                    if found_item:
                        out.append(",")
                    found_item = True
                    if item_key == "properties":
                        out.append("properties:{")
                        if isinstance(item_value, Mapping):
                            out.append(_format_parameters(item_value))
                        out.append("}")
                    elif item_key == "required":
                        out.append("required:[" + _quoted_list(item_value) + "]")
                    elif item_key == "type":
                        if isinstance(item_value, str):
                            out.append("type:" + _format_argument(item_value.upper()))
                        else:
                            out.append("type:" + _format_argument([_upper(t) for t in item_value]))
                    else:
                        out.append(f"{item_key}:{_format_argument(item_value)}")
                out.append("}")
        if _get(value, "nullable"):
            comma()
            out.append("nullable:true")
        if kind == "OBJECT":
            if isinstance(_get(value, "properties"), Mapping):
                comma()
                out.append("properties:{" + _format_parameters(value["properties"]) + "}")
            elif isinstance(value, Mapping):
                comma()
                out.append("properties:{" + _format_parameters(value, filter_keys=True) + "}")
            if _get(value, "required"):
                comma()
                out.append("required:[" + _quoted_list(value["required"]) + "]")
        comma()
        out.append(f"type:{_Q}{_upper(_get(value, 'type'))}{_Q}}}")
    return "".join(out)


def _format_function_declaration(tool) -> str:
    function = tool["function"]
    out = [f"declaration:{function['name']}{{description:{_Q}{function.get('description', '')}{_Q}"]
    params = function.get("parameters")
    if params:
        out.append(",parameters:{")
        if params.get("properties"):
            out.append("properties:{" + _format_parameters(params["properties"]) + "},")
        if params.get("required"):
            out.append("required:[" + _quoted_list(params["required"]) + "],")
        if params.get("type"):
            out.append(f"type:{_Q}{_upper(params['type'])}{_Q}}}")
    if "response" in function:
        response = function["response"]
        out.append(",response:{")
        if _get(response, "description"):
            out.append(f"description:{_Q}{response['description']}{_Q},")
        if _upper(_get(response, "type")) == "OBJECT":
            out.append(f"type:{_Q}OBJECT{_Q}}}")
    out.append("}")
    return "".join(out).strip()


# -- messages -----------------------------------------------------------------

def _strip_thinking(text: str) -> str:
    result = ""
    for part in text.split("<channel|>"):
        result += part.split("<|channel>")[0] if "<|channel>" in part else part
    return result.strip()


def _tool_response_block(tool_name, response) -> str:
    if isinstance(response, Mapping):
        body = ",".join(f"{key}:{_format_argument(value, False)}"
                        for key, value in _dictsort(response))
        inner = f"response:{tool_name}{{{body}}}"
    else:
        inner = f"response:{tool_name}{{value:{_format_argument(response, False)}}}"
    return "<|tool_response>" + inner + "<tool_response|>"


def _media(item) -> str:
    kind = item.get("type")
    if kind in ("image", "image_url"):
        return "<|image|>"
    if kind in ("audio", "input_audio"):
        return "<|audio|>"
    if kind == "video":
        return "<|video|>"
    return ""


def _render_tool_call(tool_call) -> str:
    function = tool_call["function"]
    arguments = function.get("arguments")
    out = f"<|tool_call>call:{function['name']}{{"
    if isinstance(arguments, Mapping):
        out += ",".join(f"{key}:{_format_argument(value, False)}"
                        for key, value in _dictsort(arguments))
    elif isinstance(arguments, str):
        # Arguments already serialized as JSON: drop the outer braces so they
        # compose with the call's own.
        text = arguments.strip()
        out += text[1:-1] if text[:1] == "{" and text[-1:] == "}" else arguments
    return out + "}<tool_call|>"


def _tool_results_after(messages, index, tool_calls) -> list[str]:
    """The result blocks for the `tool` messages that directly follow
    messages[index], which holds `tool_calls`."""
    blocks = []
    for follow in messages[index + 1:]:
        if follow["role"] != "tool":
            break
        name = follow.get("name") or "unknown"
        for tool_call in tool_calls:
            if tool_call.get("id") == follow.get("tool_call_id"):
                name = tool_call["function"]["name"]
        body = follow.get("content")
        if isinstance(body, str):
            blocks.append(_tool_response_block(name, body))
        elif _is_sequence(body):
            text = "".join((part.get("text") or "") for part in body
                           if part.get("type") == "text")
            blocks.append(_tool_response_block(name, text)
                          + "".join(_media(part) for part in body))
        else:
            blocks.append(_tool_response_block(name, body))
    return blocks


def _content_text(message, role: str) -> str:
    content = message.get("content")
    clean = _strip_thinking if role == "model" else str.strip
    if isinstance(content, str):
        return clean(content)
    if _is_sequence(content):
        return "".join(clean(item.get("text")) if item.get("type") == "text" else _media(item)
                       for item in content)
    return ""


def render_prompt(messages, tools=None, *, add_generation_prompt: bool = True,
                  enable_thinking: bool = False) -> str:
    """The prompt string for a conversation.

    `messages` are chat-format dicts (`role` of system, user, assistant or
    tool).  `tools` is a list of `{"type": "function", "function": {...}}`
    declarations.  The result begins with the `<bos>` token and, by default,
    ends with the opening of the model's turn."""
    out = [BOS]
    previous = None            # what the last message produced
    loop_messages = list(messages)
    if enable_thinking or tools or (messages and messages[0]["role"] in ("system", "developer")):
        out.append("<|turn>system\n")
        if enable_thinking:
            out.append("<|think|>\n")
            previous = "think"
        if messages and messages[0]["role"] in ("system", "developer"):
            content = messages[0].get("content")
            if isinstance(content, str):
                out.append(content.strip())
            elif _is_sequence(content):
                for item in content:
                    out.append(item["text"].strip() + " ")
            loop_messages = loop_messages[1:]
        if tools:
            for tool in tools:
                out.append("<|tool>" + _format_function_declaration(tool) + "<tool|>")
            previous = "tool"
        out.append("<turn|>\n")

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
            out.append("<|turn>" + role + "\n")

        thinking = message.get("reasoning") or message.get("reasoning_content")
        if thinking and i > last_user:
            out.append("<|channel>thought\n" + thinking + "\n<channel|>")

        tool_calls = message.get("tool_calls")
        if tool_calls:
            for tool_call in tool_calls:
                out.append(_render_tool_call(tool_call))
            previous = "tool_call"

        had_results = False
        if message.get("tool_responses"):
            for response in message["tool_responses"]:
                out.append(_tool_response_block(response.get("name") or "unknown",
                                                response["response"]))
                had_results = True
                previous = "tool_response"
        elif tool_calls:
            for block in _tool_results_after(loop_messages, i, tool_calls):
                out.append(block)
                had_results = True
                previous = "tool_response"

        text = _content_text(message, role)
        out.append(text)
        has_content = len(text.strip()) > 0

        next_role = None
        for later in loop_messages[i + 1:]:
            if later["role"] != "tool":
                next_role = later["role"]
                break
        continues = (role == "model" and next_role == "assistant"
                     and (not tool_calls or had_results))
        if previous == "tool_call" and not had_results:
            out.append("<|tool_response>")
        elif continues:
            pass
        elif not (had_results and not has_content and next_role is None):
            out.append("<turn|>\n")
        previous_role = message["role"]

    if add_generation_prompt:
        if previous not in ("tool_response", "tool_call"):
            out.append("<|turn>model\n")
            if not enable_thinking:
                out.append("<|channel>thought\n<channel|>")
        elif previous == "tool_response" and enable_thinking:
            out.append("<|channel>thought\n")
    return "".join(out)


class GemmaChat:
    """A Gemma model loaded into this process, driven through chat messages.

    The engine (`_ophis_llm`) is imported when the first instance is made, so
    `import ophis` never needs it.  Weights that are not installed raise
    `ophis.models.ModelNotInstalled`, which names the setup command."""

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
        self.name = Path(path).stem
        self.context_window = n_ctx

    def complete(self, messages, *, tools=None, max_tokens: int, temperature: float) -> str:
        """The model's reply to the conversation, as raw text (tool-call and
        channel markers included)."""
        prompt = render_prompt(messages, tools)
        result = self._model.generate(
            prompt, max_tokens=max_tokens, temperature=temperature,
            top_p=0.95, top_k=40, min_p=0.05, stop=[END_OF_TURN])
        return result.text

    def count_tokens(self, s: object) -> int:
        """Tokens in str(s), as the model counts them (never less than 1)."""
        text = str(s)
        if not text:
            return 1
        return max(1, len(self._model.tokenize(text.encode("utf-8", "replace"),
                                               add_bos=False, special=True)))

    def close(self) -> None:
        self._model.close()
