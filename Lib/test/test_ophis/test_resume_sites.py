# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Resolve-hook coverage of LOAD_NAME and LOAD_ATTR.

`test_resume_capi` pins the hook contract at LOAD_GLOBAL. This file pins down the
*widened* surface:

  - LOAD_NAME (bare name miss in module scope and class-body scope) fires
    the hook as ``hook(op_id, frame, operands, exception)`` with
    ``op_id == "load_name"``, ``operands == (name,)`` and ``exception is
    None`` -- same shape as LOAD_GLOBAL -- and resumes when the hook returns
    ``(value,)``; a decline (return None) is a stock NameError
  - LOAD_ATTR's plain attribute-load form (``x = obj.missing``) fires the
    hook with ``op_id == "load_attr"``, ``operands == (owner, name)`` -- the
    object whose attribute was missing rides along as ``operands[0]`` -- and
    ``exception`` set to the already-formed AttributeError; it resumes on
    ``(value,)``; a decline leaves the original AttributeError (with its
    ``.name``/``.obj`` context)
  - LOAD_ATTR's method-call form (``obj.missing()``, the oparg&1 variant
    that pushes two stack slots for CALL) is deliberately NOT hooked: it
    still raises AttributeError, the hook is never invoked, and the stack
    around the call site stays coherent (the surrounding arithmetic checks
    would break, and the pydebug build would abort, on any stack-effect
    mistake)

A single Python hook ``def hook(op_id, frame, operands, exception)`` serves
all three sites: the missing name is always ``operands[-1]``, and the owner
object is ``operands[0]`` only when ``op_id == "load_attr"`` (else there is
no owner).

