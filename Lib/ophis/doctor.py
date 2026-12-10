# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# LICENSE file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""A read-only health check for an Ophis installation.

    python -m ophis.doctor                text report, exit 1 if a check fails
    python -m ophis.doctor --json         one JSON object, for scripts
    python -m ophis.doctor --verify       also checksum the model file (slow)
    python -m ophis.doctor --run          also resolve one real `posit` (loads
                                          the model: about 7 GB, tens of seconds)

Nothing is changed and, without `--run`, the model is not loaded.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import platform as _platform
import shutil
import sys
import sysconfig
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Mapping

from ophis import models
from ophis.models import GiB

__all__ = ["Check", "run_checks", "main"]

OK, WARN, FAIL = "ok", "warn", "fail"


@dataclass
class Check:
    name: str
    status: str          # "ok" | "warn" | "fail"
    detail: str
    fix: str = ""


@contextlib.contextmanager
def _quiet_stderr():
    """Silence file descriptor 2: the engine's Metal start-up logs there."""
    try:
        saved = os.dup(2)
        devnull = os.open(os.devnull, os.O_WRONLY)
    except OSError:
        yield
        return
    try:
        sys.stderr.flush()
        os.dup2(devnull, 2)
        yield
    finally:
        os.dup2(saved, 2)
        os.close(saved)
        os.close(devnull)


def _load_engine():
    """The `_ophis_llm` extension module (ImportError if it is not built)."""
    import _ophis_llm
    return _ophis_llm


def _resolve_posit() -> str:
    """Resolve one real `posit` with the real model; return what it gave.
    The source is compiled here because `posit` is a soft keyword of this
    fork and this module must stay importable as plain Python."""
    source = 'x: int = posit "the number seven"\n'
    namespace: dict = {}
    exec(compile(source, "<ophis.doctor>", "exec"), namespace)
    return repr(namespace["x"])


def _built_from() -> str:
    """", built from <commit>" when the interpreter knows its commit."""
    git = getattr(sys, "_git", None)
    commit = git[2] if git and len(git) > 2 else ""
    return f", built from {commit}" if commit else ""


def _check_version() -> Check:
    import ophis
    implementation = getattr(sys.implementation, "ophis_version", None)
    if implementation is None:
        return Check("version", FAIL, f"Python {platform_python()} is not an Ophis build",
                     "Tools/ophis/build.sh")
    if implementation != ophis.__version__:
        return Check("version", WARN,
                     f"interpreter says Ophis {implementation}, library says "
                     f"{ophis.__version__}{_built_from()}",
                     "Tools/ophis/build.sh")
    return Check("version", OK,
                 f"Ophis {implementation} on Python {platform_python()}{_built_from()}")


def platform_python() -> str:
    return _platform.python_version()


def _check_platform() -> Check:
    system, machine = sys.platform, _platform.machine()
    detail = f"{system} {machine}"
    if system == "darwin" and machine == "arm64":
        return Check("platform", OK, detail)
    return Check("platform", WARN, detail + " (only macOS on arm64 is tested)")


def _check_memory() -> Check:
    total = models.total_memory()
    if total is None:
        return Check("memory", WARN, "cannot tell how much memory this machine has")
    needed = models.CATALOG[models.DEFAULT_MODEL].min_memory
    detail = f"{total / GiB:.0f} GiB"
    if total < needed:
        return Check("memory", WARN,
                     f"{detail}; the default model wants {needed / GiB:.0f} GiB",
                     "use a machine with 16 GiB or more")
    return Check("memory", OK, detail)


def _check_engine():
    """The check, and the engine module (None if it cannot be loaded)."""
    try:
        with _quiet_stderr():
            engine = _load_engine()
    except ImportError as exc:
        return Check("engine", FAIL, f"_ophis_llm cannot be imported: {exc}",
                     "build it: Tools/ophis/build.sh"), None
    return Check("engine", OK, "_ophis_llm loaded"), engine


def _check_gpu(engine) -> Check:
    if engine is None:
        return Check("gpu", WARN, "no engine, so no devices to list")
    try:
        with _quiet_stderr():
            devices = list(engine.devices())
    except Exception as exc:
        return Check("gpu", WARN, f"cannot list devices: {exc}")
    gpus = [d for d in devices if d.get("type") == "gpu" and "MTL" in str(d.get("name", ""))]
    if gpus:
        return Check("gpu", OK, ", ".join(f"{d['name']} ({d.get('description', '')})" for d in gpus))
    names = ", ".join(str(d.get("name")) for d in devices) or "none"
    return Check("gpu", WARN, f"no Metal device (devices: {names}); inference will run on the CPU")


