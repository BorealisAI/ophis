# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""The workbench channel: how a parked process talks to the tool that operates it.

Nothing here listens. The tool (a separate program, which an agent launches)
creates a Unix socket; a process that parks connects out to it, says hello, and
then answers requests until it is released. The wire format is one JSON object
per line, in both directions, UTF-8:

    process -> tool   {"type": "hello", "protocol": 1, "pid": 4242,
                       "kind": "breakpoint" | "failure", "qualname": "...",
                       "file": "...", "line": 12}
    tool -> process   {"id": 7, "op": "evaluate",
                       "args": {"frame_index": 0, "expr": "n + 1"}}
    process -> tool   {"id": 7, "result": {...}}      the operation's result,
                                                       exactly as session.py
                                                       returns it
                      {"id": 7, "error": "..."}       the operation raised, was
                                                       refused, or was vetoed

The operations are the ten methods of `session.Session` named in OPERATIONS.
`finish` releases the parked thread and the process then closes the socket;
closing it is also how the tool learns that nothing is parked any more.

Threads. The parked thread only waits. While a session is open a reader thread
reads requests and each request runs on its own short-lived thread (so a
`finish` can arrive while a `rerun` is still running); replies are written one
at a time. Both go away when the session closes. No thread exists outside a
parked session.

The socket's directory and the socket itself must belong to the process's own
user and must not be writable by anyone else; otherwise the process refuses to
connect and acts as if nothing were listening.
"""
from __future__ import annotations

import hashlib
import json
import os
import socket
import stat
import struct
import sys
import tempfile
import threading
import time

from ophis.workbench import session as S

PROTOCOL = 1
OPERATIONS = ("status", "frames", "locals", "source", "evaluate", "swap", "revert", "rerun", "persist", "finish")

DEFAULT_SOCKET = os.path.join(".ophis", "workbench.sock")
_RETRY_INTERVAL = 0.25
_FINISH_REPLY_GRACE = 5.0
_MAX_LINE = 64 * 1024 * 1024
# The longest socket path the platform allows, not counting the terminating NUL.
_MAX_PATH = 103 if sys.platform == "darwin" or "bsd" in sys.platform else 107


class WorkbenchError(Exception):
    """The channel cannot be used as configured (for instance a socket path
    that is too long). Never raised for 'nobody is listening'."""


class WorkbenchThread(threading.Thread):
    """A thread the workbench itself started: the reader and the request threads.
    Code running on one of these is an operator's operation, not the program."""


_forked_thread_ident: int | None = None     # set in a forked child: that thread is the program's now


def on_workbench_thread() -> bool:
    if threading.get_ident() == _forked_thread_ident:
        return False
    return isinstance(threading.current_thread(), WorkbenchThread)


# -- where the socket is -----------------------------------------------------------

_default_path: str | None = None
_logged: set = set()


def default_socket_path(directory: str) -> str:
    """The socket for a project directory: `.ophis/workbench.sock` under it, or,
    when that path would be too long for a Unix socket, a short one in the
    temporary directory named by a hash of the project directory:
    <tempdir>/ophis-<uid>/<first 16 hex of sha256(directory)>.sock, or, when even
    that is too long (a long TMPDIR), /tmp/ophis-<uid>/<same>.sock. The tool
    (`workbench_mcp.py` in the examples repository) computes it the same way;
    keep the two identical."""
    directory = os.path.abspath(directory)
    path = os.path.join(directory, DEFAULT_SOCKET)
    if len(os.fsencode(path)) <= _MAX_PATH:
        return path
    digest = hashlib.sha256(os.fsencode(directory)).hexdigest()[:16]
    for base in (tempfile.gettempdir(), "/tmp"):
        path = os.path.join(base, f"ophis-{os.geteuid()}", digest + ".sock")
        if len(os.fsencode(path)) <= _MAX_PATH:
            return path
    return path        # nothing fits: the caller reports the path as too long


