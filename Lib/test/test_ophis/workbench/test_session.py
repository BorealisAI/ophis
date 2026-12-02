# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Session: the parked state machine and the read-only tools, exercised with a
real worker thread parked in a real frame. No MCP here."""
import threading
import time

from ophis.workbench import session as S

from test.test_ophis.support import OphisTestCase


def _park(kind="breakpoint", timeout=None, **locals_):
    """Park a worker thread inside `inner` (with the given locals) and return
    (thread, box). box['outcome'] holds what wait() returned."""
    box = {}
    ready = threading.Event()

    def inner(**kw):
        answer = 42
        items = {"US": 1, "CA": 2}
        sess = S.open_session(kind, S.frames_from(S.current_frame()), timeout=timeout)
        ready.set()
        box["outcome"] = sess.wait()
        box["after"] = answer

    t = threading.Thread(target=inner, kwargs=locals_, daemon=True)
    t.start()
    assert ready.wait(5)
    return t, box


class SessionTests(OphisTestCase):
    def setUp(self):
        super().setUp()
        S.close_current()
        self.addCleanup(S.close_current)

    def test_open_publishes_current_and_finish_releases(self):
        t, box = _park()
        sess = S.current()
        self.assertIsNotNone(sess)
        self.assertEqual(sess.kind, "breakpoint")
        r = sess.finish("continue")
        self.assertIs(r["ok"], True)
        t.join(5)
        self.assertFalse(t.is_alive())
        self.assertEqual(box["outcome"], ("continue",))
        self.assertIsNone(S.current())

    def test_status_and_frames_describe_the_parked_frame(self):
        t, box = _park()
        sess = S.current()
        st = sess.status()
        self.assertEqual(st["kind"], "breakpoint")
        self.assertTrue(st["frame"]["qualname"].endswith("inner"))
        self.assertTrue(st["frame"]["file"].endswith("test_session.py"))
        self.assertIsInstance(st["parked_seconds"], float)
        fr = sess.frames()
        self.assertTrue(fr[0]["qualname"].endswith("inner"))
        self.assertEqual(fr[0]["index"], 0)
        self.assertGreaterEqual(len(fr), 2)
        sess.finish("continue"); t.join(5)

    def test_locals_render_with_describe_value(self):
        t, box = _park()
        sess = S.current()
        loc = sess.locals(0)
        self.assertEqual(loc["answer"], "42")
        self.assertEqual(loc["items"], "{'US': 1, 'CA': 2}")
        sess.finish("continue"); t.join(5)

    def test_evaluate_runs_in_the_frame_and_reports_errors(self):
        t, box = _park()
        sess = S.current()
        self.assertEqual(sess.evaluate(0, "answer * 2"), {"ok": True, "value": "84"})
        r = sess.evaluate(0, "items['ZZ']")
        self.assertIs(r["ok"], False)
        self.assertIn("KeyError", r["error"])
        sess.finish("continue"); t.join(5)

    def test_source_by_frame_index(self):
        t, box = _park()
        sess = S.current()
        src = sess.source(frame_index=0)
        self.assertIn("def inner(", src["source"])
        self.assertTrue(src["file"].endswith("test_session.py"))
        sess.finish("continue"); t.join(5)

    def test_wrong_action_is_rejected_and_session_stays_open(self):
        t, box = _park()
        sess = S.current()
        r = sess.finish("resolve", "1")
        self.assertIs(r["ok"], False)
        self.assertIn("breakpoint", r["error"])
        self.assertIs(S.current(), sess)
        sess.finish("continue"); t.join(5)

    def test_failure_session_times_out_as_decline(self):
        t, box = _park(kind="failure", timeout=0.2)
        t.join(5)
        self.assertFalse(t.is_alive())
        self.assertEqual(box["outcome"], ("decline",))

    def test_failure_resolve_evaluates_the_value_in_the_frame(self):
        t, box = _park(kind="failure", timeout=30)
        sess = S.current()
        r = sess.finish("resolve", "answer + 1")
        self.assertIs(r["ok"], True)
        t.join(5)
        self.assertEqual(box["outcome"], ("resolve", 43))

    def test_second_session_waits_for_the_first(self):
        t1, b1 = _park()
        first = S.current()
        t2 = threading.Thread(target=lambda: _park_direct(), daemon=True)

        def _park_direct():
            sess = S.open_session("breakpoint", S.frames_from(S.current_frame()))
            b1["second"] = sess
            sess.wait()

        t2.start()
        time.sleep(0.2)
        self.assertIs(S.current(), first)
        self.assertNotIn("second", b1)
        first.finish("continue"); t1.join(5)
        deadline = time.time() + 5
        while "second" not in b1 and time.time() < deadline:
            time.sleep(0.01)
        self.assertIs(S.current(), b1["second"])
        b1["second"].finish("continue"); t2.join(5)
