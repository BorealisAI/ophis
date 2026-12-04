# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# LICENSE file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""HarnessPositBrain: resolve a `posit` by running the harness.

An ordinary posit brain answers in one shot from the intent, the shapes, and
the contract description. This brain instead runs the agent loop with tools
that inspect the live scope the engine binds via `bind_scope`: the model can
read the source of the classes it must construct and of the contract predicate
before it writes code. That extra structural information is not in the one-shot
prompt.

`decide(point)` returns synthesized code (from a fenced block in the final
answer) for the volition engine to gate, evaluate, and contract-check, exactly
like any other brain.
"""
from __future__ import annotations

import inspect

from ophis.brains.llm import describe_rejections, extract_code_block
from ophis.harness.app import Application, run_app
from ophis.harness.model import Model
from ophis.harness.tools import Tool, ToolRegistry
from ophis.introspect import describe_contract, describe_value


class HarnessPositBrain:
    name = "harness-posit"

    def __init__(self, model: Model) -> None:
        self.model = model
        self._scope: dict = {}
        self._contract = None
        self._saved: list = []

    # Engine hook (see volition.VolitionEngine.resolve): the live namespace and
    # the contract, available only during a resolve. Saved and restored so a
    # nested resolve on the same brain does not clear an outer one's scope.
    def bind_scope(self, namespace: dict, contract) -> None:
        self._saved.append((self._scope, self._contract))
        self._scope = namespace
        self._contract = contract

    def unbind_scope(self) -> None:
        self._scope, self._contract = self._saved.pop() if self._saved else ({}, None)

    def _tools(self, point) -> list[Tool]:
        scope = self._scope
        contract = self._contract

        def list_names():
            return sorted(point.shapes.keys())

        def get_shape(name: str):
            return point.shapes.get(name, f"(no shape recorded for {name!r})")

        def get_value(name: str):
            # Read the LIVE object when the engine bound the scope, so the
            # investigate path can always recover what the one-shot snapshot cut.
            if name in scope:
                return describe_value(scope[name])
            return point.context.get(name, f"(no value recorded for {name!r})")

        def get_source(name: str):
            if name not in scope:
                raise LookupError(f"{name!r} is not in scope; try one of: {sorted(scope)[:25]}")
            obj = scope[name]
            for target in (obj, type(obj)):
                try:
                    return inspect.getsource(target)
                except (OSError, TypeError):
                    continue
            return f"(no source available for {name!r}: a {type(obj).__name__})"

        def get_contract_source():
            if callable(contract):
                try:
                    return inspect.getsource(contract)
                except (OSError, TypeError):
                    pass
            return f"The contract is: {describe_contract(contract)} (no source available)."

        return [
            Tool("list_names", "List the names available in scope for this posit.",
                 {"type": "object", "properties": {}}, list_names),
            Tool("get_shape", "Get the recorded shape (fields/signature) of a name in scope.",
                 {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
                 get_shape),
            Tool("get_value", "Get the current value (repr) of a name in scope.",
                 {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
                 get_value),
            Tool("get_source", "Read the source of a class or function named in scope.",
                 {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
                 get_source),
            Tool("get_contract_source", "Read the source (or description) of the contract the value must satisfy.",
                 {"type": "object", "properties": {}}, get_contract_source),
        ]

    def _goal(self, point) -> str:
        return (
            "Write Python code that produces the value this program needs at a posit site.\n"
            f"Intent: {point.intent}\n"
            f"The value must satisfy this contract: {describe_contract(self._contract)}\n"
            f"Names in scope with their shapes: {point.shapes}\n"
            f"{describe_rejections(point)}\n"
            "Before writing code, use the tools to learn the exact structure and constraints: "
            "read the source of any class you must construct and read the contract's source, so "
            "your value is valid on the first attempt. Call one tool per step.\n\n"
            "When ready, give a final answer containing exactly one fenced ```python code block. "
            "It must be either a single expression whose value is the result, or a few statements "
            "that end by binding the result to a variable named `result`. Put nothing else in the "
            "final answer."
        )

    def decide(self, point) -> str | None:
        registry = ToolRegistry()
        for tool in self._tools(point):
            registry.register(tool)
        app = Application(
            goal=self._goal(point), registry=registry,
            read_result=lambda result: extract_code_block(result.answer or "") if result.answer else None,
        )
        return run_app(app, self.model)