Every test runs a small script in a subprocess *under the fork binary*
(resolved exactly like tests/test_resume_capi.py: the gitignored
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
    (
        f"fork interpreter not built at {FORK_PY} -- run Tools/ophis/build.sh "
        "(override the location with OPHIS_FORK_DIR or OPHIS_FORK_PY)"
    ),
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


class ResumeSitesTests(OphisTestCase):
    @needs_fork
    def test_load_name_module_scope_resumes(self):
        """A bare missing name at module top level (LOAD_NAME) resumes when the
        hook supplies a value; the hook sees the name-miss shape (no owner
        object, so operands is just (name,))."""
        result = run_under_fork(
            """
            import json, sys

            calls = []

            def hook(op_id, frame, operands, exception):
                obj = operands[0] if op_id == "load_attr" else None
                calls.append((operands[-1], obj is None))
                return (21,)

            sys._ophis_set_resolve_hook(hook)
            value = missing_module_name + missing_module_name
            sys._ophis_set_resolve_hook(None)

            print(json.dumps({"value": value, "calls": calls}))
            """
        )
        self.assertEqual(result.returncode, 0, f"stderr:\n{result.stderr}")
        data = json.loads(result.stdout)
        self.assertEqual(data["value"], 42)  # both LOAD_NAME misses repaired with 21
        self.assertEqual(data["calls"], [["missing_module_name", True]] * 2)

    @needs_fork
    def test_load_name_class_body_resumes(self):
        """A missing bare name inside a class body (LOAD_NAME under the class's
        frame) resumes; the frame passed to the hook is the class-body frame."""
        result = run_under_fork(
            """
            import json, sys

            captured = {}

            def hook(op_id, frame, operands, exception):
                obj = operands[0] if op_id == "load_attr" else None
                captured["name"] = operands[-1]
                captured["qualname"] = frame.f_code.co_qualname
                captured["obj_is_none"] = obj is None
                return ("supplied",)

            sys._ophis_set_resolve_hook(hook)

            class Widget:
                label = missing_class_body_name

            sys._ophis_set_resolve_hook(None)

            print(json.dumps({
                "label": Widget.label,
                "name": captured["name"],
                "qualname": captured["qualname"],
                "obj_is_none": captured["obj_is_none"],
            }))
            """
        )
        self.assertEqual(result.returncode, 0, f"stderr:\n{result.stderr}")
        data = json.loads(result.stdout)
        self.assertEqual(data["label"], "supplied")
        self.assertEqual(data["name"], "missing_class_body_name")
        self.assertEqual(data["qualname"], "Widget")
        self.assertIs(data["obj_is_none"], True)

    @needs_fork
    def test_load_name_decline_still_raises_nameerror(self):
        """A hook that declines (returns None) leaves the stock NameError."""
        result = run_under_fork(
            """
            import sys

            def hook(op_id, frame, operands, exception):
                return None

            sys._ophis_set_resolve_hook(hook)
            try:
                missing_module_name
            except NameError as e:
                print("NAMEERROR", e.name)
            else:
                print("NOERROR")
            finally:
                sys._ophis_set_resolve_hook(None)
            """
        )
        self.assertEqual(result.returncode, 0, f"stderr:\n{result.stderr}")
        self.assertEqual(result.stdout.strip(), "NAMEERROR missing_module_name")

    @needs_fork
    def test_load_attr_resumes_and_hook_receives_obj(self):
        """obj.missing_attr (plain LOAD_ATTR form) resumes when the hook supplies
        a value; the hook receives the owner object as operands[0]. The repaired
        value is used inside surrounding arithmetic, so exactly one value must
        have been pushed for the LOAD_ATTR."""
        result = run_under_fork(
            """
            import json, sys

            class Widget:
                pass

            w = Widget()
            w.real = 3
            captured = {}

            def hook(op_id, frame, operands, exception):
                obj = operands[0] if op_id == "load_attr" else None
                captured["name"] = operands[-1]
                captured["obj_is_w"] = obj is w
                captured["qualname"] = frame.f_code.co_qualname
                return (7,)

            sys._ophis_set_resolve_hook(hook)

            def compute(o):
                base = 100
                return base + o.missing_attr * 2 + o.real

            value = compute(w)
            sys._ophis_set_resolve_hook(None)

            print(json.dumps({
                "value": value,
                "name": captured["name"],
                "obj_is_w": captured["obj_is_w"],
                "qualname": captured["qualname"],
            }))
            """
        )
        self.assertEqual(result.returncode, 0, f"stderr:\n{result.stderr}")
        data = json.loads(result.stdout)
        self.assertEqual(data["value"], 117)  # 100 + 7*2 + 3: one value pushed, expression intact
        self.assertEqual(data["name"], "missing_attr")
        self.assertIs(data["obj_is_w"], True)
        self.assertEqual(data["qualname"], "compute")

    @needs_fork
    def test_load_attr_decline_still_raises_attributeerror(self):
        """A hook that declines leaves the original AttributeError -- including
        its .name/.obj did-you-mean context."""
        result = run_under_fork(
            """
            import json, sys

            class Widget:
                pass

            w = Widget()
            seen = []

            def hook(op_id, frame, operands, exception):
                obj = operands[0] if op_id == "load_attr" else None
                seen.append((operands[-1], obj is w))
                return None

            sys._ophis_set_resolve_hook(hook)
            try:
                w.missing_attr
            except AttributeError as e:
                outcome = {
                    "kind": "attrerror",
                    "name": e.name,
                    "obj_is_w": e.obj is w,
                }
            else:
                outcome = {"kind": "noerror"}
            finally:
                sys._ophis_set_resolve_hook(None)

            outcome["seen"] = seen
            print(json.dumps(outcome))
            """
        )
        self.assertEqual(result.returncode, 0, f"stderr:\n{result.stderr}")
        data = json.loads(result.stdout)
        self.assertEqual(data["kind"], "attrerror")
        self.assertEqual(data["name"], "missing_attr")
        self.assertIs(data["obj_is_w"], True)
        self.assertEqual(data["seen"], [["missing_attr", True]])

    @needs_fork
    def test_load_attr_method_call_form_not_hooked(self):
        """obj.missing_method() compiles to the oparg&1 LOAD_ATTR form (pushes
        two stack slots for CALL). That form is deliberately not hooked: the
        hook must never fire, the AttributeError must surface, and the
        surrounding stack must stay coherent -- the accumulator arithmetic
        below (and the pydebug build's stack assertions) would break if the
        hook pushed the wrong number of values there."""
        result = run_under_fork(
            """
            import json, sys

            class Widget:
                def real_method(self):
                    return 11

            w = Widget()
            calls = []

            def hook(op_id, frame, operands, exception):
                calls.append(operands[-1])
                return (lambda *a: "wrongly-hooked",)

            sys._ophis_set_resolve_hook(hook)

            def probe(o):
                acc = 5
                try:
                    acc = acc + o.missing_method(1, 2)
                    kind = "noerror"
                except AttributeError as e:
                    kind = "attrerror:" + e.name
                # Stack sanity after the failed method-call form: a real method
                # call and plain arithmetic must still work in this frame.
                acc = acc + o.real_method()
                return kind, acc

            kind, acc = probe(w)
            sys._ophis_set_resolve_hook(None)

            print(json.dumps({"kind": kind, "acc": acc, "calls": calls}))
            """
        )
        self.assertEqual(result.returncode, 0, f"stderr:\n{result.stderr}")
        data = json.loads(result.stdout)
        self.assertEqual(data["kind"], "attrerror:missing_method")
        self.assertEqual(data["acc"], 16)  # 5 untouched by the failed call, + 11
        self.assertEqual(data["calls"], [])  # hook never fired for the method-call form

    @needs_fork
    def test_load_attr_hook_exception_propagates(self):
        """A hook that raises at the LOAD_ATTR site propagates its exception
        (replacing the AttributeError), same contract as LOAD_GLOBAL."""
        result = run_under_fork(
            """
            import sys

            class Widget:
                pass

            w = Widget()

            def hook(op_id, frame, operands, exception):
                raise RuntimeError("attr-boom")

            sys._ophis_set_resolve_hook(hook)
            try:
                w.missing_attr
            except RuntimeError as e:
                print("RUNTIME", e)
            except AttributeError:
                print("ATTRERROR")
            finally:
                sys._ophis_set_resolve_hook(None)

            # Interpreter healthy afterwards: cleared hook -> stock AttributeError.
            try:
                w.missing_attr
            except AttributeError:
                print("STOCK-AFTER")
            """
        )
        self.assertEqual(result.returncode, 0, f"stderr:\n{result.stderr}")
        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], "RUNTIME attr-boom")
        self.assertEqual(lines[1], "STOCK-AFTER")
