# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# LICENSE file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""The volition engine: the shared seam behind the fork's `posit` keyword
(see `_keyword_resolver`) and this module's own tests.

`_resolve_volition(intent, frame, context, contract=None)` is the whole
public surface: build a `VolitionPoint` from the live frame + `given`
context, ask the installed brain to `decide` it (which may synthesize code --
a literal is the trivial case), gate the generated *code* (parse/sandbox) and
then the resulting *value* (against `contract`), append a provenance record
capturing the code, raise `sys.audit("ophis.posit", intent, code, value)`,
and return the value.

No cadence knob: every call is live -- the resolver always asks the brain
(unless the log is in replay mode). Caching a decision is the caller's job
via ordinary binding (`rate = posit ...`, then reuse `rate`); re-deciding
each time is the caller's job via placement (put the posit in a loop).
Reproducibility is the orthogonal record/replay mode on `ProvenanceLog` (see
`ophis/substrate/provenance.py`) -- the `random.seed` analogue.

Mirrors `ResumableSubstrate` (`ophis/substrate/interpreter.py`): a
module-level `install()`/`uninstall()` pair configures the brain the free
function `_resolve_volition` delegates to. Under the fork, `install` also
registers `_keyword_resolver` via `sys._ophis_set_volition_resolver`, so
a `posit` expression (which desugars to the hidden `__ophis_posit__`
builtin) resolves through this exact engine -- no brain plumbing at each
call site.

Unlike a resume decline (safe default: let the original error raise), a
`posit` that can't be resolved has nothing to fall back to -- the program
asked for a value it has no other way to get. So failure here is loud:
`VolitionError`, not a silent None.

**Sealed mode** (the "compiles out / sealable" property, the
`assert`/`-O` precedent): `install(..., sealed=True)` (or `OPHIS_SEALED=1`
in the environment) makes every posit refuse to call the brain at all --
`SealedVolitionError` instead, unless a replay `ProvenanceLog` has a pinned
record for that exact site, in which case it still replays. See
`SealedVolitionError`'s docstring for why gating this one engine seals every
posit site without touching the fork.

**"Ships with a brain" (the `breakpoint()` precedent):**
stock `breakpoint()` calls `sys.breakpointhook`, which by default imports
`pdb` lazily and drops into it -- no setup required -- but is fully
reconfigurable via `sys.breakpointhook` itself or the `PYTHONBREAKPOINT` env
var (`"0"` disables it; `module.attr` swaps in something else; read lazily,
not cached at import). This module mirrors that shape for `posit`:
`resolve_default_brain()` reads `OPHIS_BRAIN` (unset -> `LazyLocalBrain()`,
Ophis's pdb-equivalent "just works" default; `"0"` -> `None`, meaning "off";
`"module:callable"` -- colon-, not dot-separated, the entry-points
convention -- imports and calls a factory). `using(brain=None, ...)` is the
scoped override (the `sys.breakpointhook = ...` analogue, but exception-safe
and restorable).

Faithful to `breakpoint()`'s own laziness -- `PYTHONBREAKPOINT` is read only
when `breakpoint()` is CALLED, never at interpreter startup -- import time
only registers `_keyword_resolver` as the posit entry point (fork-only,
idempotent, builds nothing). Resolving `OPHIS_BRAIN` into an actual brain
and installing it is deferred to the FIRST posit that finds no engine
installed (`_keyword_resolver` calls `ensure_default_installed()` then,
not at import) -- so a malformed `OPHIS_BRAIN` fails loud at that first
`posit`, exactly like a bad `PYTHONBREAKPOINT` only misbehaves when
`breakpoint()` runs, never merely from importing a module that happens to
use it. This is also what keeps the DIRECT `_resolve_volition` seam's
existing contract intact on both stock AND fork: it still raises
`VolitionError` when nothing is installed, full stop -- the "ships with a
brain" default is a property of the `posit` KEYWORD path only. See each
function's docstring below for the details.

