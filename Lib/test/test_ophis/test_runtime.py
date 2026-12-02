# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
from ophis import runtime

from test.test_ophis.support import OphisTestCase


class RuntimeTests(OphisTestCase):
    def test_use_model_sets_the_runtime_model(self):
        sentinel = object()
        runtime.use_model(sentinel)
        try:
            self.assertIs(runtime.get_model(), sentinel)
        finally:
            runtime.reset_model()

    def test_flag_reads_env(self):
        self.setenv("OPHIS_THING", "1")
        self.assertIs(runtime.flag("THING"), True)
        self.setenv("OPHIS_THING", "off")
        self.assertIs(runtime.flag("THING"), False)
        self.delenv("OPHIS_THING", raising=False)
        self.assertIs(runtime.flag("THING"), False)
        self.assertIs(runtime.flag("THING", default=True), True)

    def test_overriding_wins_over_env_and_restores(self):
        self.setenv("OPHIS_THING", "0")
        self.assertIs(runtime.flag("THING"), False)
        with runtime.overriding("THING", True):
            self.assertIs(runtime.flag("THING"), True)
        self.assertIs(runtime.flag("THING"), False)  # restored after the block
