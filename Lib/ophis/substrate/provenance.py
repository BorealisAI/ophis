# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Append-only log of volition resolutions, with a record/replay mode.

Every `posit` resolution is a *nondeterministic* event -- like `random()` or
`time.time()`, calling the brain again can (and usually will) produce a
different value. Reproducibility is handled the same way Python handles it
for `random`: a **record/replay mode**, not a property of the construct
itself.

- **Record mode** (default): each resolution appends a `ProvenanceRecord`
  capturing the generated code (not just the value) -- `{intent, qualname,
  context snapshot, code, value, model, timestamp}` -- and the brain is
  called normally.
- **Replay mode**: the log is pre-seeded with records from a prior run (or
  written by hand for a test/CI fixture). Each resolution looks up the next
  recorded record for its *site* -- `(qualname, intent)` -- and returns its
  value, *without calling the brain at all*. Multiple posits at the same
  site (e.g. inside a loop) replay in the order they were originally
  recorded (FIFO per site).
"""
from __future__ import annotations

import time
from collections import defaultdict, deque
from dataclasses import dataclass, field


@dataclass
class ProvenanceRecord:
    intent: str
    qualname: str
    context: dict[str, str]
    code: str
    value: object
    model: str
    timestamp: float = field(default_factory=time.time)


class ProvenanceLog:
    """Append-only in `record` mode; consumed FIFO-per-site in `replay` mode."""

    def __init__(
        self,
        records: list[ProvenanceRecord] | None = None,
        *,
        replay: bool = False,
    ) -> None:
        self.records: list[ProvenanceRecord] = list(records or [])
        self.replay = replay
        self._replay_queues: dict[tuple[str, str], deque[ProvenanceRecord]] = defaultdict(deque)
        for record in self.records:
            self._replay_queues[(record.qualname, record.intent)].append(record)

    def record(
        self,
        *,
        intent: str,
        qualname: str,
        context: dict[str, str],
        code: str,
        value: object,
        model: str,
    ) -> ProvenanceRecord:
        entry = ProvenanceRecord(
            intent=intent, qualname=qualname, context=context, code=code, value=value, model=model,
        )
        self.records.append(entry)
        return entry

    def next_replay(self, *, intent: str, qualname: str) -> ProvenanceRecord | None:
        """Pop and return the next recorded record for this site, or None if
        the replay log has nothing left for it (caller's job to fail)."""
        queue = self._replay_queues.get((qualname, intent))
        if not queue:
            return None
        return queue.popleft()