**On the code gate's real boundary (read before touching `_validate_code`):**
the gate blocks import syntax, a fixed list of dangerous builtin names, and
dunder-attribute access at the AST level -- but the eval namespace is built
from the live frame's `f_globals` (see `VolitionEngine.resolve`), and that is
INTENTIONAL: the brain must be able to reference whatever module-level names
the host module already has in scope (a `Room`/`Labyrinth` type to construct,
a helper function, an already-imported module) -- that's the feature, not a
leak. It also means synthesized code can call methods on any such object,
including `os.system(...)` if the host module happens to have `import os` at
module scope. This gate is NOT a security sandbox and does not claim to
contain a hostile actor; it exists to catch the mundane failure mode (a
model reaching for `eval`/`exec`/an import statement/dunder introspection
out of habit), not to make untrusted code safe to run. Containment against a
genuinely adversarial brain relies on the project's sacrificial-apps-only
rule (design doc: "the fork never leaves the lab"), not on this module.
"""
from __future__ import annotations

import ast
import builtins
import collections.abc
import copy
import importlib
import inspect
import os
import sys
import types
import typing
from contextlib import contextmanager
from types import FrameType, ModuleType

from ophis import runtime
from ophis.brains.base import Brain
from ophis.events import MAX_REPR, VolitionPoint
from ophis.introspect import describe_shape, describe_value
from ophis.substrate.gates import GateResult
from ophis.substrate.provenance import ProvenanceLog

# Names a posit's synthesized code may never reference by their obvious
# spelling -- catches the mundane cases (a model reaching for eval/exec, an
# import-by-another-name, introspecting the sandbox itself). This is a
# denylist on *names*, not a containment boundary: it does nothing about
# reaching the same capability through an object already in scope (e.g.
# calling a method on a module the host code imported) -- see the module
# docstring's "real boundary" note.
_FORBIDDEN_NAMES = frozenset({
    "eval", "exec", "compile", "__import__", "open", "input",
    "globals", "locals", "vars", "breakpoint", "exit", "quit",
})

# Builtins deliberately left reachable in synthesized code so it can do
# ordinary computation (len, sum, round, container construction, ...)
# without every posit having to be a bare literal. Not a security boundary
# either -- see the module docstring; `frame.f_globals` is merged into the
# same namespace and can carry far more capability than this list ever
# would.
_SAFE_BUILTINS = {
    name: getattr(builtins, name)
    for name in (
        "abs", "all", "any", "bool", "dict", "enumerate", "float", "int",
        "len", "list", "max", "min", "range", "round", "set", "sorted",
        "str", "sum", "tuple", "zip",
    )
    if hasattr(builtins, name)
}
# `__build_class__` is not a name synthesized code can ever reference
# directly -- no source-level `class` body contains a call to it. It's what
# the `class` STATEMENT itself compiles to (`LOAD_BUILD_CLASS` looks it up in
# `__builtins__` implicitly, exactly like `for`/`with` compile to opcodes,
# not ordinary name lookups). Needed only so a statement-block posit (Part B:
# a `class` def bound to `result`, see `_eval_code`) can define a class at
# all; it adds no capability beyond what `class` syntax already provides,
# and the dunder-attribute/forbidden-name gate checks in `_validate_code`
# still see and reject any *explicit* dunder reference in the code itself.
_SAFE_BUILTINS["__build_class__"] = builtins.__build_class__


class VolitionError(RuntimeError):
    """A `posit` could not be resolved after bounded retries. Fails loudly by
    design -- unlike a resumable fault's decline-to-let-it-raise default, a
    posit has no fallback value to fall back to."""


# Read at `install()` time (not import time) so a test/subprocess can set it
# before installing and have it take effect -- see `install(sealed=...)`.
SEALED_ENV_VAR = "OPHIS_SEALED"


class SealedVolitionError(VolitionError):
    """Raised instead of calling the brain when the engine is SEALED (the
    `assert`/`-O` precedent -- the "compiles out / sealable" property): a
    sealed build forbids all LIVE volition. Two ways to still resolve a
    posit under a seal: (a) pre-load a replay `ProvenanceLog` with a pinned
    transcript recorded by an earlier unsealed run -- a site with a matching
    record still replays, only unresolved sites raise; or (b) don't seal.

    Why this lives here (ophis-side), not in the fork: every posit --
    whether reached through the `posit` keyword's desugared
    `__ophis_posit__` call or the direct `_resolve_volition` seam -- routes
    through this module's single installed `VolitionEngine`. Gating *that*
    one choke point seals every site without touching a single C file: the
    keyword's only job is producing the Call node, and the engine
    is already the sole place all such calls arrive to be resolved. Combined
    with `ophis/tools/posit_sites.py` (which finds every one of those Call
    nodes statically), sealing here is exhaustively verifiable -- something
    a library-based `brain.ask(...)` sprinkled through a codebase can't
    offer, because you can't statically enumerate all of ITS call sites to
    check they're gated (see that module's docstring)."""


def _safe_repr(value: object) -> str:
    try:
        return repr(value)[:MAX_REPR]
    except Exception:
        return "<unreprable>"


def _safe_value(value: object) -> str:
    """The rendering a `given` value gets in the prompt: larger than the
    ambient-locals cap and structure-aware, with a visible marker when cut.
    A given value is the author's deliberate choice, so a silent 200-char
    fragment (which once hid a summary's `scores` from the model) is wrong."""
    try:
        return describe_value(value)
    except Exception:
        return "<unreprable>"


def _safe_shape(value: object) -> str:
    # Parity with _safe_repr: describe_shape is best-effort introspection and
    # should degrade to a placeholder on a pathological object rather than let
    # an exception escape resolve() while merely building the prompt snapshot.
    try:
        return describe_shape(value)
    except Exception:
        return "<unshapable>"


def _validate_code(code: str) -> tuple[GateResult, ast.AST | None]:
    """The code gate: parse -- as a single EXPRESSION first (`ast.Expression`,
    the historical/common case: a literal, a lambda, any value expression),
    and only when THAT fails with a SyntaxError, fall back to parsing as a
    STATEMENT BLOCK (`ast.Module`, exec mode: a `def`/`class`/assignments
    that ultimately bind a variable named `result` -- see `_eval_code` for
    how that binding is read back out). Whichever tree results, reject the
    same mundane escape attempts (imports, a forbidden name, dunder-attribute
    access, `.format`/`.format_map` -- the dunder-via-format-minilanguage
    bypass) over the WHOLE tree, including inside any `def`/`class` bodies
    (`ast.walk` recurses into them). Mirrors gates.py's syntax/shape/
    shadow-exec shape, adapted from "a patch defines a function" to "a posit
    computes a value". This is NOT airtight containment -- see the module
    docstring's "real boundary" note; it catches the obvious/habitual escape
    shapes, not a determined adversary. Widening the accepted code FORM
    (statements, `def`, `class`) does not widen what names/builtins are
    reachable -- see `_eval_code`'s docstring."""
    try:
        tree: ast.AST = ast.parse(code, mode="eval")
    except SyntaxError:
        try:
            tree = ast.parse(code, mode="exec")
        except SyntaxError as e:
            return GateResult(False, "syntax", str(e)), None

    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            return GateResult(False, "forbidden", "imports are not allowed in posited code"), None
        if isinstance(node, ast.Name) and node.id in _FORBIDDEN_NAMES:
            return GateResult(False, "forbidden", f"forbidden name: {node.id}"), None
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            return GateResult(False, "forbidden", f"forbidden dunder access: .{node.attr}"), None
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in ("format", "format_map")
        ):
            # `'{0.__class__}'.format(x)` / `'{0.__globals__}'.format(fn)`
            # reach dunder attributes through the format mini-language, not
            # an ast.Attribute node -- the dunder check above can't see it.
            return GateResult(
                False, "forbidden", f"forbidden call: .{node.func.attr}(...) can reach dunder attributes"
            ), None

    return GateResult(True), tree


