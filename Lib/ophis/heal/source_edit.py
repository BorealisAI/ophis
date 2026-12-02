# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""File mechanics for persisting a verified heal to source. No policy here.

Three operations: rotate the `.brk` backup chain for a file, rewrite a
module-level function in place, and restore a backup. The rotation keeps
`<file>.brk` as the state just before the newest fix, `<file>.brk.1` as the one
before that, and so on. `rewrite_function` re-parses the whole file after the
edit and refuses to write a result that does not parse.

Only a module-level function is ever a target. A dotted qualname (a method, a
nested function) is refused rather than matched by its last component, which
could name an unrelated module-level function. A caller that knows what the
function looked like when the fix was made passes `expected_source`; the
rewrite is then refused as stale if the file's definition has changed since.
"""
from __future__ import annotations

import ast
import difflib
import shutil
import textwrap
from dataclasses import dataclass
from pathlib import Path


def _numbered_backups(parent: Path, name: str) -> list[int]:
    out = []
    for f in parent.glob(name + ".brk.*"):
        tail = f.name[len(name) + len(".brk."):]
        if tail.isdigit():
            out.append(int(tail))
    return out


def rotate_backups(path) -> None:
    """Shift the backup chain down by one, then snapshot the current file to
    `<file>.brk`. Call this before writing a new version, so `.brk` always holds
    the state immediately prior to the newest fix."""
    p = Path(path)
    parent, name = p.parent, p.name
    for n in sorted(_numbered_backups(parent, name), reverse=True):
        (parent / f"{name}.brk.{n}").rename(parent / f"{name}.brk.{n + 1}")
    brk = parent / f"{name}.brk"
    if brk.exists():
        brk.rename(parent / f"{name}.brk.1")
    shutil.copy2(p, brk)


@dataclass
class RewriteResult:
    ok: bool
    diff: str = ""
    error: str = ""
    new_text: str = ""
    stale: bool = False   # refused because the target no longer matches expected_source


def _find_module_level_def(tree: ast.Module, funcname: str):
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == funcname:
            return node
    return None


def _same_source(a: str, b: str) -> bool:
    """Compare two definitions ignoring indentation depth and surrounding
    blank lines, so `inspect.getsource` output matches the file's own text."""
    return textwrap.dedent(a).strip() == textwrap.dedent(b).strip()


def preview_rewrite(path, qualname: str, new_source: str, marker: str = "",
                    expected_source: str | tuple[str, ...] | None = None) -> RewriteResult:
    """Compute and validate the rewrite without writing. Sets `new_text` and
    `diff` on success. Used by the persister so a backup is only made once a
    rewrite is known to be valid.

    With `expected_source` (one source text, or a tuple of acceptable ones),
    the definition currently in the file (decorators included) must still
    match; otherwise the result is not ok and `stale`
    is set, so an edit made since the fix was computed is never overwritten."""
    p = Path(path)
    if "." in qualname:
        return RewriteResult(False, error=f"{qualname!r} is not a module-level function; "
                                          "only module-level functions can be rewritten")
    funcname = qualname
    original = p.read_text()
    lines = original.splitlines(keepends=True)
    try:
        tree = ast.parse(original)
    except SyntaxError as e:
        return RewriteResult(False, error=f"target file does not parse: {e}")

    node = _find_module_level_def(tree, funcname)
    if node is None:
        return RewriteResult(False, error=f"no module-level function {funcname!r} in {p.name}")

    start = node.lineno
    if node.decorator_list:
        start = min(d.lineno for d in node.decorator_list)
    end = node.end_lineno  # 1-indexed inclusive

    if isinstance(expected_source, str):
        expected_source = (expected_source,)
    current = "".join(lines[start - 1:end])
    if expected_source and not any(_same_source(current, e) for e in expected_source):
        return RewriteResult(False, stale=True,
                             error=f"{funcname!r} in {p.name} changed since the fix was computed")

    block = marker + new_source
    if not block.endswith("\n"):
        block += "\n"
    new_text = "".join(lines[: start - 1] + [block] + lines[end:])

    try:
        ast.parse(new_text)
    except SyntaxError as e:
        return RewriteResult(False, error=f"rewrite would not parse: {e}")

    diff = "".join(difflib.unified_diff(
        original.splitlines(keepends=True), new_text.splitlines(keepends=True),
        fromfile=p.name, tofile=p.name))
    return RewriteResult(True, diff=diff, new_text=new_text)


def rewrite_function(path, qualname: str, new_source: str, marker: str = "") -> RewriteResult:
    """Replace the module-level function `qualname` in `path` with
    `marker + new_source`, preserving the rest of the file. Refuses to write a
    result that does not parse."""
    result = preview_rewrite(path, qualname, new_source, marker)
    if result.ok:
        Path(path).write_text(result.new_text)
    return result


def restore(path, step: int = 0) -> None:
    """Copy a backup back over the file. step=0 restores `<file>.brk` (undo the
    latest fix); step=N restores `<file>.brk.N`."""
    p = Path(path)
    src = p.parent / (f"{p.name}.brk" if step == 0 else f"{p.name}.brk.{step}")
    shutil.copy2(src, p)
