# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""A tiny, healthy orders pipeline — the guinea pig for sensing and the REPL."""

ORDERS = [
    {"id": 1, "sku": "ANVIL", "qty": 2, "price": 9.50},
    {"id": 2, "sku": "ROCKET", "qty": 1, "price": 120.00},
    {"id": 3, "sku": "MAGNET", "qty": 0, "price": 3.25},
    {"id": 4, "sku": "TNT", "qty": 5, "price": 1.10},
]


def validate(order: dict) -> bool:
    return order["qty"] > 0 and order["price"] > 0


def total(order: dict) -> float:
    return order["qty"] * order["price"]


def main() -> float:
    return round(sum(total(o) for o in ORDERS if validate(o)), 2)
