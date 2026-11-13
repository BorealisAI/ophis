"""Task V3: static enumeration (`ophis/tools/posit_sites.py`) and sealed
mode (`ophis/substrate/volition.py`'s `VolitionEngine(sealed=...)` /
`OPHIS_SEALED`) -- the two internal-only powers (alongside V1/V2's frame
capture) that make up RQ4's evidence that a language keyword beats a library
call:

  1. **Statically enumerable.** Every `posit` desugars, at PARSE time, to the
     exact same `Call(func=Name("__ophis_posit__"))` shape -- so a walker
     can list ALL of them. A library-shaped "ask for a decision" call has no
     such fixed shape: it can be aliased or dispatched through a data
     structure, and a name-based static search misses it. Part 1 below
     proves both halves on one fixture.
  2. **Compiles out / sealable** (the `assert`/`-O` precedent). Part 2 below
     proves a sealed engine refuses every LIVE posit -- unless a pinned
     transcript (V1's replay mode) has the answer already -- and that this
     holds for the real `posit` keyword, not just the direct engine call.

Everything here runs under the fork: the walker needs the fork's `ast.parse`
to see posit's desugared shape at all (on stock Python, `posit` is a
SyntaxError), and the sealed-mode tests exercise the actual keyword so they
prove sealing holds for the path a real program uses -- not just the direct
`_resolve_volition` seam (that's covered, unsealed, by
tests/test_volition_engine.py). Harness copied from tests/test_posit_keyword.py:
resolved via the gitignored `<repo>/cpython` signpost symlink, overridable
via OPHIS_FORK_DIR / OPHIS_FORK_PY, and skips gracefully when the fork
isn't built.
"""

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

FORK_PY = Path(os.environ.get("OPHIS_FORK_PY", sys.executable))

needs_fork = pytest.mark.skipif(
    not FORK_PY.exists(),
    reason=(
        f"fork interpreter not built at {FORK_PY} -- run Tools/ophis/build.sh "
        "(override the location with OPHIS_FORK_DIR or OPHIS_FORK_PY)"
    ),
)


def run_under_fork(script: str, *, prelude: str = "") -> subprocess.CompletedProcess:
    """Run a script in a fresh fork subprocess with `ophis` importable.

    The script is dedented BEFORE the (already flush-left) prelude is
    prepended -- see tests/test_posit_keyword.py's identical helper for why
    (an indented body silently mis-parses as a continuation of the
    prelude's last statement otherwise)."""
    env = dict(os.environ)
    return subprocess.run(
        [str(FORK_PY), "-c", prelude + textwrap.dedent(script)],
        capture_output=True,
        text=True,
        errors="replace",  # a pydebug abort can emit non-UTF-8 heap bytes
        timeout=60,
        env=env,
    )


def payload(result: subprocess.CompletedProcess):
    assert result.returncode == 0, (
        f"fork subprocess failed (rc={result.returncode})\n"
        f"stdout: {result.stdout}\nstderr: {result.stderr}"
    )
    return json.loads(result.stdout.strip().splitlines()[-1])


# A scripted brain, shared by the resolving tests -- identical shape to
# tests/test_posit_keyword.py's BRAIN_PRELUDE.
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


# ===========================================================================
# Part 1: static enumeration
# ===========================================================================

# Three REAL posit sites (bare, `given`, and annotated-with-contract, across
# two scopes) plus a DECOY: a library-shaped "ask for a decision by intent"
# call that is functionally similar but expressed as an ordinary callable
# value -- aliased, then dispatched through a dict, so it presents no fixed
# syntactic marker. This is the RQ4 contrast this task exists to demonstrate.
FIXTURE_MODULE = '''
class Customer:
    tier = "gold"

customer = Customer()

def price(base):
    margin = posit "a fair margin" given customer
    return base + margin

total = posit "a total adjustment"

rate: float = posit "a discount rate" given customer, total

# --- decoy: a library-shaped "volition" call, NOT the posit keyword -------
# Same idea (ask something for a decision, by an intent string) but as an
# ordinary callable value -- which means it can be aliased and dispatched
# through a data structure, defeating a static search for a fixed call shape.
def _lib_ask(intent):
    return "faked:" + intent

ask = _lib_ask                 # alias: the call site no longer spells "_lib_ask"
dispatch = {"go": ask}         # hidden behind a dict lookup
decoy_result = dispatch["go"]("a hidden decision nobody can enumerate statically")
'''


