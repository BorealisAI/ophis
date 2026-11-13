from ophis.harness.apps.root_cause import diagnose
from ophis.harness.model import ScriptedModel, ToolCall, FinalAnswer


def compute_tax_rate(region):
    return {"US": 0.07}.get(region)  # None for unknown region


def finalize(subtotal, tax_rate):
    return subtotal * (1 + tax_rate)


def process_order(order):
    return finalize(order["subtotal"], compute_tax_rate(order["region"]))


def test_diagnose_investigates_frames_then_reports_root_cause():
    try:
        process_order({"region": "APAC", "subtotal": 100})
    except Exception as e:
        exc = e

    model = ScriptedModel([
        ToolCall("walk_stack", {}),
        ToolCall("get_source", {"qualname": "compute_tax_rate"}),
        FinalAnswer("Root cause: compute_tax_rate returns None for unknown regions."),
    ])
    report = diagnose(exc, model=model)
    assert "compute_tax_rate" in report
    # the scripted investigation actually ran the tools
    assert len(model.calls) == 3
