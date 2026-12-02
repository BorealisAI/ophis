# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""First-class tools: a Tool is a described Python fn the model can call.
No model and no live-state knowledge here -- pure call/validate/wrap."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


@dataclass
class ToolResult:
    ok: bool
    content: object          # JSON-serializable on success
    error: str | None = None


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict         # JSON Schema for the args object
    fn: Callable[..., object]

    def spec(self) -> dict:
        return {"name": self.name, "description": self.description, "parameters": self.parameters}

    def call(self, args: dict) -> ToolResult:
        args = args or {}
        required = self.parameters.get("required", [])
        missing = [k for k in required if k not in args]
        if missing:
            # Restate the full signature so the model can retry correctly.
            props = self.parameters.get("properties", {})
            need = ", ".join(f"{k} ({props.get(k, {}).get('type', 'any')})" for k in required) or "(none)"
            return ToolResult(False, None,
                              f"missing required argument(s): {', '.join(missing)}. "
                              f"'{self.name}' requires: {need}. Call it again with those arguments.")
        try:
            return ToolResult(True, self.fn(**args))
        except Exception as e:  # a tool never raises into the loop
            return ToolResult(False, None, f"{type(e).__name__}: {e}")


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def specs(self) -> list[dict]:
        return [t.spec() for t in self._tools.values()]

    def call(self, name: str, args: dict) -> ToolResult:
        tool = self._tools.get(name)
        if tool is None:
            return ToolResult(False, None, f"unknown tool: {name!r}")
        return tool.call(args or {})
