# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""The brain contract. Brains DECIDE; the substrate APPLIES. Never the reverse."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from ophis.events import ExceptionEvent, ResumableFault, VolitionPoint


@dataclass
class ProposePatch:
    module: str
    qualname: str
    new_source: str
    rationale: str


@dataclass
class NoAction:
    reason: str


Action = ProposePatch | NoAction


class Brain(Protocol):
    name: str

    def observe(self, event: ExceptionEvent) -> Action: ...

    def observe_resumable(self, fault: ResumableFault) -> object | None: ...

    def narrate(self, context: str) -> str: ...

    def decide(self, point: VolitionPoint) -> str | None:
        """Optional: resolve a `posit` site. Returns synthesized Python CODE
        (a single expression string; a literal like "0.10" is the trivial
        case) for the volition engine to gate and evaluate -- NOT the
        evaluated value itself, so provenance can capture the code. Returns
        None to decline this attempt (the engine bounded-retries, then fails
        loudly with VolitionError -- unlike `observe_resumable`'s None,
        which is a safe default because the caller falls back to raising the
        original error; a posit has no such fallback).

        A brain that doesn't implement this at all (no `decide` attribute)
        makes every posit at that brain fail immediately with a clear
        VolitionError, rather than silently declining -- see
        `ophis/substrate/volition.py`."""
        ...
