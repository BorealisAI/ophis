# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# LICENSE file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Unit tests for ophis/introspect.py -- specifically `describe_contract`,
which renders a posit's `contract` for the LLM prompt (see
`ophis/brains/llm.py`'s `POSIT_SYSTEM`). Exercises the render side of
typed-signature contracts -- `_check_contract` (tested in
tests/test_volition_engine.py) is the GATE side of the same feature.
"""
from __future__ import annotations

import collections.abc
import typing
from dataclasses import dataclass

from ophis.introspect import describe_contract

from test.test_ophis.support import OphisTestCase


@dataclass
class Hero:
    name: str
    hp: int


class IntrospectTests(OphisTestCase):
    def test_describe_contract_none(self):
        self.assertEqual(describe_contract(None), "(none -- infer from intent)")

    def test_describe_contract_plain_type(self):
        self.assertEqual(describe_contract(float), "float")

    def test_describe_contract_builtin_callable_predicate(self):
        self.assertEqual(describe_contract(callable), "a callable")

    def test_describe_contract_predicate_lambda_describes_as_a_value_not_a_signature(self):
        # A lambda validator has no useful name, and its call signature must NOT
        # leak into the description (that read as "produce a function of this
        # shape" -- see describe_contract's docstring).
        result = describe_contract(lambda v: v > 0)
        self.assertEqual(result, "a value that satisfies the check")
        self.assertNotIn("callable", result)
        self.assertNotIn("(v)", result)

    def test_describe_contract_named_predicate_surfaces_name_and_docstring(self):
        def a_valid_action(move):
            """the decision must be one of the allowed moves"""
            return move in ("forage", "rest")

        result = describe_contract(a_valid_action)
        self.assertEqual(
            result,
            "a value that satisfies `a_valid_action` (the decision must be one of the allowed moves)",
        )
        # never its call signature -- that's what misled models into writing a fn
        self.assertNotIn("(move)", result)

    def test_describe_contract_named_predicate_without_doc_still_names_it(self):
        def positive(v):
            return v > 0

        self.assertEqual(describe_contract(positive), "a value that satisfies `positive`")

    def test_describe_contract_typed_callable_renders_signature(self):
        result = describe_contract(typing.Callable[[Hero], Hero])
        self.assertTrue(result.startswith("a function (Hero) -> Hero, where "), result)

    def test_describe_contract_typed_callable_multi_arg(self):
        result = describe_contract(typing.Callable[[Hero, int], Hero])
        self.assertTrue(result.startswith("a function (Hero, int) -> Hero, where "), result)

    def test_describe_contract_no_arg_callable_shows_empty_arglist(self):
        result = describe_contract(typing.Callable[[], Hero])
        self.assertTrue(result.startswith("a function () -> Hero, where "), result)

    def test_describe_contract_collections_abc_callable_subscripted(self):
        result = describe_contract(collections.abc.Callable[[Hero], Hero])
        self.assertTrue(result.startswith("a function (Hero) -> Hero, where "), result)

    def test_describe_contract_bare_typing_callable_is_plain_callable(self):
        self.assertEqual(describe_contract(typing.Callable), "a callable")

    def test_describe_contract_ellipsis_callable_is_plain_callable(self):
        self.assertEqual(describe_contract(typing.Callable[..., Hero]), "a callable")

    def test_describe_contract_other_generic_best_effort_via_str_does_not_crash(self):
        # Not a Callable generic -- must not crash, and should render something
        # more informative than the misleading "a callable(iterable=(), /)" the
        # old code produced (list[Hero] IS technically callable() == True and
        # has an inspectable __init__ signature, so it used to fall through to
        # the predicate-callable branch).
        result = describe_contract(list[Hero])
        self.assertIn("Hero", result)
        self.assertIn("list", result)
        self.assertNotIn("a callable", result)


class Move:
    def __init__(self, dx: int, dy: int = 0):
        self.dx, self.dy = dx, dy


class Empty:
    pass


class ContractNamesItsClassesTests(OphisTestCase):
    """A contract that is a function type names classes.  The model has to be
    told what those classes are, or it guesses their fields."""

    def test_a_class_named_by_a_function_contract_is_described(self):
        self.assertEqual(
            describe_contract(typing.Callable[[dict], Hero]),
            "a function (dict) -> Hero, where a Hero is built as Hero(name: str, hp: int)")

    def test_a_class_named_twice_is_described_once(self):
        result = describe_contract(typing.Callable[[Hero], Hero])
        self.assertEqual(result.count("Hero(name: str, hp: int)"), 1)
        self.assertTrue(result.startswith("a function (Hero) -> Hero, where "))

    def test_built_in_types_are_only_named(self):
        self.assertEqual(describe_contract(typing.Callable[[int, dict], float]),
                         "a function (int, dict) -> float")

    def test_every_class_is_described_in_the_order_it_appears(self):
        result = describe_contract(typing.Callable[[Move], Hero])
        self.assertEqual(
            result,
            "a function (Move) -> Hero, where a Move is built as "
            "Move(dx: int, dy: int = 0) and a Hero is built as Hero(name: str, hp: int)")

    def test_a_class_inside_a_container_is_described(self):
        result = describe_contract(typing.Callable[[list[Hero]], int])
        self.assertIn("where a Hero is built as Hero(name: str, hp: int)", result)

    def test_a_class_with_nothing_to_show_is_only_named(self):
        self.assertEqual(describe_contract(typing.Callable[[Empty], int]),
                         "a function (Empty) -> int")

    def test_the_collections_abc_spelling_is_described_the_same_way(self):
        self.assertEqual(describe_contract(collections.abc.Callable[[dict], Hero]),
                         describe_contract(typing.Callable[[dict], Hero]))
