# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Live healing on the resolve hook (M2): model-backed inline resolution."""
import sys
import threading
import unittest

from ophis.harness.model import ScriptedModel
from ophis.harness.apps.live_heal import (
    _NO_VALUE, _locals_snippet, _prompt, expected_type, live_healing, make_handler,
    parse_function, parse_value,
)
from ophis.resolve import FailureContext, Resolve

from test.test_ophis.support import OphisTestCase

needs_fork = unittest.skipIf(
    not hasattr(sys, "_ophis_set_resolve_hook"),
    reason="requires the Ophis fork (sys._ophis_set_resolve_hook)",
)


class _Code:
    co_qualname = "compute"


class _Frame:
    f_code = _Code()
    f_locals = {"region": "APAC"}
    f_back = None          # the catch-chain walk stops here
    f_lasti = -1


def _ctx(op="subscript", operands=({"US": 0.07}, "APAC"), exc=None):
    return FailureContext(op=op, frame=_Frame(), operands=operands,
                          exception=exc or KeyError("APAC"))


class _SeqModel:
    """Returns successive chat replies (value, then the rewritten function)."""
    def __init__(self, replies):
        self.replies = list(replies)
        self.i = 0

    def chat(self, messages, **kw):
        r = self.replies[min(self.i, len(self.replies) - 1)]
        self.i += 1
        return r


