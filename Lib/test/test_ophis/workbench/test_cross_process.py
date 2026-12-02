# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Cross-process: the workbench in a SEPARATE process started with
OPHIS_WORKBENCH=1 (the way an agent actually uses it), operated through the
channel by a minimal test client. This is the case the in-process tests cannot
see: the real hooks installed by `import ophis`, the resolve hook firing on the
program's own failing operation, nothing listening in the process."""
import json
import os
import subprocess
import sys
import unittest

from test.test_ophis.support import OphisTestCase
from test.test_ophis.workbench._client import Tool, ToolThread

needs_fork = unittest.skipUnless(hasattr(sys, "_ophis_set_resolve_hook"), "requires the Ophis fork")

PROBE = '''
import json, os, socket, stat, threading

def probe():
    listening = []
    for fd in range(256):
        try:
            st = os.fstat(fd)
        except OSError:
            continue
        if stat.S_ISSOCK(st.st_mode):
            s = socket.socket(fileno=os.dup(fd))      # a dup; the family is detected
            try:
                # A socket that was connected out has no name of its own; one
                # that listens (or accepts) is bound. (SO_ACCEPTCONN is not
                # available for Unix sockets on macOS.)
                if s.getsockname():
                    listening.append(fd)
            finally:
                s.close()
    return {"listening": listening,
            "threads": sorted(t.name for t in threading.enumerate() if t.name.startswith("ophis-workbench"))}
'''

BREAKPOINT_APP = PROBE + '''
import ophis
print("BEFORE", json.dumps(probe()), flush=True)
total = 5
breakpoint()
print("AFTER", json.dumps(probe()), total * 2, flush=True)
'''

FAILING_APP = PROBE + '''
import ophis

RATES = {"US": 0.07, "CA": 0.05}

def rate_for(region):
    return RATES[region]

def main():
    print("BEFORE", json.dumps(probe()), flush=True)
    charged = []
    for region, amount in [("US", 100.0), ("APAC", 50.0), ("CA", 20.0)]:
        charged.append(round(amount * (1 + rate_for(region)), 2))   # APAC is uncaught: parks
        print("charged", region, charged[-1], flush=True)
    print("AFTER", json.dumps(probe()), flush=True)
    print("TOTAL", sum(charged), flush=True)

main()
'''


class CrossProcessTests(OphisTestCase):
    def setUp(self):
        super().setUp()
        self.sock = self.tmp_path / "wb.sock"

    def _run(self, source, tool_script=None, timeout=60, extra_env=None, listen=True):
        (self.tmp_path / "app.py").write_text(source)
        env = {**os.environ, "OPHIS_WORKBENCH": "1", "OPHIS_WORKBENCH_SOCKET": str(self.sock),
               "OPHIS_WORKBENCH_TIMEOUT": "60", **(extra_env or {})}
        env.pop("OPHIS_WORKBENCH_WAIT", None)
        env.pop("OPHIS_DISABLE_WORKBENCH", None)
        tool = None
        tt = None
        if listen:
            tool = Tool(self.sock)
            self.addCleanup(tool.close)
            tt = ToolThread(tool, tool_script, timeout=timeout)
        r = subprocess.run([sys.executable, "app.py"], cwd=self.tmp_path, env=env, capture_output=True,
                           text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        return r, (tt.join() if tt else None)

    @staticmethod
    def _line(out, tag):
        for line in out.splitlines():
            if line.startswith(tag + " "):
                return line[len(tag) + 1:]
        raise AssertionError(f"no {tag} line in {out!r}")

    def test_a_breakpoint_is_operated_and_nothing_listens_before_during_or_after(self):
        seen = {}

        def script(conn):
            seen["hello"] = conn.hello
            seen["during"] = conn.result("evaluate", frame_index=0, expr="probe()")["value"]
            seen["total"] = conn.result("locals", frame_index=0)["total"]
            return conn.result("finish", action="continue")

        r, finished = self._run(BREAKPOINT_APP, script)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(finished, {"ok": True, "action": "continue"})
        self.assertEqual(seen["hello"]["kind"], "breakpoint")
        self.assertEqual(seen["total"], "5")
        before = json.loads(self._line(r.stdout, "BEFORE"))
        self.assertEqual(before, {"listening": [], "threads": []})
        after = self._line(r.stdout, "AFTER")
        self.assertEqual(json.loads(after.rsplit(" ", 1)[0]), {"listening": [], "threads": []})
        self.assertTrue(after.endswith(" 10"))
        # while parked: still no listening socket; the channel's own threads exist
        self.assertIn("'listening': []", seen["during"])
        self.assertIn("ophis-workbench-reader", seen["during"])

    @needs_fork
    def test_an_uncaught_failure_parks_the_app_and_resolve_continues_it(self):
        seen = {}

        def script(conn):
            st = conn.result("status")
            seen["kind"] = st["kind"]
            seen["frame"] = st["frame"]["qualname"]
            seen["exception"] = st["failure"]["exception"]
            seen["region"] = conn.result("locals", frame_index=0)["region"]
            seen["lower"] = conn.result("evaluate", frame_index=0, expr="region.lower()")["value"]
            return conn.result("finish", action="resolve", value="0.06")

        r, finished = self._run(FAILING_APP, script)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIs(finished["ok"], True)
        self.assertEqual((seen["kind"], seen["frame"], seen["exception"]), ("failure", "rate_for", "KeyError: 'APAC'"))
        self.assertEqual((seen["region"], seen["lower"]), ("'APAC'", "'apac'"))
        self.assertIn("charged APAC 53.0", r.stdout)
        self.assertIn("TOTAL 181.0", r.stdout)
        self.assertEqual(json.loads(self._line(r.stdout, "BEFORE")), {"listening": [], "threads": []})
        self.assertEqual(json.loads(self._line(r.stdout, "AFTER")), {"listening": [], "threads": []})

    @needs_fork
    def test_a_declined_failure_raises_the_original_error(self):
        r, _ = self._run(FAILING_APP, lambda conn: conn.result("finish", action="decline"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("KeyError: 'APAC'", r.stderr)

    @needs_fork
    def test_with_nobody_listening_a_failure_is_declined_at_once(self):
        r, _ = self._run(FAILING_APP, listen=False, timeout=30)
        self.assertEqual(r.returncode, 1)
        self.assertIn("KeyError: 'APAC'", r.stderr)

    def test_with_nobody_listening_a_breakpoint_prints_one_line_and_continues(self):
        r, _ = self._run(BREAKPOINT_APP, listen=False, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("no tool is listening", r.stderr)
        self.assertTrue(self._line(r.stdout, "AFTER").endswith(" 10"))
