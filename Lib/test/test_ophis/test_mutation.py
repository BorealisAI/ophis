# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
import sys
import types

from ophis.substrate.mutation import PatchError, PatchStore

from test.test_ophis.support import OphisTestCase


def _make_module(name: str, source: str) -> types.ModuleType:
    mod = types.ModuleType(name)
    exec(compile(source, f"<{name}>", "exec"), mod.__dict__)
    sys.modules[name] = mod
    return mod


class MutationTests(OphisTestCase):

    def test_hot_swap_updates_existing_references(self):
        mod = _make_module("fake_mut_app", "def double(x):\n    return x + x\n")
        old_ref = mod.double  # simulate a call site that grabbed the function earlier
        store = PatchStore()
        rec = store.apply("fake_mut_app", "double", "def double(x):\n    return 2 * x + 1\n")
        self.assertEqual(old_ref(3), 7)
        self.assertEqual(rec.patch_id, 1)
        self.assertTrue(rec.applied)

    def test_rollback_restores_old_behavior(self):
        mod = _make_module("fake_mut_app2", "def f(x):\n    return x\n")
        store = PatchStore()
        rec = store.apply("fake_mut_app2", "f", "def f(x):\n    return -x\n")
        self.assertEqual(mod.f(5), -5)
        store.rollback(rec.patch_id)
        self.assertEqual(mod.f(5), 5)
        self.assertIs(store.history("f")[0].applied, False)

    def test_patch_must_define_target_name(self):
        _make_module("fake_mut_app3", "def g():\n    return 1\n")
        store = PatchStore()
        with self.assertRaises(PatchError):
            store.apply("fake_mut_app3", "g", "def other():\n    return 2\n")

    def test_stacked_rollback_marks_later_patches_unapplied(self):
        """When rolling back a patch, later patches for the same qualname must also be marked unapplied."""
        mod = _make_module("fake_mut_stacked", "def h(x):\n    return x\n")
        store = PatchStore()
        # Apply first patch: h(5) -> 10
        rec1 = store.apply("fake_mut_stacked", "h", "def h(x):\n    return x * 2\n")
        self.assertEqual(mod.h(5), 10)
        self.assertIs(rec1.applied, True)
        # Apply second patch: h(5) -> 30 (on top of first)
        rec2 = store.apply("fake_mut_stacked", "h", "def h(x):\n    return x * 6\n")
        self.assertEqual(mod.h(5), 30)
        self.assertIs(rec2.applied, True)
        # Rollback first patch
        store.rollback(rec1.patch_id)
        # Function should behave as original
        self.assertEqual(mod.h(5), 5)
        # Both records should be marked unapplied
        self.assertIs(store.history("h")[0].applied, False)
        self.assertIs(store.history("h")[1].applied, False)

    def test_rollback_validates_patch_id(self):
        """Rollback must validate that patch_id is in range [1, len(records)]."""
        mod = _make_module("fake_mut_validate", "def k():\n    return 42\n")
        store = PatchStore()
        rec = store.apply("fake_mut_validate", "k", "def k():\n    return 99\n")
        self.assertEqual(mod.k(), 99)
        # Try invalid patch IDs
        with self.assertRaises(PatchError):
            store.rollback(0)
        with self.assertRaises(PatchError):
            store.rollback(99)
        # Verify function behavior unchanged
        self.assertEqual(mod.k(), 99)

    def test_apply_wraps_module_import_error(self):
        """Applying a patch to a non-existent module must raise PatchError."""
        store = PatchStore()
        with self.assertRaises(PatchError):
            store.apply("no_such_module_xyz", "func", "def func():\n    return 1\n")
