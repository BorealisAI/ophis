"""The mutating tools: swap (hot-swap through the gates), revert, rerun on the
live arguments, persist to source through the heal path."""
import importlib
import shutil
import sys
import threading
from pathlib import Path

import pytest

from ophis.workbench import session as S
from ophis.substrate.mutation import PatchStore

import test.test_ophis.workbench._target as target

NEW_RATE_FOR = "def rate_for(region):\n    return RATES.get(region, 0.0)\n"


@pytest.fixture(autouse=True)
def _clean():
    S.close_current()
    importlib.reload(target)
    yield
    S.close_current()
    importlib.reload(target)


def _park_in_total(amount=100.0, region="US"):
    box, ready = {}, threading.Event()
    orig = target.total

    def parked_total(amount, region):
        sess = S.open_session("breakpoint", S.frames_from(S.current_frame()))
        ready.set()
        box["outcome"] = sess.wait()
        return orig(amount, region)

    t = threading.Thread(target=lambda: box.__setitem__("result", parked_total(amount, region)), daemon=True)
    t.start()
    assert ready.wait(5)
    return t, box


def test_swap_hot_swaps_through_the_gates_and_rerun_sees_it():
    t, box = _park_in_total()
    sess = S.current()
    before = sess.evaluate(0, "__import__('test.test_ophis.workbench._target', fromlist=['x']).rate_for('ZZ')")
    assert before["ok"] is False and "KeyError" in before["error"]
    r = sess.swap("test.test_ophis.workbench._target.rate_for", NEW_RATE_FOR)
    assert r["ok"] is True and r["patch_id"] == 1
    assert target.rate_for("ZZ") == 0.0
    sess.finish("continue"); t.join(5)


def test_swap_rejects_a_patch_that_fails_the_gates():
    t, box = _park_in_total()
    sess = S.current()
    r = sess.swap("test.test_ophis.workbench._target.rate_for", "def other(region):\n    return 1\n")
    assert r["ok"] is False and r["gate"] == "shape"
    r = sess.swap("test.test_ophis.workbench._target.rate_for", "def rate_for(region:\n")
    assert r["ok"] is False and r["gate"] == "syntax"
    sess.finish("continue"); t.join(5)


def test_revert_restores_the_previous_code():
    t, box = _park_in_total()
    sess = S.current()
    sess.swap("test.test_ophis.workbench._target.rate_for", NEW_RATE_FOR)
    assert target.rate_for("ZZ") == 0.0
    assert sess.revert()["ok"] is True
    with pytest.raises(KeyError):
        target.rate_for("ZZ")
    assert sess.revert()["ok"] is False
    sess.finish("continue"); t.join(5)


def _park_inside_total(amount=100.0, region="US"):
    """Park a thread *inside* target.total: rate_for is temporarily replaced by a
    function that opens the session, so frame 1 is `total` (a module-level
    function with live arguments) and frame 0 is the parking helper."""
    box, ready = {}, threading.Event()
    real_rate_for = target.rate_for

    def parking_rate_for(region):
        sess = S.open_session("breakpoint", S.frames_from(S.current_frame()))
        ready.set()
        box["outcome"] = sess.wait()
        return real_rate_for(region)

    target.rate_for = parking_rate_for
    t = threading.Thread(target=lambda: box.__setitem__("result", target.total(amount, region)), daemon=True)
    t.start()
    assert ready.wait(5)
    return t, box


def test_rerun_of_a_nested_function_frame_is_an_explicit_error():
    t, box = _park_in_total()
    sess = S.current()
    r = sess.rerun(0)          # parked_total is nested: no function object to call
    assert r["ok"] is False and "cannot resolve" in r["error"]
    sess.finish("continue"); t.join(5)


