# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Full self-healing: persist a verified in-memory heal back to source, behind a
flag, with a .brk backup chain and a review CLI (`python -m ophis.heal.review`)."""
from ophis.heal.persist import (
    PersistResult,
    persist_heals,
    persist_source_fix,
    persistence_enabled,
    persisting,
)
from ophis.heal.source_edit import rotate_backups

__all__ = [
    "PersistResult",
    "persist_heals",
    "persist_source_fix",
    "persistence_enabled",
    "persisting",
    "rotate_backups",
]
