# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
import json

from ophis.heal import review
from ophis.heal.review import backup_chain, diff_timeline, find_healed_files, keep, revert
from ophis.heal.source_edit import rotate_backups

from test.support import captured_stdout
from test.test_ophis.support import OphisTestCase


def _versioned_file(tmp_path):
    f = tmp_path / "m.py"
    f.write_text("v1\n"); rotate_backups(f)   # .brk = v1
    f.write_text("v2\n"); rotate_backups(f)   # .brk = v2, .brk.1 = v1
    f.write_text("v3\n")                        # current
    return f


class ReviewTests(OphisTestCase):
    def test_backup_chain_lists_newest_prior_first(self):
        f = _versioned_file(self.tmp_path)
        names = [b.name for b in backup_chain(f)]
        self.assertEqual(names, ["m.py.brk", "m.py.brk.1"])

    def test_find_healed_files_finds_files_with_a_backup(self):
        f = _versioned_file(self.tmp_path)
        self.assertEqual(find_healed_files(self.tmp_path), [f])

    def test_diff_timeline_has_one_diff_per_heal(self):
        f = _versioned_file(self.tmp_path)
        diffs = diff_timeline(f)
        self.assertEqual(len(diffs), 2)                       # current<-.brk, .brk<-.brk.1
        self.assertIn("+v3", diffs[0])
        self.assertIn("-v2", diffs[0])
        self.assertIn("+v2", diffs[1])
        self.assertIn("-v1", diffs[1])

    def test_keep_removes_the_backup_chain(self):
        f = _versioned_file(self.tmp_path)
        keep(f)
        self.assertEqual(backup_chain(f), [])
        self.assertEqual(f.read_text(), "v3\n")               # file itself is untouched

    def test_revert_undoes_latest_and_shifts_chain_up(self):
        f = _versioned_file(self.tmp_path)
        revert(f)                                     # undo v3 -> v2
        self.assertEqual(f.read_text(), "v2\n")
        self.assertEqual([b.name for b in backup_chain(f)], ["m.py.brk"])  # .brk.1 shifted to .brk
        revert(f)                                     # undo v2 -> v1
        self.assertEqual(f.read_text(), "v1\n")
        self.assertEqual(backup_chain(f), [])

    def test_proposals_command_prints_each_proposed_diff(self):
        log = self.tmp_path / ".ophis" / "heals.jsonl"
        log.parent.mkdir()
        log.write_text(json.dumps({"status": "proposed", "qualname": "f", "module": "m",
                                   "exc_type": "KeyError", "exc_message": "'x'", "diff": "+new\n-old\n"}) + "\n"
                       + json.dumps({"status": "applied", "qualname": "g", "module": "m", "diff": "+applied\n"}) + "\n")
        with captured_stdout() as out:
            review.main(["proposals", "--root", str(self.tmp_path)])
        out = out.getvalue()
        self.assertIn("f", out)
        self.assertIn("+new", out)
        self.assertNotIn("+applied", out)
