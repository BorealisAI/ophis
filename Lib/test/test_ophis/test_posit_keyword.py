# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""The `posit` / `given` soft keywords.

The fork desugars the expression

    rate = posit "<intent>" given customer, history

at parse time into an ordinary call to the hidden builtin
``__ophis_posit__(intent, names, values[, contract])`` -- no new AST node,
no new opcode, mirroring how ``class`` desugars to ``__build_class__``. The
builtin captures the caller's frame, reads the per-interpreter volition
resolver registered via ``sys._ophis_set_volition_resolver(fn)`` (the
sibling of ``sys._ophis_set_resume_hook``), and calls
``resolver(intent, context, frame, contract)``. The ophis side registers a
bridge to the volition engine (`ophis.substrate.volition.install`), so a
posit resolves through the same brain -> code gate -> contract gate ->
provenance pipeline the V1 tests already pin down.

Pinned here:

  - `posit "<intent>" given <premises>` returns the brain's decided value,
    and the brain sees the intent + the named premises (VolitionPoint)
  - bare `posit "<intent>"` uses the ambient frame: synthesized code can
    reference the site's locals with no `given` clause at all
  - `posit` and `given` remain ordinary identifiers everywhere else --
    they are SOFT keywords (the match/case precedent)
  - with no resolver registered, a posit FAILS LOUD (RuntimeError) --
    unlike a resume decline, there is no value to fall back to
  - a target annotation (`rate: float = posit ...`) supplies the `contract`
    the engine enforces on the produced value

Every test runs a small script in a subprocess *under the fork binary*
(resolved exactly like tests/test_resume_sites.py: the gitignored
``<repo>/cpython`` signpost symlink, overridable via OPHIS_FORK_DIR /
OPHIS_FORK_PY) and skips gracefully when the fork isn't built. The scripts
import ``ophis`` via PYTHONPATH, so the real V1 engine -- not a mock of
it -- is what resolves each posit.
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


def run_under_fork(script: str, *, prelude: str = "") -> subprocess.CompletedProcess:
    """Run a script in a fresh fork subprocess with `ophis` importable.

    The script is dedented BEFORE the (already flush-left) prelude is
    prepended -- concatenating first would leave the body indented, and an
    8-space-indented body would silently parse as a continuation of the
    prelude's last method body instead of failing."""
    env = dict(os.environ)
    return subprocess.run(
        [str(FORK_PY), "-c", prelude + textwrap.dedent(script)],
        capture_output=True,
        text=True,
        errors="replace",  # a pydebug abort can emit non-UTF-8 heap bytes
        timeout=60,
        env=env,
    )


def payload(result: subprocess.CompletedProcess) -> dict:
    assert result.returncode == 0, (
        f"fork subprocess failed (rc={result.returncode})\n"
        f"stdout: {result.stdout}\nstderr: {result.stderr}"
    )
    return json.loads(result.stdout.strip().splitlines()[-1])


# A scripted brain + engine install, shared by the resolving tests. The brain
# pops the next code string off a fixed script and records every
# VolitionPoint it is shown -- the posit tests then assert on both the value
# that came back and what the brain saw.
BRAIN_PRELUDE = """\
import json, sys
from ophis.substrate import volition

class ScriptedBrain:
    name = "scripted"
    def __init__(self, codes):
        self.codes = list(codes)
        self.points = []
    def decide(self, point):
        self.points.append(point)
        return self.codes.pop(0)
"""