def remember_default_path() -> str:
    """Fix the default socket path from the current directory, once. Called when
    the workbench is enabled, so a later chdir does not move it."""
    global _default_path
    if _default_path is None:
        _default_path = default_socket_path(os.getcwd())
    return _default_path


def forget_default_path() -> None:
    global _default_path
    _default_path = None


def workbench_env(name: str, default: str | None = None) -> str | None:
    """Read one of the workbench's own library options (OPHIS_WORKBENCH_WAIT,
    OPHIS_WORKBENCH_*) through ophis.runtime.option: a scoped override, `-X
    ophis_workbench_*`, then the variable unless -E or -I. (The switches
    OPHIS_WORKBENCH and OPHIS_DISABLE_WORKBENCH are not read here: they are
    interpreter configuration, see the guard in entry.py.)"""
    from ophis import runtime
    return runtime.option(name[len("OPHIS_"):], default)


def socket_path() -> str:
    """OPHIS_WORKBENCH_SOCKET if set (made absolute against the current
    directory), else `.ophis/workbench.sock` under the directory the workbench
    was enabled in (or the short temporary-directory fallback, see
    default_socket_path)."""
    env = workbench_env("OPHIS_WORKBENCH_SOCKET")
    if env:
        return os.path.abspath(env)
    return remember_default_path()


def log_once(message: str) -> None:
    """One diagnostic line on stderr, not repeated."""
    if message not in _logged:
        _logged.add(message)
        print(f"ophis workbench: {message}", file=sys.stderr)


def refusal(path: str) -> str | None:
    """Why the process will not connect to `path`, or None when it may. A socket
    that does not exist is not a refusal (nobody is listening); one that exists
    but is not trustworthy is."""
    me = os.geteuid()
    directory = os.path.dirname(path) or "."
    try:
        d = os.stat(directory)
    except OSError:
        return None
    if d.st_uid != me:
        return f"the directory {directory} is not owned by this user"
    if d.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        return f"the directory {directory} is writable by others"
    try:
        s = os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISSOCK(s.st_mode):
        return f"{path} is not a socket"
    if s.st_uid != me:
        return f"the socket {path} is not owned by this user"
    if s.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        return f"the socket {path} is writable by others"
    return None


def peer_uid(sock: socket.socket) -> int:
    """The user id of the process at the other end of a connected Unix socket.
    Linux: SO_PEERCRED (struct ucred: pid, uid, gid). macOS and the BSDs:
    LOCAL_PEERCRED at level SOL_LOCAL (struct xucred: version, uid, ngroups,
    groups[16]; the uid is the second 32-bit word). Raises WorkbenchError where
    the platform has no such call."""
    if hasattr(socket, "SO_PEERCRED"):
        data = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        return struct.unpack("3i", data)[1]
    if sys.platform == "darwin" or "bsd" in sys.platform:
        data = sock.getsockopt(0, 1, 76)            # SOL_LOCAL = 0, LOCAL_PEERCRED = 1, sizeof(struct xucred) = 76
        return struct.unpack_from("=I", data, 4)[0]
    raise WorkbenchError(f"this platform ({sys.platform}) has no peer-credential call")