def _check_model(verify: bool) -> Check:
    entry = models.CATALOG[models.DEFAULT_MODEL]
    path = Path(models.default_model_path())
    setup = "ophis -m ophis.setup"
    if not path.is_file():
        return Check("model", WARN, f"{path} is not installed", setup)
    size = path.stat().st_size
    if path != models.installed_path(entry):
        return Check("model", OK, f"{path} ({size} bytes; a model of your own, not checked)")
    if size != entry.size:
        return Check("model", FAIL,
                     f"{path} is {size} bytes; {entry.name} should be {entry.size} bytes",
                     setup + " --force")
    if verify:
        try:
            models.verify(path, entry)
        except models.ChecksumError as exc:
            return Check("model", FAIL, str(exc), setup + " --force")
        return Check("model", OK, f"{path} (checksum verified)")
    return Check("model", OK, f"{path} (size matches; --verify checks the checksum)")


def _check_workbench() -> Check:
    included = sysconfig.get_config_var("OPHIS_WITH_WORKBENCH") == "yes"
    if not included:
        return Check("workbench", OK, "not included in this build")
    try:
        import ophis.workbench.entry  # noqa: F401
    except ImportError as exc:
        return Check("workbench", FAIL, f"built in but cannot be imported: {exc}",
                     "Tools/ophis/build.sh")
    return Check("workbench", OK, "included")


def _path_fix() -> str:
    exe = Path(sys.executable)
    sibling = Path(os.path.normpath(Path(sys.base_prefix) / ".." / "bin"))
    for directory in (sibling, exe.parent):
        if (directory / "ophis").exists():
            return f'export PATH="{directory}:$PATH"'
    # A build tree: the interpreter is `python.exe` or `python`, so no
    # directory on PATH would give an `ophis` command.  A link does.
    return f'ln -s "{exe}" DIR/ophis, where DIR is a directory on your PATH'


def _check_path() -> Check:
    found = shutil.which("ophis")
    if found is None:
        return Check("path", WARN, "no `ophis` on PATH", _path_fix())
    if os.path.realpath(found) == os.path.realpath(sys.executable):
        return Check("path", OK, f"{found}")
    return Check("path", WARN,
                 f"`ophis` on PATH is {found}, which is not this interpreter", _path_fix())


def _check_settings(env: Mapping) -> Check:
    found = sorted(f"{k}={v}" for k, v in env.items() if k.startswith("OPHIS_"))
    return Check("settings", OK, ", ".join(found) if found else "no OPHIS_* variables set")


def _check_posit() -> Check:
    try:
        result = _resolve_posit()
    except BaseException as exc:
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return Check("posit", FAIL, f"{type(exc).__name__}: {exc}")
    return Check("posit", OK, f'resolved "the number seven" to {result}')


def run_checks(*, verify: bool = False, run: bool = False,
               env: Mapping | None = None) -> list[Check]:
    env = os.environ if env is None else env
    engine_check, engine = _check_engine()
    checks = [
        _check_version(),
        _check_platform(),
        _check_memory(),
        engine_check,
        _check_gpu(engine),
        _check_model(verify),
        _check_workbench(),
        _check_path(),
        _check_settings(env),
    ]
    if run:
        checks.append(_check_posit())
    return checks


def _summary(checks: list[Check]) -> str:
    failed = sum(c.status == FAIL for c in checks)
    warned = sum(c.status == WARN for c in checks)
    if failed:
        return f"ophis doctor: {failed} failed, {warned} warning{'s' * (warned != 1)}"
    if warned:
        return f"ophis doctor: {warned} warning{'s' * (warned != 1)}, no failures"
    return "ophis doctor: ok"


def main(argv=None, *, out=None) -> int:
    out = out or sys.stdout
    parser = argparse.ArgumentParser(
        prog="python -m ophis.doctor",
        description="Check an Ophis installation. Read-only.")
    parser.add_argument("--json", action="store_true", help="print one JSON object")
    parser.add_argument("--verify", action="store_true",
                        help="checksum the model file (reads 7 GB)")
    parser.add_argument("--run", action="store_true",
                        help="resolve one real posit (loads the model)")
    args = parser.parse_args(argv)

    checks = run_checks(verify=args.verify, run=args.run)
    ok = not any(c.status == FAIL for c in checks)
    if args.json:
        import ophis
        json.dump({
            "ok": ok,
            "ophis_version": ophis.__version__,
            "python_version": platform_python(),
            "prefix": sys.prefix,
            "checks": [asdict(c) for c in checks],
        }, out, indent=2)
        out.write("\n")
    else:
        for c in checks:
            print(f"{c.status:<4}  {c.name:<9} {c.detail}", file=out)
            if c.fix and c.status != OK:
                print(f"{'':<16}fix: {c.fix}", file=out)
        print(_summary(checks), file=out)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
