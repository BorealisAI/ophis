# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# LICENSE file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""The volition engine seam: _resolve_volition, the shared backend the `posit`
keyword (V2 grammar) and these tests both call. Exercised here with a scripted
brain -- no fork, no model."""
from __future__ import annotations

import collections.abc
import sys
import threading
import typing
import unittest

from ophis.substrate import volition
from ophis.substrate.provenance import ProvenanceLog, ProvenanceRecord
from ophis.substrate.volition import SEALED_ENV_VAR, SealedVolitionError, VolitionError

from test.test_ophis.support import OphisTestCase


class ScriptedBrain:
    """Deterministic test double: `decide` returns the next scripted code
    string (or raises IndexError if exhausted -- tests provide enough)."""

    name = "scripted"

    def __init__(self, codes):
        self.codes = list(codes)
        self.calls = 0

    def decide(self, point):
        self.calls += 1
        return self.codes.pop(0) if self.codes else None


def _frame():
    return sys._getframe(1)  # the caller's frame, not this helper's


def _install(brain, **kwargs):
    engine = volition.install(brain, **kwargs)
    return engine


class ExplodingBrain:
    """A brain whose `decide` must never be called -- used by the sealed
    tests below to prove the engine doesn't even attempt to reach it."""

    name = "exploding"

    def decide(self, point):
        raise AssertionError("brain must not be called on a sealed engine")


class Hero:
    """A module-global name, reachable via the test frame's `f_globals`,
    for `test_synthesized_callable_closes_over_frame_globals_for_later_calls`
    to reference from synthesized code."""

    def __init__(self, name, hp):
        self.name = name
        self.hp = hp