class PositKeywordTests(OphisTestCase):
    @needs_fork
    def test_posit_with_given_resolves_through_engine(self):
        """`rate = posit "..." given customer` returns the brain's decided value,
        and the brain saw the intent plus the named premise."""
        result = run_under_fork(
            prelude=BRAIN_PRELUDE,
            script="""
            brain = ScriptedBrain(["0.2"])
            volition.install(brain)

            customer = {"tier": "gold", "years": 7}
            rate = posit "a fair loyalty discount, in [0, 0.3]" given customer

            point = brain.points[0]
            print(json.dumps({
                "rate": rate,
                "intent": point.intent,
                "context_names": sorted(point.context),
                "qualname": point.qualname,
            }))
            """
        )
        data = payload(result)
        self.assertEqual(data["rate"], 0.2)
        self.assertEqual(data["intent"], "a fair loyalty discount, in [0, 0.3]")
        self.assertEqual(data["context_names"], ["customer"])
        self.assertEqual(data["qualname"], "<module>")

    @needs_fork
    def test_given_premises_are_named_in_the_eval_namespace(self):
        """The synthesized code can compute FROM the given premises by name --
        the premise rides into the eval namespace under its own identifier."""
        result = run_under_fork(
            prelude=BRAIN_PRELUDE,
            script="""
            brain = ScriptedBrain(["round(base * (1 + margin), 2)"])
            volition.install(brain)

            def price_it(base, margin):
                return posit "a price with margin applied" given base, margin

            print(json.dumps({"price": price_it(10.0, 0.15)}))
            """
        )
        self.assertEqual(payload(result)["price"], 11.5)

    @needs_fork
    def test_bare_posit_uses_ambient_frame(self):
        """No `given` clause: the synthesized code still sees the site's locals,
        because the engine builds its namespace from the captured frame."""
        result = run_under_fork(
            prelude=BRAIN_PRELUDE,
            script="""
            brain = ScriptedBrain(["flavor.upper()"])
            volition.install(brain)

            def pick():
                flavor = "vanilla"
                return posit "the flavor, shouted"

            got = pick()
            point = brain.points[0]
            print(json.dumps({
                "got": got,
                "context_names": sorted(point.context),
                "local_flavor": point.local_vars.get("flavor"),
                "qualname": point.qualname,
            }))
            """
        )
        data = payload(result)
        self.assertEqual(data["got"], "VANILLA")
        self.assertEqual(data["context_names"], [])  # no given clause -> empty context
        self.assertEqual(data["local_flavor"], "'vanilla'")
        self.assertEqual(data["qualname"], "pick")

    @needs_fork
    def test_posit_and_given_remain_ordinary_identifiers(self):
        """The critical soft-keyword property: unrelated code that uses `posit`
        and `given` as plain names still parses and runs exactly as on stock
        CPython."""
        result = run_under_fork(
            """
            import json

            posit = 6
            given = 5
            total = posit + given            # plain binary expression
            given, posit = posit, given      # tuple assignment both ways

            def f(given, posit=2):           # parameter names
                return given * posit

            class C:
                posit = "attr"               # class attribute
            squares = [posit for posit in range(3)]   # comprehension target
            kw = dict(given=1, posit=2)      # keyword-argument names
            given = lambda posit: posit + 1  # lambda parameter

            print(json.dumps({
                "total": total,
                "f": f(3),
                "attr": C.posit,
                "squares": squares,
                "kw": sorted(kw),
                "lam": given(4),
            }))
            """
        )
        data = payload(result)
        self.assertEqual(data["total"], 11)
        self.assertEqual(data["f"], 6)
        self.assertEqual(data["attr"], "attr")
        self.assertEqual(data["squares"], [0, 1, 2])
        self.assertEqual(data["kw"], ["given", "posit"])
        self.assertEqual(data["lam"], 5)

    @needs_fork
    def test_unresolved_posit_fails_loud(self):
        """With no brain (OPHIS_BRAIN=0) a posit fails loud -- the program asked for
        a value it has no way to get. A bare posit otherwise self-bootstraps the
        default brain (see tests/test_activation.py), so the loud failure now needs
        an explicitly empty brain rather than an unregistered resolver."""
        result = run_under_fork(
            """
            import os, json
            os.environ["OPHIS_BRAIN"] = "0"
            from ophis.substrate import volition
            try:
                x = posit "anything at all"
            except volition.VolitionError as e:
                print(json.dumps({"type": type(e).__name__, "msg": str(e)}))
            else:
                print(json.dumps({"type": "no-error", "msg": ""}))
            """
        )
        data = payload(result)
        self.assertIn("VolitionError", data["type"])
        self.assertIn("anything at all", data["msg"])

    @needs_fork
    def test_uninstall_clears_the_resolver(self):
        """volition.uninstall() deregisters the interpreter-level resolver, so a
        later posit fails loud again rather than hitting a stale engine."""
        result = run_under_fork(
            prelude=BRAIN_PRELUDE,
            script="""
            brain = ScriptedBrain(["1"])
            volition.install(brain)
            one = posit "the loneliest number"
            volition.uninstall()
            try:
                two = posit "one more"
            except RuntimeError as e:
                print(json.dumps({"one": one, "after": type(e).__name__}))
            else:
                print(json.dumps({"one": one, "after": "no-error"}))
            """
        )
        data = payload(result)
        self.assertEqual(data["one"], 1)
        self.assertEqual(data["after"], "RuntimeError")

    @needs_fork
    def test_annotation_supplies_contract(self):
        """`rate: float = posit ...` hands the annotation to the engine as the
        contract: a decided value of the wrong type is rejected and the brain is
        re-asked (bounded retries), and the brain sees contract=float."""
        result = run_under_fork(
            prelude=BRAIN_PRELUDE,
            script="""
            brain = ScriptedBrain(["'nope'", "0.25"])  # str fails float contract
            volition.install(brain)

            rate: float = posit "a fair discount rate"

            print(json.dumps({
                "rate": rate,
                "attempts": len(brain.points),
                "contract": getattr(brain.points[0].contract, "__name__", None),
            }))
            """
        )
        data = payload(result)
        self.assertEqual(data["contract"], "float")
        self.assertEqual(data["attempts"], 2)  # first value flunked the contract
        self.assertEqual(data["rate"], 0.25)

    @needs_fork
    def test_callable_annotation_contract_accepts_correctly_shaped_value(self):
        """`spring: Callable[[Hero], Hero] = posit ...` -- the motivating shape
        for typed-signature contracts: the annotation is a subscripted
        `typing.Callable`, not a plain type, and the engine must both accept a
        correctly-shaped callable AND actually be able to call it afterward."""
        result = run_under_fork(
            prelude=BRAIN_PRELUDE,
            script="""
            from dataclasses import dataclass
            from typing import Callable

            @dataclass
            class Hero:
                name: str
                hp: int

            brain = ScriptedBrain(["lambda h: Hero(h.name, h.hp - 3)"])
            volition.install(brain)

            spring: Callable[[Hero], Hero] = posit "a hazard effect"
            healed = spring(Hero("Rin", 10))

            print(json.dumps({
                "attempts": len(brain.points),
                "name": healed.name,
                "hp": healed.hp,
            }))
            """
        )
        data = payload(result)
        self.assertEqual(data["attempts"], 1)
        self.assertEqual(data["name"], "Rin")
        self.assertEqual(data["hp"], 7)

    @needs_fork
    def test_callable_annotation_contract_rejects_wrong_arity_and_reasks(self):
        """A `Callable[[Hero], Hero]` contract must reject a wrong-arity
        callable -- here a zero-arg lambda -- and re-ask, not silently accept
        the wrong shape."""
        result = run_under_fork(
            prelude=BRAIN_PRELUDE,
            script="""
            from dataclasses import dataclass
            from typing import Callable

            @dataclass
            class Hero:
                name: str
                hp: int

            brain = ScriptedBrain(["lambda: Hero('x', 1)", "lambda h: Hero(h.name, h.hp - 1)"])
            volition.install(brain)

            spring: Callable[[Hero], Hero] = posit "a hazard effect"
            healed = spring(Hero("Rin", 10))

            print(json.dumps({"attempts": len(brain.points), "hp": healed.hp}))
            """
        )
        data = payload(result)
        self.assertEqual(data["attempts"], 2)  # first (0-arg) attempt flunked the arity gate
        self.assertEqual(data["hp"], 9)

    @needs_fork
    def test_posit_provenance_records_the_code(self):
        """The end-to-end pipeline is the V1 engine, provenance included: the
        keyword path appends the same {intent, code, value} record a direct
        _resolve_volition call would."""
        result = run_under_fork(
            prelude=BRAIN_PRELUDE,
            script="""
            brain = ScriptedBrain(["2 + 2"])
            engine = volition.install(brain)
            four = posit "a small even number"
            rec = engine.provenance.records[0]
            print(json.dumps({
                "four": four,
                "code": rec.code,
                "value": rec.value,
                "intent": rec.intent,
            }))
            """
        )
        data = payload(result)
        self.assertEqual(data["four"], 4)
        self.assertEqual(data["code"], "2 + 2")
        self.assertEqual(data["value"], 4)
        self.assertEqual(data["intent"], "a small even number")
