import sys
from ophis.harness.scope import RunScope
from ophis.harness.sensors import make_sensor_tools


def _sample(a, b):
    x = a + b            # a real frame we can introspect
    return sys._getframe()


def _tools_by_name(scope):
    return {t.name: t for t in make_sensor_tools(scope)}


def test_walk_stack_lists_frames_top_first():
    frame = _sample(2, 3)
    scope = RunScope([frame])
    tools = _tools_by_name(scope)
    r = tools["walk_stack"].call({})
    assert r.ok
    assert r.content[0]["qualname"].endswith("_sample")
    assert "file" in r.content[0] and "lineno" in r.content[0]


def test_read_locals_returns_frame_locals_as_reprs():
    frame = _sample(2, 3)
    scope = RunScope([frame])
    tools = _tools_by_name(scope)
    r = tools["read_locals"].call({"frame_index": 0})
    assert r.ok
    assert r.content["a"] == "2" and r.content["b"] == "3" and r.content["x"] == "5"


def test_get_source_returns_a_functions_source():
    scope = RunScope([_sample(1, 1)])
    r = _tools_by_name(scope)["get_source"].call({"qualname": "test_sensors._sample"})
    assert r.ok and "def _sample" in r.content


def test_inspect_object_reports_type_and_fields():
    scope = RunScope([_sample(1, 1)])
    oid = scope.register_object({"k": 1})
    r = _tools_by_name(scope)["inspect_object"].call({"object_id": oid})
    assert r.ok and r.content["type"] == "dict"


def test_run_check_evaluates_a_readonly_expression_against_a_frame():
    frame = _sample(4, 5)
    scope = RunScope([frame])
    r = _tools_by_name(scope)["run_check"].call({"frame_index": 0, "expr": "a * b"})
    assert r.ok and r.content == "20"


def test_run_check_rejects_dunder_access():
    scope = RunScope([_sample(1, 1)])
    r = _tools_by_name(scope)["run_check"].call({"frame_index": 0, "expr": "().__class__"})
    assert r.ok is False