class VolitionEngineTests(OphisTestCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(volition.uninstall)

    def test_scripted_brain_resolves_and_logs_one_provenance_record(self):
        brain = ScriptedBrain(["0.10"])
        engine = _install(brain)
        frame = _frame()
        value = volition._resolve_volition("a rate", frame, [])
        self.assertEqual(value, 0.10)
        self.assertEqual(len(engine.provenance.records), 1)
        record = engine.provenance.records[0]
        self.assertEqual(record.code, "0.10")
        self.assertEqual(record.value, 0.10)
        self.assertEqual(record.intent, "a rate")

    def test_called_twice_calls_brain_twice_no_caching(self):
        brain = ScriptedBrain(["0.10", "0.20"])
        engine = _install(brain)
        frame = _frame()
        v1 = volition._resolve_volition("a rate", frame, [])
        v2 = volition._resolve_volition("a rate", frame, [])
        self.assertEqual((v1, v2), (0.10, 0.20))
        self.assertEqual(brain.calls, 2)
        self.assertEqual(len(engine.provenance.records), 2)

    def test_contract_rejects_out_of_range_value_then_fails(self):
        # Every attempt returns an out-of-range value; bounded re-ask exhausts and
        # the engine fails loudly (unlike a resume decline).
        brain = ScriptedBrain(["5.0", "9.0", "3.0"])
        _install(brain, max_attempts=3)
        frame = _frame()
        with self.assertRaises(VolitionError):
            volition._resolve_volition("a rate", frame, [], contract=lambda v: 0 <= v <= 1)
        self.assertEqual(brain.calls, 3)

    def test_code_gate_rejects_forbidden_code(self):
        # __import__ is on the forbidden-name list; the code gate must reject it
        # before it's ever executed, and after bounded retries the engine fails.
        brain = ScriptedBrain(["__import__('os')", "__import__('os')"])
        _install(brain, max_attempts=2)
        frame = _frame()
        with self.assertRaises(VolitionError):
            volition._resolve_volition("a rate", frame, [])
        self.assertEqual(brain.calls, 2)

    def test_replay_mode_returns_recorded_value_without_calling_brain(self):
        class ExplodingBrain:
            name = "exploding"

            def decide(self, point):
                raise AssertionError("brain must not be called in replay mode")

        record = ProvenanceRecord(
            intent="a rate",
            qualname="VolitionEngineTests.test_replay_mode_returns_recorded_value_without_calling_brain",
            context={},
            code="0.42",
            value=0.42,
            model="scripted",
            timestamp=0.0,
        )
        log = ProvenanceLog(records=[record], replay=True)
        _install(ExplodingBrain(), provenance=log)
        frame = _frame()
        value = volition._resolve_volition("a rate", frame, [])
        self.assertEqual(value, 0.42)

    def test_given_context_and_ambient_locals_reach_the_synthesized_code(self):
        # `base` comes from the ambient frame's f_locals; `bonus` is never a
        # local here at all -- it only exists via the `given` context list --
        # proving the namespace is built from frame + context, not just literals.
        brain = ScriptedBrain(["base + bonus"])
        _install(brain)
        base = 10
        frame = _frame()
        value = volition._resolve_volition("a total", frame, [("bonus", 5)])
        self.assertEqual(value, 15)

    def test_type_contract_rejects_wrong_type_then_fails(self):
        brain = ScriptedBrain(["'not a number'", "'still not a number'"])
        _install(brain, max_attempts=2)
        frame = _frame()
        with self.assertRaises(VolitionError):
            volition._resolve_volition("a rate", frame, [], contract=float)
        self.assertEqual(brain.calls, 2)

    def test_dunder_access_rejected_by_code_gate(self):
        brain = ScriptedBrain(["(1).__class__", "(1).__class__"])
        _install(brain, max_attempts=2)
        frame = _frame()
        with self.assertRaises(VolitionError):
            volition._resolve_volition("a rate", frame, [])

    def test_format_dunder_bypass_rejected_by_code_gate(self):
        # '{0.__class__}'.format(x) reaches a dunder attribute through the
        # format mini-language, not an ast.Attribute node -- the plain
        # dunder-attribute check alone can't see it. Direct gate-level check:
        gate, tree = volition._validate_code("'{0.__class__}'.format(obj)")
        self.assertFalse(gate.passed)
        self.assertEqual(gate.gate, "forbidden")
        self.assertIsNone(tree)

        gate_map, _ = volition._validate_code("'{0.__globals__}'.format_map({'0': fn})")
        self.assertFalse(gate_map.passed)
        self.assertEqual(gate_map.gate, "forbidden")

        # And end-to-end through the engine: every scripted attempt uses the
        # bypass, so it's rejected every time and the engine fails loudly.
        brain = ScriptedBrain(["'{0.__class__}'.format(obj)", "'{0.__class__}'.format(obj)"])
        _install(brain, max_attempts=2)
        frame = _frame()
        with self.assertRaises(VolitionError):
            volition._resolve_volition("a rate", frame, [])
        self.assertEqual(brain.calls, 2)

    def test_no_brain_installed_raises_clear_error(self):
        with self.assertRaises(VolitionError):
            volition._resolve_volition("a rate", _frame(), [])

    def test_brain_lacking_decide_raises_clear_error(self):
        class NoDecideBrain:
            name = "no-decide"

        _install(NoDecideBrain())
        with self.assertRaises(VolitionError):
            volition._resolve_volition("a rate", _frame(), [])

    def test_sealed_engine_rejects_live_resolution_without_calling_brain(self):
        _install(ExplodingBrain(), sealed=True)
        with self.assertRaises(SealedVolitionError):
            volition._resolve_volition("a rate", _frame(), [])

    def test_sealed_error_is_a_volition_error(self):
        _install(ExplodingBrain(), sealed=True)
        with self.assertRaises(VolitionError):
            volition._resolve_volition("a rate", _frame(), [])

    def test_unsealed_engine_still_calls_the_brain(self):
        brain = ScriptedBrain(["0.10"])
        _install(brain, sealed=False)
        value = volition._resolve_volition("a rate", _frame(), [])
        self.assertEqual(value, 0.10)
        self.assertEqual(brain.calls, 1)

    def test_sealed_engine_replays_a_pinned_transcript_without_calling_brain(self):
        record = ProvenanceRecord(
            intent="a rate",
            qualname="VolitionEngineTests.test_sealed_engine_replays_a_pinned_transcript_without_calling_brain",
            context={},
            code="0.42",
            value=0.42,
            model="scripted",
            timestamp=0.0,
        )
        log = ProvenanceLog(records=[record], replay=True)
        _install(ExplodingBrain(), provenance=log, sealed=True)
        value = volition._resolve_volition("a rate", _frame(), [])
        self.assertEqual(value, 0.42)

    def test_sealed_engine_replay_miss_raises_sealed_error_not_plain_volition_error(self):
        log = ProvenanceLog(records=[], replay=True)  # nothing pinned
        _install(ExplodingBrain(), provenance=log, sealed=True)
        with self.assertRaises(SealedVolitionError):
            volition._resolve_volition("a rate", _frame(), [])

    def test_install_reads_sealed_from_env_var_when_not_given_explicitly(self):
        self.setenv(SEALED_ENV_VAR, "1")
        engine = _install(ExplodingBrain())  # sealed=None -> read from env
        self.assertIs(engine.sealed, True)
        with self.assertRaises(SealedVolitionError):
            volition._resolve_volition("a rate", _frame(), [])

    def test_install_explicit_sealed_overrides_env_var(self):
        self.setenv(SEALED_ENV_VAR, "1")
        brain = ScriptedBrain(["0.10"])
        engine = _install(brain, sealed=False)  # explicit False beats the env var
        self.assertIs(engine.sealed, False)
        value = volition._resolve_volition("a rate", _frame(), [])
        self.assertEqual(value, 0.10)

    def test_synthesized_callable_closes_over_frame_globals_for_later_calls(self):
        # The synthesized code is a *deferred* value: a lambda that references
        # `Hero`, a name that only exists in this module's globals (not in
        # _SAFE_BUILTINS). Evaluating the lambda expression itself works fine at
        # posit-time -- `Hero` just needs to be a NAME reachable from wherever
        # eval() looks up names. But the returned function is called LATER, and a
        # function's free-variable lookups at call time go through its
        # `__globals__`, not through whatever dict eval() used as locals. If the
        # eval namespace were passed as locals only (with globals = builtins-only),
        # the lambda would close over that builtins-only dict as __globals__ and
        # calling it later would raise NameError: name 'Hero' is not defined.
        brain = ScriptedBrain(["lambda h: Hero(h.name, h.hp - 3)"])
        _install(brain)
        frame = _frame()
        spring = volition._resolve_volition("a hazard effect", frame, [], contract=callable)

        hero = Hero("Rin", 10)
        healed = spring(hero)  # must NOT raise NameError: name 'Hero' is not defined

        self.assertEqual((healed.name, healed.hp), ("Rin", 7))

    def test_immediate_value_posit_still_resolves_after_closure_fix(self):
        # No regression check for the plain, non-deferred case: a scalar literal
        # posit must still resolve to the same value as before.
        brain = ScriptedBrain(["0.10"])
        _install(brain)
        frame = _frame()
        value = volition._resolve_volition("a rate", frame, [])
        self.assertEqual(value, 0.10)

    def test_sys_audit_hook_sees_ophis_posit_event(self):
        events = []

        def hook(event, args):
            if event == "ophis.posit":
                events.append(args)

        sys.addaudithook(hook)
        brain = ScriptedBrain(["0.10"])
        _install(brain)
        frame = _frame()
        volition._resolve_volition("a rate", frame, [])
        self.assertTrue(any(a[0] == "a rate" and a[1] == "0.10" and a[2] == 0.10 for a in events))

    # ---------------------------------------------------------------------------
    # `_eval_code` / `_validate_code` accepting a STATEMENT BLOCK bound to
    # `result`, not just a single expression. The single-expression path (a bare literal, a lambda) must keep
    # working unchanged; these tests add the second code FORM alongside it.
    # ---------------------------------------------------------------------------

    def test_statement_block_defining_function_bound_to_result_resolves_and_runs(self):
        # The synthesized code is a full `def`, not a lambda, referencing `Hero`
        # (an in-scope dataclass-ish name reachable via frame globals) and
        # binding the function itself to `result` -- the statement-block
        # convention `_eval_code` must now support alongside plain `eval`.
        code = (
            "def spring(h):\n"
            "    return Hero(h.name, h.hp - 3)\n"
            "result = spring\n"
        )
        brain = ScriptedBrain([code])
        _install(brain)
        frame = _frame()
        spring = volition._resolve_volition("a hazard effect", frame, [], contract=callable)

        hero = Hero("Rin", 10)
        healed = spring(hero)  # actually CALL the returned callable

        self.assertEqual((healed.name, healed.hp), ("Rin", 7))

    def test_statement_block_defining_class_bound_to_result_resolves_and_runs(self):
        code = (
            "class Boosted:\n"
            "    def __init__(self, h):\n"
            "        self.name = h.name\n"
            "        self.hp = h.hp + 5\n"
            "result = Boosted\n"
        )
        brain = ScriptedBrain([code])
        _install(brain)
        frame = _frame()
        boosted_cls = volition._resolve_volition("a boosted-hero type", frame, [])

        hero = Hero("Rin", 10)
        boosted = boosted_cls(hero)

        self.assertEqual((boosted.name, boosted.hp), ("Rin", 15))

    def test_statement_block_without_result_binding_fails_gate_and_engine_raises(self):
        code = "x = 1\n"  # never binds `result`
        brain = ScriptedBrain([code, code])
        _install(brain, max_attempts=2)
        frame = _frame()
        with self.assertRaises(VolitionError):
            volition._resolve_volition("a rate", frame, [])
        self.assertEqual(brain.calls, 2)

    def test_import_inside_statement_block_still_rejected_by_gate(self):
        code = "import os\nresult = 1\n"
        brain = ScriptedBrain([code, code])
        _install(brain, max_attempts=2)
        frame = _frame()
        with self.assertRaises(VolitionError):
            volition._resolve_volition("a rate", frame, [])
        self.assertEqual(brain.calls, 2)

    def test_dunder_access_inside_def_body_still_rejected_by_gate(self):
        code = "def f():\n    return (1).__class__\nresult = f\n"
        brain = ScriptedBrain([code, code])
        _install(brain, max_attempts=2)
        frame = _frame()
        with self.assertRaises(VolitionError):
            volition._resolve_volition("a rate", frame, [])
        self.assertEqual(brain.calls, 2)

    def test_single_expression_path_unaffected_by_statement_block_support(self):
        # Regression check: plain expressions -- including a lambda and an
        # immediate scalar/string -- must still resolve via the eval path,
        # unchanged, now that a second (exec + `result`) code form exists.
        brain = ScriptedBrain(["0.10", "'hello'", "lambda h: Hero(h.name, h.hp - 1)"])
        _install(brain)
        frame = _frame()

        self.assertEqual(volition._resolve_volition("a rate", frame, []), 0.10)
        self.assertEqual(volition._resolve_volition("a greeting", frame, []), "hello")

        nudge = volition._resolve_volition("a nudge", frame, [], contract=callable)
        hero = Hero("Rin", 10)
        self.assertEqual(nudge(hero).hp, 9)

    # ---------------------------------------------------------------------------
    # Typed `Callable[[...], ...]` contracts.
    # A subscripted `typing.Callable[[ArgType], RetType]` (or its
    # `collections.abc.Callable[...]` twin) is neither a plain `type`
    # (isinstance fails) nor a clean predicate -- calling it as `contract(value)`
    # raises `TypeError: Callable() takes no arguments`, which the old
    # `_check_contract` swallowed into an always-False result, silently
    # rejecting every value. `_check_contract` now special-cases it: accept iff
    # the value is callable AND (best-effort, via inspect.signature) its arity
    # matches the declared argument count.
    # ---------------------------------------------------------------------------

    def test_callable_annotation_contract_accepts_correctly_shaped_callable(self):
        # Before this fix, this contract made EVERY value fail (see the comment
        # block above) -- the model had to be told the weaker `contract=callable`
        # and guess the arity itself. Now the real typed signature works end to
        # end: resolves, the value is callable, the contract passes, and calling
        # it does the right thing.
        code = "lambda h: Hero(h.name, h.hp - 3)"
        brain = ScriptedBrain([code])
        _install(brain)
        frame = _frame()
        spring = volition._resolve_volition(
            "a hazard effect", frame, [], contract=typing.Callable[[Hero], Hero]
        )

        hero = Hero("Rin", 10)
        healed = spring(hero)

        self.assertEqual((healed.name, healed.hp), ("Rin", 7))

    def test_callable_annotation_contract_rejects_wrong_arity_then_raises(self):
        # Every scripted attempt IS callable but the WRONG shape for
        # Callable[[Hero], Hero] -- a zero-arg lambda, then a two-arg lambda.
        # Both must FAIL the contract (not be silently accepted), exhausting
        # retries and raising VolitionError.
        brain = ScriptedBrain(["lambda: Hero('x', 1)", "lambda a, b: a"])
        _install(brain, max_attempts=2)
        frame = _frame()
        with self.assertRaises(VolitionError):
            volition._resolve_volition(
                "a hazard effect", frame, [], contract=typing.Callable[[Hero], Hero]
            )
        self.assertEqual(brain.calls, 2)

    def test_callable_annotation_contract_accepts_varargs_for_any_arity(self):
        brain = ScriptedBrain(["lambda *a: Hero(a[0].name, a[0].hp - 1)"])
        _install(brain)
        frame = _frame()
        nudge = volition._resolve_volition(
            "a nudge", frame, [], contract=typing.Callable[[Hero], Hero]
        )
        hero = Hero("Rin", 10)
        self.assertEqual(nudge(hero).hp, 9)

    def test_callable_annotation_contract_rejects_varargs_with_unmet_required_arg(self):
        # `*args` raises the MAX arity to infinity but must not lower the MIN:
        # `lambda a, b, *rest` still requires 2 positionals, so a
        # Callable[[Hero], Hero] (arity 1) contract must REJECT it -- a caller
        # invoking it with the declared 1 arg would blow up on the missing `b`.
        # The second, correctly-shaped candidate is then accepted.
        brain = ScriptedBrain(["lambda a, b, *rest: a", "lambda h: Hero(h.name, h.hp - 1)"])
        _install(brain, max_attempts=2)
        frame = _frame()
        spring = volition._resolve_volition(
            "a hazard effect", frame, [], contract=typing.Callable[[Hero], Hero]
        )
        hero = Hero("Rin", 10)
        self.assertEqual(spring(hero).hp, 9)
        self.assertEqual(brain.calls, 2)  # the wrong-shape *args candidate flunked the arity gate

    def test_callable_annotation_contract_rejects_required_keyword_only_param(self):
        # A required keyword-only param can't be supplied by a positional call
        # at the declared arity, so `lambda h, *, k` must FAIL Callable[[Hero],
        # Hero] even though it has one positional slot -- calling it as
        # `f(hero)` would raise `missing required keyword-only argument 'k'`.
        brain = ScriptedBrain(["lambda h, *, k: h", "lambda h: Hero(h.name, h.hp - 1)"])
        _install(brain, max_attempts=2)
        frame = _frame()
        spring = volition._resolve_volition(
            "a hazard effect", frame, [], contract=typing.Callable[[Hero], Hero]
        )
        hero = Hero("Rin", 10)
        self.assertEqual(spring(hero).hp, 9)
        self.assertEqual(brain.calls, 2)  # the keyword-only candidate flunked the arity gate

    def test_bare_callable_annotation_contract_accepts_any_arity(self):
        brain = ScriptedBrain(["lambda a, b: a + b"])
        _install(brain)
        frame = _frame()
        fn = volition._resolve_volition("an adder", frame, [], contract=typing.Callable)
        self.assertEqual(fn(2, 3), 5)

    def test_collections_abc_callable_subscripted_contract_checked_like_typing(self):
        brain = ScriptedBrain(["lambda h: Hero(h.name, h.hp - 3)"])
        _install(brain)
        frame = _frame()
        spring = volition._resolve_volition(
            "a hazard effect", frame, [], contract=collections.abc.Callable[[Hero], Hero]
        )
        hero = Hero("Rin", 10)
        self.assertEqual(spring(hero).hp, 7)

    # Generic and union annotations are checked structurally. Before, a
    # subscripted generic was CALLED as a predicate (`list[int](value)`
    # builds a list and tests its truthiness), and a union, not being
    # callable, accepted anything.

    def test_check_contract_list_of_int_accepts_an_empty_list(self):
        self.assertIs(volition._check_contract([], list[int]), True)

    def test_check_contract_list_of_int_checks_elements(self):
        self.assertIs(volition._check_contract([1, 2], list[int]), True)
        self.assertIs(volition._check_contract(["wrong"], list[int]), False)
        self.assertIs(volition._check_contract((1, 2), list[int]), False)

    def test_check_contract_dict_checks_keys_and_values(self):
        self.assertIs(volition._check_contract({}, dict[str, float]), True)
        self.assertIs(volition._check_contract({"usd": 1.0}, dict[str, float]), True)
        self.assertIs(volition._check_contract({"usd": "1.0"}, dict[str, float]), False)
        self.assertIs(volition._check_contract({1: 1.0}, dict[str, float]), False)

    def test_check_contract_tuple_fixed_and_variadic(self):
        self.assertIs(volition._check_contract((1, "a"), tuple[int, str]), True)
        self.assertIs(volition._check_contract((1, 2), tuple[int, str]), False)
        self.assertIs(volition._check_contract((1,), tuple[int, str]), False)
        self.assertIs(volition._check_contract((), tuple[int, ...]), True)
        self.assertIs(volition._check_contract((1, 2, 3), tuple[int, ...]), True)
        self.assertIs(volition._check_contract((1, "a"), tuple[int, ...]), False)

    def test_check_contract_set_checks_elements(self):
        self.assertIs(volition._check_contract(set(), set[str]), True)
        self.assertIs(volition._check_contract({"a"}, set[str]), True)
        self.assertIs(volition._check_contract({1}, set[str]), False)

    def test_check_contract_union_rejects_a_value_of_neither_type(self):
        self.assertIs(volition._check_contract(1, int | str), True)
        self.assertIs(volition._check_contract("a", int | str), True)
        self.assertIs(volition._check_contract(object(), int | str), False)
        self.assertIs(volition._check_contract(object(), typing.Union[int, str]), False)

    def test_check_contract_optional_accepts_none(self):
        self.assertIs(volition._check_contract(None, int | None), True)
        self.assertIs(volition._check_contract(None, typing.Optional[int]), True)
        self.assertIs(volition._check_contract("a", int | None), False)

    def test_check_contract_literal(self):
        self.assertIs(volition._check_contract("north", typing.Literal["north", "south"]), True)
        self.assertIs(volition._check_contract("up", typing.Literal["north", "south"]), False)

    def test_check_contract_nested_generics(self):
        self.assertIs(volition._check_contract({"a": [1, None]}, dict[str, list[int | None]]), True)
        self.assertIs(volition._check_contract({"a": [1, "x"]}, dict[str, list[int | None]]), False)

    def test_check_contract_any_and_annotated(self):
        self.assertIs(volition._check_contract(object(), typing.Any), True)
        self.assertIs(volition._check_contract(3, typing.Annotated[int, "positive"]), True)
        self.assertIs(volition._check_contract("3", typing.Annotated[int, "positive"]), False)

    def test_check_contract_unrecognised_generic_checks_the_origin_type_only(self):
        self.assertIs(volition._check_contract(iter([1]), collections.abc.Iterator[int]), True)
        self.assertIs(volition._check_contract(5, collections.abc.Iterator[int]), False)

    def test_check_contract_int_satisfies_float(self):
        self.assertIs(volition._check_contract(1, float), True)
        self.assertIs(volition._check_contract(1.5, float), True)
        self.assertIs(volition._check_contract("1", float), False)

    def test_check_contract_int_satisfies_float_inside_containers_and_unions(self):
        self.assertIs(volition._check_contract([1, 2.5], list[float]), True)
        self.assertIs(volition._check_contract({"usd": 1}, dict[str, float]), True)
        self.assertIs(volition._check_contract(1, float | None), True)

    def test_check_contract_a_bool_is_not_a_number(self):
        # A model that answers True where a number was asked has not answered:
        # here a bool satisfies `bool` and nothing numeric, unlike PEP 484.
        self.assertIs(volition._check_contract(True, int), False)
        self.assertIs(volition._check_contract(True, float), False)
        self.assertIs(volition._check_contract([True], list[float]), False)
        self.assertIs(volition._check_contract({"n": False}, dict[str, int]), False)
        self.assertIs(volition._check_contract(True, bool), True)
        self.assertIs(volition._check_contract(True, int | bool), True)
        self.assertIs(volition._check_contract(True, float | None), False)
        self.assertIs(volition._check_contract(True, object), True)
        self.assertIs(volition._check_contract(True, typing.Any), True)

    def test_a_contract_that_cannot_be_checked_is_an_error_not_a_pass(self):
        T = typing.TypeVar("T")
        for contract in ("str", "list[int]", T, 5, list["int"], dict[str, "float"],
                         typing.Optional["int"], typing.Annotated["int", "x"],
                         tuple["int", ...], typing.Final[int]):
            with self.subTest(contract=contract):
                self.assertIsInstance(volition._uncheckable(contract), str)
        for contract in (None, typing.Any, int, float, list[int], dict[str, float],
                         int | None, typing.Literal["a", "b"], tuple[int, ...],
                         tuple[()], typing.Annotated[int, "positive"],
                         collections.abc.Iterator[int], typing.Callable[[int], str],
                         (lambda v: v > 3)):
            with self.subTest(contract=contract):
                self.assertIsNone(volition._uncheckable(contract))

    def test_a_posit_with_an_uncheckable_contract_raises_before_the_brain_is_asked(self):
        brain = ScriptedBrain(["42"])
        _install(brain)
        with self.assertRaises(TypeError) as caught:
            volition._resolve_volition("a word", _frame(), [], contract="str")
        self.assertEqual(brain.calls, 0)
        message = str(caught.exception)
        self.assertIn("'a word'", message)
        self.assertIn("'str'", message)
        self.assertIn("cannot be checked", message)

    def test_check_contract_float_does_not_satisfy_int(self):
        self.assertIs(volition._check_contract(1.0, int), False)

    def test_check_contract_predicate_still_applies(self):
        self.assertIs(volition._check_contract(5, lambda v: v > 3), True)
        self.assertIs(volition._check_contract(1, lambda v: v > 3), False)

    def test_statement_block_that_never_binds_result_does_not_inherit_the_callers(self):
        gate, value = volition._eval_code("x = 1", {"result": 73})
        self.assertFalse(gate.passed)
        self.assertEqual(gate.gate, "sandbox-exec")
        self.assertIsNone(value)

    def test_statement_block_conditional_path_that_skips_result_does_not_inherit(self):
        gate, _ = volition._eval_code("if flag:\n    result = 1\n", {"result": 73, "flag": False})
        self.assertFalse(gate.passed)

    def test_statement_block_may_bind_result_to_none(self):
        gate, value = volition._eval_code("x = 1\nresult = None", {"result": 73})
        self.assertTrue(gate.passed)
        self.assertIsNone(value)

    def test_statement_block_may_read_and_rebind_an_ambient_result(self):
        gate, value = volition._eval_code("result = result + 1", {"result": 73})
        self.assertTrue(gate.passed, gate.detail)
        self.assertEqual(value, 74)

    def test_statement_block_may_rebind_result_to_the_same_object(self):
        gate, value = volition._eval_code("total = result\nresult = total", {"result": 73})
        self.assertTrue(gate.passed, gate.detail)
        self.assertEqual(value, 73)

    def test_statement_block_may_bind_result_by_loop_or_augmented_assignment(self):
        gate, value = volition._eval_code("result += 1", {"result": 73})
        self.assertEqual((gate.passed, value), (True, 74))
        gate, value = volition._eval_code("for result in items:\n    pass", {"result": 73, "items": [1, 2]})
        self.assertEqual((gate.passed, value), (True, 2))

    def test_statement_block_function_can_read_the_ambient_result(self):
        code = "def bump():\n    return result + 1\nresult = bump()"
        gate, value = volition._eval_code(code, {"result": 73})
        self.assertEqual((gate.passed, value), (True, 74))

    def test_statement_block_that_deletes_result_has_not_bound_it(self):
        gate, _ = volition._eval_code("result = 1\ndel result", {"result": 73})
        self.assertFalse(gate.passed)

    def test_statement_block_function_sees_names_the_block_bound(self):
        code = "bonus = 5\ndef f(x):\n    return x + bonus\nresult = f"
        gate, value = volition._eval_code(code, {})
        self.assertTrue(gate.passed, gate.detail)
        self.assertEqual(value(1), 6)

    def test_expression_may_still_read_an_ambient_name_called_result(self):
        gate, value = volition._eval_code("result + 1", {"result": 73})
        self.assertTrue(gate.passed)
        self.assertEqual(value, 74)

    def test_check_contract_callable_annotation_correct_arity(self):
        self.assertIs(volition._check_contract(lambda h: h, typing.Callable[[Hero], Hero]), True)

    def test_check_contract_callable_annotation_wrong_arity(self):
        self.assertIs(volition._check_contract(lambda: None, typing.Callable[[Hero], Hero]), False)
        self.assertIs(volition._check_contract(lambda a, b: a, typing.Callable[[Hero], Hero]), False)

    def test_check_contract_callable_annotation_rejects_non_callable(self):
        self.assertIs(volition._check_contract(42, typing.Callable[[Hero], Hero]), False)

    def test_check_contract_callable_annotation_varargs_any_arity(self):
        self.assertIs(volition._check_contract(lambda *a: a, typing.Callable[[Hero], Hero]), True)

    def test_check_contract_callable_annotation_optional_extra_param_still_matches(self):
        # A default-valued extra param doesn't change the REQUIRED arity -- still
        # callable with exactly one positional argument, so it matches.
        self.assertIs(
            volition._check_contract(lambda h, extra=None: h, typing.Callable[[Hero], Hero]), True
        )

    def test_check_contract_bare_callable_annotation_accepts_any_arity(self):
        self.assertIs(volition._check_contract(lambda a, b: a, typing.Callable), True)
        self.assertIs(volition._check_contract(lambda: None, typing.Callable), True)

    def test_check_contract_callable_annotation_ellipsis_accepts_any_arity(self):
        self.assertIs(volition._check_contract(lambda a, b: a, typing.Callable[..., Hero]), True)

    def test_check_contract_no_arg_callable_annotation_requires_zero_arity(self):
        self.assertIs(volition._check_contract(lambda: None, typing.Callable[[], Hero]), True)
        self.assertIs(volition._check_contract(lambda h: h, typing.Callable[[], Hero]), False)

    # ---------------------------------------------------------------------------
    # Namespace isolation -- resolving a posit must not mutate LIVE objects, even
    # via candidate code that reaches into `given`/frame-scope state and mutates
    # it in place. Before the fix, `_eval_code` ran candidate code against
    # `dict(namespace)` -- a SHALLOW copy that duplicates the name->object
    # mapping but shares the actual objects, so `hero.hp -= 5` hit the real
    # `hero`. The fix runs candidate code against a DEEP COPY of the namespace
    # instead (see `_eval_code`'s docstring for the best-effort/per-key-fallback
    # shape).
    # ---------------------------------------------------------------------------

    def test_mutating_candidate_does_not_touch_the_live_object(self):
        # FAILING FIRST (before the fix): the candidate's statement block
        # decrements `h.hp` in place and binds `result` to the (now-mutated)
        # value. Before the deep-copy fix, this hits the REAL `h` via the shared
        # object reference the shallow `dict(namespace)` copy still points at --
        # `h.hp` observed here, after resolve, would be 5, not 10.
        code = "h.hp -= 5\nresult = h.hp\n"
        brain = ScriptedBrain([code])
        _install(brain)
        h = Hero("Rin", 10)
        frame = _frame()
        value = volition._resolve_volition("a hazard tick", frame, [("h", h)])

        self.assertEqual(value, 5)  # the copy inside the candidate's namespace WAS decremented
        self.assertEqual(h.hp, 10)  # but the LIVE object must be untouched

    def test_rejected_mutating_candidate_leaves_no_side_effect_before_valid_one_is_accepted(self):
        # The first candidate mutates `h` in its namespace but its RESULT fails
        # the contract (a string where `int` is required), so the engine
        # re-asks; the second candidate is valid and returns the (still-10)
        # hp read back off a fresh copy of `h`. Proves rejected/re-asked
        # candidates -- not just the eventually-accepted one -- don't leak
        # mutations into the live object.
        mutate_then_fail = "h.hp -= 5\nresult = 'not a number'\n"
        valid = "result = h.hp\n"
        brain = ScriptedBrain([mutate_then_fail, valid])
        _install(brain, max_attempts=2)
        h = Hero("Rin", 10)
        frame = _frame()
        value = volition._resolve_volition("a hazard tick", frame, [("h", h)], contract=int)

        self.assertEqual(value, 10)
        self.assertEqual(h.hp, 10)  # the rejected candidate's mutation never reached the live object
        self.assertEqual(brain.calls, 2)

    def test_isinstance_contract_still_passes_after_deepcopy(self):
        # Regression: constructing a real instance of an in-scope class under an
        # isinstance-checked `type` contract must still work -- deepcopy treats
        # classes as ATOMIC (shared, not copied), so `Hero` the class stays
        # identical and `isinstance(result, Hero)` still passes.
        code = "result = Hero('New', 20)\n"
        brain = ScriptedBrain([code])
        _install(brain)
        frame = _frame()
        value = volition._resolve_volition("a fresh hero", frame, [], contract=Hero)
        self.assertIsInstance(value, Hero)
        self.assertEqual((value.name, value.hp), ("New", 20))

    def test_typed_callable_contract_behavior_posit_works_with_real_object_after_resolve(self):
        # Regression: a deferred value (a lambda closing over the class `Hero`)
        # under a typed Callable[[Hero], Hero] contract still resolves, and
        # calling it LATER with a genuinely live object still works -- deepcopy
        # of the namespace at resolve time doesn't taint the closure's later use
        # with real, non-copied arguments (a well-formed behavior posit takes
        # its inputs as parameters, so the program passes the REAL object when
        # it calls the function afterward, not anything from the resolve-time
        # copy).
        code = "lambda h: Hero(h.name, h.hp - 3)"
        brain = ScriptedBrain([code])
        _install(brain)
        frame = _frame()
        spring = volition._resolve_volition(
            "a hazard effect", frame, [], contract=typing.Callable[[Hero], Hero]
        )

        live_hero = Hero("Rin", 10)
        healed = spring(live_hero)

        self.assertEqual((healed.name, healed.hp), ("Rin", 7))
        self.assertEqual(live_hero.hp, 10)  # calling the synthesized function doesn't touch the input either

    def test_immediate_scalar_posit_still_resolves_after_deepcopy_fix(self):
        # Regression: the trivial immediate-value case (no namespace mutation at
        # all) must be unaffected by copying the namespace before eval.
        brain = ScriptedBrain(["0.10"])
        _install(brain)
        frame = _frame()
        self.assertEqual(volition._resolve_volition("a rate", frame, []), 0.10)

    def test_undeepcopyable_object_in_namespace_does_not_crash_resolution(self):
        # EDGE: a `given` value that copy.deepcopy cannot handle at all (a
        # threading.Lock -- verified above to raise TypeError: cannot pickle
        # '_thread.lock' object) must not crash resolution. Its per-key copy
        # fails, so it falls back to a shared reference (a documented limit, not
        # a crash) while everything else in the namespace still gets isolated.
        lock = threading.Lock()
        code = "result = 1 + 1\n"
        brain = ScriptedBrain([code])
        _install(brain)
        frame = _frame()
        value = volition._resolve_volition("a computation", frame, [("stuck_lock", lock)])
        self.assertEqual(value, 2)

    def test_isolated_namespace_preserves_intra_namespace_aliasing(self):
        # Two names bound to the SAME live object must map to the SAME single
        # copy (one shared deepcopy memo), not two independent copies that could
        # drift apart -- `x is y` stays True inside candidate code.
        hero = Hero("Rin", 10)
        iso = volition._isolated_namespace({"hero": hero, "alias": hero})
        self.assertIsNot(iso["hero"], hero)        # the live object was copied...
        self.assertIs(iso["hero"], iso["alias"])   # ...and both names still alias that one copy

    def test_isolated_namespace_shares_modules_but_isolates_a_sibling_instance(self):
        # A module value (not deep-copyable) stays SHARED, and its presence must
        # not defeat isolation of a sibling mutable instance in the same dict.
        hero = Hero("Rin", 10)
        iso = volition._isolated_namespace({"sys": sys, "hero": hero})
        self.assertIs(iso["sys"], sys)             # modules can't/shouldn't be copied -> shared
        self.assertIsNot(iso["hero"], hero)        # the sibling instance is still isolated
        iso["hero"].hp -= 5
        self.assertEqual(hero.hp, 10)              # mutation landed on the copy, not the live object

    def test_isolated_namespace_container_with_uncopyable_element_falls_back_no_crash(self):
        # A container whose copy fails PART-WAY (a dict holding a lock) must fall
        # back to the live reference rather than crash, while a sibling top-level
        # value is still isolated into its own copy. (Aliasing between the live
        # container's internals and the sibling copy is NOT reconciled -- a
        # documented best-effort limit -- but that's moot: the container is
        # already live/unprotected. The point here is: no crash either way.)
        lock = threading.Lock()
        shared = [1, 2, 3]
        container = {"lock": lock, "list": shared}
        iso = volition._isolated_namespace({"container": container, "list": shared})
        self.assertIs(iso["container"], container)       # un-copyable container -> live fallback
        self.assertIsNot(iso["list"], shared)            # sibling still isolated (a copy)
        # No crash regardless of key order either:
        iso2 = volition._isolated_namespace({"list": shared, "container": container})
        self.assertIs(iso2["container"], container)
        self.assertIsNot(iso2["list"], shared)

    def test_isolated_namespace_copies_instance_that_references_an_in_scope_module(self):
        # Realistic frame shape: an imported module is a TOP-LEVEL namespace
        # value (that's how it got into f_globals) AND an instance in scope
        # references it. The module is pre-seeded into the memo (shared), so the
        # instance deep-copies cleanly instead of aborting on "cannot pickle
        # 'module'" and silently falling back to a live/shared reference.
        holder = Hero("holder", 10)
        holder.mod = sys
        iso = volition._isolated_namespace({"sys": sys, "holder": holder})
        self.assertIs(iso["sys"], sys)                   # the module stays shared
        self.assertIsNot(iso["holder"], holder)          # the instance was still copied...
        self.assertIs(iso["holder"].mod, sys)            # ...with its module ref shared
        iso["holder"].hp -= 5
        self.assertEqual(holder.hp, 10)                  # isolation held for the instance


class RecordingBrain(ScriptedBrain):
    """A scripted brain that keeps what each attempt was told about the
    attempts before it."""

    def __init__(self, codes):
        super().__init__(codes)
        self.told = []

    def decide(self, point):
        self.told.append(tuple(point.rejections))
        return super().decide(point)


class RejectionFeedbackTests(OphisTestCase):
    """An attempt that is rejected is not thrown away: the next attempt is
    told the code that was tried and why it was refused."""

    def setUp(self):
        super().setUp()
        self.addCleanup(volition.uninstall)

    def test_the_first_attempt_is_told_of_no_rejection(self):
        brain = RecordingBrain(["0.10"])
        _install(brain)
        volition._resolve_volition("a rate", _frame(), [])
        self.assertEqual(brain.told, [()])

    def test_a_value_of_the_wrong_type_is_reported_to_the_next_attempt(self):
        brain = RecordingBrain(["'about three'", "3"])
        _install(brain)
        value = volition._resolve_volition("a count", _frame(), [], contract=int)
        self.assertEqual(value, 3)
        self.assertEqual(brain.told[0], ())
        (code, why), = brain.told[1]
        self.assertEqual(code, "'about three'")
        self.assertIn("'about three'", why)
        self.assertIn("int", why)

    def test_a_predicate_that_says_no_is_reported(self):
        brain = RecordingBrain(["5.0", "0.5"])
        _install(brain)
        value = volition._resolve_volition("a rate", _frame(), [],
                                           contract=lambda v: 0 <= v <= 1)
        self.assertEqual(value, 0.5)
        (code, why), = brain.told[1]
        self.assertEqual(code, "5.0")
        self.assertIn("returned false", why)

    def test_the_error_a_predicate_raised_is_reported(self):
        def joins(value):
            return value("C", 3) == "C3"

        brain = RecordingBrain(["lambda plate, number: plate + number",
                                "lambda plate, number: plate + str(number)"])
        _install(brain)
        value = volition._resolve_volition("a label maker", _frame(), [], contract=joins)
        self.assertEqual(value("C", 3), "C3")
        (code, why), = brain.told[1]
        self.assertEqual(code, "lambda plate, number: plate + number")
        self.assertIn("TypeError", why)
        self.assertIn("can only concatenate str", why)

    def test_a_predicate_is_called_once_for_each_answer(self):
        seen = []

        def counts(value):
            seen.append(value)
            return value == 2

        brain = RecordingBrain(["1", "2"])
        _install(brain)
        volition._resolve_volition("a number", _frame(), [], contract=counts)
        self.assertEqual(seen, [1, 2])

    def test_code_refused_before_it_runs_is_reported(self):
        brain = RecordingBrain(["__import__('os')", "1"])
        _install(brain)
        value = volition._resolve_volition("a number", _frame(), [])
        self.assertEqual(value, 1)
        (code, why), = brain.told[1]
        self.assertEqual(code, "__import__('os')")
        self.assertIn("__import__", why)

    def test_code_that_raises_when_run_is_reported(self):
        brain = RecordingBrain(["1 / 0", "1"])
        _install(brain)
        value = volition._resolve_volition("a number", _frame(), [])
        self.assertEqual(value, 1)
        (code, why), = brain.told[1]
        self.assertEqual(code, "1 / 0")
        self.assertIn("ZeroDivisionError", why)

    def test_every_earlier_rejection_is_kept_in_order(self):
        brain = RecordingBrain(["'a'", "'b'", "3"])
        _install(brain, max_attempts=3)
        value = volition._resolve_volition("a count", _frame(), [], contract=int)
        self.assertEqual(value, 3)
        self.assertEqual([code for code, why in brain.told[2]], ["'a'", "'b'"])

    def test_one_posit_does_not_carry_rejections_into_the_next(self):
        brain = RecordingBrain(["'a'", "3", "4"])
        _install(brain)
        frame = _frame()
        volition._resolve_volition("a count", frame, [], contract=int)
        volition._resolve_volition("a count", frame, [], contract=int)
        self.assertEqual(brain.told[2], ())

    def test_the_error_message_of_a_failed_posit_is_unchanged(self):
        brain = RecordingBrain(["'about three'"] * 3)
        _install(brain, max_attempts=3)
        with self.assertRaises(VolitionError) as caught:
            volition._resolve_volition("how many words there are", _frame(), [], contract=int)
        self.assertIn("unresolved after 3 attempt(s): value 'about three' failed "
                      "contract for posit 'how many words there are'", str(caught.exception))

    def test_a_brain_that_ignores_rejections_still_works(self):
        brain = ScriptedBrain(["'a'", "3"])
        _install(brain)
        self.assertEqual(volition._resolve_volition("a count", _frame(), [], contract=int), 3)
