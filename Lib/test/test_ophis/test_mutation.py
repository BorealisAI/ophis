import sys
import types

import pytest

from ophis.substrate.mutation import PatchError, PatchStore


def _make_module(name: str, source: str) -> types.ModuleType:
    mod = types.ModuleType(name)
    exec(compile(source, f"<{name}>", "exec"), mod.__dict__)
    sys.modules[name] = mod
    return mod


def test_hot_swap_updates_existing_references():
    mod = _make_module("fake_mut_app", "def double(x):\n    return x + x\n")
    old_ref = mod.double  # simulate a call site that grabbed the function earlier
    store = PatchStore()
    rec = store.apply("fake_mut_app", "double", "def double(x):\n    return 2 * x + 1\n")
    assert old_ref(3) == 7
    assert rec.patch_id == 1 and rec.applied


def test_rollback_restores_old_behavior():
    mod = _make_module("fake_mut_app2", "def f(x):\n    return x\n")
    store = PatchStore()
    rec = store.apply("fake_mut_app2", "f", "def f(x):\n    return -x\n")
    assert mod.f(5) == -5
    store.rollback(rec.patch_id)
    assert mod.f(5) == 5
    assert store.history("f")[0].applied is False


def test_patch_must_define_target_name():
    _make_module("fake_mut_app3", "def g():\n    return 1\n")
    store = PatchStore()
    with pytest.raises(PatchError):
        store.apply("fake_mut_app3", "g", "def other():\n    return 2\n")


def test_stacked_rollback_marks_later_patches_unapplied():
    """When rolling back a patch, later patches for the same qualname must also be marked unapplied."""
    mod = _make_module("fake_mut_stacked", "def h(x):\n    return x\n")
    store = PatchStore()
    # Apply first patch: h(5) -> 10
    rec1 = store.apply("fake_mut_stacked", "h", "def h(x):\n    return x * 2\n")
    assert mod.h(5) == 10
    assert rec1.applied is True
    # Apply second patch: h(5) -> 30 (on top of first)
    rec2 = store.apply("fake_mut_stacked", "h", "def h(x):\n    return x * 6\n")
    assert mod.h(5) == 30
    assert rec2.applied is True
    # Rollback first patch
    store.rollback(rec1.patch_id)
    # Function should behave as original
    assert mod.h(5) == 5
    # Both records should be marked unapplied
    assert store.history("h")[0].applied is False
    assert store.history("h")[1].applied is False


def test_rollback_validates_patch_id():
    """Rollback must validate that patch_id is in range [1, len(records)]."""
    mod = _make_module("fake_mut_validate", "def k():\n    return 42\n")
    store = PatchStore()
    rec = store.apply("fake_mut_validate", "k", "def k():\n    return 99\n")
    assert mod.k() == 99
    # Try invalid patch IDs
    with pytest.raises(PatchError):
        store.rollback(0)
    with pytest.raises(PatchError):
        store.rollback(99)
    # Verify function behavior unchanged
    assert mod.k() == 99


def test_apply_wraps_module_import_error():
    """Applying a patch to a non-existent module must raise PatchError."""
    store = PatchStore()
    with pytest.raises(PatchError):
        store.apply("no_such_module_xyz", "func", "def func():\n    return 1\n")
