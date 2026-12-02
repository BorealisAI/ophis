# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Passive senses via sys.monitoring (PEP 669): call counts and raised exceptions.

app_root is a plain substring matched against absolute code filenames — adequate for
the lab's sacrificial apps, NOT a path-boundary check. False positives are possible
if unrelated paths contain the substring.
"""
from __future__ import annotations

import sys
from collections import Counter

TOOL_ID = 3  # one of sys.monitoring's free tool ids


class Sensor:
    def __init__(self, app_root: str):
        self.app_root = app_root
        self.calls: Counter[str] = Counter()
        self.raises: list[str] = []
        self._active = False

    def start(self) -> None:
        if self._active:
            return
        mon = sys.monitoring
        # Acquire the id outside the try: if it's held by someone else, this raises
        # and we must NOT free it — freeing here would steal it out from under them.
        mon.use_tool_id(TOOL_ID, "ophis")
        try:
            mon.register_callback(TOOL_ID, mon.events.PY_START, self._on_start)
            mon.register_callback(TOOL_ID, mon.events.RAISE, self._on_raise)
            mon.set_events(TOOL_ID, mon.events.PY_START | mon.events.RAISE)
            self._active = True
        except Exception:
            mon.free_tool_id(TOOL_ID)
            raise

    def stop(self) -> None:
        if not self._active:
            return
        mon = sys.monitoring
        mon.set_events(TOOL_ID, 0)
        mon.free_tool_id(TOOL_ID)
        self._active = False

    def _on_start(self, code, instruction_offset):
        if self.app_root in code.co_filename:
            self.calls[code.co_qualname] += 1

    def _on_raise(self, code, instruction_offset, exception):
        if self.app_root in code.co_filename:
            self.raises.append(
                f"{code.co_qualname}: {type(exception).__name__}: {exception}"
            )

    def context(self) -> str:
        lines = ["Call counts:"]
        lines += [f"  {q}: {n}" for q, n in self.calls.most_common(10)] or ["  (none)"]
        lines.append("Recent exceptions:")
        lines += [f"  {r}" for r in self.raises[-5:]] or ["  (none)"]
        return "\n".join(lines)
