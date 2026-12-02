# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Startup activation of the Ophis switches (private).

The interpreter calls `activate()` once, from the main interpreter's
initialisation, after `site` has been imported (or at the same point under -S),
when any of the enabling switches in `sys._ophis_config` is on: OPHIS_SMART_ERRORS
/ -X ophis_smart_errors, OPHIS_LIVE_HEAL / -X ophis_live_heal, OPHIS_WORKBENCH /
-X ophis_workbench. It installs what those ask for and nothing else. A switch
that cannot be activated prints one line to standard error and the others still
run; nothing here may abort the interpreter's startup.

Smart errors install the excepthook (uncaught errors only). Live healing
installs a process-wide model-backed resolve handler that heals only a failure
that would otherwise go uncaught. The workbench installs its breakpoint hook and failure
handler; nothing listens until the process parks.
"""
import sys


def _say(text):
    # With no stderr, say nothing: print(file=None) would use stdout and put
    # the diagnostic into the program's output.
    if sys.stderr is not None:
        print(text, file=sys.stderr)


def _report(what, exc):
    _say(f"ophis: startup activation failed ({what}: {type(exc).__name__}: {exc})")


def activate():
    config = sys._ophis_config

    if config.smart_errors:
        try:
            from ophis.harness.apps.smart_errors import install_excepthook
            install_excepthook()          # the model loads lazily on the first uncaught error
        except Exception as e:
            _report("smart_errors", e)

    if config.live_heal:
        try:
            from ophis.harness.apps.live_heal import make_handler
            from ophis.resolve import set_handler
            set_handler(make_handler())   # lazy model; declines would-be-caught failures
        except Exception as e:
            _report("live_heal", e)

    if config.workbench:
        try:
            from ophis.workbench import enable
            enable()
        except Exception as e:
            # Left out of the build, or disabled by OPHIS_DISABLE_WORKBENCH.
            _say(f"ophis workbench: not started ({e})")
