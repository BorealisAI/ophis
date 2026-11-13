from ophis.brains.base import ProposePatch
from ophis.substrate.gates import run_gates


def _patch(source: str, qualname: str = "f", module: str = "json") -> ProposePatch:
    # module="json" — any importable stdlib module works as a globals donor
    return ProposePatch(module=module, qualname=qualname, new_source=source, rationale="t")


def test_syntax_gate_rejects_bad_python():
    result = run_gates(_patch("def f(:\n"))
    assert not result.passed and result.gate == "syntax"


def test_shape_gate_rejects_wrong_name():
    result = run_gates(_patch("def other():\n    return 1\n"))
    assert not result.passed and result.gate == "shape"
    # also assert good patch still passes
    result = run_gates(_patch("def f():\n    return 1\n"))
    assert result.passed and result.gate == ""


def test_shape_gate_rejects_nested_def():
    # nested def should not satisfy shape gate even if name matches
    result = run_gates(_patch("def other():\n    def f():\n        return 1\n"))
    assert not result.passed and result.gate == "shape"


def test_shadow_exec_gate_rejects_definition_errors():
    result = run_gates(_patch("@no_such_decorator\ndef f():\n    return 1\n"))
    assert not result.passed and result.gate == "shadow-exec"


def test_good_patch_passes_all_gates():
    result = run_gates(_patch("def f():\n    return 1\n"))
    assert result.passed and result.gate == ""


def test_shadow_exec_isolation_prevents_module_pollution():
    # patch that rebinds a module-level name should pass gates but not affect live module
    import json
    original_x = getattr(json, "X", None)

    # if json.X doesn't exist, create a test module with X
    if original_x is None:
        import sys
        from types import ModuleType
        test_mod = ModuleType("test_module_with_x")
        test_mod.X = 1
        sys.modules["test_module_with_x"] = test_mod

        result = run_gates(_patch("X = 99\ndef f():\n    return 1\n", module="test_module_with_x"))
        assert result.passed
        assert test_mod.X == 1  # live module X not affected
    else:
        # json module has X already, use it
        json.X = 1
        result = run_gates(_patch("X = 99\ndef f():\n    return 1\n"))
        assert result.passed
        assert json.X == 1  # live module X not affected