@needs_fork
def test_walker_finds_every_real_posit_site_and_ignores_the_decoy():
    result = run_under_fork(f'''
        import ast, json
        from ophis.tools.posit_sites import find_posit_sites_in_source

        source = {FIXTURE_MODULE!r}
        sites = find_posit_sites_in_source(source)

        # The RQ4 contrast, made concrete: a walker over the SAME parsed
        # tree, but looking for what a library-based "ask" call would look
        # like (a call to a known name, or a known attribute) -- this is
        # what any static tool CAN do for a library API. It must miss the
        # decoy, because the decoy is invoked as dispatch["go"](...), a
        # Subscript call, not a Name/Attribute call to anything on the list.
        tree = ast.parse(source)
        naive_library_hits = [
            n for n in ast.walk(tree)
            if isinstance(n, ast.Call) and (
                (isinstance(n.func, ast.Name) and n.func.id in ("_lib_ask", "ask"))
                or (isinstance(n.func, ast.Attribute) and n.func.attr in ("given", "ask"))
            )
        ]

        print(json.dumps({{
            "sites": [
                {{
                    "lineno": s.lineno,
                    "intent": s.intent,
                    "intent_is_literal": s.intent_is_literal,
                    "has_given": s.has_given,
                    "given_names": list(s.given_names),
                    "has_contract": s.has_contract,
                    "qualname": s.qualname,
                }}
                for s in sites
            ],
            "naive_library_hits": len(naive_library_hits),
        }}))
    ''')
    data = payload(result)
    sites = data["sites"]

    assert len(sites) == 3, f"expected exactly 3 real posit sites, got {sites!r}"

    bare, given_only, annotated = sites  # already sorted by (lineno, col_offset)

    assert bare["intent"] == "a fair margin"
    assert bare["intent_is_literal"] is True
    assert bare["has_given"] is True
    assert bare["given_names"] == ["customer"]
    assert bare["has_contract"] is False
    assert bare["qualname"] == "price"

    assert given_only["intent"] == "a total adjustment"
    assert given_only["has_given"] is False
    assert given_only["given_names"] == []
    assert given_only["qualname"] == "<module>"

    assert annotated["intent"] == "a discount rate"
    assert annotated["has_given"] is True
    assert annotated["given_names"] == ["customer", "total"]
    assert annotated["has_contract"] is True  # the `rate: float` annotation
    assert annotated["qualname"] == "<module>"

    # Locations are distinct and increase with source order.
    linenos = [s["lineno"] for s in sites]
    assert linenos == sorted(linenos)
    assert len(set(linenos)) == 3

    # The decoy executes a functionally-equivalent "ask for a decision by
    # intent string" -- but it is NOT statically enumerable the way posit
    # is: a name/attribute-based static search (the best a library API
    # affords) finds zero hits for it.
    assert data["naive_library_hits"] == 0


@needs_fork
def test_walker_finds_nothing_in_a_posit_free_module():
    result = run_under_fork('''
        import json
        from ophis.tools.posit_sites import find_posit_sites_in_source
        sites = find_posit_sites_in_source("x = 1\\ny = x + 2\\n")
        print(json.dumps({"count": len(sites)}))
    ''')
    assert payload(result)["count"] == 0


# ===========================================================================
# Part 2: sealed mode
# ===========================================================================

@needs_fork
def test_unsealed_posit_resolves_normally():
    """Baseline/contrast: with no seal engaged, a posit resolves through the
    brain exactly as in tests/test_posit_keyword.py."""
    result = run_under_fork(
        prelude=BRAIN_PRELUDE,
        script="""
        brain = ScriptedBrain(["0.15"])
        volition.install(brain)  # sealed defaults to False (env unset)
        rate = posit "a discount"
        print(json.dumps({"rate": rate, "brain_calls": len(brain.points)}))
        """,
    )
    data = payload(result)
    assert data["rate"] == 0.15
    assert data["brain_calls"] == 1


