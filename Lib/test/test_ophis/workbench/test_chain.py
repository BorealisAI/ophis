# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""resolve.chain: the workbench handler runs ahead of the model handler and a
decline falls through. Pure Python; the fork test exercises it via the hook."""
from ophis.resolve import FailureContext, Resolve, chain

from test.test_ophis.support import OphisTestCase


def _ctx():
    return FailureContext(op="subscript", frame=None, operands=({}, "k"), exception=KeyError("k"))


class ChainTests(OphisTestCase):

    def test_first_resolve_wins(self):
        calls = []
        h = chain(lambda c: (calls.append("a"), Resolve(1))[1], lambda c: (calls.append("b"), Resolve(2))[1])
        out = h(_ctx())
        self.assertIsInstance(out, Resolve)
        self.assertEqual(out.value, 1)
        self.assertEqual(calls, ["a"])

    def test_decline_falls_through(self):
        h = chain(lambda c: None, lambda c: Resolve("second"))
        self.assertEqual(h(_ctx()).value, "second")

    def test_all_decline_is_decline(self):
        self.assertIsNone(chain(lambda c: None, lambda c: None)(_ctx()))

    def test_a_raising_handler_counts_as_decline(self):
        def boom(c):
            raise RuntimeError("handler bug")
        self.assertEqual(chain(boom, lambda c: Resolve(3))(_ctx()).value, 3)

    def test_none_handlers_are_skipped(self):
        self.assertEqual(chain(None, lambda c: Resolve(4))(_ctx()).value, 4)
