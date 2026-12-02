# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""The mutating tools: swap (hot-swap through the gates), revert, rerun on the
live arguments, persist to source through the heal path."""
import importlib
import shutil
import sys
import threading
from pathlib import Path

from ophis.workbench import session as S
from ophis.substrate.mutation import PatchStore

import test.test_ophis.workbench._target as target
from test.test_ophis.support import OphisTestCase

NEW_RATE_FOR = "def rate_for(region):\n    return RATES.get(region, 0.0)\n"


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


class ToolsTests(OphisTestCase):
    def setUp(self):
        super().setUp()
        S.close_current()
        importlib.reload(target)
        # Cleanups run last-in first-out: close the session, then reload the target.
        self.addCleanup(importlib.reload, target)
        self.addCleanup(S.close_current)

    def test_swap_hot_swaps_through_the_gates_and_rerun_sees_it(self):
        t, box = _park_in_total()
        sess = S.current()
        before = sess.evaluate(0, "__import__('test.test_ophis.workbench._target', fromlist=['x']).rate_for('ZZ')")
        self.assertIs(before["ok"], False)
        self.assertIn("KeyError", before["error"])
        r = sess.swap("test.test_ophis.workbench._target.rate_for", NEW_RATE_FOR)
        self.assertIs(r["ok"], True)
        self.assertEqual(r["patch_id"], 1)
        self.assertEqual(target.rate_for("ZZ"), 0.0)
        sess.finish("continue"); t.join(5)

    def test_swap_rejects_a_patch_that_fails_the_gates(self):
        t, box = _park_in_total()
        sess = S.current()
        r = sess.swap("test.test_ophis.workbench._target.rate_for", "def other(region):\n    return 1\n")
        self.assertIs(r["ok"], False)
        self.assertEqual(r["gate"], "shape")
        r = sess.swap("test.test_ophis.workbench._target.rate_for", "def rate_for(region:\n")
        self.assertIs(r["ok"], False)
        self.assertEqual(r["gate"], "syntax")
        sess.finish("continue"); t.join(5)

    def test_revert_restores_the_previous_code(self):
        t, box = _park_in_total()
        sess = S.current()
        sess.swap("test.test_ophis.workbench._target.rate_for", NEW_RATE_FOR)
        self.assertEqual(target.rate_for("ZZ"), 0.0)
        self.assertIs(sess.revert()["ok"], True)
        with self.assertRaises(KeyError):
            target.rate_for("ZZ")
        self.assertIs(sess.revert()["ok"], False)
        sess.finish("continue"); t.join(5)

    def test_rerun_of_a_nested_function_frame_is_an_explicit_error(self):
        t, box = _park_in_total()
        sess = S.current()
        r = sess.rerun(0)          # parked_total is nested: no function object to call
        self.assertIs(r["ok"], False)
        self.assertIn("cannot resolve", r["error"])
        sess.finish("continue"); t.join(5)

    def test_rerun_calls_the_module_function_with_its_live_arguments(self):
        t, box = _park_inside_total(amount=100.0, region="US")
        sess = S.current()
        self.assertEqual(sess.frames()[1]["qualname"], "total")
        # rerun frame 1 (total) re-enters total -> rate_for -> the *parking* rate_for again,
        # which would open a second session on the server thread. Swap the real one back first.
        import test.test_ophis.workbench._target as tgt
        importlib.reload(tgt)          # restores the module-level rate_for
        r = sess.rerun(1)
        self.assertIs(r["ok"], True)
        self.assertEqual(r["result"], "107.0")
        self.assertEqual(r["note"], "called with the frame's current argument values")
        self.assertIn("side effects", r["warning"])           # rerun replays whatever the call already did
        r2 = sess.rerun(1, {"region": "'CA'"})
        self.assertIs(r2["ok"], True)
        self.assertEqual(r2["result"], "105.0")
        self.assertIn("overrides", r2["note"])
        r3 = sess.rerun(1, {"region": "'ZZ'"})
        self.assertIs(r3["ok"], False)
        self.assertIn("KeyError", r3["error"])
        self.assertIn("Traceback", r3["traceback"])
        sess.finish("continue"); t.join(5)

    def test_persist_writes_through_the_heal_path(self):
        # Copy the target module under a tmp root so the root rule passes and the real file is untouched.
        root = self.tmp_path / "proj"
        (root / "pkg").mkdir(parents=True)
        (root / "pkg" / "__init__.py").write_text("")
        src_file = root / "pkg" / "mod.py"
        shutil.copy(Path(target.__file__), src_file)
        self.chdir(root)
        self.syspath_prepend(str(root))
        self.delitem(sys.modules, "pkg.mod", raising=False)
        self.delitem(sys.modules, "pkg", raising=False)  # earlier tests' pkg.mod points at their own tmp root
        mod = importlib.import_module("pkg.mod")
        box, ready = {}, threading.Event()

        def run():
            sess = S.open_session("breakpoint", S.frames_from(S.current_frame()))
            ready.set()
            box["outcome"] = sess.wait()

        t = threading.Thread(target=run, daemon=True); t.start(); self.assertTrue(ready.wait(5))
        sess = S.current()
        r = sess.persist("pkg.mod.rate_for", NEW_RATE_FOR)
        self.assertEqual(r["status"], "applied", msg=r)
        self.assertIn("RATES.get(region, 0.0)", src_file.read_text())
        self.assertTrue(list(root.glob("pkg/mod.py.*brk*")) or list(root.glob("pkg/*.brk*")), msg="backup chain missing")
        self.assertTrue((root / ".ophis" / "heals.jsonl").exists())
        sess.finish("continue"); t.join(5)

    def test_persist_rejects_a_patch_that_fails_the_gates(self):
        # Same tmp-root setup as test_persist_writes_through_the_heal_path.
        root = self.tmp_path / "proj"
        (root / "pkg").mkdir(parents=True)
        (root / "pkg" / "__init__.py").write_text("")
        src_file = root / "pkg" / "mod.py"
        shutil.copy(Path(target.__file__), src_file)
        self.chdir(root)
        self.syspath_prepend(str(root))
        self.delitem(sys.modules, "pkg.mod", raising=False)
        self.delitem(sys.modules, "pkg", raising=False)  # earlier tests' pkg.mod points at their own tmp root
        original_text = src_file.read_text()
        mod = importlib.import_module("pkg.mod")
        box, ready = {}, threading.Event()

        def run():
            sess = S.open_session("breakpoint", S.frames_from(S.current_frame()))
            ready.set()
            box["outcome"] = sess.wait()

        t = threading.Thread(target=run, daemon=True); t.start(); self.assertTrue(ready.wait(5))
        sess = S.current()
        r = sess.persist("pkg.mod.rate_for", "not_a_function = 1\n")
        self.assertEqual(r["status"], "rejected", msg=r)
        self.assertEqual(r["gate"], "shape", msg=r)
        self.assertEqual(src_file.read_text(), original_text)
        self.assertFalse((root / ".ophis" / "heals.jsonl").exists())
        sess.finish("continue"); t.join(5)

    def test_persist_after_swap_uses_the_original_source_location(self):
        # Same tmp-root setup as test_persist_writes_through_the_heal_path.
        root = self.tmp_path / "proj"
        (root / "pkg").mkdir(parents=True)
        (root / "pkg" / "__init__.py").write_text("")
        src_file = root / "pkg" / "mod.py"
        shutil.copy(Path(target.__file__), src_file)
        self.chdir(root)
        self.syspath_prepend(str(root))
        self.delitem(sys.modules, "pkg.mod", raising=False)
        self.delitem(sys.modules, "pkg", raising=False)  # earlier tests' pkg.mod points at their own tmp root
        mod = importlib.import_module("pkg.mod")
        box, ready = {}, threading.Event()

        def run():
            sess = S.open_session("breakpoint", S.frames_from(S.current_frame()))
            ready.set()
            box["outcome"] = sess.wait()

        t = threading.Thread(target=run, daemon=True); t.start(); self.assertTrue(ready.wait(5))
        sess = S.current()
        r = sess.swap("pkg.mod.rate_for", NEW_RATE_FOR)
        self.assertIs(r["ok"], True, msg=r)
        self.assertEqual(mod.rate_for("ZZ"), 0.0)
        r = sess.persist("pkg.mod.rate_for", NEW_RATE_FOR)
        self.assertEqual(r["status"], "applied", msg=r)
        self.assertIn("RATES.get(region, 0.0)", src_file.read_text())
        self.assertTrue(list(root.glob("pkg/mod.py.*brk*")) or list(root.glob("pkg/*.brk*")), msg="backup chain missing")
        self.assertTrue((root / ".ophis" / "heals.jsonl").exists())
        sess.finish("continue"); t.join(5)

    def test_persist_after_two_swaps_still_finds_the_original_source(self):
        # Same tmp-root setup as test_persist_writes_through_the_heal_path.
        root = self.tmp_path / "proj"
        (root / "pkg").mkdir(parents=True)
        (root / "pkg" / "__init__.py").write_text("")
        src_file = root / "pkg" / "mod.py"
        shutil.copy(Path(target.__file__), src_file)
        self.chdir(root)
        self.syspath_prepend(str(root))
        self.delitem(sys.modules, "pkg.mod", raising=False)
        self.delitem(sys.modules, "pkg", raising=False)  # earlier tests' pkg.mod points at their own tmp root
        mod = importlib.import_module("pkg.mod")
        box, ready = {}, threading.Event()

        def run():
            sess = S.open_session("breakpoint", S.frames_from(S.current_frame()))
            ready.set()
            box["outcome"] = sess.wait()

        t = threading.Thread(target=run, daemon=True); t.start(); self.assertTrue(ready.wait(5))
        sess = S.current()
        r = sess.swap("pkg.mod.rate_for", NEW_RATE_FOR)
        self.assertIs(r["ok"], True, msg=r)
        self.assertEqual(mod.rate_for("ZZ"), 0.0)
        second_body = "def rate_for(region):\n    return RATES.get(region, 0.5)\n"
        r = sess.swap("pkg.mod.rate_for", second_body)
        self.assertIs(r["ok"], True, msg=r)
        self.assertEqual(mod.rate_for("ZZ"), 0.5)
        r = sess.persist("pkg.mod.rate_for", second_body)
        self.assertEqual(r["status"], "applied", msg=r)
        self.assertIn("RATES.get(region, 0.5)", src_file.read_text())
        sess.finish("continue"); t.join(5)

    def test_persist_twice_in_one_session_applies_the_second_fix_over_the_first(self):
        # Same tmp-root setup as test_persist_writes_through_the_heal_path.
        root = self.tmp_path / "proj"
        (root / "pkg").mkdir(parents=True)
        (root / "pkg" / "__init__.py").write_text("")
        src_file = root / "pkg" / "mod.py"
        shutil.copy(Path(target.__file__), src_file)
        self.chdir(root)
        self.syspath_prepend(str(root))
        self.delitem(sys.modules, "pkg.mod", raising=False)
        self.delitem(sys.modules, "pkg", raising=False)
        mod = importlib.import_module("pkg.mod")
        box, ready = {}, threading.Event()

        def run():
            sess = S.open_session("breakpoint", S.frames_from(S.current_frame()))
            ready.set()
            box["outcome"] = sess.wait()

        t = threading.Thread(target=run, daemon=True); t.start(); self.assertTrue(ready.wait(5))
        sess = S.current()
        r = sess.persist("pkg.mod.rate_for", NEW_RATE_FOR)
        self.assertEqual(r["status"], "applied", msg=r)
        second_body = "def rate_for(region):\n    return RATES.get(region, 0.5)\n"
        r = sess.persist("pkg.mod.rate_for", second_body)
        self.assertEqual(r["status"], "applied", msg=r)
        text = src_file.read_text()
        self.assertIn("RATES.get(region, 0.5)", text)
        self.assertNotIn("RATES.get(region, 0.0)", text)
        sess.finish("continue"); t.join(5)

    def test_persist_of_a_function_swapped_outside_the_session_is_an_explicit_skip(self):
        # Same tmp-root setup as test_persist_writes_through_the_heal_path.
        root = self.tmp_path / "proj"
        (root / "pkg").mkdir(parents=True)
        (root / "pkg" / "__init__.py").write_text("")
        src_file = root / "pkg" / "mod.py"
        shutil.copy(Path(target.__file__), src_file)
        self.chdir(root)
        self.syspath_prepend(str(root))
        self.delitem(sys.modules, "pkg.mod", raising=False)
        self.delitem(sys.modules, "pkg", raising=False)  # earlier tests' pkg.mod points at their own tmp root
        mod = importlib.import_module("pkg.mod")
        outside_store = PatchStore()
        outside_store.apply("pkg.mod", "rate_for", NEW_RATE_FOR)
        box, ready = {}, threading.Event()

        def run():
            sess = S.open_session("breakpoint", S.frames_from(S.current_frame()))
            ready.set()
            box["outcome"] = sess.wait()

        t = threading.Thread(target=run, daemon=True); t.start(); self.assertTrue(ready.wait(5))
        sess = S.current()
        r = sess.persist("pkg.mod.rate_for", NEW_RATE_FOR)
        self.assertEqual(r["status"], "skipped", msg=r)
        self.assertIn("outside this session", r["error"], msg=r)
        sess.finish("continue"); t.join(5)

    def test_bad_frame_index_is_a_json_error(self):
        t, box = _park_in_total()
        sess = S.current()
        for call in (
            lambda: sess.locals(5),
            lambda: sess.source(frame_index=5),
            lambda: sess.evaluate(5, "1"),
            lambda: sess.rerun(5),
        ):
            r = call()
            self.assertIs(r["ok"], False)
            self.assertIn("frame_index", r["error"])
            self.assertIn("out of range", r["error"])
        sess.finish("continue"); t.join(5)