def test_rerun_calls_the_module_function_with_its_live_arguments():
    t, box = _park_inside_total(amount=100.0, region="US")
    sess = S.current()
    assert sess.frames()[1]["qualname"] == "total"
    # rerun frame 1 (total) re-enters total -> rate_for -> the *parking* rate_for again,
    # which would open a second session on the server thread. Swap the real one back first.
    import test.test_ophis.workbench._target as tgt
    importlib.reload(tgt)          # restores the module-level rate_for
    r = sess.rerun(1)
    assert r["ok"] is True and r["result"] == "107.0"
    assert r["note"] == "called with the frame's current argument values"
    assert "side effects" in r["warning"]           # rerun replays whatever the call already did
    r2 = sess.rerun(1, {"region": "'CA'"})
    assert r2["ok"] is True and r2["result"] == "105.0" and "overrides" in r2["note"]
    r3 = sess.rerun(1, {"region": "'ZZ'"})
    assert r3["ok"] is False and "KeyError" in r3["error"] and "Traceback" in r3["traceback"]
    sess.finish("continue"); t.join(5)


def test_persist_writes_through_the_heal_path(tmp_path, monkeypatch):
    # Copy the target module under a tmp root so the root rule passes and the real file is untouched.
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text("")
    src_file = root / "pkg" / "mod.py"
    shutil.copy(Path(target.__file__), src_file)
    monkeypatch.chdir(root)
    monkeypatch.syspath_prepend(str(root))
    monkeypatch.delitem(sys.modules, "pkg.mod", raising=False)
    monkeypatch.delitem(sys.modules, "pkg", raising=False)  # earlier tests' pkg.mod points at their own tmp root
    mod = importlib.import_module("pkg.mod")
    box, ready = {}, threading.Event()

    def run():
        sess = S.open_session("breakpoint", S.frames_from(S.current_frame()))
        ready.set()
        box["outcome"] = sess.wait()

    t = threading.Thread(target=run, daemon=True); t.start(); assert ready.wait(5)
    sess = S.current()
    r = sess.persist("pkg.mod.rate_for", NEW_RATE_FOR)
    assert r["status"] == "applied", r
    assert "RATES.get(region, 0.0)" in src_file.read_text()
    assert list(root.glob("pkg/mod.py.*brk*")) or list(root.glob("pkg/*.brk*")), "backup chain missing"
    assert (root / ".ophis" / "heals.jsonl").exists()
    sess.finish("continue"); t.join(5)


def test_persist_rejects_a_patch_that_fails_the_gates(tmp_path, monkeypatch):
    # Same tmp-root setup as test_persist_writes_through_the_heal_path.
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text("")
    src_file = root / "pkg" / "mod.py"
    shutil.copy(Path(target.__file__), src_file)
    monkeypatch.chdir(root)
    monkeypatch.syspath_prepend(str(root))
    monkeypatch.delitem(sys.modules, "pkg.mod", raising=False)
    monkeypatch.delitem(sys.modules, "pkg", raising=False)  # earlier tests' pkg.mod points at their own tmp root
    original_text = src_file.read_text()
    mod = importlib.import_module("pkg.mod")
    box, ready = {}, threading.Event()

    def run():
        sess = S.open_session("breakpoint", S.frames_from(S.current_frame()))
        ready.set()
        box["outcome"] = sess.wait()

    t = threading.Thread(target=run, daemon=True); t.start(); assert ready.wait(5)
    sess = S.current()
    r = sess.persist("pkg.mod.rate_for", "not_a_function = 1\n")
    assert r["status"] == "rejected" and r["gate"] == "shape", r
    assert src_file.read_text() == original_text
    assert not (root / ".ophis" / "heals.jsonl").exists()
    sess.finish("continue"); t.join(5)


