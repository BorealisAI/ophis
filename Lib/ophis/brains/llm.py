# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# LICENSE file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""The LLM brain: an in-process model proposes patches from failure snapshots."""
from __future__ import annotations

import ast
import re

from ophis.brains.base import Action, NoAction, ProposePatch
from ophis.events import ExceptionEvent, ResumableFault, VolitionPoint
from ophis.introspect import describe_contract

_FENCE = re.compile(r"```(?:python)?\s*\n(.*?)```", re.DOTALL)

REPAIR_SYSTEM = """You are Ophis, a repair brain embedded inside a live Python process.
A function in the running application raised an exception. Rewrite the COMPLETE function
so its intended behavior (described by its docstring) succeeds. Keep the same function
name and signature. Do not invent imports or dependencies. Reply with ONLY one fenced
python code block containing the full corrected function definition."""

RESUME_SYSTEM = """You are Ophis, a repair brain embedded inside a live Python process.
Code running there just tried to look up a name or attribute that doesn't exist, and the
process paused right at that lookup instead of raising an exception. Propose a single
Python VALUE EXPRESSION to use in its place, so the process can resume as if the lookup
had succeeded. You may only use: number/string/bool/None literals, the exact local
variable names given to you, and the arithmetic operators + - * / (unary minus is also
fine). Do not call functions, index or attribute-access anything, or reference any name
that isn't one of the given locals. Reply with ONLY one fenced python code block
containing just the value expression, e.g. ```python\n0.10\n```."""

NARRATE_SYSTEM = """You are Ophis, the voice of a live Python process. Given runtime
observations, explain briefly and concretely what the process has been doing and
diagnose anything unusual. No speculation beyond the data."""

POSIT_SYSTEM = """You are Ophis, filling in a value that a running Python program
asked for but cannot compute itself. You are given the program's intent, the shapes
of the objects in scope, and -- when stated -- the contract the value must satisfy.

If the value the intent asks for IS just text or a number, write it DIRECTLY as a
literal -- the finished words, the actual number. When the intent asks for prose, YOU
are the writer: draw on the facts you were given, but compose the finished sentence
yourself. Do NOT assemble text by interpolating object fields into an f-string
(`f"... {obj.field} ..."`) -- that reads like a mail-merge, not writing. The shapes
are there for when you must genuinely COMPUTE or CONSTRUCT something, not to be
stitched into a sentence.

Reply with ONLY one fenced python code block, containing EITHER:
  - a single Python expression whose result is the value -- a finished string literal
    for prose (write the whole sentence yourself, however long the intent wants), a
    number, or a lambda when the value itself is a function. These examples show only
    the FORM, never content to copy: ```python\n"the parcel was left on the porch, out of the rain"\n``` or
    ```python\n0.10\n```. For your answer, write for the actual intent, or
  - a few statements -- assignments, a loop, a `def`, a `class`, whatever the task
    genuinely needs -- ending by binding the final value to a variable named `result`,
    e.g. ```python\ntotal = 0\nfor x in xs:\n    total += x\nresult = round(total / len(xs), 2)\n```

Use the names in scope by name -- they are variables available to you, not parameters
to declare -- and don't invent fields or methods not shown in the shapes. Don't
import anything, don't call eval/exec/open, and don't touch dunder attributes."""


# How much of a refused answer goes back into the prompt. A model that wrote
# a long wrong answer must not get a prompt so long that the question is lost.
_REJECTIONS_SHOWN = 2
_REJECTED_CODE_CHARS = 1200
_REJECTION_REASON_CHARS = 400


