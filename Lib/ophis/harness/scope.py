# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Per-run table of the frames/objects tools may reference by id."""
from __future__ import annotations

from types import FrameType


class RunScope:
    def __init__(self, frames: list[FrameType]) -> None:
        self._frames = list(frames)
        self._objects: dict[str, object] = {}
        self._n = 0

    def frame(self, i: int) -> FrameType:
        return self._frames[i]

    @property
    def frames(self) -> list[FrameType]:
        return list(self._frames)

    def register_object(self, obj: object) -> str:
        oid = f"obj:{self._n}"
        self._n += 1
        self._objects[oid] = obj
        return oid

    def object(self, oid: str) -> object:
        return self._objects[oid]
