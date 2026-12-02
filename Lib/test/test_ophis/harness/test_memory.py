# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
from ophis.harness.memory import Memory

from test.test_ophis.support import OphisTestCase


class MemoryTests(OphisTestCase):
    def test_add_then_recall_returns_texts_most_recent_first(self):
        m = Memory()
        m.add("heal:foo", "fixed a NameError in foo")
        m.add("heal:bar", "fixed a TypeError in bar")
        self.assertEqual(m.recall(), ["fixed a TypeError in bar", "fixed a NameError in foo"])

    def test_recall_filters_by_substring(self):
        m = Memory()
        m.add("heal:foo", "NameError in foo")
        m.add("heal:bar", "TypeError in bar")
        self.assertEqual(m.recall("foo"), ["NameError in foo"])

    def test_recall_respects_limit(self):
        m = Memory()
        for i in range(5):
            m.add(f"k{i}", f"note {i}")
        self.assertEqual(len(m.recall(limit=2)), 2)

    def test_memory_is_bounded_to_max_notes(self):
        m = Memory(max_notes=3)
        for i in range(5):
            m.add(f"k{i}", f"note {i}")
        self.assertEqual(m.recall(limit=100), ["note 4", "note 3", "note 2"])