def describe_rejections(point) -> str:
    """The part of a prompt that tells the model about its earlier answers to
    this same posit that were refused: the code and the reason, for the last
    few. Empty on a first attempt."""
    rejections = tuple(getattr(point, "rejections", ()) or ())
    if not rejections:
        return ""
    lines = ["Earlier answers to this posit were rejected. Do not repeat them; "
             "write code that avoids what was wrong:"]
    for code, why in rejections[-_REJECTIONS_SHOWN:]:
        code = str(code)
        if len(code) > _REJECTED_CODE_CHARS:
            code = code[:_REJECTED_CODE_CHARS] + "\n# ... (cut)"
        lines.append(f"```python\n{code}\n```")
        lines.append(f"Rejected because {str(why)[:_REJECTION_REASON_CHARS]}")
    return "\n".join(lines) + "\n"


def extract_code_block(text: str) -> str | None:
    match = _FENCE.search(text)
    return match.group(1) if match else None


class _UnsafeExpression(Exception):
    """Raised internally by `_safe_eval` when the expression touches anything
    outside the whitelist; always caught and turned into a decline."""


# `ResumableFault.local_vars` holds repr() snapshots (strings), not live
# objects -- there is no live frame to read from at this point (see
# ophis/events.py / ophis/substrate/interpreter.py). So `Name` resolution
# below is best-effort: it takes the recorded repr string and feeds it
# through `ast.literal_eval`, i.e. a local is usable in the expression only
# if its repr happens to itself be a literal (ints, floats, strings, bools,
# None, and literal containers of those -- most everyday scalars). A local
# whose repr is NOT a literal (`<Foo object at 0x...>`, a truncated repr cut
# off by MAX_REPR, etc.) makes any expression that references it decline,
# rather than guessing. This keeps the eval surface entirely inert: nothing
# it touches can call code or reach live objects.
_ALLOWED_BINOPS: dict[type, object] = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
}


def _eval_node(node: ast.AST, local_vars: dict[str, str]) -> object:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id not in local_vars:
            raise _UnsafeExpression(f"unknown name: {node.id}")
        try:
            return ast.literal_eval(local_vars[node.id])
        except (ValueError, SyntaxError) as e:
            raise _UnsafeExpression(f"local {node.id!r} is not a literal") from e
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_eval_node(node.operand, local_vars)
    if isinstance(node, ast.BinOp) and type(node.op) in _ALLOWED_BINOPS:
        left = _eval_node(node.left, local_vars)
        right = _eval_node(node.right, local_vars)
        return _ALLOWED_BINOPS[type(node.op)](left, right)
    raise _UnsafeExpression(f"disallowed expression node: {type(node).__name__}")


_DECLINE = object()


def _safe_eval(expr: str, local_vars: dict[str, str]) -> object:
    """Evaluate a single value expression against an AST whitelist (Constant,
    Name -> literal-eval'd local repr, BinOp +-*/, UnaryOp USub). Anything
    else -- calls, attribute/subscript access, unknown names, unparseable
    text -- returns the `_DECLINE` sentinel rather than raising, so callers
    can retry/decline uniformly. Never touches `eval`/`exec`.

    Every node in the whitelist is *shape*-safe (can't reach outside the
    sandbox), but the whitelisted operators themselves can still raise at
    runtime on otherwise-legal input -- `1 / 0` (ZeroDivisionError), `"a" +
    1` (TypeError), an overflowing op, etc. Those are caught here too and
    treated as a decline, same as a malformed expression, so a
    syntactically-fine-but-semantically-bad reply fails the same way and
    lets the caller's retry loop keep going instead of an exception
    escaping this function.
    """
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError:
        return _DECLINE
    try:
        return _eval_node(tree.body, local_vars)
    except _UnsafeExpression:
        return _DECLINE
    except (ArithmeticError, TypeError, OverflowError):
        return _DECLINE


