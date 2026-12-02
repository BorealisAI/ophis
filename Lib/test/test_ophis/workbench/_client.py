# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""A minimal standard-library stand-in for the workbench tool: it creates the
socket, accepts the parked process and speaks the channel's JSON lines."""
import json
import os
import socket


class Tool:
    def __init__(self, path):
        self.path = str(path)
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.listener.bind(self.path)
        os.chmod(self.path, 0o600)
        self.listener.listen(8)

    def accept(self, timeout=10):
        self.listener.settimeout(timeout)
        sock, _ = self.listener.accept()
        return Conn(sock, timeout)

    def close(self):
        self.listener.close()
        try:
            os.unlink(self.path)
        except OSError:
            pass


class Conn:
    def __init__(self, sock, timeout=10):
        sock.settimeout(timeout)
        self.sock = sock
        self.file = sock.makefile("rb")
        self.next_id = 0
        self.hello = self.read()

    def read(self):
        line = self.file.readline()
        if not line:
            raise EOFError("the process closed the connection")
        return json.loads(line)

    def send(self, message):
        self.sock.sendall((json.dumps(message) + "\n").encode())

    def call(self, op, **args):
        self.next_id += 1
        self.send({"id": self.next_id, "op": op, "args": args})
        reply = self.read()
        assert reply["id"] == self.next_id, reply
        return reply

    def result(self, op, **args):
        reply = self.call(op, **args)
        assert "result" in reply, reply
        return reply["result"]

    def closed(self, timeout=5):
        """True once the process has closed its end."""
        self.sock.settimeout(timeout)
        try:
            return self.file.readline() == b""
        except (socket.timeout, TimeoutError):
            return False

    def close(self):
        try:
            self.file.close()
            self.sock.close()
        except OSError:
            pass


class ToolThread:
    """Run `script(conn)` on a thread against the next process that connects:
    the parked thread is often the test's own, so the tool cannot be."""

    def __init__(self, tool, script, timeout=10):
        import threading
        self.result = None
        self.error = None
        self.connected = threading.Event()

        def run():
            try:
                conn = tool.accept(timeout)
                self.connected.set()
                try:
                    self.result = script(conn)
                finally:
                    conn.close()
            except BaseException as e:      # reported by join()
                self.error = e

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()

    def join(self, timeout=15):
        self.thread.join(timeout)
        assert not self.thread.is_alive(), "the tool script did not finish"
        if self.error is not None:
            raise self.error
        return self.result
