from ophis.brains.rule import RuleBrain
from ophis.repl import ReplContext, dispatch
from ophis.substrate.mutation import PatchStore
from ophis.substrate.sensing import Sensor
from test.test_ophis import _pipeline as pipeline


class EchoBrain:
    name = "echo"

    def observe(self, event):
        from ophis.brains.base import NoAction

        return NoAction("echo brain never patches")

    def narrate(self, context):
        return f"NARRATED<{len(context)} chars>"


def _ctx(brain=None):
    return ReplContext(
        module=pipeline, entry="main", brain=brain or EchoBrain(),
        sensor=Sensor(app_root="test_ophis"), store=PatchStore(), last_report=None,
    )


def test_run_executes_entry_and_reports():
    out = dispatch("run", _ctx())
    assert "144.5" in out


def test_stats_shows_call_counts():
    ctx = _ctx()
    dispatch("run", ctx)
    out = dispatch("stats", ctx)
    assert "total" in out and "Call counts" in out


def test_why_narrates_through_brain():
    ctx = _ctx()
    dispatch("run", ctx)
    assert dispatch("why", ctx).startswith("NARRATED<")


def test_ask_passes_question_to_brain():
    ctx = _ctx()
    out = dispatch("ask what is going on?", ctx)
    assert out.startswith("NARRATED<")


def test_unknown_command_shows_help():
    assert "commands" in dispatch("wat", _ctx()).lower()


def test_history_and_rollback_roundtrip():
    ctx = _ctx()
    rec = ctx.store.apply("test.test_ophis._pipeline", "total", "def total(order):\n    return 0.0\n")
    assert "total" in dispatch("history", ctx)
    assert "rolled back" in dispatch(f"rollback {rec.patch_id}", ctx)
    assert pipeline.main() == 144.5  # behavior restored


def test_rollback_invalid_id_returns_friendly_message():
    ctx = _ctx()
    out = dispatch("rollback 999", ctx)
    assert "no such patch" in out.lower() or "invalid" in out.lower()


def test_rollback_non_integer_arg_returns_friendly_message():
    ctx = _ctx()
    out = dispatch("rollback abc", ctx)
    assert "invalid" in out.lower() or "not a valid" in out.lower()

    out_missing = dispatch("rollback", ctx)
    assert "usage" in out_missing.lower() or "invalid" in out_missing.lower()
