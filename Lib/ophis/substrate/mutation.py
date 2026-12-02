# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Versioned, reversible hot-swap of live functions. The ONLY mutation path.

Limitation: supports module-level functions and simple methods only.
Does not support closures or decorated wrappers (incompatible code objects).
"""
from __future__ import annotations

import importlib
import sys
import types
from dataclasses import dataclass


class PatchError(Exception):
    pass


@dataclass
class PatchRecord:
    patch_id: int
    module: str
    qualname: str
    old_code: types.CodeType
    new_source: str
    applied: bool = True


def _resolve(mod: types.ModuleType, qualname: str):
    obj = mod
    for part in qualname.split("."):
        obj = getattr(obj, part)
    return obj


class PatchStore:
    def __init__(self) -> None:
        self._records: list[PatchRecord] = []

    def apply(self, module: str, qualname: str, new_source: str) -> PatchRecord:
        try:
            mod = sys.modules.get(module) or importlib.import_module(module)
        except (ImportError, ModuleNotFoundError) as e:
            raise PatchError(f"cannot import module {module!r}: {e}")
        try:
            target = _resolve(mod, qualname)
        except AttributeError as e:
            raise PatchError(f"cannot resolve {qualname!r} in {module!r}: {e}")
        ns: dict = {}
        try:
            # globals=mod.__dict__ so the patched function sees the module's names;
            # locals=ns so the def lands in a scratch namespace, not the module.
            exec(compile(new_source, f"<ophis-patch:{qualname}>", "exec"), mod.__dict__, ns)
        except Exception as e:
            raise PatchError(f"patch failed to exec: {type(e).__name__}: {e}")
        name = qualname.split(".")[-1]
        if name not in ns or not callable(ns[name]):
            raise PatchError(f"patch must define a function named {name!r}")
        record = PatchRecord(
            patch_id=len(self._records) + 1,
            module=module,
            qualname=qualname,
            old_code=target.__code__,
            new_source=new_source,
        )
        try:
            target.__code__ = ns[name].__code__  # updates every reference at once
        except (ValueError, AttributeError) as e:
            raise PatchError(f"incompatible code object (closures differ?): {e}")
        self._records.append(record)
        return record

    def rollback(self, patch_id: int) -> None:
        if not (1 <= patch_id <= len(self._records)):
            raise PatchError(f"invalid patch_id {patch_id}: must be in range [1, {len(self._records)}]")
        record = self._records[patch_id - 1]
        target = _resolve(sys.modules[record.module], record.qualname)
        target.__code__ = record.old_code
        record.applied = False
        # Mark all later patches for the same qualname as unapplied
        for later_record in self._records[patch_id:]:
            if later_record.qualname == record.qualname and later_record.applied:
                later_record.applied = False

    def history(self, qualname: str | None = None) -> list[PatchRecord]:
        if qualname is None:
            return list(self._records)
        return [r for r in self._records if r.qualname == qualname]
