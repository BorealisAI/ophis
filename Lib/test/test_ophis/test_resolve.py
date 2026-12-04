# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# LICENSE file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""The ergonomic resolve layer (ophis/resolve.py) over the fork's generalized
resolve hook (M1). The stock-safe tests exercise the trampoline and wrappers
directly; the fork tests drive the real hook through resolve.using()."""
import subprocess
import sys
import unittest

from ophis.resolve import (
    Decline, FailureContext, Resolution, Resolve, _trampoline,
    resolutions_to_jsonl, using, would_be_caught,
)

from test.test_ophis.support import OphisTestCase

needs_fork = unittest.skipIf(
    not hasattr(sys, "_ophis_set_resolve_hook"),
    "requires the Ophis fork (sys._ophis_set_resolve_hook)",
)


class ResolveTests(OphisTestCase):

    # --- stock-safe: wrappers + trampoline -----------------------------------

    def test_resolve_wrapper_carries_value_including_none(self):
        self.assertEqual(Resolve(5).value, 5)
        self.assertIsNone(Resolve(None).value)

    def test_decline_repr(self):
        self.assertEqual(repr(Decline), "Decline")

    def test_trampoline_resolves_declines_and_swallows_handler_bugs(self):
        seen = []

        def handler(ctx):
            seen.append(ctx)
            if ctx.op == "load_global":
                return Resolve(99)
            if ctx.op == "boom":
                raise ValueError("handler bug")
            return None  # decline

        raw = _trampoline(handler)
        self.assertEqual(raw("load_global", object(), ("x",), None), (99,))          # resolve
        self.assertIsNone(raw("load_attr", object(), (object(), "y"), AttributeError("y")))  # decline
        self.assertIsNone(raw("boom", object(), (), None))                     # bug -> decline

        self.assertIsInstance(seen[0], FailureContext)
        self.assertEqual(seen[0].op, "load_global")
        self.assertEqual(seen[0].operands, ("x",))
        self.assertIsNone(seen[0].exception)
        self.assertIsInstance(seen[1].exception, AttributeError)

    def test_trampoline_can_resolve_to_none_value(self):
        # The 1-tuple convention distinguishes "resolve to None" from "decline",
        # which the old value/None convention could not express.
        raw = _trampoline(lambda ctx: Resolve(None))
        self.assertEqual(raw("load_name", object(), ("z",), None), (None,))

    def test_using_requires_the_fork_on_stock(self):
        if hasattr(sys, "_ophis_set_resolve_hook"):
            self.skipTest("running under the fork; the stock guard does not apply")
        with self.assertRaisesRegex(RuntimeError, "requires the Ophis CPython fork"):
            with using(lambda ctx: None):
                pass

    # --- fork: the real hook through the ergonomic layer ---------------------

    @needs_fork
    def test_using_resolves_name_and_attr_via_failure_context(self):
        events = []

        def handler(ctx):
            events.append((ctx.op, ctx.operands,
                           type(ctx.exception) if ctx.exception else None))
            if ctx.op in ("load_name", "load_global") and ctx.operands[-1] == "MISSING_X":
                return Resolve(11)
            if ctx.op == "load_attr" and ctx.operands[1] == "ghost":
                return Resolve(22)
            return None  # decline

        def use_name():
            return MISSING_X + 1          # NameError -> resolve to 11

        def use_attr():
            return (0).ghost              # AttributeError -> resolve to 22

        with using(handler):
            self.assertEqual(use_name(), 12)
            self.assertEqual(use_attr(), 22)
            with self.assertRaises(NameError):    # unresolved miss still raises
                _ = STILL_UNDEFINED

        # the hook is restored on exit -> stock behavior again
        with self.assertRaises(NameError):
            _ = STILL_UNDEFINED_AFTER

        ops_seen = {e[0] for e in events}
        self.assertLessEqual({"load_global", "load_attr"}, ops_seen)
        self.assertIn(("load_attr", (0, "ghost"), AttributeError), events)

    @needs_fork
    def test_using_resolves_subscript_and_binary_op_with_live_operands(self):
        seen = {}

        def handler(ctx):
            seen[ctx.op] = ctx.operands
            if ctx.op == "subscript":
                container, key = ctx.operands
                return Resolve(("subbed", key))
            if ctx.op == "binary_op":
                left, right, symbol = ctx.operands
                return Resolve(left)   # supply the left operand as the result
            return None

        with using(handler):
            d = {"US": 1}
            self.assertEqual(d["MISSING"], ("subbed", "MISSING"))   # KeyError resolved
            self.assertEqual(10 + "x", 10)                          # TypeError resolved

        # the handler saw the live operands the interpreter was operating on, and
        # the arithmetic site names its operator
        self.assertEqual(seen["subscript"], ({"US": 1}, "MISSING"))
        self.assertEqual(seen["binary_op"], (10, "x", "+"))

    @needs_fork
    def test_binary_op_operands_carry_the_operator_symbol(self):
        seen = []

        def handler(ctx):
            if ctx.op == "binary_op":
                seen.append(ctx.operands[2])
                return Resolve(0)
            return None

        with using(handler):
            self.assertEqual(1 - "x", 0)
            self.assertEqual("a" * None, 0)
            self.assertEqual(2 ** "y", 0)
            n = 1
            n += "z"           # in-place form carries its own symbol
            self.assertEqual(n, 0)
        self.assertEqual(seen, ["-", "*", "**", "+="])

    @needs_fork
    def test_subscript_and_binary_op_decline_still_raise(self):
        with using(lambda ctx: None):
            with self.assertRaises(KeyError):
                _ = {"a": 1}["z"]
            with self.assertRaises(IndexError):
                _ = [][3]
            with self.assertRaises(TypeError):
                _ = 1 + "x"

    @needs_fork
    def test_using_resolves_call_with_callable_and_args(self):
        seen = []

        def handler(ctx):
            if ctx.op == "call":
                seen.append(ctx.operands)
                callable_, args, kwargs = ctx.operands
                return Resolve(("resolved", args))
            return None

        with using(handler):
            self.assertEqual(len(1, 2, 3), ("resolved", (1, 2, 3)))   # TypeError bad args -> resolved
            five = 5
            self.assertEqual(five(), ("resolved", ()))                # int not callable -> resolved

        # the handler saw the callable, the live positional args, and no kwargs
        self.assertIs(seen[0][0], len)
        self.assertEqual(seen[0][1], (1, 2, 3))
        self.assertEqual(seen[0][2], {})
        self.assertEqual(seen[1][1], ())
        self.assertEqual(seen[1][2], {})

    @needs_fork
    def test_call_operands_carry_keyword_arguments(self):
        seen = []

        def handler(ctx):
            if ctx.op == "call":
                seen.append(ctx.operands)
                return Resolve("resolved")
            return None

        with using(handler):
            self.assertEqual(len([1], key=2, reverse=True), "resolved")        # CALL_KW
            extra = {"flag": 7}
            self.assertEqual(len(*([1], 2), **extra), "resolved")               # CALL_FUNCTION_EX
            self.assertEqual(len(*()), "resolved")                              # star call, no kwargs

        # positional and keyword arguments are separated, as the call wrote them
        self.assertEqual(seen[0], (len, ([1],), {"key": 2, "reverse": True}))
        self.assertEqual(seen[1], (len, ([1], 2), {"flag": 7}))
        self.assertEqual(seen[2], (len, (), {}))

    @needs_fork
    def test_call_decline_still_raises_typeerror(self):
        with using(lambda ctx: None):
            with self.assertRaises(TypeError):
                len(1, 2, 3)

    @needs_fork
    def test_resolve_hooks_specialized_dict_subscript(self):
        # A dict subscript that runs hot specializes to BINARY_OP_SUBSCR_DICT, which
        # raises KeyError from its own path (not the generic op). The hook must fire
        # there too, or a warmed-up lookup would slip past healing.
        d = {"a": 1, "b": 2}

        def lookup(k):
            return d[k]

        def handler(ctx):
            if ctx.op == "subscript":
                return Resolve(("subbed", ctx.operands[1]))
            return None

        with using(handler):
            for _ in range(20):
                self.assertEqual(lookup("a"), 1)                  # warm up -> specialize
            self.assertEqual(lookup("zzz"), ("subbed", "zzz"))    # specialized miss resolves

    def test_trampoline_logs_resolutions_not_declines(self):
        log = []
        raw = _trampoline(lambda ctx: Resolve(42) if ctx.op == "subscript" else None, log)
        raw("subscript", _FakeFrame(), ({}, "k"), KeyError("k"))   # resolves -> logged
        raw("load_name", _FakeFrame(), ("x",), None)               # declines -> not logged
        self.assertEqual(len(log), 1)
        r = log[0]
        self.assertEqual(r.op, "subscript")
        self.assertEqual(r.value, "42")
        self.assertIn("KeyError", r.exception)
        self.assertEqual(r.qualname, "f")
        self.assertEqual(r.lineno, 7)

    def test_resolutions_to_jsonl(self):
        log = [Resolution("subscript", "f", "x.py", 7, "KeyError: 'k'", "0.0")]
        path = self.tmp_path / ".ophis" / "resolutions.jsonl"
        resolutions_to_jsonl(log, str(path))
        line = path.read_text().strip()
        self.assertIn('"op": "subscript"', line)
        self.assertIn('"value": "0.0"', line)

    @needs_fork
    def test_using_yields_a_resolution_log(self):
        def handler(ctx):
            return Resolve(0.0) if ctx.op == "subscript" else None
        d = {"a": 1}
        with using(handler) as log:
            self.assertEqual(d["zzz"], 0.0)
        self.assertEqual(len(log), 1)
        self.assertEqual(log[0].op, "subscript")
        self.assertEqual(log[0].value, "0.0")
        self.assertIn("KeyError", log[0].exception)
        self.assertTrue(log[0].qualname)  # the failing function's qualname is recorded

    @needs_fork
    def test_resolve_hooks_keyword_and_star_calls(self):
        seen = []

        def handler(ctx):
            if ctx.op == "call":
                seen.append(ctx.operands[1])
                return Resolve("ok")
            return None

        with using(handler):
            self.assertEqual(len(x=1), "ok")            # keyword call to a builtin -> resolved
            self.assertEqual(len(*[1, 2, 3]), "ok")      # star call to a builtin -> resolved
        # positional args only: the keyword argument rides in operands[2], not here
        self.assertEqual(seen, [(), (1, 2, 3)])

    @needs_fork
    def test_resolve_hooks_unbound_local_and_closure(self):
        seen = []

        def handler(ctx):
            if ctx.op == "load_name":
                seen.append(ctx.operands[0])
                return Resolve(42)
            return None

        def use_before_assign(cond):
            if cond:
                v = 10
            return v                      # UnboundLocalError -> LOAD_FAST_CHECK

        def outer():
            def inner():
                return cv
            r = inner()                   # unbound closure cell -> LOAD_DEREF
            cv = 5                        # noqa: F841 (makes cv a free variable)
            return r

        with using(handler):
            self.assertEqual(use_before_assign(False), 42)
            self.assertEqual(outer(), 42)
        self.assertEqual(seen, ["v", "cv"])

    def test_handler_catches_discriminates_except_from_cleanup(self):
        import dis
        from ophis.resolve import _handler_catches

        def try_except():
            try:
                return {}["x"]
            except KeyError:
                return None

        def with_block():
            with open("/dev/null"):
                return {}["x"]

        te = list(dis._parse_exception_table(try_except.__code__))[0]
        wb = list(dis._parse_exception_table(with_block.__code__))[0]
        self.assertIs(_handler_catches(try_except.__code__, te.target), True)    # except catches
        self.assertIs(_handler_catches(with_block.__code__, wb.target), False)   # with re-raises

    def test_a_bare_except_catches_and_a_finally_does_not(self):
        import dis
        from ophis.resolve import _handler_catches

        def bare_except():
            try:
                return {}["x"]
            except:                       # noqa: E722 (the case under test)
                return None

        def bare_except_with_a_body():
            try:
                return {}["x"]
            except:                       # noqa: E722
                print("handled")
                raise

        def try_finally():
            try:
                return {}["x"]
            finally:
                len("cleanup")

        def except_star():
            try:
                {}["x"]
            except* KeyError:
                pass

        def first(function):
            return list(dis._parse_exception_table(function.__code__))[0].target

        for function, catches in ((bare_except, True),
                                  (bare_except_with_a_body, True),
                                  (try_finally, False),
                                  (except_star, True)):
            with self.subTest(function=function.__name__):
                self.assertIs(_handler_catches(function.__code__, first(function)),
                              catches)

    def test_would_be_caught_sees_a_bare_except(self):
        def failing():
            try:
                return would_be_caught(sys._getframe(0))
            except:                       # noqa: E722
                return None

        self.assertIs(failing(), True)

    # --- fork: C-caller detection --------------------------------------------

    @needs_fork
    def test_entered_from_c_sees_a_c_caller_between_python_frames(self):
        seen = []

        class C:
            @property
            def p(self):
                seen.append(sys._ophis_frame_entered_from_c(sys._getframe(0)))
                raise AttributeError("missing")

        class Seq:
            def __getitem__(self, i):
                seen.append(sys._ophis_frame_entered_from_c(sys._getframe(0)))
                if i >= 2:
                    raise IndexError(i)
                return i

        def plain():
            return sys._ophis_frame_entered_from_c(sys._getframe(0))

        self.assertIs(hasattr(C(), "p"), False)                 # hasattr is the C caller
        self.assertEqual(seen, [True])
        self.assertEqual(list(Seq()), [0, 1])
        self.assertEqual(seen[1:], [True, True, True])
        self.assertIs(plain(), False)                           # Python-to-Python call

    @needs_fork
    def test_entered_from_c_is_false_for_a_top_level_script_frame(self):
        code = "import sys; print(sys._ophis_frame_entered_from_c(sys._getframe(0)))"
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "False", r.stderr)

    _C_CALLER_PROBE = (
        "import sys\n"
        "from ophis.resolve import set_handler, caught_by_c_caller\n"
        "seen = []\n"
        "def h(ctx):\n"
        "    seen.append((ctx.frame.f_code.co_name,"
        " caught_by_c_caller(ctx.frame, ctx.exception)))\n"
        "    return None\n"
        "set_handler(h)\n"
        "RATES = {'emea': 0.2}\n"
        "def rate_for(region):\n"
        "    return RATES[region]\n"
        "class Empty: pass\n"
        "class Probe:\n"
        "    def __getattr__(self, name):\n"
        "        return Empty().missing\n"
        "try: rate_for('APAC')\n"
        "except KeyError: pass\n"
        "class Body:\n"
        "    try: X = RATES['APAC']\n"
        "    except KeyError: X = 0\n"
        "hasattr(Probe(), 'APAC')\n"
        "print(seen)\n")

    def _run_probe(self, how):
        (self.tmp_path / "probe_app.py").write_text(self._C_CALLER_PROBE)
        args = {
            "script": ["probe_app.py"],
            "module": ["-m", "probe_app"],
            "run_path": ["-c", "import runpy; runpy.run_path('probe_app.py', run_name='__main__')"],
        }[how]
        r = subprocess.run([sys.executable, *args], cwd=self.tmp_path,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return eval(r.stdout.strip().splitlines()[-1])

    @needs_fork
    def test_c_caller_check_does_not_count_module_or_class_bodies(self):
        # A program run with `python -m`, or through runpy, has its whole call
        # chain under a module body that exec() entered from C. That is not a
        # protocol caller: a plain failing lookup must stay resolvable there,
        # exactly as when the same file is run as a script. A class body
        # (entered from C by __build_class__) is the same case.
        for how in ("script", "module", "run_path"):
            with self.subTest(how):
                seen = dict(self._run_probe(how))
                self.assertIs(seen["rate_for"], False)
                self.assertIs(seen["Body"], False)

    @needs_fork
    def test_c_caller_check_still_sees_a_protocol_method_under_python_m(self):
        # hasattr() calling __getattr__ is the case the check exists for, and
        # it must still be recognised however the program was started.
        for how in ("script", "module", "run_path"):
            with self.subTest(how):
                seen = dict(self._run_probe(how))
                self.assertIs(seen["__getattr__"], True)

    @needs_fork
    def test_entered_from_c_rejects_non_frames(self):
        with self.assertRaises(TypeError):
            sys._ophis_frame_entered_from_c(42)

    # --- stock-safe: the catch-chain walk ------------------------------------

    def test_would_be_caught_walks_callers_up_to_the_boundary(self):
        def inner():
            f = sys._getframe(0)
            outer_frame = f.f_back
            # inner has no try of its own; outer's try covers the call to inner
            return (would_be_caught(f),
                    would_be_caught(f, boundary=outer_frame),
                    would_be_caught(f, boundary=outer_frame, boundary_offset=outer_frame.f_lasti))

        def outer():
            try:
                return inner()
            except KeyError:
                return None

        caught_all, caught_at_boundary, caught_after_offset = outer()
        self.assertIs(caught_all, True)            # the walk reaches outer's try
        self.assertIs(caught_at_boundary, True)    # the boundary frame itself counts ...
        self.assertIs(caught_after_offset, False)  # ... but only handlers that start after the offset

    def test_would_be_caught_sees_a_try_through_a_with_or_finally_cleanup(self):
        from contextlib import nullcontext
        top = sys._getframe(0)                         # stop before the test runner's own handlers

        def inner():
            return would_be_caught(sys._getframe(0), boundary=top)

        def via_with():
            try:
                with nullcontext():
                    return inner()
            except KeyError:
                return None

        def via_finally():
            try:
                try:
                    return inner()
                finally:
                    pass
            except KeyError:
                return None

        self.assertIs(via_with(), True)
        self.assertIs(via_finally(), True)

    def test_would_be_caught_checks_the_boundary_frame_after_the_boundary_offset(self):
        def body():
            f = sys._getframe(0)
            offset = f.f_lasti                         # "the with" is here
            try:
                return would_be_caught(f, boundary=f, boundary_offset=offset)
            except KeyError:
                return None

        def outer():
            try:
                return body()                           # a try OUTSIDE the boundary frame must not count
            except KeyError:
                return None

        self.assertIs(outer(), True)                    # the try after the offset, in the boundary frame, counts

    def test_exception_table_parse_is_cached_per_code_object(self):
        import dis
        from ophis import resolve
        resolve._exception_entries.cache_clear()
        calls = []
        real = dis._parse_exception_table
        self.setattr(dis, "_parse_exception_table", lambda code: (calls.append(code), real(code))[1])

        def f():
            return sys._getframe(0)

        fr = f()
        would_be_caught(fr); would_be_caught(fr)
        self.assertEqual(calls.count(fr.f_code), 1)


class _FakeCode:
    co_qualname = "f"
    co_filename = "x.py"


class _FakeFrame:
    f_code = _FakeCode()
    f_lineno = 7