def _try_connect(path: str) -> socket.socket | None:
    """Connect to the tool, or return None: nobody is listening, the socket is
    not trustworthy (logged), or an audit hook vetoed the connection."""
    if len(os.fsencode(path)) > _MAX_PATH:
        raise WorkbenchError(f"the socket path is too long for a Unix socket ({len(os.fsencode(path))} bytes, "
                             f"at most {_MAX_PATH}): {path}; set OPHIS_WORKBENCH_SOCKET to a shorter path")
    why = refusal(path)
    if why is not None:
        log_once(f"not connecting: {why}")
        return None
    try:
        os.lstat(path)
    except OSError:
        return None                        # nothing there at all: nobody is listening
    try:
        sys.audit("ophis.workbench.connect", path)
    except Exception as e:
        log_once(f"the connection to {path} was vetoed ({type(e).__name__}: {e})")
        return None
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.settimeout(5.0)
        s.connect(path)
        s.settimeout(None)
        # The path checks above and connect() each look the path up: someone who
        # can write to a directory above it could swap in their own listener in
        # between. So trust nothing until the peer proves to be this user.
        try:
            uid = peer_uid(s)
        except WorkbenchError as e:
            s.close()
            log_once(f"not connecting to {path}: {e}")
            return None
        if uid != os.geteuid():
            s.close()
            log_once(f"not connecting to {path}: the listener belongs to user {uid}, not to this user")
            return None
        return s
    except OSError as e:
        s.close()
        if not isinstance(e, (FileNotFoundError, ConnectionRefusedError)):
            log_once(f"cannot connect to {path}: {e}")
        return None


# -- one connection ----------------------------------------------------------------

class Channel:
    """The connection of one parked session."""

    def __init__(self, sock: socket.socket, session: S.Session):
        self.sock = sock
        self.session = session
        self._write_lock = threading.Lock()
        self._closing = False
        self._finish_lock = threading.Lock()
        self._finishers: list = []            # events of `finish` requests still being answered
        self._reader: WorkbenchThread | None = None
        self._requests: list = []
        _connections.append(self)

    # wire

    def send(self, message: dict) -> None:
        data = (json.dumps(message, ensure_ascii=False, default=str) + "\n").encode("utf-8")
        with self._write_lock:
            self.sock.sendall(data)

    def start(self) -> None:
        frame = self.session.scope.frame(0)
        code = frame.f_code
        self.send({"type": "hello", "protocol": PROTOCOL, "pid": os.getpid(), "kind": self.session.kind,
                   "qualname": code.co_qualname, "file": code.co_filename, "line": frame.f_lineno})
        self._reader = WorkbenchThread(target=self._read_loop, name="ophis-workbench-reader", daemon=True)
        self._reader.start()

    def _read_loop(self) -> None:
        try:
            with self.sock.makefile("rb") as f:
                while True:
                    line = f.readline(_MAX_LINE)
                    if not line:
                        break
                    if not line.strip():
                        continue
                    request = WorkbenchThread(target=self._serve, args=(line,), name="ophis-workbench-request",
                                              daemon=True)
                    self._requests = [r for r in self._requests if r.is_alive()] + [request]
                    request.start()
        except (OSError, ValueError):
            pass
        finally:
            if not self._closing:
                self.session.abandon()         # the tool went away: continue / decline

    def _serve(self, line: bytes) -> None:
        rid = None
        done = None
        try:
            try:
                message = json.loads(line)
            except ValueError as e:
                raise _Refused(f"not valid JSON: {e}")
            if not isinstance(message, dict) or not isinstance(message.get("op"), str):
                raise _Refused("a request is a JSON object with a string 'op'")
            rid = message.get("id")
            op = message["op"]
            args = message.get("args", {})
            if op not in OPERATIONS:
                raise _Refused(f"unknown operation {op!r}")
            if not isinstance(args, dict):
                raise _Refused("'args' must be an object")
            try:
                sys.audit("ophis.workbench.request", op)
            except Exception as e:
                raise _Refused(f"vetoed by an audit hook ({type(e).__name__}: {e})")
            if op == "finish":
                # Released the moment finish() sets the outcome, so this reply
                # must be written before close() shuts the socket: register
                # before running it. A refused finish (wrong action, bad value)
                # is registered too but finishes at once and nobody waits on it
                # for long; each request has its own event, so one request's
                # reply never stands in for another's.
                done = threading.Event()
                with self._finish_lock:
                    self._finishers.append(done)
            reply = {"id": rid, "result": getattr(self.session, op)(**args)}
        except _Refused as e:
            reply = {"id": rid, "error": str(e)}
        except Exception as e:                 # a bad argument, or the operation itself raised
            reply = {"id": rid, "error": str(e)}
        try:
            try:
                self.send(reply)
            except OSError:
                pass
            except (TypeError, ValueError, RecursionError) as e:      # a result that cannot be serialised
                try:
                    self.send({"id": rid, "error": f"the result cannot be sent: {type(e).__name__}: {e}"})
                except OSError:
                    pass
        finally:
            if done is not None:
                with self._finish_lock:
                    self._finishers.remove(done)
                done.set()

    def close(self) -> None:
        """Close the socket. If a `finish` is being answered, let its reply out first."""
        self._closing = True
        with self._finish_lock:
            pending = list(self._finishers)
        for done in pending:
            done.wait(_FINISH_REPLY_GRACE)
        if self in _connections:
            _connections.remove(self)
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()
        # Wait for our own threads, so that "no workbench thread after release"
        # is true when park() returns. A request still running an operation
        # (a long rerun) is not waited for: it is a daemon and ends with it.
        me = threading.current_thread()
        reader = self._reader
        if reader is not None and reader is not me:
            reader.join(2.0)
        for request in self._requests:
            if request is not me and request.name == "ophis-workbench-request":
                request.join(0.5)


