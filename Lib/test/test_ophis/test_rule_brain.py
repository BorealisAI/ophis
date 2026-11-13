import ast

from ophis.brains.base import NoAction, ProposePatch
from ophis.brains.rule import RuleBrain
from ophis.events import ExceptionEvent, FrameSnapshot, VolitionPoint


def _event(source: str, qualname: str = "f", module: str = "m") -> ExceptionEvent:
    return ExceptionEvent(
        exc_type="ValueError",
        exc_message="boom",
        traceback_str="Traceback...",
        frame=FrameSnapshot(qualname, module, "f.py", 2, source, {"x": "1"}),
    )


def test_rule_brain_declines_every_posit():
    point = VolitionPoint(intent="a fair rate", qualname="f", context={}, local_vars={"x": "1"})
    assert RuleBrain().decide(point) is None


def test_rule_brain_wraps_body_in_fallback():
    action = RuleBrain().observe(_event("def f(x):\n    return 1 / x\n"))
    assert isinstance(action, ProposePatch)
    assert action.qualname == "f" and action.module == "m"
    tree = ast.parse(action.new_source)  # patch must be valid Python
    assert isinstance(tree.body[0].body[0], ast.Try)


def test_rule_brain_declines_unparseable_source():
    action = RuleBrain().observe(_event("<source unavailable>"))
    assert isinstance(action, NoAction)


def test_rule_brain_narrates_deterministically():
    text = RuleBrain().narrate("calls: 3")
    assert "calls: 3" in text


def test_rule_brain_preserves_docstring():
    source = 'def f(x):\n    """keep me"""\n    return 1 / x\n'
    action = RuleBrain().observe(_event(source))
    assert isinstance(action, ProposePatch)

    # Execute the patched source and verify __doc__ is preserved
    namespace = {}
    exec(action.new_source, namespace)
    assert namespace["f"].__doc__ == "keep me"

    # Verify the Try wrap is still present
    tree = ast.parse(action.new_source)
    assert isinstance(tree.body[0].body[1], ast.Try)
