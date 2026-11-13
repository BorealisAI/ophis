import pytest

from ophis.events import ResumableFault, capture_exception


def _inner():
    x = 41
    return x + None  # TypeError, innermost frame


def _outer():
    return _inner()


def test_capture_innermost_app_frame():
    try:
        _outer()
    except TypeError as exc:
        event = capture_exception(exc, app_root="test_ophis")
    assert event.exc_type == "TypeError"
    assert event.frame.qualname == "_inner"
    assert "x = 41" in event.frame.source
    assert event.frame.local_vars["x"] == "41"
    assert event.frame.module == "tests.test_events" or event.frame.module.endswith("test_events")
    assert "TypeError" in event.traceback_str


def test_capture_falls_back_when_no_frame_matches():
    try:
        _outer()
    except TypeError as exc:
        event = capture_exception(exc, app_root="no-such-path")
    assert event.exc_type == "TypeError"
    assert event.frame.qualname  # something was still captured


def test_resumable_fault_rejects_kind_obj_mismatch():
    with pytest.raises(ValueError):
        ResumableFault(name="x", qualname="q", kind="attr", local_vars={}, obj=None)
    with pytest.raises(ValueError):
        ResumableFault(name="x", qualname="q", kind="name", local_vars={}, obj=object())


def test_resumable_fault_accepts_consistent_kind_obj():
    name_fault = ResumableFault(name="x", qualname="q", kind="name", local_vars={}, obj=None)
    assert name_fault.kind == "name"
    attr_fault = ResumableFault(name="x", qualname="q", kind="attr", local_vars={}, obj=object())
    assert attr_fault.kind == "attr"
