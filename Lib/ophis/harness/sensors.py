# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""The core sensor tools -- the model's senses over live state, bound to a
RunScope. Read-only; `run_check` reuses the posit-style AST safety posture
(no dunder/import/call-to-arbitrary escape) but is a habit-catcher, not a
sandbox (see ophis/substrate/volition.py's boundary note)."""
from __future__ import annotations

import ast
import inspect

from ophis.harness.scope import RunScope
from ophis.harness.tools import Tool

_MAX_REPR = 300


def _safe_repr(v: object) -> str:
    try:
        return repr(v)[:_MAX_REPR]
    except Exception:
        return "<unreprable>"


def make_sensor_tools(scope: RunScope) -> list[Tool]:
    def walk_stack() -> list[dict]:
        out = []
        for f in scope.frames:
            code = f.f_code
            out.append({"qualname": code.co_qualname, "file": code.co_filename, "lineno": f.f_lineno})
        return out

    def read_locals(frame_index: int) -> dict:
        return {k: _safe_repr(v) for k, v in scope.frame(frame_index).f_locals.items()}

    def get_source(qualname: str) -> str:
        # Resolve `module.qual` against the target frame globals, best-effort.
        name = qualname.split(".")[-1]
        for f in scope.frames:
            obj = f.f_globals.get(name)
            if obj is not None:
                try:
                    return inspect.getsource(obj)
                except (OSError, TypeError):
                    pass
        raise LookupError(f"could not resolve source for {qualname!r}")

    def inspect_object(object_id: str) -> dict:
        obj = scope.object(object_id)
        return {"type": type(obj).__name__, "repr": _safe_repr(obj),
                "attributes": [a for a in dir(obj) if not a.startswith("__")][:50]}

    def run_check(frame_index: int, expr: str) -> str:
        # Attribute/subscript/operator expressions only. No function calls, so
        # the check cannot invoke arbitrary code. A habit-catcher, not a
        # sandbox (see the module docstring on the volition engine).
        tree = ast.parse(expr, mode="eval")
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
                raise ValueError("dunder access is not allowed")
            if isinstance(node, ast.Call):
                raise ValueError("function calls are not allowed in a read-only check")
        frame = scope.frame(frame_index)
        return _safe_repr(eval(compile(tree, "<run_check>", "eval"), dict(frame.f_globals), dict(frame.f_locals)))

    return [
        Tool("walk_stack", "List the frames leading to the point of interest, top first.",
             {"type": "object", "properties": {}}, walk_stack),
        Tool("read_locals", "Read a frame's local variables (as reprs).",
             {"type": "object", "properties": {"frame_index": {"type": "integer"}}, "required": ["frame_index"]},
             read_locals),
        Tool("get_source", "Get the source of a function/class by (partial) qualname.",
             {"type": "object", "properties": {"qualname": {"type": "string"}}, "required": ["qualname"]},
             get_source),
        Tool("inspect_object", "Inspect a referenced object's type, repr, and attributes.",
             {"type": "object", "properties": {"object_id": {"type": "string"}}, "required": ["object_id"]},
             inspect_object),
        Tool("run_check",
             "Evaluate a read-only expression (attributes, subscripts, operators; no function calls) against a frame's scope.",
             {"type": "object", "properties": {"frame_index": {"type": "integer"}, "expr": {"type": "string"}},
              "required": ["frame_index", "expr"]}, run_check),
    ]
