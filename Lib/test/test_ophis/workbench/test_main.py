"""python -m ophis.workbench: connect prints the claude command, status reports, run launches a script with the server up."""
import json
import os
import subprocess
import sys
import time

from test.support.import_helper import import_module
from test.test_ophis.support import OphisTestCase

import_module("mcp")

IDLE_APP = ("import ophis.workbench.server as W\n"
            "W.serve(breakpoint_hook=False, failures=False)\n"
            "import sys\n"
            "sys.stdin.readline()\n")


def _spawn_idle_server(tmp_path, timeout=30):
    """Start a bare workbench server (no fork, no hooks) in its own process
    and return (process, discovery info) once it is reachable -- the same
    subprocess-hosted-server pattern as tests/workbench/test_cross_process.py."""
    (tmp_path / "app.py").write_text(IDLE_APP)
    env = {**os.environ}
    proc = subprocess.Popen([sys.executable, "app.py"], cwd=tmp_path, env=env, text=True,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    discovery = tmp_path / ".ophis" / "workbench.json"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            out, err = proc.communicate()
            raise AssertionError(f"app exited early ({proc.returncode})\nstdout:\n{out}\nstderr:\n{err}")
        try:
            return proc, json.loads(discovery.read_text())
        except (OSError, ValueError):
            time.sleep(0.05)
    proc.kill()
    raise AssertionError("the app never wrote .ophis/workbench.json")


def _kill(proc):
    if proc.poll() is None:
        proc.kill()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:  # pragma: no cover - defensive
            pass


class MainTests(OphisTestCase):

    def test_connect_without_a_server_says_so(self):
        tmp_path = self.tmp_path
        r = subprocess.run([sys.executable, "-m", "ophis.workbench", "connect"], cwd=tmp_path,
                           capture_output=True, text=True, env={**os.environ})
        self.assertEqual(r.returncode, 1)
        self.assertIn("no workbench", (r.stdout + r.stderr).lower())

    def test_connect_prints_the_command_from_discovery(self):
        tmp_path = self.tmp_path
        (tmp_path / ".ophis").mkdir()
        (tmp_path / ".ophis" / "workbench.json").write_text(json.dumps(
            {"url": "http://127.0.0.1:5555/mcp", "token": "tok", "pid": 1, "started": 0}))
        r = subprocess.run([sys.executable, "-m", "ophis.workbench", "connect"], cwd=tmp_path,
                           capture_output=True, text=True, env={**os.environ})
        self.assertEqual(r.returncode, 0)
        self.assertIn("claude mcp add --transport http ophis-workbench http://127.0.0.1:5555/mcp", r.stdout)
        self.assertIn("Bearer tok", r.stdout)

    def test_status_reports_serving_and_nothing_parked_against_a_live_server(self):
        tmp_path = self.tmp_path
        proc, info = _spawn_idle_server(tmp_path)
        try:
            r = subprocess.run([sys.executable, "-m", "ophis.workbench", "status"], cwd=tmp_path,
                               capture_output=True, text=True, env={**os.environ},
                               timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(f"serving: {info['url']} (pid {info['pid']})", r.stdout)
            self.assertIn("parked: nothing", r.stdout)
        finally:
            _kill(proc)

    def test_status_reports_a_stale_pid_as_an_error(self):
        tmp_path = self.tmp_path
        (tmp_path / ".ophis").mkdir()
        (tmp_path / ".ophis" / "workbench.json").write_text(json.dumps(
            {"url": "http://127.0.0.1:5555/mcp", "token": "tok", "pid": 999999, "started": 0}))
        r = subprocess.run([sys.executable, "-m", "ophis.workbench", "status"], cwd=tmp_path,
                           capture_output=True, text=True, env={**os.environ})
        self.assertEqual(r.returncode, 1)
        self.assertIn("stale discovery file: process 999999 is gone", r.stdout + r.stderr)

    def test_run_starts_the_server_and_runs_the_script(self):
        tmp_path = self.tmp_path
        script = tmp_path / "app.py"
        script.write_text("import json, pathlib, sys\n"
                          "info = json.loads(pathlib.Path('.ophis/workbench.json').read_text())\n"
                          "print('SERVING', info['url'].startswith('http://127.0.0.1:'), sys.argv[1:])\n")
        r = subprocess.run([sys.executable, "-m", "ophis.workbench", "run", str(script), "a", "b"], cwd=tmp_path,
                           capture_output=True, text=True, env={**os.environ}, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("SERVING True ['a', 'b']", r.stdout)

    def test_run_still_runs_the_script_when_serve_raises(self):
        tmp_path = self.tmp_path
        # spec Sec8: a server that fails to start (e.g. an explicitly taken
        # OPHIS_WORKBENCH_PORT) logs and does nothing -- `run` must still run the
        # script rather than crashing before it gets the chance to.
        import socket
        held = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        held.bind(("127.0.0.1", 0))
        held.listen(1)
        taken_port = held.getsockname()[1]
        try:
            script = tmp_path / "app.py"
            script.write_text("print('SCRIPT RAN')\n")
            env = {**os.environ, "OPHIS_WORKBENCH_PORT": str(taken_port)}
            r = subprocess.run([sys.executable, "-m", "ophis.workbench", "run", str(script)], cwd=tmp_path,
                               capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("SCRIPT RAN", r.stdout)
            self.assertNotEqual(r.stderr.strip(), "", "a diagnostic line is expected on stderr")
        finally:
            held.close()

    def test_importing_ophis_without_the_flag_never_imports_the_workbench(self):
        tmp_path = self.tmp_path
        env = {**os.environ}
        env.pop("OPHIS_WORKBENCH", None)
        r = subprocess.run([sys.executable, "-c", "import ophis, sys; print('ophis.workbench' in sys.modules)"],
                           cwd=tmp_path, capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "False")

    def test_run_puts_the_scripts_directory_first_on_sys_path(self):
        tmp_path = self.tmp_path
        # runpy.run_path() (unlike `python script.py`) does not put the script's
        # own directory on sys.path, so a sibling import fails unless `run`
        # inserts it itself -- and it must do so even when invoked from a
        # different cwd, since that is the whole point of the fix.
        script_dir = tmp_path / "proj"
        script_dir.mkdir()
        (script_dir / "helper.py").write_text("VALUE = 7\n")
        (script_dir / "app.py").write_text("import helper\nprint('HELPER', helper.VALUE)\n")
        other_cwd = tmp_path / "elsewhere"
        other_cwd.mkdir()
        r = subprocess.run([sys.executable, "-m", "ophis.workbench", "run", str(script_dir / "app.py")],
                           cwd=other_cwd, capture_output=True, text=True,
                           env={**os.environ}, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("HELPER 7", r.stdout)

    def test_importing_ophis_with_the_flag_serves_and_writes_discovery(self):
        tmp_path = self.tmp_path
        env = {**os.environ, "OPHIS_WORKBENCH": "1"}
        r = subprocess.run([sys.executable, "-c",
                           "import ophis, pathlib\n"
                           "print((pathlib.Path('.ophis') / 'workbench.json').exists())\n"
                           "ophis.workbench.stop()\n"],
                           cwd=tmp_path, capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("True", r.stdout.splitlines())
