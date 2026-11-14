"""The guard: one function decides whether the workbench may be used, and every
way into parking passes it. Environment, -X option, -E and -I, precedence, the
two audit events (seen and vetoed), and that nothing parks around the guard."""
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

from ophis.workbench import channel, entry, session as S
from ophis.workbench.entry import WorkbenchDisabled

from test.test_ophis.support import OphisTestCase
from test.test_ophis.workbench._client import Tool, ToolThread

_audit_listeners = []


def _audit_dispatch(event, args):
    if event.startswith("ophis.workbench."):
        for listener in list(_audit_listeners):
            listener(event, args)


sys.addaudithook(_audit_dispatch)      # hooks cannot be removed; the listeners can


class GuardFunctionTests(OphisTestCase):
    def setUp(self):
        super().setUp()
        self.delenv("OPHIS_DISABLE_WORKBENCH", raising=False)
        self.setattr(sys, "_xoptions", {k: v for k, v in sys._xoptions.items() if k != "ophis_disable_workbench"})

    def test_nothing_set_means_allowed(self):
        self.assertIsNone(entry.disabled_reason())
        entry.require()

    def test_the_environment_variable_disables(self):
        for value in ("1", "true", "yes", "on", "anything"):
            self.setenv("OPHIS_DISABLE_WORKBENCH", value)
            self.assertIn("OPHIS_DISABLE_WORKBENCH", entry.disabled_reason(), value)
            with self.assertRaises(WorkbenchDisabled):
                entry.require()

    def test_the_variable_set_to_a_false_word_does_not_disable(self):
        for value in ("", "0", "false", "no", "off"):
            self.setenv("OPHIS_DISABLE_WORKBENCH", value)
            self.assertIsNone(entry.disabled_reason(), value)

    def test_the_x_option_disables(self):
        sys._xoptions["ophis_disable_workbench"] = True
        self.assertIn("-X ophis_disable_workbench", entry.disabled_reason())
        sys._xoptions["ophis_disable_workbench"] = "1"
        self.assertIsNotNone(entry.disabled_reason())
        sys._xoptions["ophis_disable_workbench"] = "0"
        self.assertIsNone(entry.disabled_reason())

    def test_either_level_alone_is_enough_and_both_together_too(self):
        self.setenv("OPHIS_DISABLE_WORKBENCH", "1")
        sys._xoptions["ophis_disable_workbench"] = True
        self.assertIsNotNone(entry.disabled_reason())

    def test_it_is_read_afresh_each_time(self):
        self.assertIsNone(entry.disabled_reason())
        self.setenv("OPHIS_DISABLE_WORKBENCH", "1")
        self.assertIsNotNone(entry.disabled_reason())
        self.delenv("OPHIS_DISABLE_WORKBENCH")
        self.assertIsNone(entry.disabled_reason())

    def test_enable_raises_when_disabled_and_installs_nothing(self):
        self.setenv("OPHIS_DISABLE_WORKBENCH", "1")
        hook = sys.breakpointhook
        with self.assertRaises(WorkbenchDisabled):
            entry.enable()
        self.assertIs(sys.breakpointhook, hook)
        self.assertFalse(entry.enabled())

    def test_the_workbench_is_the_only_caller_of_the_parking_function(self):
        lib = Path(entry.__file__).parents[1]
        callers = []
        for path in lib.rglob("*.py"):
            text = path.read_text()
            for m in re.finditer(r"channel\.park\(", text):
                callers.append(path.name)
        self.assertEqual(callers, ["entry.py"], "channel.park must be called from entry.py's _park, once")
        for name in ("channel.py", "session.py"):
            text = (lib / "workbench" / name).read_text()
            self.assertNotIn("disabled_reason", text)
            self.assertNotIn("WorkbenchDisabled", text)