def _isolated_namespace(namespace: dict) -> dict:
    """Best-effort deep copy of `namespace` so `_eval_code` runs candidate
    code against COPIES of whatever's in scope, never the live objects
    themselves -- resolving a posit (including a REJECTED, re-asked
    candidate) must not be able to mutate a live object the running program
    still holds a reference to. Called ONCE per `_eval_code` invocation --
    i.e. once per CANDIDATE -- and that single copy reused for the whole of
    that one candidate's eval/exec, including as any closure's
    `__globals__` (see the ISOLATION NOTE on `_eval_code`'s docstring); it
    is deliberately NOT shared across separate candidates in
    `VolitionEngine.resolve`'s retry loop, so a rejected candidate's
    mutations don't bleed into the copy the NEXT candidate sees either --
    each re-ask starts from the same pristine state the live objects were
    in when `resolve()` was first called, matching the reproduced bug's
    shape (a hazard posit re-asking after a rejected, HP-draining
    candidate; the accepted candidate must still see hp=10, not an
    already-drained copy).

    Copies value-by-value through ONE shared `copy.deepcopy` memo, so
    intra-namespace aliasing is preserved AMONG SUCCESSFULLY-COPIED values:
    two names bound to the same live object end up bound to the same single
    copy, not two independent copies that could drift apart. (A value that
    can't be copied and falls back to live -- see below -- is the one
    exception: an object reachable both as a top-level name and only through
    such a live fallback isn't reconciled, since the fallback keeps its live
    internals while the top-level name is isolated. That's the same
    best-effort limit as isolation itself, not the common case.) `deepcopy`
    treats classes and functions as
    ATOMIC -- returns them SHARED, not copied -- which is exactly what's
    wanted: a class like `Hero` stays IDENTICAL to the live class, so
    `isinstance(result, Hero)` and `Callable[[Hero], Hero]` contracts keep
    working and candidate code can still construct real instances of it.
    Mutable INSTANCES in scope (a `hero`, a dict, a list) DO get deep-copied,
    so any in-place mutation the candidate performs lands on the copy, never
    the live object.

    MODULES are NOT deep-copyable (`deepcopy(os)` raises "cannot pickle
    'module' object"), and a namespace built from a frame's `f_globals`
    always contains some (`__builtins__`, the module's own top-level
    imports). So a first pass pre-seeds every module that appears as a
    namespace VALUE into the memo mapped to ITSELF: that keeps modules
    shared (the desired outcome -- a module is stateless-enough scope, like
    a class) AND, crucially, lets any mutable instance that merely
    REFERENCES one of those modules still deep-copy cleanly (the recursion
    hits the memo and shares the module instead of trying to pickle it).
    Because a module an in-scope instance holds is virtually always itself
    imported into the frame's globals, and thus a top-level namespace value,
    this covers the realistic case. Without the pre-seed the whole copy of
    that instance would abort and it would be kept live/shared -- silently
    defeating isolation.

    Any value that still isn't deep-copyable (an open file, a lock, a
    socket, a `__deepcopy__` that fails -- or a module reachable ONLY
    through an instance attribute, never itself in scope) is caught per-key:
    keep the live reference for just that value and record it in the shared
    memo so other references to it resolve to the same shared original.
    That's a documented limit (isolation isn't guaranteed for that one
    value), not a crash -- it keeps one un-copyable object from defeating
    isolation for everything else.

    This makes resolution side-effect-free on in-memory LIVE objects,
    best-effort. It does not, and cannot, contain EXTERNAL side effects (a
    candidate writing to a file, a socket, ...) -- see the module
    docstring's "real boundary" note; that's the same habit-catcher, not
    airtight-sandbox, posture as the rest of this module."""
    memo: dict = {}
    # Pre-seed: modules can't be deep-copied, so map each to itself. This
    # both keeps them shared and lets instances that reference them copy
    # cleanly (deepcopy's recursion hits the memo instead of pickling).
    for value in namespace.values():
        if isinstance(value, ModuleType):
            memo[id(value)] = value

    isolated: dict = {}
    for key, value in namespace.items():
        try:
            isolated[key] = copy.deepcopy(value, memo)
        except Exception:
            # Un-copyable (a lock, socket, open file, a module reachable only
            # through this value, a `__deepcopy__` that fails): keep the live
            # reference and record it in the shared memo so any sibling that
            # also references this exact object stays bound to the same shared
            # original rather than re-failing. Isolation isn't guaranteed for
            # this value or anything reachable only through it (documented
            # best-effort limit). NB: the memo is deepcopy's own working dict
            # (it carries internal keep-alive bookkeeping), so it must be
            # passed straight through, never `dict()`-forked between keys --
            # a shallow-copied memo is not a valid deepcopy memo and corrupts
            # the next copy.
            memo[id(value)] = value
            isolated[key] = value
    return isolated


