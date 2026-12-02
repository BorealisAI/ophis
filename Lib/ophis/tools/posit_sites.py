# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Static enumeration of every `posit` site in a module: the proof that
posit sites are statically enumerable, which calls into a library are not.

The fork's grammar desugars `posit "<intent>" [given <premises>]` at PARSE
time (not runtime) into a fixed-shape `ast.Call`:

    __ophis_posit__(intent, (name, ...), (value, ...)[, contract])

-- see `_PyPegen_ophis_posit_call` in cpython/Parser/action_helpers.c and
the runtime side in ophis/substrate/volition.py. Because every posit site
compiles to `Call(func=Name(id="__ophis_posit__"), ...)`, and user code
cannot spell that identifier by accident (it is not a legal identifier
anyone would write, and the parser -- not user code -- is what produces the
Call node), a plain `ast.walk` finds ALL of them: every posit in a module,
unconditionally, regardless of how the surrounding code is organized.

Contrast with a library-shaped equivalent, e.g. `brain.given("intent")`:
that call can be aliased (`f = brain.given; f("intent")`), stored in a
dispatch table (`table["ask"]("intent")`), or reached through getattr --
none of which present a fixed syntactic marker a static walker can search
for. `tests/test_posit_sealed.py` contrasts the two directly: it enumerates
a fixture with a decoy library-style call and shows the decoy is invisible
to a name-based static search while every posit is always found.

Must run under the Ophis distribution. On stock CPython `posit` is a SyntaxError
(there is no desugar to produce), so parsing a posit-containing module at
all -- let alone enumerating its posit sites -- requires the fork's
`ast.parse`.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path

# The hidden builtin every `posit` expression desugars to. Not a public
# Ophis name -- reserved by the parser (see the module docstring) so user
# code cannot produce a false-positive by writing this identifier itself.
POSIT_BUILTIN_NAME = "__ophis_posit__"


@dataclass(frozen=True)
class PositSite:
    """One statically-discovered `posit` call site."""

    lineno: int
    col_offset: int
    end_lineno: int | None
    end_col_offset: int | None
    intent: str | None
    # False when the intent expression isn't a plain string literal (e.g. an
    # f-string or a concatenation the brain would see evaluated) -- `intent`
    # then holds a best-effort `ast.unparse` of the expression instead.
    intent_is_literal: bool
    has_given: bool
    given_names: tuple[str, ...] = field(default_factory=tuple)
    has_contract: bool = False
    qualname: str = "<module>"


def _is_posit_call(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == POSIT_BUILTIN_NAME
    )


def _extract_intent(node: ast.expr) -> tuple[str | None, bool]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value, True
    try:
        return ast.unparse(node), False
    except Exception:
        return None, False


def _extract_given_names(node: ast.expr) -> tuple[str, ...]:
    if isinstance(node, ast.Tuple):
        return tuple(
            elt.value
            for elt in node.elts
            if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
        )
    return ()


class _QualnameTracker(ast.NodeVisitor):
    """Walks the tree carrying an enclosing-scope qualname stack (module ->
    function/class nesting, the same shape `co_qualname` uses) so each
    discovered posit site can report where it lives, matching how the
    engine's `VolitionPoint.qualname` identifies a site at runtime."""

    def __init__(self) -> None:
        self.sites: list[PositSite] = []
        self._stack: list[str] = ["<module>"]

    def _qualname(self) -> str:
        # Matches `co_qualname` for the common cases this walker's fixtures
        # exercise (top-level function -> "name", method -> "Class.method")
        # -- best-effort only: it doesn't reproduce CPython's "<locals>"
        # marker for closures nested inside a function.
        if len(self._stack) == 1:
            return self._stack[0]  # "<module>"
        return ".".join(self._stack[1:])

    def _visit_scope(self, node: ast.AST, name: str) -> None:
        self._stack.append(name)
        self.generic_visit(node)
        self._stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_scope(node, node.name)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_scope(node, node.name)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._visit_scope(node, node.name)

    def visit_Call(self, node: ast.Call) -> None:
        if _is_posit_call(node) and len(node.args) >= 3:
            intent, intent_is_literal = _extract_intent(node.args[0])
            given_names = _extract_given_names(node.args[1])
            self.sites.append(
                PositSite(
                    lineno=node.lineno,
                    col_offset=node.col_offset,
                    end_lineno=node.end_lineno,
                    end_col_offset=node.end_col_offset,
                    intent=intent,
                    intent_is_literal=intent_is_literal,
                    has_given=len(given_names) > 0,
                    given_names=given_names,
                    has_contract=len(node.args) >= 4,
                    qualname=self._qualname(),
                )
            )
        self.generic_visit(node)


def find_posit_sites(tree: ast.AST) -> list[PositSite]:
    """Enumerate every posit site in an already-parsed tree, in source
    order. `len(node.args) < 3` calls to the dunder (which the parser never
    produces) are skipped defensively rather than mistaken for a posit."""
    tracker = _QualnameTracker()
    tracker.visit(tree)
    return sorted(tracker.sites, key=lambda s: (s.lineno, s.col_offset))


def find_posit_sites_in_source(source: str, filename: str = "<posit-walker>") -> list[PositSite]:
    """Parse `source` under the running interpreter and enumerate its posit
    sites. Requires the Ophis fork -- see the module docstring."""
    tree = ast.parse(source, filename=filename)
    return find_posit_sites(tree)


def find_posit_sites_in_file(path: str | Path) -> list[PositSite]:
    path = Path(path)
    return find_posit_sites_in_source(path.read_text(), filename=str(path))
