# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
from ophis.events import ResumableFault, capture_exception

from test.test_ophis.support import OphisTestCase


def _inner():
    x = 41
    return x + None  # TypeError, innermost frame


def _outer():
    return _inner()


class EventsTests(OphisTestCase):
    def test_capture_innermost_app_frame(self):
        try:
            _outer()
        except TypeError as exc:
            event = capture_exception(exc, app_root="test_ophis")
        self.assertEqual(event.exc_type, "TypeError")
        self.assertEqual(event.frame.qualname, "_inner")
        self.assertIn("x = 41", event.frame.source)
        self.assertEqual(event.frame.local_vars["x"], "41")
        self.assertTrue(event.frame.module == "tests.test_events" or event.frame.module.endswith("test_events"))
        self.assertIn("TypeError", event.traceback_str)

    def test_capture_falls_back_when_no_frame_matches(self):
        try:
            _outer()
        except TypeError as exc:
            event = capture_exception(exc, app_root="no-such-path")
        self.assertEqual(event.exc_type, "TypeError")
        self.assertTrue(event.frame.qualname)  # something was still captured

    def test_resumable_fault_rejects_kind_obj_mismatch(self):
        with self.assertRaises(ValueError):
            ResumableFault(name="x", qualname="q", kind="attr", local_vars={}, obj=None)
        with self.assertRaises(ValueError):
            ResumableFault(name="x", qualname="q", kind="name", local_vars={}, obj=object())

    def test_resumable_fault_accepts_consistent_kind_obj(self):
        name_fault = ResumableFault(name="x", qualname="q", kind="name", local_vars={}, obj=None)
        self.assertEqual(name_fault.kind, "name")
        attr_fault = ResumableFault(name="x", qualname="q", kind="attr", local_vars={}, obj=object())
        self.assertEqual(attr_fault.kind, "attr")
