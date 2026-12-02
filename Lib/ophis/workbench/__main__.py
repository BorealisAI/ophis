# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""python -m ophis.workbench run script.py [args...]"""
from __future__ import annotations

import os
import runpy
import sys

from ophis import workbench


def _run(argv: list[str]) -> int:
    if not argv:
        print("usage: python -m ophis.workbench run script.py [args...]", file=sys.stderr)
        return 2
    try:
        workbench.enable()
    except Exception as e:
        print(f"ophis workbench: not enabled ({e}); running the script without it", file=sys.stderr)
    sys.argv = list(argv)
    # runpy.run_path() -- unlike `python script.py` -- does not put the
    # script's own directory on sys.path, so a sibling import (`import
    # helper` from `app.py` in the same directory) fails unless we do it
    # ourselves.
    sys.path.insert(0, os.path.dirname(os.path.abspath(argv[0])))
    runpy.run_path(argv[0], run_name="__main__")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "run":
        return _run(argv[1:])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
