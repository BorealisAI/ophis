# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""A real module the workbench tests hot-swap, re-run, and persist."""
RATES = {"US": 0.07, "CA": 0.05}


def rate_for(region):
    return RATES[region]


def total(amount, region):
    return round(amount * (1 + rate_for(region)), 2)
