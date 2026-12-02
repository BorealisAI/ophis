# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
import json
from dataclasses import dataclass

from ophis.heal.persist import persist_heals, persist_source_fix, persisting

from test.test_ophis.support import OphisTestCase

_ORIGINAL_FN = "def price(x):\n    return x * rate\n"
_FIX = "def price(x):\n    rate = 0.1\n    return x * rate\n"


@dataclass
class _Frame:
    qualname: str
    module: str
    filename: str
    lineno: int
    source: str


@dataclass
class _Event:
    frame: _Frame
    exc_type: str = "NameError"
    exc_message: str = "name 'rate' is not defined"


@dataclass
class _Record:
    module: str
    qualname: str
    new_source: str
    applied: bool = True
    patch_id: int = 1
    old_code: object = None


class _Store:
    def __init__(self, records):
        self._records = records

    def history(self, qualname=None):
        return list(self._records)


@dataclass
class _Report:
    healed: bool
    events: list
    store: object


def _report(filename, new_source=_FIX, healed=True):
    frame = _Frame("price", "buggy", str(filename), 1, _ORIGINAL_FN)
    return _Report(healed=healed, events=[_Event(frame)],
                   store=_Store([_Record("buggy", "price", new_source)]))


class PersistTests(OphisTestCase):
    def test_off_by_default_is_ephemeral(self):
        f = self.tmp_path / "buggy.py"
        f.write_text(_ORIGINAL_FN)
        result = persist_heals(_report(f), root=self.tmp_path, enabled=False)
        self.assertEqual(f.read_text(), _ORIGINAL_FN)  # source untouched
        self.assertEqual(result.persisted, [])

    def test_full_healing_writes_fix_backup_and_log(self):
        f = self.tmp_path / "buggy.py"
        f.write_text(_ORIGINAL_FN)
        result = persist_heals(_report(f), root=self.tmp_path, enabled=True)
        self.assertEqual(result.persisted, ["price"])
        text = f.read_text()
        self.assertIn("rate = 0.1", text)
        self.assertIn("ophis-heal", text)
        self.assertEqual((self.tmp_path / "buggy.py.brk").read_text(), _ORIGINAL_FN)
        log = (self.tmp_path / ".ophis" / "heals.jsonl").read_text()
        self.assertIn('"status": "applied"', log)
        self.assertIn("price", log)

    def test_persisting_context_manager_enables_full_healing(self):
        f = self.tmp_path / "buggy.py"
        f.write_text(_ORIGINAL_FN)
        # no enabled= argument, so it reads the flag; the context manager turns it on
        with persisting():
            result = persist_heals(_report(f), root=self.tmp_path)
        self.assertEqual(result.persisted, ["price"])
        self.assertIn("rate = 0.1", f.read_text())

    def test_not_healed_persists_nothing(self):
        f = self.tmp_path / "buggy.py"
        f.write_text(_ORIGINAL_FN)
        result = persist_heals(_report(f, healed=False), root=self.tmp_path, enabled=True)
        self.assertEqual(f.read_text(), _ORIGINAL_FN)
        self.assertEqual(result.persisted, [])

    def test_file_outside_root_is_skipped(self):
        root = self.tmp_path / "app"
        root.mkdir()
        f = self.tmp_path / "buggy.py"  # outside root/app
        f.write_text(_ORIGINAL_FN)
        result = persist_heals(_report(f), root=root, enabled=True)
        self.assertEqual(result.skipped, ["price"])
        self.assertEqual(f.read_text(), _ORIGINAL_FN)

    def test_large_rewrite_is_held_not_written(self):
        f = self.tmp_path / "buggy.py"
        f.write_text(_ORIGINAL_FN)
        big_fix = "def price(x):\n" + "".join(f"    a{i} = {i}\n" for i in range(60)) + "    return x\n"
        result = persist_heals(_report(f, new_source=big_fix), root=self.tmp_path, enabled=True, max_diff_lines=40)
        self.assertEqual(result.held, ["price"])
        self.assertEqual(f.read_text(), _ORIGINAL_FN)  # held, not written

    def test_persist_source_fix_writes_backup_and_log(self):
        f = self.tmp_path / "buggy.py"
        f.write_text(_ORIGINAL_FN)
        fix = "def price(x):\n    rate = 0.1\n    return x * rate\n"
        status = persist_source_fix(str(f), "price", fix, orig_source=_ORIGINAL_FN,
                                    root=self.tmp_path, enabled=True)
        self.assertEqual(status, "applied")
        text = f.read_text()
        self.assertIn("rate = 0.1", text)
        self.assertIn("ophis-heal", text)
        self.assertEqual((self.tmp_path / "buggy.py.brk").read_text(), _ORIGINAL_FN)
        self.assertIn('"status": "applied"', (self.tmp_path / ".ophis" / "heals.jsonl").read_text())

    def test_persist_source_fix_off_by_default(self):
        f = self.tmp_path / "buggy.py"
        f.write_text(_ORIGINAL_FN)
        self.assertEqual(
            persist_source_fix(str(f), "price", "def price(x):\n    return 1\n",
                               orig_source=_ORIGINAL_FN, root=self.tmp_path, enabled=False),
            "off",
        )
        self.assertEqual(f.read_text(), _ORIGINAL_FN)

    def test_persist_source_fix_holds_large_rewrite(self):
        f = self.tmp_path / "buggy.py"
        f.write_text(_ORIGINAL_FN)
        big = "def price(x):\n" + "".join(f"    a{i} = {i}\n" for i in range(60)) + "    return x\n"
        self.assertEqual(
            persist_source_fix(str(f), "price", big, orig_source=_ORIGINAL_FN,
                               root=self.tmp_path, enabled=True, max_diff_lines=40),
            "held",
        )
        self.assertEqual(f.read_text(), _ORIGINAL_FN)

    def test_persist_source_fix_propose_logs_a_diff_and_leaves_the_file_alone(self):
        src = self.tmp_path / "m.py"
        src.write_text("def f(x):\n    return x\n")
        status = persist_source_fix(src, "f", "def f(x):\n    return x + 1\n", orig_source=src.read_text(),
                                    root=self.tmp_path, enabled=True, mode="propose")
        self.assertEqual(status, "proposed")
        self.assertEqual(src.read_text(), "def f(x):\n    return x\n")
        self.assertFalse((self.tmp_path / "m.py.brk").exists())
        entry = json.loads((self.tmp_path / ".ophis" / "heals.jsonl").read_text().splitlines()[-1])
        self.assertEqual(entry["status"], "proposed")
        self.assertIn("+    return x + 1", entry["diff"])


    def test_persist_source_fix_holds_when_the_source_changed_since_capture(self):
        f = self.tmp_path / "buggy.py"
        human = "def price(x):\n    return x * 0.2  # human edit\n"
        f.write_text(human)
        status = persist_source_fix(str(f), "price", _FIX, orig_source=_ORIGINAL_FN,
                                    root=self.tmp_path, enabled=True)
        self.assertEqual(status, "held")
        self.assertEqual(f.read_text(), human)
        self.assertFalse((self.tmp_path / "buggy.py.brk").exists())
        entry = json.loads((self.tmp_path / ".ophis" / "heals.jsonl").read_text().splitlines()[-1])
        self.assertEqual(entry["status"], "held")
        self.assertIn("changed since", entry["reason"])

    def test_persist_source_fix_does_not_propose_against_changed_source(self):
        f = self.tmp_path / "buggy.py"
        human = "def price(x):\n    return x * 0.2  # human edit\n"
        f.write_text(human)
        status = persist_source_fix(str(f), "price", _FIX, orig_source=_ORIGINAL_FN,
                                    root=self.tmp_path, enabled=True, mode="propose")
        self.assertEqual(status, "held")

    def test_persist_heals_holds_when_the_source_changed_since_capture(self):
        f = self.tmp_path / "buggy.py"
        human = "def price(x):\n    return x * 0.2  # human edit\n"
        f.write_text(human)
        result = persist_heals(_report(f), root=self.tmp_path, enabled=True)
        self.assertEqual(result.held, ["price"])
        self.assertEqual(result.persisted, [])
        self.assertEqual(f.read_text(), human)
        self.assertFalse((self.tmp_path / "buggy.py.brk").exists())

    def test_persist_source_fix_refuses_a_method_and_leaves_a_same_named_function_alone(self):
        f = self.tmp_path / "buggy.py"
        original = "def f():\n    return 'top-level'\n\nclass C:\n    def f(self):\n        return 'method'\n"
        f.write_text(original)
        status = persist_source_fix(str(f), "C.f", "def f(self):\n    return 'replacement'\n",
                                    orig_source="    def f(self):\n        return 'method'\n",
                                    root=self.tmp_path, enabled=True)
        self.assertEqual(status, "failed")
        self.assertEqual(f.read_text(), original)
        self.assertFalse((self.tmp_path / "buggy.py.brk").exists())


    def test_a_second_fix_to_a_function_this_process_already_persisted_is_applied(self):
        f = self.tmp_path / "buggy.py"
        f.write_text(_ORIGINAL_FN)
        self.assertEqual(persist_source_fix(str(f), "price", _FIX, orig_source=_ORIGINAL_FN,
                                            root=self.tmp_path, enabled=True), "applied")
        second = "def price(x):\n    rate = 0.2\n    return x * rate\n"
        self.assertEqual(persist_source_fix(str(f), "price", second, orig_source=_ORIGINAL_FN,
                                            root=self.tmp_path, enabled=True), "applied")
        self.assertIn("rate = 0.2", f.read_text())

    def test_a_human_edit_after_our_own_persist_is_still_held(self):
        f = self.tmp_path / "buggy.py"
        f.write_text(_ORIGINAL_FN)
        persist_source_fix(str(f), "price", _FIX, orig_source=_ORIGINAL_FN,
                           root=self.tmp_path, enabled=True)
        human = "def price(x):\n    return x * 0.3  # human edit\n"
        f.write_text(human)
        second = "def price(x):\n    rate = 0.2\n    return x * rate\n"
        self.assertEqual(persist_source_fix(str(f), "price", second, orig_source=_ORIGINAL_FN,
                                            root=self.tmp_path, enabled=True), "held")
        self.assertEqual(f.read_text(), human)