class GuardedParkingTests(OphisTestCase):
    """Each path to parking, with a tool listening and ready to answer: the guard
    stops it before the process connects."""

    def setUp(self):
        super().setUp()
        self.chdir(self.tmp_path)
        self.sock = self.tmp_path / "wb.sock"
        self.setenv("OPHIS_WORKBENCH_SOCKET", str(self.sock))
        self.delenv("OPHIS_WORKBENCH_WAIT", raising=False)
        self.delenv("OPHIS_DISABLE_WORKBENCH", raising=False)
        S.close_current()
        self.addCleanup(S.close_current)
        old_hook = sys.breakpointhook
        self.addCleanup(setattr, sys, "breakpointhook", old_hook)
        self.tool = Tool(self.sock)
        self.addCleanup(self.tool.close)
        self.connects = []
        _audit_listeners.append(self._record)
        self.addCleanup(_audit_listeners.remove, self._record)

    def _record(self, event, args):
        if event == "ophis.workbench.connect":
            self.connects.append(args[0])

    def test_the_breakpoint_hook_does_not_park_once_disabled(self):
        entry.install_breakpointhook()
        calls = []
        entry._previous_breakpointhook = lambda *a, **k: calls.append("previous")
        self.setenv("OPHIS_DISABLE_WORKBENCH", "1")
        breakpoint()
        self.assertEqual(calls, ["previous"])
        self.assertEqual(self.connects, [])
        self.assertIsNone(S.current())

    def test_the_failure_handler_declines_once_disabled(self):
        from ophis.resolve import FailureContext
        h = entry.make_handler(timeout=5, boundary=sys._getframe(0))
        self.setenv("OPHIS_DISABLE_WORKBENCH", "1")
        ctx = FailureContext(op="subscript", frame=sys._getframe(0), operands=({}, "k"), exception=KeyError("k"))
        self.assertIsNone(h(ctx))
        self.assertEqual(self.connects, [])
        self.assertIsNone(S.current())

    def test_the_guard_is_checked_every_time_not_once(self):
        """Enabled and parked once; disabled; enabled again and it parks again."""
        entry.install_breakpointhook()
        box = []

        def work():
            breakpoint()
            box.append(1)

        def operate():
            tt = ToolThread(self.tool, lambda c: c.result("finish", action="continue"))
            t = threading.Thread(target=work, daemon=True)
            t.start()
            tt.join()
            t.join(5)

        operate()
        self.assertEqual(len(self.connects), 1)
        self.setenv("OPHIS_DISABLE_WORKBENCH", "1")
        entry._previous_breakpointhook = lambda *a, **k: None
        work()
        self.assertEqual(len(self.connects), 1)
        self.delenv("OPHIS_DISABLE_WORKBENCH")
        operate()
        self.assertEqual(len(self.connects), 2)
        self.assertEqual(len(box), 3)

    def test_the_parking_helper_itself_raises(self):
        self.setenv("OPHIS_DISABLE_WORKBENCH", "1")
        with self.assertRaises(WorkbenchDisabled):
            entry._park("breakpoint", S.frames_from(sys._getframe(0)))
        self.assertEqual(self.connects, [])

    # -- audit events -------------------------------------------------------------

    def test_the_connect_event_is_raised_with_the_socket_path(self):
        entry.install_breakpointhook()
        tt = ToolThread(self.tool, lambda c: c.result("finish", action="continue"))
        t = threading.Thread(target=breakpoint, daemon=True)
        t.start()
        tt.join()
        t.join(5)
        self.assertEqual(self.connects, [str(self.sock)])

    def test_a_vetoed_connect_is_treated_as_nobody_listening(self):
        def veto(event, args):
            if event == "ophis.workbench.connect":
                raise RuntimeError("no")
        _audit_listeners.append(veto)
        self.addCleanup(_audit_listeners.remove, veto)
        self.assertIsNone(channel.park("failure", S.frames_from(sys._getframe(0)), timeout=5))
        self.tool.listener.settimeout(0.3)
        with self.assertRaises(OSError):                 # nothing ever connected
            self.tool.listener.accept()

    def test_the_request_event_names_the_operation_and_a_veto_returns_an_error_and_goes_on(self):
        seen = []

        def listener(event, args):
            if event == "ophis.workbench.request":
                seen.append(args[0])
                if args[0] == "evaluate":
                    raise RuntimeError("evaluate is not allowed here")
        _audit_listeners.append(listener)
        self.addCleanup(_audit_listeners.remove, listener)
        box = {}
        ready = threading.Event()

        def work():
            n = 3
            ready.set()
            box["outcome"] = channel.park("breakpoint", S.frames_from(sys._getframe(0)))

        t = threading.Thread(target=work, daemon=True)
        t.start()
        conn = self.tool.accept()
        self.assertIn("vetoed", conn.call("evaluate", frame_index=0, expr="n")["error"])
        self.assertEqual(conn.result("locals", frame_index=0)["n"], "3")       # the session continues
        conn.result("finish", action="continue")
        t.join(5)
        conn.close()
        self.assertEqual(seen, ["evaluate", "locals", "finish"])
        self.assertEqual(box["outcome"], ("continue",))


