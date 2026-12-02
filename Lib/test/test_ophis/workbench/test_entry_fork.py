# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Fork: a would-be-uncaught failure parks a failure session through the real
resolve hook; resolve continues the program, decline raises, caught failures
never park, and chain() falls through to a model handler."""
import sys
import unittest

from ophis.harness.apps.live_heal import make_handler as model_handler
from ophis.harness.model import ScriptedModel
from ophis.resolve import chain, using
from ophis.workbench import entry, session as S

from test.test_ophis.support import OphisTestCase
from test.test_ophis.workbench._client import Tool, ToolThread

needs_fork = unittest.skipIf(not hasattr(sys, "_ophis_set_resolve_hook"), "requires the Ophis fork")


class EntryForkTests(OphisTestCase):
    def setUp(self):
        super().setUp()
        S.close_current()
        self.addCleanup(S.close_current)
        sock = self.tmp_path / "wb.sock"
        self.setenv("OPHIS_WORKBENCH_SOCKET", str(sock))
        self.delenv("OPHIS_WORKBENCH_WAIT", raising=False)
        self.tool = Tool(sock)
        self.addCleanup(self.tool.close)

    def _tool_finishes(self, action, value=None):
        def script(conn):
            self.assertEqual(conn.hello["kind"], "failure")
            self.assertEqual(conn.result("status")["failure"]["op"], "subscript")
            return conn.result("finish", action=action, value=value)
        return ToolThread(self.tool, script)

    @needs_fork
    def test_uncaught_keyerror_parks_and_resolves(self):
        rates = {"US": 0.07}
        tt = self._tool_finishes("resolve", "0.0")
        with using(entry.make_handler(timeout=10, boundary=sys._getframe(0))):
            self.assertEqual(rates["APAC"], 0.0)
        tt.join()

    @needs_fork
    def test_decline_raises_the_original(self):
        tt = self._tool_finishes("decline")
        with using(entry.make_handler(timeout=10, boundary=sys._getframe(0))):
            with self.assertRaises(KeyError):
                {}["missing"]
        tt.join()

    @needs_fork
    def test_a_caught_failure_never_parks(self):
        with using(entry.make_handler(timeout=10, boundary=sys._getframe(0))):
            try:
                {}["missing"]
            except KeyError:
                pass
        self.assertIsNone(S.current())

    @needs_fork
    def test_chain_falls_through_to_the_model_on_decline(self):
        tt = self._tool_finishes("decline")
        handler = chain(entry.make_handler(timeout=10, boundary=sys._getframe(0)),
                        model_handler(ScriptedModel([], chat_reply="0.5"), boundary=sys._getframe(0)))
        with using(handler):
            self.assertEqual({"US": 1.0}["APAC"], 0.5)
        tt.join()

    @needs_fork
    def test_a_failure_with_nobody_listening_is_declined_and_chain_reaches_the_model(self):
        self.tool.close()
        handler = chain(entry.make_handler(timeout=10, boundary=sys._getframe(0)),
                        model_handler(ScriptedModel([], chat_reply="0.5"), boundary=sys._getframe(0)))
        with using(handler):
            self.assertEqual({"US": 1.0}["APAC"], 0.5)

    @needs_fork
    def test_hasattr_getattr_default_and_iteration_never_park(self):
        class C:
            @property
            def p(self):
                return self._missing

        class Seq:
            def __getitem__(self, i):
                return [1, 2, 3][i]

        parked = []

        class _Never:
            def wait(self):
                return ("decline",)

        def fake_open(kind, frames, failure=None, timeout=None):
            parked.append(failure.op)
            return _Never()

        original = S.open_session
        S.open_session = fake_open
        try:
            with using(entry.make_handler(wait="always", timeout=1, boundary=sys._getframe(0))):
                self.assertIs(hasattr(C(), "p"), False)
                self.assertEqual(getattr(C(), "p", "dflt"), "dflt")
                self.assertEqual(list(Seq()), [1, 2, 3])
        finally:
            S.open_session = original
        self.assertEqual(parked, [])