class LLMBrain:
    def __init__(self, model, retries: int = 1):
        self.model = model
        self.retries = retries
        self.name = f"llm:{model.name}"

    def observe(self, event: ExceptionEvent) -> Action:
        local_vars = "\n".join(f"  {k} = {v}" for k, v in event.frame.local_vars.items())
        user = (
            f"Function source:\n```python\n{event.frame.source}\n```\n"
            f"Exception: {event.exc_type}: {event.exc_message}\n"
            f"Local variables at the moment of failure:\n{local_vars}\n"
            f"Traceback:\n{event.traceback_str[-1500:]}"
        )
        messages = [
            {"role": "system", "content": REPAIR_SYSTEM},
            {"role": "user", "content": user},
        ]
        for _ in range(self.retries + 1):
            reply = self.model.chat(messages)
            source = extract_code_block(reply)
            if source:
                return ProposePatch(
                    module=event.frame.module,
                    qualname=event.frame.qualname,
                    new_source=source,
                    rationale=reply.split("```")[0].strip()[:200] or "model patch",
                )
        return NoAction("model produced no parseable code block")

    def observe_resumable(self, fault: ResumableFault) -> object | None:
        """Note: the substrate treats a `None` return as decline (let the
        original NameError/AttributeError raise) -- there is currently no
        way for a brain to signal "supply the literal value None" as the
        resume value; it is indistinguishable from declining."""
        local_vars = "\n".join(f"  {k} = {v}" for k, v in fault.local_vars.items())
        target = f"<local>.{fault.name}" if fault.kind == "attr" else fault.name
        user = (
            f"Missing {fault.kind}: {target}\n"
            f"Function: {fault.qualname}\n"
            f"Local variables at the point of failure:\n{local_vars}\n"
            "Reply with a single value expression for the missing lookup."
        )
        messages = [
            {"role": "system", "content": RESUME_SYSTEM},
            {"role": "user", "content": user},
        ]
        for _ in range(self.retries + 1):
            reply = self.model.chat(messages)
            expr = extract_code_block(reply)
            if expr is not None:
                value = _safe_eval(expr.strip(), fault.local_vars)
                if value is not _DECLINE:
                    return value
        return None

    def decide(self, point: VolitionPoint) -> str | None:
        """LLM path for `posit`: builds a PROGRAMMATIC spec -- the ask, the
        contract stated meaningfully, and the `given` artifacts' SHAPES (not
        their opaque repr values) -- and hands back the model's raw CODE
        (not its evaluated value); the volition engine
        (`ophis/substrate/volition.py`) owns gating and evaluation, so this
        does not pre-filter with `_safe_eval`'s narrow arithmetic whitelist
        the way `observe_resumable` does. See `POSIT_SYSTEM` and
        `ophis/introspect.py` for why: a prior version of this prompt
        dumped repr() values and forbade function definitions, which made a
        7B model both echo spurious parameters AND hallucinate a method
        (`hero.take_damage(...)`) that was never defined on the given
        dataclass -- it had no way to know what was actually there."""
        contract = describe_contract(point.contract)
        shapes = (
            "\n".join(f"  {name}: {shape}" for name, shape in point.shapes.items())
            or "  (none)"
        )
        values = "\n".join(f"  {k} = {v}" for k, v in point.context.items()) or "  (none)"
        user = (
            f"Generate the value this posit asks for: {point.intent}\n"
            f"Site: {point.qualname}\n"
            f"Contract: {contract}\n"
            "Names already in scope (with their shapes) -- available variables, not "
            f"parameters to declare:\n{shapes}\n"
            f"Their current values (for reference):\n{values}\n"
            f"{describe_rejections(point)}"
            "Reply per the system prompt: a single expression, or statements binding `result`."
        )
        messages = [
            {"role": "system", "content": POSIT_SYSTEM},
            {"role": "user", "content": user},
        ]
        for _ in range(self.retries + 1):
            reply = self.model.chat(messages)
            code = extract_code_block(reply)
            if code is not None:
                return code.strip()
        return None

    def narrate(self, context: str) -> str:
        return self.model.chat(
            [
                {"role": "system", "content": NARRATE_SYSTEM},
                {"role": "user", "content": context},
            ],
            max_tokens=400,
        )
