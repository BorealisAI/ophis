# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Review CLI for full self-healing.

Persisted heals leave a `.brk` backup chain beside each source file and a log at
`.ophis/heals.jsonl`. This tool lets a person review and undo them out of band,
which is where the decision to keep a machine-written fix belongs.

    python -m ophis.heal.review                 # list healed files and the log
    python -m ophis.heal.review proposals       # show every proposed (unapplied) diff
    python -m ophis.heal.review diff <file>     # show the heal diffs for a file
    python -m ophis.heal.review revert <file>   # undo the latest heal
    python -m ophis.heal.review keep <file>     # accept: remove the .brk chain
"""
from __future__ import annotations

import argparse
import difflib
import json
from pathlib import Path

from ophis.heal.source_edit import restore


def backup_chain(path) -> list[Path]:
    """The .brk backups for a file, newest-prior first: .brk, .brk.1, .brk.2, ..."""
    p = Path(path)
    chain = []
    brk = p.parent / f"{p.name}.brk"
    if brk.exists():
        chain.append(brk)
    n = 1
    while (p.parent / f"{p.name}.brk.{n}").exists():
        chain.append(p.parent / f"{p.name}.brk.{n}")
        n += 1
    return chain


def find_healed_files(root) -> list[Path]:
    """Source files under root that have a .brk backup, meaning they were healed
    in source."""
    out = []
    for brk in Path(root).rglob("*.py.brk"):
        src = brk.parent / brk.name[: -len(".brk")]
        if src.exists() and src not in out:
            out.append(src)
    return sorted(out)


def diff_timeline(path) -> list[str]:
    """Unified diffs of the heal timeline, newest first: current vs .brk, then
    .brk vs .brk.1, and so on. Each diff is one heal."""
    versions = [Path(path)] + backup_chain(path)
    diffs = []
    for newer, older in zip(versions, versions[1:]):
        diffs.append("".join(difflib.unified_diff(
            older.read_text().splitlines(keepends=True),
            newer.read_text().splitlines(keepends=True),
            fromfile=older.name, tofile=newer.name)))
    return diffs


def keep(path) -> None:
    """Accept the healed file: remove its .brk backup chain."""
    for backup in backup_chain(path):
        backup.unlink()


def revert(path) -> None:
    """Undo the latest heal: restore the .brk backup over the file and shift the
    chain up so .brk.1 becomes the new .brk."""
    p = Path(path)
    restore(p, 0)
    brk = p.parent / f"{p.name}.brk"
    if brk.exists():
        brk.unlink()
    n = 1
    while (p.parent / f"{p.name}.brk.{n}").exists():
        target = p.parent / (f"{p.name}.brk" if n == 1 else f"{p.name}.brk.{n - 1}")
        (p.parent / f"{p.name}.brk.{n}").rename(target)
        n += 1


def read_log(root) -> list[dict]:
    log = Path(root) / ".ophis" / "heals.jsonl"
    if not log.exists():
        return []
    entries = []
    for line in log.read_text().splitlines():
        line = line.strip()
        if line:
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return entries


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description="Review full self-healing edits.")
    parser.add_argument("command", nargs="?", default="list",
                        choices=["list", "proposals", "diff", "revert", "keep"])
    parser.add_argument("file", nargs="?")
    parser.add_argument("--root", default=".")
    args = parser.parse_args(argv)

    if args.command == "list":
        healed = find_healed_files(args.root)
        if not healed:
            print("No healed files under", args.root)
        for f in healed:
            print(f"  {f}  ({len(backup_chain(f))} backup(s))")
        log = read_log(args.root)
        if log:
            print("\nHeal log (.ophis/heals.jsonl):")
            for e in log:
                print(f"  [{e.get('status')}] {e.get('qualname')} in {e.get('module')} "
                      f"-- {e.get('exc_type')}: {e.get('exc_message')}")
        return

    if args.command == "proposals":
        proposed = [e for e in read_log(args.root) if e.get("status") == "proposed"]
        if not proposed:
            print("No proposed fixes under", args.root)
        for e in proposed:
            print(f"--- proposed: {e.get('qualname')} in {e.get('module')} "
                  f"-- {e.get('exc_type')}: {e.get('exc_message')} ---")
            print(e.get("diff") or e.get("new_source") or "(no diff recorded)")
        return

    if not args.file:
        parser.error(f"{args.command} needs a file argument")
    if args.command == "diff":
        for i, d in enumerate(diff_timeline(args.file), 1):
            print(f"--- heal {i} (newest first) ---")
            print(d or "(no textual difference)")
    elif args.command == "revert":
        revert(args.file)
        print(f"Reverted the latest heal in {args.file}")
    elif args.command == "keep":
        keep(args.file)
        print(f"Kept {args.file}; removed its backup chain")


if __name__ == "__main__":
    main()
