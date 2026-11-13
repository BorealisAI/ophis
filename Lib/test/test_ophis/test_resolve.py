"""The ergonomic resolve layer (ophis/resolve.py) over the fork's generalized
resolve hook (M1). The stock-safe tests exercise the trampoline and wrappers
directly; the fork tests drive the real hook through resolve.using()."""
import subprocess
import sys

import pytest

from ophis.resolve import (
    Decline, FailureContext, Resolution, Resolve, _trampoline,
    resolutions_to_jsonl, using, would_be_caught,
)

needs_fork = pytest.mark.skipif(
    not hasattr(sys, "_ophis_set_resolve_hook"),
    reason="requires the Ophis fork (sys._ophis_set_resolve_hook)",
)


# --- stock-safe: wrappers + trampoline ---------------------------------------

def test_resolve_wrapper_carries_value_including_none():
    assert Resolve(5).value == 5
    assert Resolve(None).value is None


def test_decline_repr():
    assert repr(Decline) == "Decline"


def test_trampoline_resolves_declines_and_swallows_handler_bugs():
    seen = []

    def handler(ctx):
        seen.append(ctx)
        if ctx.op == "load_global":
            return Resolve(99)
        if ctx.op == "boom":
            raise ValueError("handler bug")
        return None  # decline

    raw = _trampoline(handler)
    assert raw("load_global", object(), ("x",), None) == (99,)          # resolve
    assert raw("load_attr", object(), (object(), "y"), AttributeError("y")) is None  # decline
    assert raw("boom", object(), (), None) is None                     # bug -> decline

    assert isinstance(seen[0], FailureContext)
    assert seen[0].op == "load_global" and seen[0].operands == ("x",) and seen[0].exception is None
    assert isinstance(seen[1].exception, AttributeError)


def test_trampoline_can_resolve_to_none_value():
    # The 1-tuple convention distinguishes "resolve to None" from "decline",
    # which the old value/None convention could not express.
    raw = _trampoline(lambda ctx: Resolve(None))
    assert raw("load_name", object(), ("z",), None) == (None,)


def test_using_requires_the_fork_on_stock():
    if hasattr(sys, "_ophis_set_resolve_hook"):
        pytest.skip("running under the fork; the stock guard does not apply")
    with pytest.raises(RuntimeError, match="requires the Ophis CPython fork"):
        with using(lambda ctx: None):
            pass


# --- fork: the real hook through the ergonomic layer -------------------------

@needs_fork
def test_using_resolves_name_and_attr_via_failure_context():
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
        assert use_name() == 12
        assert use_attr() == 22
        with pytest.raises(NameError):    # unresolved miss still raises
            _ = STILL_UNDEFINED

    # the hook is restored on exit -> stock behavior again
    with pytest.raises(NameError):
        _ = STILL_UNDEFINED_AFTER

    ops_seen = {e[0] for e in events}
    assert {"load_global", "load_attr"} <= ops_seen
    assert ("load_attr", (0, "ghost"), AttributeError) in events


@needs_fork
def test_using_resolves_subscript_and_binary_op_with_live_operands():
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
        assert d["MISSING"] == ("subbed", "MISSING")   # KeyError resolved
        assert (10 + "x") == 10                          # TypeError resolved

    # the handler saw the live operands the interpreter was operating on, and
    # the arithmetic site names its operator
    assert seen["subscript"] == ({"US": 1}, "MISSING")
    assert seen["binary_op"] == (10, "x", "+")


@needs_fork
def test_binary_op_operands_carry_the_operator_symbol():
    seen = []

    def handler(ctx):
        if ctx.op == "binary_op":
            seen.append(ctx.operands[2])
            return Resolve(0)
        return None

    with using(handler):
        assert (1 - "x") == 0
        assert ("a" * None) == 0
        assert (2 ** "y") == 0
        n = 1
        n += "z"           # in-place form carries its own symbol
        assert n == 0
    assert seen == ["-", "*", "**", "+="]


@needs_fork
def test_subscript_and_binary_op_decline_still_raise():
    with using(lambda ctx: None):
        with pytest.raises(KeyError):
            _ = {"a": 1}["z"]
        with pytest.raises(IndexError):
            _ = [][3]
        with pytest.raises(TypeError):
            _ = 1 + "x"


@needs_fork
def test_using_resolves_call_with_callable_and_args():
    seen = []

    def handler(ctx):
        if ctx.op == "call":
            seen.append(ctx.operands)
            callable_, args, kwargs = ctx.operands
            return Resolve(("resolved", args))
        return None

    with using(handler):
        assert len(1, 2, 3) == ("resolved", (1, 2, 3))   # TypeError bad args -> resolved
        five = 5
        assert five() == ("resolved", ())                # int not callable -> resolved

    # the handler saw the callable, the live positional args, and no kwargs
    assert seen[0][0] is len and seen[0][1] == (1, 2, 3) and seen[0][2] == {}
    assert seen[1][1] == () and seen[1][2] == {}