def _eval_code(code: str, namespace: dict) -> tuple[GateResult, object]:
    """Gate the code, then run it against the given namespace (built by the
    caller from the live frame + `given` context -- see the module
    docstring) with a small builtins allowlist. Any runtime failure --
    NameError for an out-of-scope reference, TypeError, whatever -- is a
    gate failure like any other, not an escaping exception.

    Two code FORMS, told apart by which way `_validate_code` parsed
    (`ast.Expression` vs `ast.Module` -- see its docstring):

      - a single EXPRESSION -- `eval()` it directly; the trivial case is a
        literal, but a `lambda` (a DEFERRED value, called later) works here
        too, same as before.
      - a STATEMENT BLOCK -- `exec()` it (statements, including `def`/
        `class`, are now allowed), then read the value back out of a
        variable named `result` that the block must have bound. Unbound
        `result` is a clear GATE FAILURE (not a raised exception), same
        uniform failure shape every other rejection here uses.

    SECURITY NOTE: accepting `exec` broadens the code FORM this function
    will run (statements, `def`, `class`) but NOT the reachable
    names/builtins -- both branches share the exact same `eval_globals`
    (namespace + `_SAFE_BUILTINS`) and the exact same `_validate_code` gate
    walks the WHOLE tree either way. This remains a habit-catcher, not
    airtight containment, exactly as documented in the module docstring's
    "real boundary" note and the project's sacrificial-apps-only rule --
    `exec` does not open any door `eval` didn't already leave open via
    `frame.f_globals`.

    ISOLATION NOTE: `eval_globals` is built from `_isolated_namespace(namespace)`
    (a best-effort DEEP copy), not the shallow `dict(namespace)` this used to
    be -- so candidate code that mutates an in-scope object in place (as
    opposed to merely reading it) mutates a copy, never the live object the
    running program still holds. This matters even for a candidate that
    ultimately gets REJECTED (fails the gate or the contract) and re-asked:
    without the deep copy, its mutation would already have landed on the
    live object before rejection was even decided. See
    `_isolated_namespace`'s docstring for the class-atomicity/per-key
    fallback details."""
    gate, tree = _validate_code(code)
    if not gate.passed:
        return gate, None

    # Suspend any installed resume hook for the duration of the eval below.
    # This eval executes ordinary LOAD_NAME/LOAD_GLOBAL bytecode like any
    # other code; if a ResumableSubstrate is ALSO installed (no shipped
    # experiment composes the two substrates, but Phase 3 might), an
    # unbound name in synthesized posit code would invoke the resume brain
    # and could be silently REPAIRED instead of gate-rejected here --
    # quietly changing this gate's semantics. Guarded by hasattr: the
    # engine's direct-call tests run on stock Python, which has no such
    # attribute at all.
    get_hook = getattr(sys, "_ophis_get_resolve_hook", None)
    set_hook = getattr(sys, "_ophis_set_resolve_hook", None)
    previous_hook = None
    if get_hook is not None and set_hook is not None:
        previous_hook = get_hook()
        set_hook(None)
    try:
        # A single globals dict, not globals=builtins-only + locals=namespace:
        # synthesized code can be a DEFERRED value (a function/lambda called
        # later, not just an immediate literal), and a function's free
        # variables resolve against its __globals__ at call time, not
        # against whatever dict eval() happened to use as locals here. Using
        # `namespace` as locals only would make LOAD_NAME lookups work
        # during THIS eval (name resolution checks locals too) while leaving
        # any synthesized closure's __globals__ pointed at the builtins-only
        # dict -- so calling it later raises NameError for any name it only
        # reached via `namespace`. Merging namespace into globals fixes that
        # without widening what's reachable: every name here was already
        # reachable as a local before this change (see the module docstring's
        # "real boundary" note) -- moving it to globals doesn't add anything
        # newly reachable at eval() time, it only makes the SAME names
        # reachable from a closure created here.
        # `_isolated_namespace`, not a plain `dict(namespace)`: a shallow
        # copy duplicates the name->object mapping but not the objects
        # themselves, so mutating code (`hero.hp -= 5`) would hit the SAME
        # live `hero` the running program holds -- including for a
        # candidate that ends up REJECTED below and re-asked, whose
        # mutation would otherwise still have landed. The isolated copy
        # (best-effort deep copy, see its docstring) makes resolution
        # side-effect-free on in-memory live objects while keeping classes
        # atomic/shared, so isinstance/Callable contracts and real
        # construction still work.
        eval_globals = _isolated_namespace(namespace)
        eval_globals["__builtins__"] = dict(_SAFE_BUILTINS)
        if isinstance(tree, ast.Expression):
            value = eval(  # noqa: S307 -- gated above; NOT a security sandbox, see module docstring
                compile(tree, "<ophis-posit>", "eval"),
                eval_globals,
            )
        else:
            # A single dict passed as both globals and locals (not a
            # separate locals dict): assignments land directly in
            # `eval_globals`, AND it's what any `def`/`class` defined here
            # closes over as `__globals__` -- the same reasoning as the
            # eval-mode merge above, just for exec.
            # The block's top-level names are stored THROUGH `_BoundNames`,
            # which writes them into `eval_globals` (so the paragraph above
            # still holds: one dict, and it is every def's `__globals__`)
            # and records which names the block itself bound. An ambient
            # `result` stays readable -- `result = result + 1` is ordinary
            # Python -- but a block that never assigns `result`, or skips
            # the assignment on the path taken, fails the gate below
            # instead of returning the caller's own `result`.
            ambient = eval_globals.get("result", _UNBOUND)
            names = _BoundNames(eval_globals)
            exec(  # noqa: S102 -- gated above; NOT a security sandbox, see module docstring
                compile(tree, "<ophis-posit>", "exec"),
                eval_globals,
                names,
            )
            # Bound at the top level, or rebound by a function the block
            # ran that declares `global result` (which stores straight into
            # the dict, so only the changed object shows it).
            bound = "result" in names.bound or (
                "result" in eval_globals and eval_globals["result"] is not ambient
            )
            if not bound:
                return GateResult(
                    False,
                    "sandbox-exec",
                    "statement block did not bind a variable named 'result'",
                ), None
            value = eval_globals["result"]
    except Exception as e:
        return GateResult(False, "sandbox-exec", f"{type(e).__name__}: {e}"), None
    finally:
        if set_hook is not None:
            set_hook(previous_hook)
    return GateResult(True), value


_UNBOUND = object()


class _BoundNames:
    """The locals mapping a statement block runs with. Reads and writes go
    to `namespace` (the block's globals), so the block behaves exactly as if
    it ran with that one dict; `bound` is the set of names the block's own
    top-level code stored and has not since deleted."""

    def __init__(self, namespace: dict) -> None:
        self._namespace = namespace
        self.bound: set[str] = set()

    def __getitem__(self, name):
        return self._namespace[name]

    def __setitem__(self, name, value) -> None:
        self._namespace[name] = value
        self.bound.add(name)

    def __delitem__(self, name) -> None:
        del self._namespace[name]
        self.bound.discard(name)


def _is_callable_annotation(contract: object) -> bool:
    """True for a subscripted `typing.Callable[[...], ...]` / bare
    `typing.Callable` -- and the `collections.abc.Callable[...]` twin --
    detected via `typing.get_origin`, which normalizes both spellings to the
    same `collections.abc.Callable` origin (verified: `typing.Callable`,
    subscripted or bare, always has this origin; a bare
    `collections.abc.Callable`, unsubscripted, has origin `None` -- but that
    case is already a plain `type` handled correctly by the isinstance
    branch in `_check_contract`, so it doesn't need to land here)."""
    return typing.get_origin(contract) is collections.abc.Callable


