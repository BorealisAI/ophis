"""Unit tests for ophis/introspect.py -- specifically `describe_contract`,
which renders a posit's `contract` for the LLM prompt (see
`ophis/brains/llm.py`'s `POSIT_SYSTEM`). Exercises the render side of
Task: typed-signature contracts -- `_check_contract` (tested in
tests/test_volition_engine.py) is the GATE side of the same feature.
"""
from __future__ import annotations

import collections.abc
import typing
from dataclasses import dataclass

from ophis.introspect import describe_contract


@dataclass
class Hero:
    name: str
    hp: int


def test_describe_contract_none():
    assert describe_contract(None) == "(none -- infer from intent)"


def test_describe_contract_plain_type():
    assert describe_contract(float) == "float"


def test_describe_contract_builtin_callable_predicate():
    assert describe_contract(callable) == "a callable"


def test_describe_contract_predicate_lambda_describes_as_a_value_not_a_signature():
    # A lambda validator has no useful name, and its call signature must NOT
    # leak into the description (that read as "produce a function of this
    # shape" -- see describe_contract's docstring).
    result = describe_contract(lambda v: v > 0)
    assert result == "a value that satisfies the check"
    assert "callable" not in result
    assert "(v)" not in result


def test_describe_contract_named_predicate_surfaces_name_and_docstring():
    def a_valid_action(move):
        """the decision must be one of the allowed moves"""
        return move in ("forage", "rest")

    result = describe_contract(a_valid_action)
    assert result == "a value that satisfies `a_valid_action` (the decision must be one of the allowed moves)"
    # never its call signature -- that's what misled models into writing a fn
    assert "(move)" not in result


def test_describe_contract_named_predicate_without_doc_still_names_it():
    def positive(v):
        return v > 0

    assert describe_contract(positive) == "a value that satisfies `positive`"


def test_describe_contract_typed_callable_renders_signature():
    result = describe_contract(typing.Callable[[Hero], Hero])
    assert result == "a function (Hero) -> Hero"


def test_describe_contract_typed_callable_multi_arg():
    result = describe_contract(typing.Callable[[Hero, int], Hero])
    assert result == "a function (Hero, int) -> Hero"


def test_describe_contract_no_arg_callable_shows_empty_arglist():
    result = describe_contract(typing.Callable[[], Hero])
    assert result == "a function () -> Hero"


def test_describe_contract_collections_abc_callable_subscripted():
    result = describe_contract(collections.abc.Callable[[Hero], Hero])
    assert result == "a function (Hero) -> Hero"


def test_describe_contract_bare_typing_callable_is_plain_callable():
    assert describe_contract(typing.Callable) == "a callable"


def test_describe_contract_ellipsis_callable_is_plain_callable():
    assert describe_contract(typing.Callable[..., Hero]) == "a callable"


def test_describe_contract_other_generic_best_effort_via_str_does_not_crash():
    # Not a Callable generic -- must not crash, and should render something
    # more informative than the misleading "a callable(iterable=(), /)" the
    # old code produced (list[Hero] IS technically callable() == True and
    # has an inspectable __init__ signature, so it used to fall through to
    # the predicate-callable branch).
    result = describe_contract(list[Hero])
    assert "Hero" in result
    assert "list" in result
    assert "a callable" not in result