class GuardProcessTests(OphisTestCase):
    """The levels as a real process sees them: environment, -X, -E, -I."""

    def setUp(self):
        super().setUp()
        self.sock = self.tmp_path / "wb.sock"
        self.tool = Tool(self.sock)
        self.addCleanup(self.tool.close)

    PROGRAM = (
        "import sys, ophis\n"
        "import ophis.workbench as W\n"
        "print('HOOK', sys.breakpointhook.__module__, W.enabled())\n"
        "try:\n"
        "    W.enable()\n"
        "    print('ENABLE ok')\n"
        "except W.WorkbenchDisabled as e:\n"
        "    print('ENABLE refused', e)\n"
        "if sys.breakpointhook is sys.__breakpointhook__:\n"
        "    sys.breakpointhook = lambda *a, **k: print('plain breakpoint')\n"
        "breakpoint()\n"
        "print('AFTER')\n"
    )

    def _run(self, *flags, env=None, program=None, stdin=subprocess.DEVNULL):
        e = {**os.environ, "OPHIS_WORKBENCH_SOCKET": str(self.sock)}
        for name in ("OPHIS_WORKBENCH", "OPHIS_DISABLE_WORKBENCH", "OPHIS_WORKBENCH_WAIT", "PYTHONBREAKPOINT"):
            e.pop(name, None)
        e.update(env or {})
        e["PYTHONBREAKPOINT"] = "0"          # a disabled breakpoint() must not open pdb in a test
        return subprocess.run([sys.executable, *flags, "-c", program or self.PROGRAM], cwd=self.tmp_path, env=e,
                              capture_output=True, text=True, timeout=60, stdin=stdin)

    def _assert_never_connected(self):
        self.tool.listener.settimeout(0.2)
        with self.assertRaises(OSError):
            self.tool.listener.accept()

    def test_the_environment_variable_stops_import_enabling_and_enable(self):
        r = self._run(env={"OPHIS_WORKBENCH": "1", "OPHIS_DISABLE_WORKBENCH": "1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("HOOK sys False", r.stdout)           # the hook was never installed
        self.assertIn("ENABLE refused the workbench is disabled", r.stdout)
        self.assertIn("not started (the workbench is disabled: OPHIS_DISABLE_WORKBENCH is set)", r.stderr)
        self.assertEqual(r.stderr.count("not started"), 1)
        self.assertIn("AFTER", r.stdout)
        self._assert_never_connected()

    def test_the_x_option_stops_it_too(self):
        r = self._run("-X", "ophis_disable_workbench", env={"OPHIS_WORKBENCH": "1"})
        self.assertIn("HOOK sys False", r.stdout)
        self.assertIn("ENABLE refused", r.stdout)
        self.assertIn("-X ophis_disable_workbench was given", r.stderr)
        self.assertIn("AFTER", r.stdout)
        self._assert_never_connected()

    def test_disable_wins_over_enable_under_E_and_I(self):
        for flag in ("-E", "-I"):
            r = self._run(flag, env={"OPHIS_WORKBENCH": "1", "OPHIS_DISABLE_WORKBENCH": "1"})
            self.assertEqual(r.returncode, 0, (flag, r.stderr))
            self.assertIn("HOOK sys False", r.stdout, flag)
            self.assertIn("ENABLE refused", r.stdout, flag)       # the off switch is honoured under -E / -I
            self.assertIn("AFTER", r.stdout, flag)
            self._assert_never_connected()

    def test_the_workbench_variables_are_ignored_under_E_and_I(self):
        for flag in ("-E", "-I"):
            r = self._run(flag, env={"OPHIS_WORKBENCH": "1"})
            self.assertIn("HOOK sys False", r.stdout, flag)  # OPHIS_WORKBENCH did nothing
            self.assertIn("ENABLE ok", r.stdout, flag)            # but an explicit call still works
            self._assert_never_connected()

    def test_the_socket_variable_is_ignored_under_E(self):
        program = "import ophis.workbench.channel as c, os\nprint('PATH', c.socket_path())\n"
        r = self._run("-E", program=program)
        self.assertEqual(r.stdout.strip(), f"PATH {self.tmp_path / '.ophis' / 'workbench.sock'}")
        r = self._run(program=program)
        self.assertEqual(r.stdout.strip(), f"PATH {self.sock}")

    def test_without_the_guard_the_same_program_does_park(self):
        """Control: the programs above were stopped by the guard, not by something else."""
        tt = ToolThread(self.tool, lambda c: c.result("finish", action="continue"))
        r = self._run(env={"OPHIS_WORKBENCH": "1"})
        tt.join()
        self.assertIn("HOOK ophis.workbench.entry True", r.stdout)
        self.assertIn("AFTER", r.stdout)

    def test_run_command_runs_the_script_without_the_workbench_when_disabled(self):
        script = self.tmp_path / "app.py"
        script.write_text("import sys\nprint('HOOK', sys.breakpointhook.__module__)\n")
        e = {**os.environ, "OPHIS_DISABLE_WORKBENCH": "1"}
        r = subprocess.run([sys.executable, "-m", "ophis.workbench", "run", str(script)], cwd=self.tmp_path, env=e,
                           capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("HOOK sys", r.stdout)
        self.assertIn("not enabled (the workbench is disabled", r.stderr)