class DistributionGuardTests(OphisTestCase):
    """The standard library and installed packages are never rewritten, even
    when `root` contains them."""

    def test_recognises_the_standard_library(self):
        import json as stdlib_json
        import ophis
        from ophis.heal.persist import is_distribution_file
        self.assertTrue(is_distribution_file(stdlib_json.__file__))
        self.assertTrue(is_distribution_file(ophis.__file__))

    def test_recognises_a_site_packages_directory(self):
        from ophis.heal.persist import is_distribution_file
        pkg = self.tmp_path / ".venv" / "lib" / "python3.14" / "site-packages" / "dep"
        pkg.mkdir(parents=True)
        (pkg / "mod.py").write_text(_ORIGINAL_FN)
        self.assertTrue(is_distribution_file(pkg / "mod.py"))
        (self.tmp_path / "app.py").write_text(_ORIGINAL_FN)
        self.assertFalse(is_distribution_file(self.tmp_path / "app.py"))

    def test_installed_package_under_root_is_skipped(self):
        pkg = self.tmp_path / ".venv" / "lib" / "python3.14" / "site-packages"
        pkg.mkdir(parents=True)
        src = pkg / "buggy.py"
        src.write_text(_ORIGINAL_FN)
        result = persist_heals(_report(src), root=self.tmp_path, enabled=True)
        self.assertEqual(result.skipped, ["price"])
        self.assertEqual(src.read_text(), _ORIGINAL_FN)
        for mode in ("apply", "propose"):
            status = persist_source_fix(src, "price", _FIX, orig_source=_ORIGINAL_FN,
                                        root=self.tmp_path, enabled=True, mode=mode)
            self.assertEqual(status, "skipped")
        self.assertEqual(src.read_text(), _ORIGINAL_FN)
        self.assertFalse((pkg / "buggy.py.brk").exists())

    def test_standard_library_is_skipped_when_root_contains_it(self):
        import sysconfig
        from pathlib import Path
        from unittest import mock
        stdlib = self.tmp_path / "lib" / "python3.14"
        stdlib.mkdir(parents=True)
        src = stdlib / "buggy.py"
        src.write_text(_ORIGINAL_FN)
        with mock.patch("ophis.heal.persist._distribution_dirs",
                        return_value={stdlib.resolve()}):
            result = persist_heals(_report(src), root=self.tmp_path, enabled=True)
            status = persist_source_fix(src, "price", _FIX, orig_source=_ORIGINAL_FN,
                                        root=self.tmp_path, enabled=True)
        self.assertEqual(result.skipped, ["price"])
        self.assertEqual(status, "skipped")
        self.assertEqual(src.read_text(), _ORIGINAL_FN)
        # And for real: root "/" contains the interpreter's own library.
        real = Path(sysconfig.__file__)
        before = real.read_bytes()
        status = persist_source_fix(real, "get_path", "def get_path():\n    pass\n",
                                    orig_source="def get_path():\n    pass\n",
                                    root="/", enabled=True, log_path=self.tmp_path / "log.jsonl")
        self.assertEqual(status, "skipped")
        self.assertEqual(real.read_bytes(), before)