def test_persist_after_swap_uses_the_original_source_location(tmp_path, monkeypatch):
    # Same tmp-root setup as test_persist_writes_through_the_heal_path.
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text("")
    src_file = root / "pkg" / "mod.py"
    shutil.copy(Path(target.__file__), src_file)
    monkeypatch.chdir(root)
    monkeypatch.syspath_prepend(str(root))
    monkeypatch.delitem(sys.modules, "pkg.mod", raising=False)
    monkeypatch.delitem(sys.modules, "pkg", raising=False)  # earlier tests' pkg.mod points at their own tmp root
    mod = importlib.import_module("pkg.mod")
    box, ready = {}, threading.Event()

    def run():
        sess = S.open_session("breakpoint", S.frames_from(S.current_frame()))
        ready.set()
        box["outcome"] = sess.wait()

    t = threading.Thread(target=run, daemon=True); t.start(); assert ready.wait(5)
    sess = S.current()
    r = sess.swap("pkg.mod.rate_for", NEW_RATE_FOR)
    assert r["ok"] is True, r
    assert mod.rate_for("ZZ") == 0.0
    r = sess.persist("pkg.mod.rate_for", NEW_RATE_FOR)
    assert r["status"] == "applied", r
    assert "RATES.get(region, 0.0)" in src_file.read_text()
    assert list(root.glob("pkg/mod.py.*brk*")) or list(root.glob("pkg/*.brk*")), "backup chain missing"
    assert (root / ".ophis" / "heals.jsonl").exists()
    sess.finish("continue"); t.join(5)


def test_persist_after_two_swaps_still_finds_the_original_source(tmp_path, monkeypatch):
    # Same tmp-root setup as test_persist_writes_through_the_heal_path.
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text("")
    src_file = root / "pkg" / "mod.py"
    shutil.copy(Path(target.__file__), src_file)
    monkeypatch.chdir(root)
    monkeypatch.syspath_prepend(str(root))
    monkeypatch.delitem(sys.modules, "pkg.mod", raising=False)
    monkeypatch.delitem(sys.modules, "pkg", raising=False)  # earlier tests' pkg.mod points at their own tmp root
    mod = importlib.import_module("pkg.mod")
    box, ready = {}, threading.Event()

    def run():
        sess = S.open_session("breakpoint", S.frames_from(S.current_frame()))
        ready.set()
        box["outcome"] = sess.wait()

    t = threading.Thread(target=run, daemon=True); t.start(); assert ready.wait(5)
    sess = S.current()
    r = sess.swap("pkg.mod.rate_for", NEW_RATE_FOR)
    assert r["ok"] is True, r
    assert mod.rate_for("ZZ") == 0.0
    second_body = "def rate_for(region):\n    return RATES.get(region, 0.5)\n"
    r = sess.swap("pkg.mod.rate_for", second_body)
    assert r["ok"] is True, r
    assert mod.rate_for("ZZ") == 0.5
    r = sess.persist("pkg.mod.rate_for", second_body)
    assert r["status"] == "applied", r
    assert "RATES.get(region, 0.5)" in src_file.read_text()
    sess.finish("continue"); t.join(5)


def test_persist_of_a_function_swapped_outside_the_session_is_an_explicit_skip(tmp_path, monkeypatch):
    # Same tmp-root setup as test_persist_writes_through_the_heal_path.
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text("")
    src_file = root / "pkg" / "mod.py"
    shutil.copy(Path(target.__file__), src_file)
    monkeypatch.chdir(root)
    monkeypatch.syspath_prepend(str(root))
    monkeypatch.delitem(sys.modules, "pkg.mod", raising=False)
    monkeypatch.delitem(sys.modules, "pkg", raising=False)  # earlier tests' pkg.mod points at their own tmp root
    mod = importlib.import_module("pkg.mod")
    outside_store = PatchStore()
    outside_store.apply("pkg.mod", "rate_for", NEW_RATE_FOR)
    box, ready = {}, threading.Event()

    def run():
        sess = S.open_session("breakpoint", S.frames_from(S.current_frame()))
        ready.set()
        box["outcome"] = sess.wait()

    t = threading.Thread(target=run, daemon=True); t.start(); assert ready.wait(5)
    sess = S.current()
    r = sess.persist("pkg.mod.rate_for", NEW_RATE_FOR)
    assert r["status"] == "skipped" and "outside this session" in r["error"], r
    sess.finish("continue"); t.join(5)


def test_bad_frame_index_is_a_json_error():
    t, box = _park_in_total()
    sess = S.current()
    for call in (
        lambda: sess.locals(5),
        lambda: sess.source(frame_index=5),
        lambda: sess.evaluate(5, "1"),
        lambda: sess.rerun(5),
    ):
        r = call()
        assert r["ok"] is False and "frame_index" in r["error"] and "out of range" in r["error"]
    sess.finish("continue"); t.join(5)
