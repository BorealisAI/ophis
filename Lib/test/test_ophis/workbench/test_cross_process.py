"""Cross-process: a real MCP client against a workbench server hosted by a
SEPARATE process started with OPHIS_WORKBENCH=1 (the way an agent actually
uses it).

This is the case the in-process tests cannot see. Under the fork,
OPHIS_WORKBENCH=1 installs the resolve hook with failures=True, and the hook
is process-wide: the interpreter calls it at a failing operation on *any*
thread -- including the server's own uvicorn/asyncio thread. That thread runs
EAFP failures of its own (h11's `Headers.__getitem__` raising IndexError for
`Sequence.__iter__` while parsing the NEXT request), whose try/except lives in
a caller frame, so `would_be_caught` cannot see it. Before the main-thread
rule in entry.make_handler, the first such failure parked the event loop
itself: the client's second request never got an answer, and nobody could
release the park because releasing it needs the server that is parked. Test 1
below is that regression (it hung/failed at the second tool call); test 2 is
the whole point of the feature, end to end.
"""
import asyncio
import json
import os
import subprocess
import sys
import time
import unittest

from test.support.import_helper import import_module

from test.test_ophis.support import OphisTestCase

import_module("mcp")
from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

needs_fork = unittest.skipUnless(hasattr(sys, "_ophis_set_resolve_hook"),
                                 "requires the Ophis fork")

IDLE_APP = """\
import sys
import ophis          # OPHIS_WORKBENCH=1: the server starts at import
sys.stdin.readline()  # stay alive (and off any failing operation) until the test says go
print("DONE", flush=True)
"""

FAILING_APP = """\
import sys
import ophis          # OPHIS_WORKBENCH=1: server + resolve hook (fork)

RATES = {"US": 0.07, "CA": 0.05}

def rate_for(region):
    return RATES[region]

def main():
    sys.stdin.readline()          # wait until a client has connected
    charged = []
    for region, amount in [("US", 100.0), ("APAC", 50.0), ("CA", 20.0)]:
        charged.append(round(amount * (1 + rate_for(region)), 2))   # APAC is uncaught -> parks
        print("charged", region, charged[-1], flush=True)
    print("TOTAL", sum(charged), flush=True)

main()
"""


def _kill(proc):
    """Leave nothing running and no pipe open, however the test got here."""
    if proc.poll() is None:
        proc.kill()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:  # pragma: no cover - defensive
            pass
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        if stream is not None and not stream.closed:
            try:
                stream.close()
            except OSError:  # pragma: no cover - defensive
                pass


def _client(info):
    return streamable_http_client(
        info["url"], http_client=create_mcp_http_client(headers={"Authorization": f"Bearer {info['token']}"}))


async def _tool(session, name, args=None):
    res = await session.call_tool(name, args or {})
    return json.loads(res.content[0].text)


class CrossProcessTests(OphisTestCase):
    def _spawn(self, source, timeout=30):
        """Start the app in its own process with OPHIS_WORKBENCH=1 and return
        (process, discovery info) once its server is reachable."""
        tmp_path = self.tmp_path
        (tmp_path / "app.py").write_text(source)
        env = {**os.environ, "OPHIS_WORKBENCH": "1",
               "OPHIS_WORKBENCH_TIMEOUT": "60"}
        env.pop("OPHIS_WORKBENCH_WAIT", None)
        proc = subprocess.Popen([sys.executable, "app.py"], cwd=tmp_path, env=env, text=True,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        discovery = tmp_path / ".ophis" / "workbench.json"
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                out, err = proc.communicate()
                self.fail(f"app exited early ({proc.returncode})\nstdout:\n{out}\nstderr:\n{err}")
            try:
                return proc, json.loads(discovery.read_text())
            except (OSError, ValueError):
                time.sleep(0.05)
        proc.kill()
        self.fail("the app never wrote .ophis/workbench.json")

    def test_a_client_completes_many_sequential_requests(self):
        """The wedge regression: before the fix the SECOND request was never
        answered, because parsing it raised inside h11 and parked the event loop."""
        proc, info = self._spawn(IDLE_APP)

        async def go():
            async with _client(info) as (r, w):
                async with ClientSession(r, w) as s:
                    await s.initialize()
                    return [await _tool(s, "status") for _ in range(5)]

        try:
            results = asyncio.run(asyncio.wait_for(go(), 60))
            self.assertEqual(len(results), 5)
            self.assertTrue(all(out.get("parked") is False for out in results), msg=results)
            proc.stdin.write("go\n")
            proc.stdin.flush()
            out, err = proc.communicate(timeout=30)
        finally:
            _kill(proc)
        self.assertEqual(proc.returncode, 0, err)
        self.assertIn("DONE", out)

    @needs_fork
    def test_an_uncaught_failure_parks_the_app_and_resolve_continues_it(self):
        """End to end: the app's own uncaught KeyError parks its main thread, the
        client inspects the live frame and resolves the failing operation, and the
        app runs to completion with the supplied value."""
        proc, info = self._spawn(FAILING_APP)

        async def go():
            async with _client(info) as (r, w):
                async with ClientSession(r, w) as s:
                    await s.initialize()
                    first = await _tool(s, "status")          # marks the server connected
                    self.assertIs(first.get("parked"), False, first)
                    proc.stdin.write("go\n")                  # let the app run into the failure
                    proc.stdin.flush()
                    deadline = time.monotonic() + 30
                    status = first
                    while not status.get("parked") and time.monotonic() < deadline:
                        await asyncio.sleep(0.05)
                        status = await _tool(s, "status")
                    self.assertIs(status.get("parked"), True, status)
                    self.assertEqual(status["kind"], "failure")
                    self.assertEqual(status["frame"]["qualname"], "rate_for")
                    self.assertEqual(status["failure"]["exception"], "KeyError: 'APAC'")
                    self.assertEqual((await _tool(s, "locals", {"frame_index": 0}))["region"], "'APAC'")
                    self.assertEqual((await _tool(s, "evaluate", {"frame_index": 0, "expr": "region.lower()"}))["value"], "'apac'")
                    return await _tool(s, "finish", {"action": "resolve", "value": "0.06"})

        try:
            self.assertIs(asyncio.run(asyncio.wait_for(go(), 90))["ok"], True)
            out, err = proc.communicate(timeout=30)
        finally:
            _kill(proc)
        self.assertEqual(proc.returncode, 0, err)
        self.assertIn("charged APAC 53.0", out)
        self.assertIn("TOTAL 181.0", out)