@needs_fork
def test_call_operands_carry_keyword_arguments():
    seen = []

    def handler(ctx):
        if ctx.op == "call":
            seen.append(ctx.operands)
            return Resolve("resolved")
        return None

    with using(handler):
        assert len([1], key=2, reverse=True) == "resolved"        # CALL_KW
        extra = {"flag": 7}
        assert len(*([1], 2), **extra) == "resolved"               # CALL_FUNCTION_EX
        assert len(*()) == "resolved"                              # star call, no kwargs

    # positional and keyword arguments are separated, as the call wrote them
    assert seen[0] == (len, ([1],), {"key": 2, "reverse": True})
    assert seen[1] == (len, ([1], 2), {"flag": 7})
    assert seen[2] == (len, (), {})


@needs_fork
def test_call_decline_still_raises_typeerror():
    with using(lambda ctx: None):
        with pytest.raises(TypeError):
            len(1, 2, 3)


@needs_fork
def test_resolve_hooks_specialized_dict_subscript():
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
            assert lookup("a") == 1                       # warm up -> specialize
        assert lookup("zzz") == ("subbed", "zzz")         # specialized miss resolves


class _FakeCode:
    co_qualname = "f"
    co_filename = "x.py"


class _FakeFrame:
    f_code = _FakeCode()
    f_lineno = 7


def test_trampoline_logs_resolutions_not_declines():
    log = []
    raw = _trampoline(lambda ctx: Resolve(42) if ctx.op == "subscript" else None, log)
    raw("subscript", _FakeFrame(), ({}, "k"), KeyError("k"))   # resolves -> logged
    raw("load_name", _FakeFrame(), ("x",), None)               # declines -> not logged
    assert len(log) == 1
    r = log[0]
    assert r.op == "subscript" and r.value == "42" and "KeyError" in r.exception
    assert r.qualname == "f" and r.lineno == 7


def test_resolutions_to_jsonl(tmp_path):
    log = [Resolution("subscript", "f", "x.py", 7, "KeyError: 'k'", "0.0")]
    path = tmp_path / ".ophis" / "resolutions.jsonl"
    resolutions_to_jsonl(log, str(path))
    line = path.read_text().strip()
    assert '"op": "subscript"' in line and '"value": "0.0"' in line


@needs_fork
def test_using_yields_a_resolution_log():
    def handler(ctx):
        return Resolve(0.0) if ctx.op == "subscript" else None
    d = {"a": 1}
    with using(handler) as log:
        assert d["zzz"] == 0.0
    assert len(log) == 1
    assert log[0].op == "subscript" and log[0].value == "0.0" and "KeyError" in log[0].exception
    assert log[0].qualname  # the failing function's qualname is recorded


@needs_fork
def test_resolve_hooks_keyword_and_star_calls():
    seen = []

    def handler(ctx):
        if ctx.op == "call":
            seen.append(ctx.operands[1])
            return Resolve("ok")
        return None

    with using(handler):
        assert len(x=1) == "ok"            # keyword call to a builtin -> resolved
        assert len(*[1, 2, 3]) == "ok"      # star call to a builtin -> resolved
    # positional args only: the keyword argument rides in operands[2], not here
    assert seen == [(), (1, 2, 3)]


@needs_fork
def test_resolve_hooks_unbound_local_and_closure():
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
        assert use_before_assign(False) == 42
        assert outer() == 42
    assert seen == ["v", "cv"]


def test_handler_catches_discriminates_except_from_cleanup():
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
    assert _handler_catches(try_except.__code__, te.target) is True    # except catches
    assert _handler_catches(with_block.__code__, wb.target) is False   # with re-raises


# --- fork: C-caller detection ------------------------------------------------

@needs_fork
def test_entered_from_c_sees_a_c_caller_between_python_frames():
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

    assert hasattr(C(), "p") is False and seen == [True]       # hasattr is the C caller
    assert list(Seq()) == [0, 1] and seen[1:] == [True, True, True]
    assert plain() is False                                     # Python-to-Python call


@needs_fork
def test_entered_from_c_is_false_for_a_top_level_script_frame():
    code = "import sys; print(sys._ophis_frame_entered_from_c(sys._getframe(0)))"
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert r.stdout.strip() == "False", r.stderr


@needs_fork
def test_entered_from_c_rejects_non_frames():
    with pytest.raises(TypeError):
        sys._ophis_frame_entered_from_c(42)


# --- stock-safe: the catch-chain walk ---------------------------------------

def test_would_be_caught_walks_callers_up_to_the_boundary():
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
    assert caught_all is True            # the walk reaches outer's try
    assert caught_at_boundary is True    # the boundary frame itself counts ...
    assert caught_after_offset is False  # ... but only handlers that start after the offset


def test_would_be_caught_sees_a_try_through_a_with_or_finally_cleanup():
    from contextlib import nullcontext
    top = sys._getframe(0)                         # stop before pytest's own handlers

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

    assert via_with() is True
    assert via_finally() is True


def test_would_be_caught_checks_the_boundary_frame_after_the_boundary_offset():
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

    assert outer() is True                          # the try after the offset, in the boundary frame, counts


def test_exception_table_parse_is_cached_per_code_object(monkeypatch):
    import dis
    from ophis import resolve
    resolve._exception_entries.cache_clear()
    calls = []
    real = dis._parse_exception_table
    monkeypatch.setattr(dis, "_parse_exception_table", lambda code: (calls.append(code), real(code))[1])

    def f():
        return sys._getframe(0)

    fr = f()
    would_be_caught(fr); would_be_caught(fr)
    assert calls.count(fr.f_code) == 1
