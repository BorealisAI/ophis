# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""In-process memory for the harness -- observations/resolutions recalled
into context. MVP: a flat list with substring recall. Cross-run persistence
is a named follow-on."""
from __future__ import annotations

import itertools
from dataclasses import dataclass


@dataclass
class _Note:
    key: str
    text: str


class Memory:
    def __init__(self, max_notes: int = 200) -> None:
        self._notes: list[_Note] = []
        self._max = max_notes

    def add(self, key: str, text: str) -> None:
        self._notes.append(_Note(key, text))
        if len(self._notes) > self._max:   # bounded, so a long-lived process does not grow forever
            del self._notes[: -self._max]

    def recall(self, query: str | None = None, limit: int = 10) -> list[str]:
        notes = reversed(self._notes)  # most-recent-first
        if query:
            notes = (n for n in notes if query in n.key or query in n.text)
        return [n.text for n in itertools.islice(notes, limit)]
