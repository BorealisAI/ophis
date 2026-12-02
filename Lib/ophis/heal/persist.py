# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Persist a verified heal to source. This is full self-healing.

Ephemeral healing (the default) heals in memory only and leaves source
untouched. Full self-healing writes a verified fix back into the source file.
The two modes are chosen by a flag:

    OPHIS_PERSIST off (default) -> ephemeral: source is never touched.
    OPHIS_PERSIST on            -> full: verified fixes are written to source.

Only a VERIFIED fix is ever written: `persist_heals` after a `supervise` run
that re-ran green, `stack_aware_heal` after its re-run, and the workbench's
explicit `persist` tool. A fix nobody has run -- live healing's one-shot
rewrite of the function that just failed -- is PROPOSED instead
(`persist_source_fix(..., mode="propose")`): the same gates, the diff logged to
`.ophis/heals.jsonl` with status "proposed", and the file left alone. Review
proposals with `python -m ophis.heal.review proposals`.

`persist_heals` is a no-op when the flag is off, so calling it always is safe;
the healer's in-memory behavior is unchanged either way. Persistence is
best-effort and never raises into the caller.

Gates before a write: the flag is on, the run actually healed, the file is
under `root`, the file is not part of the Python distribution or an installed
package (the standard library and every site directory are refused even when
`root` contains them), the change is small enough
(the blast-radius guard holds a large or divergent rewrite in memory rather
than writing it), the target is a module-level function (a method or nested
function is refused, never matched by name alone), and the definition in the
file is still the one the fix was made against (a file edited since is held,
not overwritten). A `.brk` backup chain is rotated before each write, and every
outcome is logged to `.ophis/heals.jsonl`.
"""
from __future__ import annotations

import difflib
import json
import os
import site
import sys
import sysconfig
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from ophis import runtime
from ophis.heal.source_edit import preview_rewrite, rotate_backups


def persistence_enabled(explicit: bool | None = None) -> bool:
    """Full self-healing is on when the OPHIS_PERSIST flag is set (or a
    `persisting()` override is active), unless an explicit value is passed. Off
    means ephemeral healing only."""
    if explicit is not None:
        return explicit
    return runtime.flag("PERSIST")


@contextmanager
def persisting(enabled: bool = True):
    """Turn full self-healing (source persistence) on, or off, for a region.
    The scoped counterpart to the OPHIS_PERSIST flag."""
    with runtime.overriding("PERSIST", enabled):
        yield


@dataclass
class PersistResult:
    persisted: list = field(default_factory=list)  # qualnames written to source
    held: list = field(default_factory=list)       # qualnames not written (too large, or rewrite failed)
    skipped: list = field(default_factory=list)     # out of root, or no source file


def _under(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


_PACKAGE_DIRS = frozenset({"site-packages", "dist-packages"})


def _distribution_dirs() -> set:
    """The directories that hold the Python distribution itself and its
    installed packages: the standard library (of this interpreter and, in a
    virtual environment, of the base one) and every site directory."""
    dirs = set()
    for scheme_vars in (None, {"base": sys.base_prefix, "platbase": sys.base_exec_prefix}):
        for key in ("stdlib", "platstdlib", "purelib", "platlib"):
            try:
                dirs.add(sysconfig.get_path(key, vars=scheme_vars))
            except (KeyError, ValueError):
                pass
    dirs.add(str(Path(os.__file__).parent))          # also right in a build tree
    try:
        dirs.update(site.getsitepackages())
        dirs.add(site.getusersitepackages())
    except Exception:
        pass
    out = set()
    for d in dirs:
        if d:
            try:
                out.add(Path(d).resolve())
            except OSError:
                pass
    return out


def is_distribution_file(path) -> bool:
    """True when `path` belongs to the Python distribution or to an installed
    package: under the standard library, under a site directory, or under any
    `site-packages` directory (a virtual environment inside the project).
    Such a file is never rewritten, whatever `root` is."""
    file = Path(path).resolve()
    if _PACKAGE_DIRS.intersection(file.parts):
        return True
    return any(_under(file, d) for d in _distribution_dirs())


_STALE_REASON = "source changed since the fix was computed"

# (file, qualname) -> the source this process last wrote there. A later fix to
# the same function finds that text in the file, not the original, and that is
# not a stale target: the change is persistence's own.
_written: dict[tuple[str, str], str] = {}


def _expected(file: Path, qualname: str, orig_source: str):
    """The definitions a rewrite may replace: the captured original, or what
    this process last persisted for the function. None (no check) when there
    is no captured original to compare."""
    if not orig_source:
        return None
    previous = _written.get((str(file), qualname))
    return (orig_source, previous) if previous is not None else (orig_source,)


def _changed_lines(before: str, after: str) -> int:
    diff = difflib.unified_diff(before.splitlines(), after.splitlines())
    return sum(1 for line in diff
               if line and line[0] in "+-" and not line.startswith(("+++", "---")))


def persist_heals(report, *, root=".", enabled: bool | None = None,
                  max_diff_lines: int = 40, log_path=None) -> PersistResult:
    result = PersistResult()
    # Gate 1: the flag. Off (default) = ephemeral healing only, source untouched.
    if not persistence_enabled(enabled):
        return result
    # Gate 2: verified only. A run that did not heal persists nothing.
    if not getattr(report, "healed", False) or getattr(report, "store", None) is None:
        return result

    root = Path(root).resolve()
    log_path = Path(log_path) if log_path else (root / ".ophis" / "heals.jsonl")

    # Map qualname -> its captured source, file, and the exception, from events.
    info = {}
    for event in report.events:
        fr = event.frame
        info.setdefault(fr.qualname, (fr.source, fr.filename, event.exc_type, event.exc_message))

    # The latest applied patch per qualname is the one to write.
    latest = {}
    for record in report.store.history():
        if getattr(record, "applied", False):
            latest[record.qualname] = record

    for qualname, record in latest.items():
        orig_src, filename, exc_type, exc_msg = info.get(qualname, ("", None, "", ""))
        # Gate 3: only rewrite files under root, and never the standard
        # library or an installed package, even when root contains them.
        if not filename:
            result.skipped.append(qualname)
            continue
        file = Path(filename).resolve()
        if not file.exists() or not _under(file, root) or is_distribution_file(file):
            result.skipped.append(qualname)
            continue
        # Gate 4: blast radius. Hold a large rewrite (it stays healed in memory).
        if _changed_lines(orig_src, record.new_source) > max_diff_lines:
            result.held.append(qualname)
            _log(log_path, qualname, record, "held", "change exceeds blast-radius limit", exc_type, exc_msg)
            continue

        marker = f"# ophis-heal {date.today().isoformat()}: healed {qualname}  (see .ophis/heals.jsonl)\n"
        rw = preview_rewrite(file, qualname, record.new_source, marker=marker,
                             expected_source=_expected(file, qualname, orig_src))
        if not rw.ok:
            # Gate 5: stale source. The file's definition is no longer the one
            # the fix was made against; the heal stays in memory.
            result.held.append(qualname)
            _log(log_path, qualname, record, "held" if rw.stale else "failed",
                 _STALE_REASON if rw.stale else rw.error, exc_type, exc_msg)
            continue
        try:
            rotate_backups(file)      # backup only once the rewrite is known valid
            file.write_text(rw.new_text)
        except OSError as e:
            result.held.append(qualname)
            _log(log_path, qualname, record, "failed", str(e), exc_type, exc_msg)
            continue
        _written[(str(file), qualname)] = record.new_source
        result.persisted.append(qualname)
        _log(log_path, qualname, record, "applied", "", exc_type, exc_msg, diff=rw.diff)

    return result


@dataclass
class _Fix:
    module: str
    new_source: str


def persist_source_fix(filename, qualname: str, new_source: str, *, orig_source: str,
                       exc_type: str = "", exc_message: str = "", module: str = "?",
                       root=".", enabled: bool | None = None,
                       max_diff_lines: int = 40, log_path=None, mode: str = "apply") -> str:
    """Persist a single function rewrite to source, following the .brk model:
    the same gates (flag on, file under root, blast-radius, module-level
    target, `orig_source` still matching the file), the same `.brk`
    backup-chain rotation, and the same `.ophis/heals.jsonl` log as
    `persist_heals`, but driven by an explicit (file, qualname, new_source)
    instead of a supervise report. Best-effort; returns the outcome status:
    "off" | "skipped" | "held" | "failed" | "applied" | "proposed".

    `mode="propose"` runs every gate and computes the rewrite, but never
    touches the file or the backup chain: it logs the diff with status
    "proposed" and returns "proposed". This is the path for a rewrite nobody
    has verified by running it."""
    if mode not in ("apply", "propose"):
        raise ValueError(f"mode must be 'apply' or 'propose', not {mode!r}")
    if not persistence_enabled(enabled):
        return "off"
    if not filename:
        return "skipped"
    root = Path(root).resolve()
    log_path = Path(log_path) if log_path else (root / ".ophis" / "heals.jsonl")
    file = Path(filename).resolve()
    if not file.exists() or not _under(file, root) or is_distribution_file(file):
        return "skipped"

    rec = _Fix(module, new_source)
    if _changed_lines(orig_source, new_source) > max_diff_lines:
        _log(log_path, qualname, rec, "held", "change exceeds blast-radius limit", exc_type, exc_message)
        return "held"

    marker = f"# ophis-heal {date.today().isoformat()}: healed {qualname}  (see .ophis/heals.jsonl)\n"
    rw = preview_rewrite(file, qualname, new_source, marker=marker,
                         expected_source=_expected(file, qualname, orig_source))
    if rw.stale:
        _log(log_path, qualname, rec, "held", _STALE_REASON, exc_type, exc_message)
        return "held"
    if not rw.ok:
        _log(log_path, qualname, rec, "failed", rw.error, exc_type, exc_message)
        return "failed"
    if mode == "propose":
        _log(log_path, qualname, rec, "proposed", "unverified rewrite: review before applying",
             exc_type, exc_message, diff=rw.diff)
        return "proposed"
    try:
        rotate_backups(file)          # backup only once the rewrite is known valid
        file.write_text(rw.new_text)
    except OSError as e:
        _log(log_path, qualname, rec, "failed", str(e), exc_type, exc_message)
        return "failed"
    _written[(str(file), qualname)] = new_source
    _log(log_path, qualname, rec, "applied", "", exc_type, exc_message, diff=rw.diff)
    return "applied"


def _log(log_path: Path, qualname, record, status, reason, exc_type, exc_msg, diff="") -> None:
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "timestamp": date.today().isoformat(),
            "qualname": qualname,
            "module": getattr(record, "module", "?"),
            "status": status,
            "reason": reason,
            "exc_type": exc_type,
            "exc_message": exc_msg,
            "new_source": getattr(record, "new_source", ""),
            "diff": diff,
        }
        with log_path.open("a") as f:
            f.write(json.dumps(entry) + "\n")
    except OSError:
        pass  # logging is best-effort
