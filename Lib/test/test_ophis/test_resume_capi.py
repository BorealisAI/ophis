# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Hardened resolve-hook contract for the Ophis CPython fork.

Other tests show that the basic hook (`sys._ophis_set_resolve_hook`) can repair
a failing LOAD_GLOBAL and that an unhooked fork is a faithful control. This
file pins down the *hardened* contract:

  - the hook is called as ``hook(op_id, frame, operands, exception)`` where
    ``op_id`` is ``"load_global"`` here, ``frame`` is a real frame object for
    the failing frame (``f_code.co_qualname`` names the failing function and
    ``f_locals`` is the live locals at the fault point), ``operands`` is the
    tuple ``(name,)`` for a name/global miss, and ``exception`` is None at a
    name/global miss. The hook resolves by returning a 1-tuple ``(value,)``
    and declines by returning None
  - a hook that raises PROPAGATES its exception out of the failing call
    (replacing the would-be NameError), instead of being silently swallowed
  - the hook is stored per-interpreter (on PyInterpreterState): registering
    a hook in the main interpreter is invisible to a subinterpreter, and
    set/get/clear round-trips with clearing restoring stock behavior

Every test runs a small script in a subprocess *under the fork binary*
(resolved exactly like tests/test_fork_faithful_control.py: the gitignored
``<repo>/cpython`` signpost symlink, overridable via OPHIS_FORK_DIR /
OPHIS_FORK_PY) and skips gracefully when the fork isn't built.
"""

import json
import os
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

from test.test_ophis.support import OphisTestCase

FORK_PY = Path(os.environ.get("OPHIS_FORK_PY", sys.executable))

needs_fork = unittest.skipIf(
    not FORK_PY.exists(),
    f"fork interpreter not built at {FORK_PY} -- run Tools/ophis/build.sh "
    "(override the location with OPHIS_FORK_DIR or OPHIS_FORK_PY)",
)


def run_under_fork(script: str) -> subprocess.CompletedProcess:
    """Run a script in a fresh fork subprocess; return the completed process."""
    return subprocess.run(
        [str(FORK_PY), "-c", textwrap.dedent(script)],
        capture_output=True,
        text=True,
        errors="replace",  # a pydebug abort can emit non-UTF-8 heap bytes
        timeout=60,
    )


class ResumeCapiTests(OphisTestCase):
    @needs_fork
    def test_hook_receives_frame_with_qualname_and_locals(self):
        """hook(op_id, frame, operands, exception): frame.f_code.co_qualname is the
        failing function's qualname and frame.f_locals holds the frame's live
        locals at the fault; operands[-1] is the missing name."""
        result = run_under_fork(
            """
            import json, sys

            captured = {}

            def hook(op_id, frame, operands, exception):
                captured["name"] = operands[-1]
                captured["qualname"] = frame.f_code.co_qualname
                captured["locals"] = dict(frame.f_locals)
                return (40,)

            sys._ophis_set_resolve_hook(hook)

            def outer():
                def inner():
                    x = 10
                    label = "at-fault"
                    return missing_global_qux + x
                return inner()

            value = outer()
            sys._ophis_set_resolve_hook(None)

            print(json.dumps({
                "value": value,
                "name": captured["name"],
                "qualname": captured["qualname"],
                "local_x": captured["locals"].get("x"),
                "local_label": captured["locals"].get("label"),
            }))
            """
        )
        self.assertEqual(result.returncode, 0, f"stderr:\n{result.stderr}")
        data = json.loads(result.stdout)
        self.assertEqual(data["value"], 50)  # repair (40) + x (10): resume really happened
        self.assertEqual(data["name"], "missing_global_qux")
        self.assertEqual(data["qualname"], "outer.<locals>.inner")
        self.assertEqual(data["local_x"], 10)
        self.assertEqual(data["local_label"], "at-fault")

    @needs_fork
    def test_hook_exception_propagates_not_nameerror(self):
        """A hook that raises RuntimeError("boom") makes the failing call raise
        that RuntimeError -- not a NameError, and not a silent decline."""
        result = run_under_fork(
            """
            import sys

            def hook(op_id, frame, operands, exception):
                raise RuntimeError("boom")

            sys._ophis_set_resolve_hook(hook)

            def f():
                return missing_global_qux

            try:
                f()
            except RuntimeError as e:
                print("RUNTIME", e)
            except NameError as e:
                print("NAMEERROR", e)
            else:
                print("NOERROR")
            finally:
                sys._ophis_set_resolve_hook(None)

            # Interpreter must still be healthy afterwards: with the hook
            # cleared, the same miss is a stock NameError again.
            try:
                f()
            except NameError:
                print("STOCK-AFTER")
            """
        )
        self.assertEqual(result.returncode, 0, f"stderr:\n{result.stderr}")
        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], "RUNTIME boom")
        self.assertEqual(lines[1], "STOCK-AFTER")

    @needs_fork
    def test_set_get_clear_round_trip(self):
        """sys._ophis_set/get_resolve_hook round-trips; None clears; a cleared
        interpreter is stock (NameError); non-callables are rejected."""
        result = run_under_fork(
            """
            import sys

            assert sys._ophis_get_resolve_hook() is None

            def h(op_id, frame, operands, exception):
                return None

            sys._ophis_set_resolve_hook(h)
            assert sys._ophis_get_resolve_hook() is h

            sys._ophis_set_resolve_hook(None)
            assert sys._ophis_get_resolve_hook() is None

            try:
                sys._ophis_set_resolve_hook(42)
            except TypeError:
                pass
            else:
                raise AssertionError("non-callable accepted")
            assert sys._ophis_get_resolve_hook() is None

            try:
                missing_global_qux
            except NameError:
                print("OK")
            """
        )
        self.assertEqual(result.returncode, 0, f"stderr:\n{result.stderr}")
        self.assertEqual(result.stdout.strip(), "OK")

    @needs_fork
    def test_hook_storage_is_per_interpreter(self):
        """The hook lives on PyInterpreterState: a hook registered in the main
        interpreter is invisible to a subinterpreter (and vice versa)."""
        result = run_under_fork(
            """
            import sys, _interpreters

            def h(op_id, frame, operands, exception):
                return None

            sys._ophis_set_resolve_hook(h)

            interp = _interpreters.create()
            try:
                _interpreters.run_string(
                    interp,
                    "import sys\\n"
                    "print('SUB-SEES', sys._ophis_get_resolve_hook())\\n"
                    "sys._ophis_set_resolve_hook(lambda op_id, frame, operands, exception: None)\\n",
                )
            finally:
                _interpreters.destroy(interp)

            # The subinterpreter's registration must not have replaced ours.
            print("MAIN-KEEPS", sys._ophis_get_resolve_hook() is h)
            sys._ophis_set_resolve_hook(None)
            """
        )
        self.assertEqual(result.returncode, 0, f"stderr:\n{result.stderr}")
        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], "SUB-SEES None")
        self.assertEqual(lines[1], "MAIN-KEEPS True")