def _callable_annotation_arity_ok(value: object, contract: object) -> bool:
    """Best-effort arity gate for a `Callable[[argtypes], rettype]`
    contract: the number of TYPE-ANNOTATION argument slots must match how
    many required positional parameters `value` actually takes.

    - No arg info at all (bare `Callable`, or `Callable[..., X]`) -> any
      arity is fine, `callable(value)` alone (already checked by the
      caller) is enough.
    - `inspect.signature(value)` unavailable/unintrospectable (raises
      TypeError/ValueError -- some builtins, C callables, ...) -> fall back
      to just `callable(value)`, i.e. accept.
    - A REQUIRED keyword-only param (no default) -> reject outright: a
      positional-only call at the declared arity can't supply it and would
      raise `missing required keyword-only argument`.
    - Otherwise: bound the declared arity between the number of REQUIRED
      positional params (the minimum a call must supply) and the maximum a
      call can supply -- unbounded if there's a `*args`, otherwise the total
      positional slots (defaulted ones included, since a call may fill
      them). Accept iff `min <= declared <= max`. A `*args` raises the max
      to infinity but does NOT lower the min: `lambda a, b, *args` still
      needs 2, so a `Callable[[X], Y]` (arity 1) contract fails it, because
      a caller invoking it with the declared 1 arg would blow up on the
      missing `b`. That last guarantee -- a caller using the declared arity
      must not blow up -- is the whole point of the gate."""
    arg_types = typing.get_args(contract)[0] if typing.get_args(contract) else None
    if arg_types is None or arg_types is Ellipsis:
        return True
    expected_arity = len(arg_types)

    try:
        sig = inspect.signature(value)
    except (TypeError, ValueError):
        return True

    params = list(sig.parameters.values())
    # A required keyword-only param (no default) can't be filled by a
    # positional-only call at any arity -> the declared-arity call blows up
    # on the missing keyword -> fail the contract regardless of positionals.
    if any(
        p.kind is inspect.Parameter.KEYWORD_ONLY and p.default is inspect.Parameter.empty
        for p in params
    ):
        return False
    positional = [
        p
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    min_args = sum(1 for p in positional if p.default is inspect.Parameter.empty)
    has_varargs = any(p.kind is inspect.Parameter.VAR_POSITIONAL for p in params)
    max_args = float("inf") if has_varargs else len(positional)
    return min_args <= expected_arity <= max_args


def _check_generic(value: object, origin: object, args: tuple) -> bool:
    """Structural check for a subscripted annotation (`list[int]`,
    `dict[str, float]`, `tuple[int, ...]`, `int | None`, `Literal[...]`,
    `Annotated[T, ...]`). An origin not listed here is checked by
    `isinstance` against the origin alone, its arguments ignored."""
    if origin is typing.Union or origin is types.UnionType:
        return any(_check_contract(value, arg) for arg in args)
    if origin is typing.Literal:
        return any(type(value) is type(arg) and value == arg for arg in args)
    if origin is typing.Annotated:
        return _check_contract(value, args[0])
    if not isinstance(origin, type):
        return True  # nothing checkable; `_uncheckable` reports these first
    try:
        if not isinstance(value, origin):
            return False
    except TypeError:
        return True
    if not args:
        return True
    if origin is tuple:
        if len(args) == 2 and args[1] is Ellipsis:
            return all(_check_contract(item, args[0]) for item in value)
        if args == ((),):  # tuple[()]
            return len(value) == 0
        return len(value) == len(args) and all(
            _check_contract(item, arg) for item, arg in zip(value, args)
        )
    if origin in (list, set, frozenset, collections.deque) and len(args) == 1:
        return all(_check_contract(item, args[0]) for item in value)
    if origin in (dict, collections.defaultdict, collections.OrderedDict) and len(args) == 2:
        return all(
            _check_contract(k, args[0]) and _check_contract(v, args[1]) for k, v in value.items()
        )
    return True


_ELEMENT_CHECKED = (list, set, frozenset, tuple, dict, collections.deque,
                    collections.defaultdict, collections.OrderedDict)


def _uncheckable(contract) -> str | None:
    """Why no part of `contract` can be checked at run time, or None when it
    can be checked, even in part. A contract that would accept every value
    without looking at it is a mistake in the program, and is reported as one
    in place of being passed."""
    if contract is None or contract is typing.Any:
        return None
    if isinstance(contract, (str, typing.ForwardRef)):
        name = contract if isinstance(contract, str) else contract.__forward_arg__
        return (f"the annotation {name!r} is written as a string, which is not "
                "resolved; write the type itself")
    if isinstance(contract, typing.TypeVar):
        return f"{contract!r} is a type variable, which names no type to check"
    if _is_callable_annotation(contract):
        return None
    origin = typing.get_origin(contract)
    if origin is not None:
        args = typing.get_args(contract)
        if origin is typing.Literal:
            return None
        if origin is typing.Annotated:
            return _uncheckable(args[0])
        if origin is typing.Union or origin is types.UnionType or origin in _ELEMENT_CHECKED:
            for arg in args:
                if arg is Ellipsis or arg == ():
                    continue
                reason = _uncheckable(arg)
                if reason is not None:
                    return reason
            return None
        if not isinstance(origin, type):
            return f"{contract!r} has nothing that can be checked at run time"
        return None
    if isinstance(contract, type) or callable(contract):
        return None
    return f"{contract!r} is not a type, a typing form or a predicate"


def _check_contract(value: object, contract) -> bool:
    """Does `value` satisfy the annotation or predicate `contract`?

    - a plain type: `isinstance`. `float` also accepts an `int`, as in
      PEP 484; the value is returned as it is, unconverted. A `bool` is the
      exception: it satisfies `bool` and never `int` or `float`.
    - a union, `Optional`, `Literal`, `Annotated`, or a subscripted
      `list`/`set`/`frozenset`/`tuple`/`dict`: checked structurally, element
      by element (see `_check_generic`). An empty container satisfies it.
    - `Callable[[...], R]`: callable, with a compatible arity. Argument and
      return TYPES are not checked.
    - any other callable: a predicate, called with the value.
    - `Any`, or no contract: accepts.

    A contract that cannot be checked at all (a string annotation, a type
    variable) never gets here: `_uncheckable` names it and the engine raises
    before a brain is asked."""
    if contract is None:
        return True
    if contract is typing.Any:
        return True
    if isinstance(value, bool) and contract in (int, float):
        # A model that answers True where a number was asked has not answered.
        # Unlike PEP 484, a bool is not accepted as a number here.
        return False
    if _is_callable_annotation(contract):
        return callable(value) and _callable_annotation_arity_ok(value, contract)
    origin = typing.get_origin(contract)
    if origin is not None:
        return _check_generic(value, origin, typing.get_args(contract))
    if contract is float:
        # An int is an acceptable float, as it is to a type checker (PEP 484;
        # a model asked for a rate writes `1` as readily as `1.0`). The value
        # is not converted.
        return isinstance(value, (int, float))
    if isinstance(contract, type):
        return isinstance(value, contract)
    if callable(contract):
        try:
            return bool(contract(value))
        except Exception:
            return False
    return True  # not a type, not callable; `_uncheckable` reports these first


def _is_predicate(contract) -> bool:
    """Is `contract` the last case of `_check_contract`: a callable of the
    program's own, called with the value?"""
    return (contract is not None and contract is not typing.Any
            and not _is_callable_annotation(contract)
            and typing.get_origin(contract) is None
            and not isinstance(contract, type) and callable(contract))


def _contract_failure(value: object, contract) -> str | None:
    """None when `value` satisfies `contract` (as `_check_contract` judges
    it); otherwise why not, in words for the brain's next attempt. A predicate
    is called once, here, and what it raised is part of the reason: "the
    answer is wrong" teaches nothing, the error it caused does."""
    if _is_predicate(contract):
        try:
            accepted = bool(contract(value))
        except Exception as e:
            return f"the contract check raised {type(e).__name__}: {e}"
        return None if accepted else "the contract check returned false for it"
    if _check_contract(value, contract):
        return None
    from ophis.introspect import describe_contract
    return (f"its value, {_safe_repr(value)}, does not satisfy the contract: "
            f"{describe_contract(contract)}")


class VolitionEngine:
    """Holds the brain + provenance log a `_resolve_volition` call resolves
    against. Construct directly for explicit control, or go through the
    module-level `install()`/`_resolve_volition()` pair to match the bare
    free-function signature a future opcode calls."""

    def __init__(
        self,
        brain: Brain | None,
        provenance: ProvenanceLog | None = None,
        *,
        max_attempts: int = 3,
        sealed: bool = False,
    ) -> None:
        self.brain = brain
        self.provenance = provenance if provenance is not None else ProvenanceLog()
        self.max_attempts = max_attempts
        self.sealed = sealed

    def resolve(
        self,
        intent: str,
        frame: FrameType,
        context: list[tuple[str, object]],
        contract=None,
    ) -> object:
        qualname = frame.f_code.co_qualname
        reason = _uncheckable(contract)
        if reason is not None:
            # A mistake in the program, not a failed answer: say so at once,
            # in every mode, and without asking a brain.
            raise TypeError(
                f"posit {intent!r} at {qualname}: the contract cannot be checked: {reason}"
            )
        context_snapshot = {name: _safe_value(val) for name, val in context}

        if self.provenance.replay:
            record = self.provenance.next_replay(intent=intent, qualname=qualname)
            if record is None:
                if self.sealed:
                    raise SealedVolitionError(
                        f"sealed: posit {intent!r} at {qualname} has no pinned transcript "
                        "record to replay, and a sealed engine forbids falling back to a "
                        "live brain call"
                    )
                raise VolitionError(
                    f"replay mode: no recorded resolution for posit {intent!r} at {qualname}"
                )
            sys.audit("ophis.posit", intent, record.code, record.value)
            return record.value

        if self.sealed:
            # SEALED + not replaying at all: this is the minimal proof of
            # "compiles out" -- no attempt to reach the brain is made, not
            # even once. See SealedVolitionError's docstring for why this
            # single check is sufficient to seal every posit site.
            raise SealedVolitionError(
                f"sealed: posit {intent!r} at {qualname} requires live volition (a brain "
                "call), which this sealed engine forbids -- pin a transcript via a replay "
                f"ProvenanceLog, or install() without sealed=True / unset {SEALED_ENV_VAR}"
            )

        decide = getattr(self.brain, "decide", None)
        if decide is None:
            raise VolitionError(
                f"brain {getattr(self.brain, 'name', self.brain)!r} does not implement "
                f"decide() -- cannot resolve posit {intent!r} at {qualname}"
            )

        # Computed from the LIVE context values (still in hand here, unlike
        # inside VolitionPoint itself -- see its docstring) via
        # ophis/introspect.py: the artifacts' programmatic SHAPES (dataclass
        # fields, __init__/callable signatures), not their reprs.
        shapes_snapshot = {name: _safe_shape(val) for name, val in context}

        point = VolitionPoint(
            intent=intent,
            qualname=qualname,
            context=context_snapshot,
            local_vars={k: _safe_repr(v) for k, v in frame.f_locals.items()},
            contract=contract,
            shapes=shapes_snapshot,
        )

        namespace: dict = {}
        namespace.update(frame.f_globals)
        namespace.update(frame.f_locals)
        namespace.update(dict(context))

        # Optional hook: let an investigating brain inspect the live scope (the
        # real objects and their source) before it writes code. Duck-typed, so
        # ordinary brains are unaffected. See ophis/harness/apps/posit_brain.py.
        bind_scope = getattr(self.brain, "bind_scope", None)
        if bind_scope is not None:
            bind_scope(namespace, contract)
        try:
            reason = "brain declined"
            for _ in range(self.max_attempts):
                try:
                    code = decide(point)
                except Exception as e:
                    reason = f"brain crashed: {type(e).__name__}: {e}"
                    continue
                if not code:
                    reason = "brain declined"
                    continue

                # A refused answer is told to the next attempt (the code and
                # why), so that the brain is not asked the same question with
                # nothing new to go on. `reason` is for the error message.
                gate, value = _eval_code(code, namespace)
                if not gate.passed:
                    reason = f"{gate.gate} gate rejected code {code!r}: {gate.detail}"
                    point.rejections += ((code, f"the {gate.gate} check refused it: {gate.detail}"),)
                    continue
                why = _contract_failure(value, contract)
                if why is not None:
                    reason = f"value {value!r} failed contract for posit {intent!r}"
                    point.rejections += ((code, why),)
                    continue

                self.provenance.record(
                    intent=intent,
                    qualname=qualname,
                    context=context_snapshot,
                    code=code,
                    value=value,
                    model=getattr(self.brain, "name", "?"),
                )
                sys.audit("ophis.posit", intent, code, value)
                return value

            raise VolitionError(
                f"posit {intent!r} at {qualname} unresolved after {self.max_attempts} attempt(s): {reason}"
            )
        finally:
            unbind_scope = getattr(self.brain, "unbind_scope", None)
            if unbind_scope is not None:
                unbind_scope()


_default_engine: VolitionEngine | None = None


def _keyword_resolver(intent, context, frame, contract=None):
    """The bridge the fork's `posit` expression resolves through.

    Under the Ophis fork, `posit "<intent>" given a, b` desugars at parse
    time into `__ophis_posit__(intent, names, values[, contract])` (the
    `class` -> `__build_class__` precedent), and that hidden builtin calls
    the per-interpreter resolver registered via
    `sys._ophis_set_volition_resolver` as
    `resolver(intent, context, frame, contract)` with `context` a tuple of
    `(name, value)` pairs. This adapter is that resolver: it reorders into
    `_resolve_volition`'s signature so the keyword path and the direct-call
    path exercise the identical engine.

    This is also the ONLY place the "ships with a brain" default gets
    lazily installed: if nothing is installed yet, it calls
    `ensure_default_installed()` -- resolving `OPHIS_BRAIN` right here, at
    the first posit, not at module import time (see the module docstring's
    "Ships with a brain" section). The direct `_resolve_volition` seam below
    deliberately does NOT do this -- it keeps raising `VolitionError` when
    nothing is installed, on stock and fork alike."""
    if _default_engine is None:
        ensure_default_installed()
    return _resolve_volition(intent, frame, list(context), contract)


def install(
    brain: Brain | None,
    provenance: ProvenanceLog | None = None,
    *,
    max_attempts: int = 3,
    sealed: bool | None = None,
) -> VolitionEngine:
    """Configure the engine `_resolve_volition` delegates to, and -- when
    running under the Ophis fork -- register the interpreter-level resolver
    so `posit` expressions resolve through the same engine. On stock Python
    (no `sys._ophis_set_volition_resolver`) the registration is skipped and
    only the direct-call seam is live. Returns the engine so callers can
    inspect `.provenance` after resolving.

    `sealed=None` (the default) reads `OPHIS_SEALED` (or -X ophis_sealed;
    see `ophis.runtime.flag`) at install time -- the `-O`/`PYTHONOPTIMIZE` precedent, an
    external build-mode switch rather than a code change. Pass an explicit
    `True`/`False` to override the environment (e.g. from a test)."""
    global _default_engine
    if sealed is None:
        sealed = runtime.flag("SEALED")
    _default_engine = VolitionEngine(brain, provenance, max_attempts=max_attempts, sealed=sealed)
    set_resolver = getattr(sys, "_ophis_set_volition_resolver", None)
    if set_resolver is not None:
        set_resolver(_keyword_resolver)
    return _default_engine


def uninstall() -> None:
    global _default_engine
    _default_engine = None
    set_resolver = getattr(sys, "_ophis_set_volition_resolver", None)
    if set_resolver is not None:
        set_resolver(None)


def _resolve_volition(
    intent: str,
    frame: FrameType,
    context: list[tuple[str, object]],
    contract=None,
) -> object:
    """The engine seam both the (future) `posit` opcode and tests call.
    Requires `install(brain)` to have been called first."""
    if _default_engine is None:
        raise VolitionError(
            "no volition engine installed -- call ophis.substrate.volition.install(brain) first"
        )
    return _default_engine.resolve(intent, frame, context, contract)


# ---------------------------------------------------------------------------
# breakpoint()-style brain configuration (OPHIS_BRAIN)
#
# The pieces below are what make `posit` "ship with a brain" (no setup
# required under the fork) while staying fully configurable, modeled
# directly on `breakpoint()` / `sys.breakpointhook` / `PYTHONBREAKPOINT`. See
# the module docstring's "Ships with a brain" section for the shape.
# ---------------------------------------------------------------------------

# Read lazily, at resolve_default_brain() call time -- never cached at
# import -- exactly like PYTHONBREAKPOINT, so a test/subprocess can set it
# right before resolving and have it take effect.
BRAIN_ENV_VAR = "OPHIS_BRAIN"


class LazyLocalBrain:
    """The "ships with a brain" default: a `Brain` that defers building the
    real local-model brain (`LLMBrain(runtime.get_model())`, the one runtime
    model, Gemma-4-12B unless `OPHIS_MODEL` says otherwise)
    until its `decide()` (or any other Brain method) is actually called, then
    caches it. Mirrors `breakpoint()`'s default hook, which imports `pdb`
    lazily rather than at `sys` import time.

    Constructing (or merely importing) this class must never load a model --
    that is what lets `resolve_default_brain()` return one unconditionally
    whenever `OPHIS_BRAIN` is unset, and what lets `ensure_default_installed`
    call it at THIS MODULE's import time with no cost. `.name` stays
    `"lazy-local"` until the first real call loads the underlying brain, at
    which point it takes on that brain's `.name`.
    """

    name = "lazy-local"

    def __init__(self) -> None:
        self._brain: Brain | None = None

    def _ensure_loaded(self) -> Brain:
        if self._brain is None:
            # Deferred imports and construction: the heavy work (building the
            # runtime model, which loads GGUF weights) stays strictly behind
            # the first real decide() call. The default posit brain wraps the
            # one runtime model (ophis.runtime.get_model), so posit and the
            # harness share it.
            from ophis import runtime
            from ophis.brains.llm import LLMBrain

            self._brain = LLMBrain(runtime.get_model())
            self.name = self._brain.name
        return self._brain

    def decide(self, point):
        return self._ensure_loaded().decide(point)

    def observe(self, event):
        return self._ensure_loaded().observe(event)

    def observe_resumable(self, fault):
        return self._ensure_loaded().observe_resumable(fault)

    def narrate(self, context: str) -> str:
        return self._ensure_loaded().narrate(context)


def resolve_default_brain() -> Brain | None:
    """The `breakpoint()`-style resolver of `OPHIS_BRAIN`. Read lazily (at
    call time, never cached) -- the `PYTHONBREAKPOINT` precedent. Three
    cases, mirroring `PYTHONBREAKPOINT`'s own but adapted to Ophis's spec
    syntax:

      - unset / empty string -> `LazyLocalBrain()` (the ships-with-a-brain
        default; constructing it is cheap, see its docstring).
      - `"0"` -> `None`, meaning "off" (the `PYTHONBREAKPOINT=0` analogue).
        Callers (`using()`, `ensure_default_installed()`) turn that into a
        SEALED engine rather than silently doing nothing -- a posit with no
        brain to ask has nothing to fall back to, so the intended behavior
        is a loud, controlled error, not a no-op.
      - `"module:callable"` (colon-separated -- Ophis's own entry-points
        convention, deliberately NOT `PYTHONBREAKPOINT`'s dotted form, since
        a dotted spec can't distinguish a package boundary from an attribute
        access) -> `importlib.import_module(module)`, `getattr` the
        callable, and CALL it with no arguments; the result is the brain.

        This import + call is intentional and unsandboxed, exactly like
        `PYTHONBREAKPOINT` itself: whoever controls the environment already
        controls what code the process runs. It is not a new attack surface
        -- see the module docstring's "real boundary" note on `_validate_code`
        for the project's actual security posture. What IS guaranteed here
        is a *clear* failure: a malformed spec, an import/getattr failure,
        the factory raising, or a returned object with no `.decide` all
        raise `VolitionError` with a specific reason, never a bare
        `ImportError`/`AttributeError`/`TypeError` bubbling up unexplained.
    """
    spec = runtime.option("BRAIN", "")
    if not spec:
        return LazyLocalBrain()
    if spec == "0":
        return None

    module_name, sep, attr_name = spec.partition(":")
    if not sep or not module_name or not attr_name:
        raise VolitionError(
            f"{BRAIN_ENV_VAR}={spec!r} is malformed -- expected 'module:callable' "
            f"(colon-separated), '0' to disable, or unset for the default brain"
        )

    try:
        module = importlib.import_module(module_name)
    except Exception as e:
        raise VolitionError(
            f"{BRAIN_ENV_VAR}={spec!r}: could not import module {module_name!r}: "
            f"{type(e).__name__}: {e}"
        ) from e

    try:
        factory = getattr(module, attr_name)
    except AttributeError as e:
        raise VolitionError(
            f"{BRAIN_ENV_VAR}={spec!r}: module {module_name!r} has no attribute {attr_name!r}"
        ) from e

    try:
        brain = factory()
    except Exception as e:
        raise VolitionError(
            f"{BRAIN_ENV_VAR}={spec!r}: calling {attr_name}() raised {type(e).__name__}: {e}"
        ) from e

    if not hasattr(brain, "decide"):
        raise VolitionError(
            f"{BRAIN_ENV_VAR}={spec!r}: {attr_name}() returned {brain!r}, which has no "
            f".decide() -- not brain-like"
        )
    return brain


@contextmanager
def using(
    brain: Brain | None = None,
    *,
    provenance: ProvenanceLog | None = None,
    max_attempts: int = 3,
    sealed: bool | None = None,
):
    """Scoped runtime override -- the `with using(other_brain): ...` /
    `sys.breakpointhook = ...` analogue, but exception-safe and restorable.

    On enter: saves whatever is currently installed (both the module-level
    `_default_engine` AND, under the fork, the registered
    `_keyword_resolver` -- mirrors `ResumableSubstrate`'s save/restore of
    the previous resume hook in `ophis/substrate/interpreter.py`), then
    `install()`s `brain`. If `brain` is None, resolves it via
    `resolve_default_brain()`; if THAT resolves to `None` (`OPHIS_BRAIN=0`),
    installs a sealed engine instead of installing nothing, so a posit
    inside the block fails loud rather than silently finding no brain.

    On exit (`finally`, so an exception inside the block doesn't skip it):
    restores both the prior `_default_engine` and the prior fork resolver --
    composing cleanly with an outer `using()`/`install()`, not merely
    clearing to `None`.
    """
    global _default_engine

    get_resolver = getattr(sys, "_ophis_get_volition_resolver", None)
    previous_resolver = get_resolver() if get_resolver is not None else None
    previous_engine = _default_engine

    if brain is None:
        brain = resolve_default_brain()
        if brain is None:
            # OPHIS_BRAIN=0: seal rather than install nothing -- see
            # resolve_default_brain()'s docstring.
            sealed = True

    try:
        engine = install(brain, provenance, max_attempts=max_attempts, sealed=sealed)
        yield engine
    finally:
        _default_engine = previous_engine
        set_resolver = getattr(sys, "_ophis_set_volition_resolver", None)
        if set_resolver is not None:
            set_resolver(previous_resolver)


def ensure_default_installed() -> None:
    """Idempotent "ship with a brain" auto-install. NOT called at import
    time (see `_register_default_resolver` below for what import time
    actually does) -- called lazily, from `_keyword_resolver`, the first
    time a `posit` resolves with nothing installed. This is what actually
    makes a bare `posit`, with zero explicit setup code, resolve under the
    fork, while keeping a malformed `OPHIS_BRAIN` from ever being able to
    crash a plain `import ophis.substrate.volition` -- the breakpoint()
    precedent: `PYTHONBREAKPOINT` is read only when `breakpoint()` is
    CALLED, never at interpreter startup.

    Guarded two ways so it can never surprise anyone:

      (a) fork-only: gated on `sys._ophis_set_volition_resolver` actually
          existing. On stock Python this is a no-op, which is what keeps the
          existing "direct `_resolve_volition` seam raises if nothing is
          installed" contract (`test_volition_engine.py`) intact -- only the
          FORK auto-installs a default; stock tests still install explicitly.
          (In practice this function is only ever reached via
          `_keyword_resolver`, which itself only runs under the fork -- this
          guard is belt-and-suspenders, and lets the function be exercised
          directly in stock-safe unit tests.)
      (b) idempotent / non-clobbering: a no-op whenever an engine is ALREADY
          installed (an earlier explicit `install()`, an earlier call to
          this function, ...) -- it only ever fills an empty slot, never
          overwrites a deliberate choice.

    Resolves to a `LazyLocalBrain` (or `None` -> sealed, for
    `OPHIS_BRAIN=0`) either way, so even this lazy call never loads model
    weights by itself -- only the first real `decide()` on the resulting
    `LazyLocalBrain` does that.
    """
    if getattr(sys, "_ophis_set_volition_resolver", None) is None:
        return
    if _default_engine is not None:
        return

    brain = resolve_default_brain()
    if brain is None:
        install(None, sealed=True)  # OPHIS_BRAIN=0: seal, don't silently no-op
    else:
        install(brain)  # sealed=None -> still honors OPHIS_SEALED if set


def _register_default_resolver() -> None:
    """The actual IMPORT-TIME step (called at the bottom of this file):
    fork-only, idempotent, and builds NOTHING -- no brain, no engine, no env
    read. It only points the interpreter's posit entry point at
    `_keyword_resolver`, so a bare `posit` has somewhere to go; that
    function is what lazily triggers `ensure_default_installed()` on first
    use. Registering the SAME function `install()` already registers is
    intentional (it's the stable, permanent entry point); the difference
    from `install()` is that this does not touch `_default_engine` at all.
    A no-op on stock Python."""
    set_resolver = getattr(sys, "_ophis_set_volition_resolver", None)
    if set_resolver is not None:
        set_resolver(_keyword_resolver)


_register_default_resolver()
