from ophis import runtime


def test_use_model_sets_the_runtime_model():
    sentinel = object()
    runtime.use_model(sentinel)
    try:
        assert runtime.get_model() is sentinel
    finally:
        runtime.reset_model()


def test_flag_reads_env(monkeypatch):
    monkeypatch.setenv("OPHIS_THING", "1")
    assert runtime.flag("THING") is True
    monkeypatch.setenv("OPHIS_THING", "off")
    assert runtime.flag("THING") is False
    monkeypatch.delenv("OPHIS_THING", raising=False)
    assert runtime.flag("THING") is False
    assert runtime.flag("THING", default=True) is True


def test_overriding_wins_over_env_and_restores(monkeypatch):
    monkeypatch.setenv("OPHIS_THING", "0")
    assert runtime.flag("THING") is False
    with runtime.overriding("THING", True):
        assert runtime.flag("THING") is True
    assert runtime.flag("THING") is False  # restored after the block