class LiveHealTests(OphisTestCase):
    # --- stock-safe: parsing + handler logic -------------------------------------

    def test_parse_value_reads_literals(self):
        self.assertEqual(parse_value("0.0"), 0.0)
        self.assertEqual(parse_value("[1, 2, 3]"), [1, 2, 3])
        self.assertEqual(parse_value("```python\n{'a': 1}\n```"), {"a": 1})
        self.assertIs(parse_value("None"), _NO_VALUE)      # a bare None is a non-answer: it resolves and then cascades
        self.assertEqual(parse_value("The value is 42\n42"), 42)     # falls back to the last line

    def test_parse_value_declines_on_prose(self):
        self.assertIs(parse_value("I am not sure what to return here"), _NO_VALUE)
        self.assertIs(parse_value(""), _NO_VALUE)

    def test_handler_resolves_with_the_models_literal(self):
        handler = make_handler(ScriptedModel([], chat_reply="0.0"))
        outcome = handler(_ctx())
        self.assertIsInstance(outcome, Resolve)
        self.assertEqual(outcome.value, 0.0)

    def test_handler_declines_when_model_gives_no_literal(self):
        handler = make_handler(ScriptedModel([], chat_reply="hmm, unclear"))
        self.assertIsNone(handler(_ctx()))

    def test_parse_value_treats_decline_as_no_value(self):
        self.assertIs(parse_value("DECLINE"), _NO_VALUE)
        self.assertIs(parse_value("'DECLINE'"), _NO_VALUE)                # quoted: still not a value
        self.assertIs(parse_value('`DECLINE`'), _NO_VALUE)
        self.assertIs(parse_value("Answer: DECLINE\n0.07"), _NO_VALUE)   # DECLINE anywhere wins over a trailing literal
        self.assertIs(parse_value("decline\n(not enough context)"), _NO_VALUE)
        self.assertIs(parse_value("```\nDECLINE\n```"), _NO_VALUE)
        self.assertIs(parse_value("DECLINE 0.0"), _NO_VALUE)

    def test_expected_type_from_homogeneous_containers_and_binary_ops(self):
        self.assertIs(expected_type(_ctx(operands=({"US": 0.07, "CA": 0.05}, "APAC"))), float)
        self.assertIsNone(expected_type(_ctx(operands=({"a": 1, "b": "x"}, "c"))))
        self.assertIs(expected_type(_ctx(operands=([1, 2, 3], 7), exc=IndexError(7))), int)
        self.assertIs(expected_type(_ctx(op="binary_op", operands=(2, 3, "+"), exc=TypeError())), int)
        self.assertIsNone(expected_type(_ctx(op="load_name", operands=("rate",), exc=NameError())))

    def test_handler_declines_a_bare_none_for_a_missing_name(self):
        handler = make_handler(ScriptedModel([], chat_reply="None"))
        self.assertIsNone(handler(_ctx(op="load_name", operands=("exchange_rate",), exc=NameError("exchange_rate"))))

    def test_handler_declines_a_value_of_the_wrong_type(self):
        handler = make_handler(ScriptedModel([], chat_reply="'seven percent'"))
        self.assertIsNone(handler(_ctx(operands=({"US": 0.07, "CA": 0.05}, "APAC"))))

    def test_handler_accepts_an_int_where_a_float_is_expected(self):
        handler = make_handler(ScriptedModel([], chat_reply="0"))
        out = handler(_ctx(operands=({"US": 0.07, "CA": 0.05}, "APAC")))
        self.assertIsInstance(out, Resolve)
        self.assertEqual(out.value, 0)

    def test_prompt_offers_decline_and_names_the_expected_type(self):
        body = _prompt(_ctx(operands=({"US": 0.07, "CA": 0.05}, "APAC")))[0]["content"]
        self.assertIn("DECLINE", body)
        self.assertIn("Expected type: float", body)

    # --- fork: the headline -- inline heal, no re-run ----------------------------

    @needs_fork
    def test_live_healing_resolves_inline_without_replaying_side_effects(self):
        calls = []

        def compute(region):
            calls.append(region)          # a side effect BEFORE the failure
            rates = {"US": 0.07}
            return rates[region]          # KeyError for an unknown region

        with live_healing(ScriptedModel([], chat_reply="0.0")):
            result = compute("APAC")

        self.assertEqual(result, 0.0)              # the subscript resolved to the model's value
        self.assertEqual(calls, ["APAC"])         # the side effect ran exactly once -- no re-run

    def test_parse_function_extracts_a_def_block(self):
        self.assertTrue(parse_function("```python\ndef f(x):\n    return x\n```").startswith("def f"))
        self.assertTrue(parse_function("Sure:\ndef g():\n    return 1").startswith("def g"))
        self.assertIsNone(parse_function("no function here"))
        self.assertIsNone(parse_function("def bad(:\n  x"))   # does not parse

    def _buggy_module(self, name="buggy_app"):
        import textwrap
        mod = self.tmp_path / f"{name}.py"
        mod.write_text(textwrap.dedent('''
            RATES = {"US": 0.07}
            def rate_for(region):
                return RATES[region]
        '''))
        sys.modules.pop(name, None)
        self.syspath_prepend(str(self.tmp_path))
        return mod, __import__(name)

    @needs_fork
    def test_live_healing_proposes_the_source_fix(self):
        import json
        mod, buggy_app = self._buggy_module()
        original = mod.read_text()
        model = _SeqModel(["0.05",
                           "def rate_for(region):\n    return RATES.get(region, 0.0)\n"])
        with live_healing(model, persist=True, root=str(self.tmp_path)):
            self.assertEqual(buggy_app.rate_for("APAC"), 0.05)      # healed inline this run

        self.assertEqual(mod.read_text(), original)                 # source is never written by live heal
        self.assertFalse((self.tmp_path / "buggy_app.py.brk").exists())
        entry = json.loads((self.tmp_path / ".ophis" / "heals.jsonl").read_text().splitlines()[-1])
        self.assertEqual(entry["status"], "proposed")
        self.assertIn("RATES.get(region, 0.0)", entry["diff"])
        sys.modules.pop("buggy_app", None)

    @needs_fork
    def test_live_healing_does_not_propose_a_rewrite_that_fails_the_gates(self):
        mod, buggy_app = self._buggy_module(name="buggy_app2")
        model = _SeqModel(["0.05",
                           "def wrong_name(region):\n    return 0.0\n"])   # shape gate: wrong function
        with live_healing(model, persist=True, root=str(self.tmp_path)):
            self.assertEqual(buggy_app.rate_for("APAC"), 0.05)
        self.assertFalse((self.tmp_path / ".ophis" / "heals.jsonl").exists())
        sys.modules.pop("buggy_app2", None)

    @needs_fork
    def test_live_healing_yields_a_resolution_log(self):
        with live_healing(ScriptedModel([], chat_reply="0.0")) as log:
            d = {"US": 1.0}
            self.assertEqual(d["APAC"], 0.0)
        self.assertTrue(any(r.op == "subscript" and r.value == "0.0" for r in log))

    @needs_fork
    def test_live_healing_heals_uncaught_but_declines_eafp(self):
        d = {"US": 1.0}
        with live_healing(ScriptedModel([], chat_reply="0.0")):
            def eafp():
                try:
                    return d["APAC"]          # typed except in this frame -> declined
                except KeyError:
                    return "handled"
            self.assertEqual(eafp(), "handled")

            def bug():
                return d["APAC"]              # uncaught -> healed
            self.assertEqual(bug(), 0.0)

    # --- fork: the heal is bounded to a visible catch chain ----------------------

    @needs_fork
    def test_live_healing_leaves_hasattr_getattr_and_legacy_iteration_alone(self):
        class C:
            @property
            def p(self):
                return self._missing          # AttributeError, swallowed by a C caller

        class Seq:
            def __init__(self):
                self.data = [1, 2, 3]

            def __getitem__(self, i):
                return self.data[i]           # IndexError ends the legacy iteration protocol

        class Indirect:                       # the protocol method calls a helper; the helper fails
            @property
            def p(self):
                return self._h()

            def _h(self):
                return self._missing

        class IndirectSeq:
            def __init__(self):
                self.data = [1, 2, 3]

            def __getitem__(self, i):
                return self._get(i)

            def _get(self, i):
                return self.data[i]

        model = ScriptedModel([], chat_reply="'MODEL-INVENTED'")
        with live_healing(model) as log:
            self.assertIs(hasattr(C(), "p"), False)
            self.assertEqual(getattr(C(), "p", "default"), "default")
            self.assertEqual(list(Seq()), [1, 2, 3])
            self.assertIs(hasattr(Indirect(), "p"), False)
            self.assertEqual(getattr(Indirect(), "p", "default"), "default")
            self.assertEqual(list(IndirectSeq()), [1, 2, 3])
        self.assertEqual(log, [])

    @needs_fork
    def test_live_healing_respects_a_try_in_the_with_frame_itself(self):
        d = {"US": 1.0}
        with live_healing(ScriptedModel([], chat_reply="99.0")) as log:
            try:
                x = d["APAC"]
            except KeyError:
                x = "handled"
        self.assertEqual(x, "handled")
        self.assertEqual(log, [])

    @needs_fork
    def test_live_healing_declines_when_a_callers_try_wraps_a_with_or_finally(self):
        from contextlib import nullcontext
        d = {"US": 1.0}

        def leaf():
            return d["APAC"]

        def via_with():
            try:
                with nullcontext():
                    return leaf()
            except KeyError:
                return "handled"

        def via_finally():
            try:
                try:
                    return leaf()
                finally:
                    pass
            except KeyError:
                return "handled"

        with live_healing(ScriptedModel([], chat_reply="0.5")) as log:
            self.assertEqual(via_with(), "handled")
            self.assertEqual(via_finally(), "handled")
        self.assertEqual(log, [])

    @needs_fork
    def test_scoped_live_healing_on_a_worker_thread_heals_there_and_not_on_main(self):
        d = {"US": 1.0}
        box = {}
        gate = threading.Event()
        done = threading.Event()

        def unrelated_on_main():
            try:
                return d["APAC"]
            except KeyError:
                return "raised"

        def worker():
            with live_healing(ScriptedModel([], chat_reply="0.5")):
                gate.set()
                done.wait(5)
                box["worker"] = d["APAC"]          # inside the worker's own with: healed there

        t = threading.Thread(target=worker)
        t.start()
        self.assertTrue(gate.wait(5))
        box["main"] = unrelated_on_main()          # outside any with on the main thread: not healed
        done.set()
        t.join(5)
        self.assertEqual(box, {"main": "raised", "worker": 0.5})

    @needs_fork
    def test_live_healing_does_not_execute_or_propose_a_rewrite_with_extra_statements(self):
        mod, buggy_app = self._buggy_module(name="buggy_app3")
        model = _SeqModel(["0.05",
                           "def rate_for(region):\n    return RATES.get(region, 0.0)\nRATES['US'] = 0.99\n"])
        with live_healing(model, persist=True, root=str(self.tmp_path)):
            self.assertEqual(buggy_app.rate_for("APAC"), 0.05)
        self.assertEqual(buggy_app.RATES, {"US": 0.07})                 # the trailing statement never ran
        self.assertFalse((self.tmp_path / ".ophis" / "heals.jsonl").exists())
        sys.modules.pop("buggy_app3", None)

    @needs_fork
    def test_live_healing_declines_a_failure_a_caller_would_catch(self):
        d = {"US": 1.0}

        def leaf():
            return d["APAC"]

        def caller():
            try:
                return leaf()
            except KeyError:
                return "handled"

        with live_healing(ScriptedModel([], chat_reply="0.0")) as log:
            self.assertEqual(caller(), "handled")
        self.assertEqual(log, [])

    @needs_fork
    def test_live_healing_boundary_ignores_a_try_outside_the_with(self):
        d = {"US": 1.0}

        def body():
            with live_healing(ScriptedModel([], chat_reply="0.0")):
                return d["APAC"]

        try:
            self.assertEqual(body(), 0.0)
        except KeyError:
            self.fail("the try outside the with block must not stop healing inside it")

    @needs_fork
    def test_live_healing_heals_inside_a_with_wrapped_by_a_try_in_the_same_frame(self):
        d = {"US": 1.0}
        try:
            with live_healing(ScriptedModel([], chat_reply="0.5")) as log:
                x = d["APAC"]                   # would escape the with: healed, whatever the outer try does
        except KeyError:
            x = "outer-caught"
        self.assertEqual(x, 0.5)
        self.assertEqual(len(log), 1)

    def test_locals_snippet_bounds_each_repr(self):
        class Big:
            def __repr__(self):
                return "x" * 100_000

        class _F:
            f_locals = {"big": Big(), "n": 1}

        snippet = _locals_snippet(_F())
        self.assertLess(len(snippet), 1_000)
        self.assertIn("n=1", snippet)

    @needs_fork
    def test_persist_failure_is_not_retried_on_every_failure(self):
        mod, buggy_app = self._buggy_module(name="buggy_app4")
        calls = []

        class _M:
            def chat(self, messages, **kw):
                calls.append(messages[0]["content"][:30])
                return "0.05" if "operation failed" in messages[0]["content"] else "not a function at all"

        with live_healing(_M(), persist=True, root=str(self.tmp_path)):
            buggy_app.rate_for("APAC")
            buggy_app.rate_for("EMEA")
        rewrite_asks = [c for c in calls if c.startswith("A Python function failed")]
        self.assertEqual(len(rewrite_asks), 1)                   # a failed rewrite is remembered, not re-asked
        sys.modules.pop("buggy_app4", None)

    @needs_fork
    def test_live_healing_declines_off_the_main_thread(self):
        d = {"US": 1.0}
        box = {}

        def worker():
            box["v"] = d["APAC"]            # no try anywhere on this thread's own chain

        old_hook = threading.excepthook
        threading.excepthook = lambda args: box.setdefault("exc", args.exc_type.__name__)
        try:
            with live_healing(ScriptedModel([], chat_reply="0.0")):
                t = threading.Thread(target=worker)
                t.start()
                t.join(5)
        finally:
            threading.excepthook = old_hook
        self.assertNotIn("v", box)
        self.assertEqual(box["exc"], "KeyError")

    @needs_fork
    def test_live_healing_declines_inside_a_generator_consumed_by_c(self):
        d = {"US": 1.0}

        def gen():
            yield d["APAC"]

        with live_healing(ScriptedModel([], chat_reply="0.0")):
            with self.assertRaises(KeyError):
                list(gen())
