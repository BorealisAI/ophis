# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Deterministic control brain: wrap the failing body, return None on any error.
Exists so experiments can separate 'the substrate works' from 'the model is smart'."""
from __future__ import annotations

import ast
import textwrap

from ophis.brains.base import Action, NoAction, ProposePatch
from ophis.events import ExceptionEvent, ResumableFault, VolitionPoint


class RuleBrain:
    name = "rule"

    def observe(self, event: ExceptionEvent) -> Action:
        try:
            tree = ast.parse(textwrap.dedent(event.frame.source))
        except SyntaxError as e:
            return NoAction(f"cannot parse failing source: {e}")
        func = tree.body[0]
        if not isinstance(func, ast.FunctionDef):
            return NoAction("failing frame is not a plain function")

        # Check if first statement is a docstring
        docstring_stmt = None
        body_to_wrap = func.body
        if (
            func.body
            and isinstance(func.body[0], ast.Expr)
            and isinstance(func.body[0].value, ast.Constant)
            and isinstance(func.body[0].value.value, str)
        ):
            docstring_stmt = func.body[0]
            body_to_wrap = func.body[1:]

        # If docstring is the only statement, decline
        if not body_to_wrap:
            return NoAction("function body is only a docstring")

        # Build the new body: keep docstring, wrap the rest
        handler = ast.ExceptHandler(
            type=ast.Name(id="Exception", ctx=ast.Load()),
            name=None,
            body=[ast.Return(value=ast.Constant(value=None))],
        )
        try_block = ast.Try(body=body_to_wrap, handlers=[handler], orelse=[], finalbody=[])
        if docstring_stmt:
            func.body = [docstring_stmt, try_block]
        else:
            func.body = [try_block]

        new_source = ast.unparse(ast.fix_missing_locations(tree))
        return ProposePatch(
            module=event.frame.module,
            qualname=event.frame.qualname,
            new_source=new_source,
            rationale="rule: wrap body in try/except, return None on failure",
        )

    def observe_resumable(self, fault: ResumableFault) -> object | None:
        # A deterministic rule brain has no way to know the intended value of
        # a missing name/attribute -- unlike patch proposals, there's no
        # syntactic transform that produces a correct answer here. Decline
        # always: this makes RuleBrain a true "does nothing useful" control
        # for resume experiments, mirroring its role in re-run healing.
        return None

    def decide(self, point: VolitionPoint) -> str | None:
        # A deterministic rule brain has no way to invent a value for an
        # open-ended intent -- unlike a patch proposal (a syntactic
        # transform) or even a resume (pick from the visible locals), a
        # `posit` asks for a genuinely new judgment call. Decline always:
        # true "does nothing useful" control, mirroring observe_resumable.
        return None

    def narrate(self, context: str) -> str:
        return f"[rule-brain] runtime report:\n{context}"