class _Refused(Exception):
    pass


# -- parking -------------------------------------------------------------------------

def _require_enabled() -> None:
    """The guard (defined in entry.py) enforced here too, at the lowest point,
    so that calling the channel directly cannot get around it."""
    from ophis.workbench import entry          # imported late: entry imports this module
    entry.require()


def dial(session: S.Session, *, retry: bool) -> Channel | None:
    """Connect `session` to the tool and say hello. None when nobody is listening
    (with `retry`, only after waiting for the session's deadline, if it has one,
    or for as long as the session stays open if it has none)."""
    _require_enabled()
    path = socket_path()
    announced = False
    deadline = session.deadline()
    while session.outcome is None:
        sock = _try_connect(path)
        if sock is not None:
            chan = Channel(sock, session)
            try:
                chan.start()
            except OSError:
                chan.close()
                return None                    # the tool hung up already
            return chan
        if not retry:
            return None
        remaining = None if deadline is None else deadline - time.monotonic()
        if remaining is not None and remaining <= 0:
            return None
        if not announced:
            announced = True
            print(f"ophis workbench: waiting for a tool on {path}", file=sys.stderr)
        session.pause(_RETRY_INTERVAL if remaining is None else min(_RETRY_INTERVAL, remaining))
    return None


def park(kind: str, frames, *, failure=None, timeout: float | None = None, wait: str = "connected"):
    """Open a session over `frames`, connect it to the tool, and block until it
    is released. Returns the outcome (`("continue",)`, `("resolve", value)` or
    `("decline",)`), or None when nobody is listening, in which case nothing was
    parked and the caller decides what to do. With wait="always" the process
    keeps looking for a tool until the session's deadline (a failure) or until a
    tool appears (a breakpoint)."""
    _require_enabled()
    sess = S.open_session(kind, frames, failure=failure, timeout=timeout)
    try:
        chan = dial(sess, retry=(wait == "always"))
        if chan is None:
            return None
        try:
            return sess.wait()
        finally:
            chan.close()
    finally:
        sess.abandon()


# -- fork ------------------------------------------------------------------------------

_connections: list = []                          # channels open in this process


def _after_fork_in_child() -> None:
    """A child of os.fork() inherits the parent's session and a copy of the
    channel's socket. It drops both, without telling the tool anything (closing
    its copy does not close the parent's), so it starts unparked."""
    global _forked_thread_ident
    S.reset_after_fork()
    _forked_thread_ident = threading.get_ident()      # this thread is the program's now, even if it was a request thread
    for chan in list(_connections):
        try:
            os.close(chan.sock.detach())     # close() would wait for the reader's file object
        except OSError:
            pass
    _connections.clear()


os.register_at_fork(after_in_child=_after_fork_in_child)
