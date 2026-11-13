"""python -m ophis.workbench connect | status | run script.py [args...]"""
from __future__ import annotations

import json
import os
import runpy
import sys
import urllib.error
import urllib.request

from ophis.workbench import server as W


def _pid_alive(pid: int) -> bool:
    """Whether `pid` names a live process. `os.kill(pid, 0)` sends no signal,
    just probes: ProcessLookupError (ESRCH) means the process is truly gone;
    any other OSError (PermissionError/EPERM, most commonly -- signaling a
    process owned by someone else) means it exists but we cannot prove it by
    signaling it, so it counts as alive."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _connect() -> int:
    info = W.read_discovery()
    if info is None:
        print("no workbench is serving in this directory (no .ophis/workbench.json)", file=sys.stderr)
        return 1
    if not _pid_alive(info["pid"]):
        print(f"stale discovery file: process {info['pid']} is gone", file=sys.stderr)
        return 1
    print(W.connect_command(info))
    return 0


def _status() -> int:
    info = W.read_discovery()
    if info is None:
        print("no workbench is serving in this directory")
        return 1
    if not _pid_alive(info["pid"]):
        print(f"stale discovery file: process {info['pid']} is gone")
        return 1
    print(f"serving: {info['url']} (pid {info['pid']})")
    health_url = info["url"].removesuffix("/mcp") + "/health"
    req = urllib.request.Request(health_url, headers={"Authorization": f"Bearer {info['token']}"})
    try:
        with urllib.request.urlopen(req, timeout=2) as r:
            data = json.loads(r.read())
    except (urllib.error.URLError, OSError, ValueError) as e:
        print(f"could not reach {health_url}: {e}")
        return 1
    if data.get("parked"):
        print(f"parked: {data['kind']} in {data['qualname']}")
    else:
        print("parked: nothing")
    return 0


def _run(argv: list[str]) -> int:
    if not argv:
        print("usage: python -m ophis.workbench run script.py [args...]", file=sys.stderr)
        return 2
    try:
        W.serve()
    except Exception as e:   # e.g. an explicitly taken OPHIS_WORKBENCH_PORT: log and do nothing (spec Sec8)
        print(f"ophis workbench: server unavailable ({e}); running the script without it", file=sys.stderr)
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
    cmd = argv[0] if argv else "connect"
    if cmd == "connect":
        return _connect()
    if cmd == "status":
        return _status()
    if cmd == "run":
        return _run(argv[1:])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
