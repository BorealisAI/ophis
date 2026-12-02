# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
__version__ = "0.7.0"

# Importing ophis registers the posit resolver. This is a cheap, fork-only,
# idempotent side effect: it points the interpreter's posit entry point at the
# default resolver and builds nothing (the brain loads lazily on first posit).
# The fork's __ophis_posit__ builtin imports ophis on first use, so this is what
# makes a bare `posit` work with no import at all, governed by OPHIS_BRAIN /
# OPHIS_SEALED. A no-op on stock Python.
from ophis.substrate import volition as _volition  # noqa: E402,F401