@needs_fork
def test_sealed_engine_rejects_unresolved_posit_without_calling_brain():
    """`install(..., sealed=True)`: a live posit raises SealedVolitionError
    immediately -- the brain is never even attempted."""
    result = run_under_fork(
        prelude=BRAIN_PRELUDE,
        script="""
        from ophis.substrate.volition import SealedVolitionError

        class ExplodingBrain:
            name = "exploding"
            def decide(self, point):
                raise AssertionError("brain must not be called under seal")

        volition.install(ExplodingBrain(), sealed=True)
        try:
            x = posit "anything at all"
        except SealedVolitionError as e:
            print(json.dumps({"type": type(e).__name__, "msg": str(e)}))
        else:
            print(json.dumps({"type": "no-error", "msg": ""}))
        """,
    )
    data = payload(result)
    assert data["type"] == "SealedVolitionError"
    assert "sealed" in data["msg"].lower()
    assert "anything at all" in data["msg"]


@needs_fork
def test_sealed_error_is_a_volition_error():
    """SealedVolitionError is a VolitionError -- code that already catches
    VolitionError around a posit keeps working under a seal."""
    result = run_under_fork(
        prelude=BRAIN_PRELUDE,
        script="""
        from ophis.substrate.volition import VolitionError

        class ExplodingBrain:
            name = "exploding"
            def decide(self, point):
                raise AssertionError("brain must not be called under seal")

        volition.install(ExplodingBrain(), sealed=True)
        try:
            x = posit "anything at all"
            caught = False
        except VolitionError:
            caught = True
        print(json.dumps({"caught": caught}))
        """,
    )
    assert payload(result)["caught"] is True


@needs_fork
def test_sealed_via_env_var_also_forbids_live_posit():
    """The `-O`/`PYTHONOPTIMIZE` precedent: OPHIS_SEALED=1 in the
    environment seals the engine at install() time with no code change."""
    result = run_under_fork(
        prelude=BRAIN_PRELUDE,
        script="""
        import os
        os.environ["OPHIS_SEALED"] = "1"
        from ophis.substrate.volition import SealedVolitionError

        class ExplodingBrain:
            name = "exploding"
            def decide(self, point):
                raise AssertionError("brain must not be called under seal")

        volition.install(ExplodingBrain())  # sealed=None -> reads the env var
        try:
            x = posit "anything at all"
            ok = False
        except SealedVolitionError:
            ok = True
        print(json.dumps({"ok": ok}))
        """,
    )
    assert payload(result)["ok"] is True


@needs_fork
def test_sealed_with_pinned_transcript_still_replays():
    """Sealed + a replay ProvenanceLog with a matching record: the pinned
    value comes back and the brain is never called -- "freezes to a pinned
    transcript" rather than merely rejecting."""
    result = run_under_fork(
        prelude=BRAIN_PRELUDE,
        script="""
        from ophis.substrate.provenance import ProvenanceLog, ProvenanceRecord

        class ExplodingBrain:
            name = "exploding"
            def decide(self, point):
                raise AssertionError("brain must not be called under seal")

        record = ProvenanceRecord(
            intent="a pinned discount",
            qualname="<module>",
            context={},
            code="0.33",
            value=0.33,
            model="scripted",
            timestamp=0.0,
        )
        log = ProvenanceLog(records=[record], replay=True)
        volition.install(ExplodingBrain(), provenance=log, sealed=True)

        rate = posit "a pinned discount"
        print(json.dumps({"rate": rate}))
        """,
    )
    assert payload(result)["rate"] == 0.33


@needs_fork
def test_sealed_replay_miss_still_raises_sealed_error():
    """Sealed + replay mode but no matching pinned record: still rejected
    (SealedVolitionError specifically, not a fall-through to the brain)."""
    result = run_under_fork(
        prelude=BRAIN_PRELUDE,
        script="""
        from ophis.substrate.provenance import ProvenanceLog
        from ophis.substrate.volition import SealedVolitionError

        class ExplodingBrain:
            name = "exploding"
            def decide(self, point):
                raise AssertionError("brain must not be called under seal")

        log = ProvenanceLog(records=[], replay=True)  # nothing pinned
        volition.install(ExplodingBrain(), provenance=log, sealed=True)
        try:
            x = posit "nothing pinned for this"
            ok = False
        except SealedVolitionError:
            ok = True
        print(json.dumps({"ok": ok}))
        """,
    )
    assert payload(result)["ok"] is True
