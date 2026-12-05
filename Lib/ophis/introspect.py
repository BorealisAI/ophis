# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# LICENSE file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Shape/signature introspection for posit prompts.

The volition engine used to hand a synthesizing brain opaque repr() VALUES
(`hero = Hero(name='Rin', hp=10)`) for the `given` context, and an opaque
repr of the `contract` (`<built-in function callable>`). A model faced with
that has no idea what API `hero` actually exposes -- it can only guess, and
guessing produces things like a hallucinated `hero.take_damage(2)` method
that was never defined (the motivating bug this module exists to fix; see
`ophis/brains/llm.py`'s `POSIT_SYSTEM`).

This module renders a live artifact's PROGRAMMATIC SHAPE instead: a
dataclass's field names+types, a class's constructor signature, or a
function/callable's `inspect.signature` -- the real surface the brain can
actually use, falling back to a bare type name when nothing more specific is
introspectable. It never touches `repr()`.

Two entry points:
  - `describe_shape(value)` -- for an artifact (a `given` context value, or
    any other in-scope object) -- used to build `VolitionPoint.shapes`.
  - `describe_contract(contract)` -- for a posit's `contract` specifically,
    which is either a type, a predicate callable, or `None`; phrased to
    match how `_check_contract` (ophis/substrate/volition.py) uses it.

Stdlib-only, no project imports -- both `ophis/substrate/volition.py`
(building `VolitionPoint.shapes` from live context) and `ophis/brains/llm.py`
(describing `point.contract`, which IS still live -- see `VolitionPoint`'s
docstring) import this module.
"""
from __future__ import annotations

import collections.abc
import dataclasses
import inspect
import typing


def _safe_signature(obj: object) -> inspect.Signature | None:
    try:
        return inspect.signature(obj)
    except (TypeError, ValueError):
        return None


def _type_name(annotation: object) -> str:
    # Under `from __future__ import annotations` a dataclass field's
    # recorded `.type` is already the string "str"/"int"/... (PEP 563);
    # without it, it's the real type object. Handle both uniformly.
    return getattr(annotation, "__name__", None) or str(annotation)


def _describe_type(tp: type) -> str:
    """A type's constructible shape: a dataclass's field names+types, or a
    plain class's OWN `__init__` signature (self dropped, inherited
    `object.__init__` ignored since it carries no real information) --
    falling back to the bare name when neither applies (e.g. `float`)."""
    if dataclasses.is_dataclass(tp):
        fields = ", ".join(f"{f.name}: {_type_name(f.type)}" for f in dataclasses.fields(tp))
        return f"{tp.__name__}({fields})"
    init = tp.__dict__.get("__init__")
    if init is not None:
        sig = _safe_signature(init)
        if sig is not None:
            params = list(sig.parameters.values())[1:]  # drop `self`
            return f"{tp.__name__}({', '.join(_param_text(p) for p in params)})"
    return tp.__name__


class _Bare:
    """Prints as the text it holds, with no quotes."""

    def __init__(self, text: str) -> None:
        self.text = text

    def __repr__(self) -> str:
        return self.text


def _param_text(param: inspect.Parameter) -> str:
    """One parameter as it is written in source.  Under `from __future__
    import annotations` an annotation is recorded as a string, which
    `inspect` would print in quotes (`dx: 'int'`); print it bare."""
    if isinstance(param.annotation, str):
        param = param.replace(annotation=_Bare(param.annotation))
    return str(param)


PROMPT_VALUE_CHARS = 2000


def _short_repr(value: object, cap: int) -> str:
    try:
        text = repr(value)
    except Exception:
        return "<unreprable>"
    if len(text) <= cap:
        return text
    return f"{text[:cap]}...(+{len(text) - cap} chars)"


def _cut_items(items, total: int, open_: str, close: str, limit: int) -> str:
    """Join rendered items until the next one would cross `limit`, then say how
    many were left out. Whole items only: a cut never lands mid-value."""
    reserve = 48  # room for the marker and brackets
    kept: list[str] = []
    used = 0
    for item in items:
        if kept and used + len(item) + 2 > limit - reserve:
            break
        kept.append(item)
        used += len(item) + 2
    body = ", ".join(kept)
    if len(kept) < total:
        body += f", ... (truncated, {len(kept)} of {total} items shown)"
    return f"{open_}{body}{close}"


def describe_value(value: object, limit: int = PROMPT_VALUE_CHARS) -> str:
    """Render a value for a prompt. Its plain repr when that fits in `limit`;
    otherwise a structure-aware cut: a dict or sequence keeps whole items (each
    item itself capped) and ends with a marker saying how many items were left
    out, and a long scalar is cut with a marker saying how many characters were.
    The model is never handed a silent fragment."""
    try:
        text = repr(value)
    except Exception:
        return "<unreprable>"
    if len(text) <= limit:
        return text
    item_cap = max(80, limit // 4)
    if isinstance(value, dict):
        items = (f"{k!r}: {_short_repr(v, item_cap)}" for k, v in value.items())
        return _cut_items(items, len(value), "{", "}", limit)
    if isinstance(value, (list, tuple, set, frozenset)):
        open_, close = {list: ("[", "]"), tuple: ("(", ")")}.get(type(value), ("{", "}"))
        return _cut_items((_short_repr(v, item_cap) for v in value), len(value), open_, close, limit)
    return f"{text[:limit]}... (truncated, {limit} of {len(text)} chars shown)"


def describe_shape(value: object) -> str:
    """Render `value`'s programmatic shape rather than its repr(): a
    dataclass instance or class -> its fields; a plain class -> its own
    `__init__` signature; a function/callable -> `inspect.signature`;
    anything else -> its bare type name."""
    if isinstance(value, type):
        return _describe_type(value)
    if not dataclasses.is_dataclass(value) and callable(value):
        sig = _safe_signature(value)
        if sig is not None:
            name = getattr(value, "__name__", type(value).__name__)
            return f"{name}{sig}"
        return f"a callable ({type(value).__name__})"
    return _describe_type(type(value))


def _describe_callable_annotation(contract: object) -> str:
    """Render a `typing.Callable[[argtypes], rettype]` (or the
    `collections.abc.Callable[...]` twin) as a readable signature, e.g.
    "a function (Hero) -> Hero" -- the whole point of typed contracts: the
    model sees the exact arity/types it must match, not an opaque repr.
    Falls back to the plain "a callable" whenever there's no concrete
    argument-type list to show (a bare `Callable`, or `Callable[..., X]`,
    where `...` means "any arguments")."""
    args = typing.get_args(contract)
    if not args or args[0] is Ellipsis:
        return "a callable"
    arg_types, ret_type = args
    arg_names = ", ".join(_type_name(t) for t in arg_types)
    signature = f"a function ({arg_names}) -> {_type_name(ret_type)}"
    # The signature names classes.  A model that is told only the name of a
    # class it must build guesses the fields; say what each one is, once.
    shapes = []
    for tp in _classes_named(list(arg_types) + [ret_type]):
        shape = _describe_type(tp)
        if shape != tp.__name__:
            shapes.append(f"a {tp.__name__} is built as {shape}")
    if not shapes:
        return signature
    return f"{signature}, where {' and '.join(shapes)}"


def _classes_named(annotations) -> list[type]:
    """The classes of the program's own that `annotations` name, each once,
    in the order they appear, looking inside containers (`list[Hero]`).
    Built-in types are left out: their names say all there is to say."""
    found: list[type] = []
    pending = list(annotations)
    while pending:
        annotation = pending.pop(0)
        inner = typing.get_args(annotation)
        if inner:
            pending[:0] = [a for a in inner if a is not Ellipsis]
            continue
        if (isinstance(annotation, type) and annotation.__module__ != "builtins"
                and annotation not in found):
            found.append(annotation)
    return found


def describe_contract(contract: object) -> str:
    """Render a posit's `contract` meaningfully -- never the bare
    `<built-in function callable>` / `<class 'float'>` repr this replaces:

      - `None` -> "(none -- infer from intent)".
      - a subscripted `typing.Callable[[argtypes], rettype]` (or
        `collections.abc.Callable[...]`) -- detected via `typing.get_origin`
        being `collections.abc.Callable`, which covers both spellings and a
        bare `typing.Callable` too -- -> a readable signature via
        `_describe_callable_annotation` (e.g. "a function (Hero) -> Hero,
        where a Hero is built as Hero(name: str, hp: int)").
        A bare, unsubscripted `collections.abc.Callable` is a plain `type`
        (isinstance-checkable) and falls through to the type branch below
        instead, which already names it correctly.
      - a type -> named via `_describe_type` (e.g. "float", or a dataclass's
        fields).
      - the `callable` builtin itself (the idiom `x: callable = posit ...`
        uses as its contract) -> plainly "a callable".
      - any other predicate callable (a VALIDATOR `_check_contract` calls on
        the value) -> "a value that satisfies `<name>` (<docstring summary>)",
        surfacing what it checks, NOT its call signature -- rendering a
        validator by its signature ("a callable(v)") wrongly reads as
        "produce a function of this shape" and drove models to do exactly
        that. A lambda (no useful name) degrades to "a value that satisfies
        the check (<summary>)".
      - any other subscripted generic (e.g. `list[Hero]`) -> best-effort via
        `str()` rather than falling into the callable-predicate branch above
        (a `types.GenericAlias` like `list[Hero]` IS `callable()` --
        constructing a `list` from it -- which used to render as a
        misleading "a callable(...)" with `list.__init__`'s signature).
      - anything else (an inert, non-type, non-callable, non-generic
        contract) -> repr() as a last resort; `_check_contract` treats
        these as always-pass.
    """
    if contract is None:
        return "(none -- infer from intent)"
    if typing.get_origin(contract) is collections.abc.Callable:
        return _describe_callable_annotation(contract)
    if isinstance(contract, type):
        return _describe_type(contract)
    if contract is callable:
        return "a callable"
    if callable(contract) and typing.get_origin(contract) is None:
        # A user-defined PREDICATE used as the contract: `_check_contract`
        # CALLS it on the produced value and requires a truthy result -- it
        # VALIDATES the value, which need not itself be a callable (that's the
        # `callable` / `Callable[...]` cases above). So describe WHAT IT
        # CHECKS via its name and docstring, never its call signature: the
        # old "a callable(move)" rendering read as "produce a function of this
        # shape" and actively drove models to synthesize a predicate function
        # instead of the value the check is meant to accept.
        name = getattr(contract, "__name__", "") or ""
        doc = (getattr(contract, "__doc__", None) or "").strip()
        summary = doc.splitlines()[0].strip() if doc else ""
        if name and name != "<lambda>":
            base = f"a value that satisfies `{name}`"
            return f"{base} ({summary})" if summary else base
        return f"a value that satisfies the check ({summary})" if summary else "a value that satisfies the check"
    if typing.get_origin(contract) is not None:
        return str(contract)
    return repr(contract)
