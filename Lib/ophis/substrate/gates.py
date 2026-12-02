# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Static safety gates every proposed patch passes before touching live code.

The shadow-exec gate executes patch code against a shallow copy of the module's globals.
This provides two guarantees:
1. Catches definition-time errors (e.g., undefined decorators, invalid syntax in class bodies).
2. Prevents top-level name bindings in the patch from polluting the live module's namespace.

This design does NOT contain arbitrary definition-time side effects on shared mutable
objects in the module globals (e.g., module.list.append(...) would affect the live
module.list). That scope limitation is intentional; deeper isolation
(subprocess sandboxing) is the responsibility of higher-level systems (supervisor's
watch gate, sacrificial-apps-only rule, etc.).
"""
from __future__ import annotations

import ast
import sys
from dataclasses import dataclass

from ophis.brains.base import ProposePatch


@dataclass
class GateResult:
    passed: bool
    gate: str = ""
    detail: str = ""


def run_gates(action: ProposePatch) -> GateResult:
    try:
        tree = ast.parse(action.new_source)
    except SyntaxError as e:
        return GateResult(False, "syntax", str(e))

    name = action.qualname.split(".")[-1]
    defs = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name]
    if not defs:
        return GateResult(False, "shape", f"patch must define a function named {name!r}")

    mod = sys.modules.get(action.module)
    shadow = dict(mod.__dict__) if mod else {}
    try:
        exec(compile(action.new_source, "<ophis-gate>", "exec"), shadow)
    except Exception as e:
        return GateResult(False, "shadow-exec", f"{type(e).__name__}: {e}")

    return GateResult(True)
