# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""The capability seam: an Application = goal + its tools + a result-reader.
The loop is generic; an application configures it and interprets the result."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from ophis.harness.loop import Result, run
from ophis.harness.memory import Memory
from ophis.harness.model import Model
from ophis.harness.tools import ToolRegistry


@dataclass
class Application:
    goal: str
    registry: ToolRegistry
    read_result: Callable[[Result], object]


def run_app(app: Application, model: Model, memory: Memory | None = None, **loop_kwargs) -> object:
    result = run(app.goal, app.registry, model, memory, **loop_kwargs)
    return app.read_result(result)
