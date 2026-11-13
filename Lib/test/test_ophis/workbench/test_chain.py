"""resolve.chain: the workbench handler runs ahead of the model handler and a
decline falls through. Pure Python; the fork test exercises it via the hook."""
from ophis.resolve import FailureContext, Resolve, chain


def _ctx():
    return FailureContext(op="subscript", frame=None, operands=({}, "k"), exception=KeyError("k"))


def test_first_resolve_wins():
    calls = []
    h = chain(lambda c: (calls.append("a"), Resolve(1))[1], lambda c: (calls.append("b"), Resolve(2))[1])
    out = h(_ctx())
    assert isinstance(out, Resolve) and out.value == 1
    assert calls == ["a"]


def test_decline_falls_through():
    h = chain(lambda c: None, lambda c: Resolve("second"))
    assert h(_ctx()).value == "second"


def test_all_decline_is_decline():
    assert chain(lambda c: None, lambda c: None)(_ctx()) is None


def test_a_raising_handler_counts_as_decline():
    def boom(c):
        raise RuntimeError("handler bug")
    assert chain(boom, lambda c: Resolve(3))(_ctx()).value == 3


def test_none_handlers_are_skipped():
    assert chain(None, lambda c: Resolve(4))(_ctx()).value == 4
