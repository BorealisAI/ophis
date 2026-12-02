# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""The baseline healing loop: catch at the boundary, ask the brain, gate, patch, re-run.
This IS the library-level ceiling that the fork's in-place resolution is measured against — re-run
healing is lossy by construction (side effects replay; in-flight state is gone)."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

from ophis.brains.base import Brain, NoAction, ProposePatch
from ophis.events import ExceptionEvent, capture_exception
from ophis.substrate.gates import run_gates
from ophis.substrate.mutation import PatchError, PatchStore


@dataclass
class SuperviseReport:
    result: object
    healed: bool
    attempts: int
    patch_ids: list[int]
    seconds_to_patch: float
    gate_failures: int
    error: str | None
    events: list[ExceptionEvent]
    store: PatchStore = field(repr=False, default=None)


def supervise(
    entry: Callable[[], object],
    brain: Brain,
    *,
    app_root: str,
    store: PatchStore | None = None,
    max_attempts: int = 3,
    confirm: Callable[[ProposePatch], bool] | None = None,
) -> SuperviseReport:
    store = store or PatchStore()
    events: list[ExceptionEvent] = []
    patch_ids: list[int] = []
    gate_failures = 0
    think_seconds = 0.0

    def _report(result, healed, attempts, error):
        return SuperviseReport(
            result, healed, attempts, patch_ids, round(think_seconds, 3),
            gate_failures, error, events, store,
        )

    def _rollback_all():
        for pid in reversed(patch_ids):
            store.rollback(pid)

    for attempt in range(max_attempts + 1):
        try:
            return _report(entry(), attempt > 0, attempt, None)
        except Exception as exc:
            event = capture_exception(exc, app_root)
            events.append(event)
            if attempt == max_attempts:
                _rollback_all()
                return _report(None, False, attempt, f"{event.exc_type}: {event.exc_message}")

            t0 = time.monotonic()
            try:
                action = brain.observe(event)
            except Exception as brain_exc:
                think_seconds += time.monotonic() - t0
                _rollback_all()
                return _report(
                    None, False, attempt,
                    f"brain crashed: {type(brain_exc).__name__}: {brain_exc}",
                )
            think_seconds += time.monotonic() - t0

            if isinstance(action, NoAction):
                _rollback_all()
                return _report(None, False, attempt, f"brain declined: {action.reason}")

            gate = run_gates(action)
            if not gate.passed:
                gate_failures += 1
                continue  # re-run raises again; brain gets another look

            if confirm is not None and not confirm(action):
                _rollback_all()
                return _report(None, False, attempt, "patch vetoed by confirm gate")

            try:
                patch_ids.append(store.apply(action.module, action.qualname, action.new_source).patch_id)
            except PatchError:
                gate_failures += 1
                continue

    raise AssertionError("unreachable")
