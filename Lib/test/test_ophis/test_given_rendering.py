"""A `given` value must reach the posit brain whole enough to be useful.

Motivating bug: every given value was snapshotted as repr()[:200], so a summary
dict was cut before its `scores` and the model never saw the history it was
explicitly given. Given values are the author's deliberate choice; they get a
larger, structure-aware rendering with a visible truncation marker. The ambient
locals snapshot keeps its short cap (it is not sent in the posit prompt).
"""
from __future__ import annotations

import sys

from ophis.harness.apps.posit_brain import HarnessPositBrain
from ophis.harness.model import ScriptedModel
from ophis.introspect import describe_value
from ophis.substrate import volition


class RecordingBrain:
    name = "recording"

    def __init__(self):
        self.points = []

    def decide(self, point):
        self.points.append(point)
        return "1"


def _summary():
    # 150-char label pushes `scores` past a 200-char repr cut.
    return {"label": "x" * 150, "history": list(range(20)), "scores": [3, 7, 9]}


# --- describe_value -----------------------------------------------------------

def test_describe_value_short_value_is_its_repr():
    assert describe_value({"a": 1, "b": [1, 2]}) == repr({"a": 1, "b": [1, 2]})


def test_describe_value_keeps_every_key_of_a_dict_under_the_limit():
    text = describe_value(_summary(), limit=2000)
    assert "scores" in text and "[3, 7, 9]" in text


def test_describe_value_marks_truncation_with_item_counts():
    big = {f"key{i:02d}": "v" * 100 for i in range(60)}   # ~6.6k chars of repr
    text = describe_value(big, limit=2000)
    assert len(text) <= 2200
    assert "truncated" in text and "of 60 items" in text
    assert text.startswith("{") and "key00" in text


def test_describe_value_marks_truncation_of_a_long_string():
    text = describe_value("a" * 5000, limit=2000)
    assert len(text) <= 2200
    # the count is of the repr (5000 a's plus two quotes), which is what is shown
    assert "truncated" in text and "2000 of 5002 chars" in text


# --- the engine's snapshot ----------------------------------------------------

def test_given_value_reaches_the_brain_beyond_200_chars():
    brain = RecordingBrain()
    volition.install(brain)
    summary = _summary()
    frame = sys._getframe()
    volition._resolve_volition("the trend", frame, [("summary", summary)])
    point = brain.points[0]
    assert "scores" in point.context["summary"]
    assert "[3, 7, 9]" in point.context["summary"]


def test_ambient_locals_snapshot_keeps_the_short_cap():
    brain = RecordingBrain()
    volition.install(brain)
    wide = "w" * 1000  # noqa: F841  -- an ambient local, not given
    frame = sys._getframe()
    volition._resolve_volition("anything", frame, [])
    point = brain.points[0]
    assert len(point.local_vars["wide"]) <= 200


# --- the investigate path's get_value tool ------------------------------------

def test_get_value_tool_reads_the_live_value_not_the_cut_snapshot():
    brain = HarnessPositBrain(ScriptedModel([]))
    summary = _summary()
    brain.bind_scope({"summary": summary}, contract=None)

    class _Point:
        intent = "x"
        shapes = {"summary": "dict"}
        context = {"summary": repr(summary)[:200]}   # the old, cut snapshot

    tools = {t.name: t for t in brain._tools(_Point())}
    result = tools["get_value"].call({"name": "summary"})
    brain.unbind_scope()
    assert result.ok and "scores" in result.content
