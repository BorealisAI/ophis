# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""The Ophis startup switches as interpreter configuration: PyConfig fields read
from -X options and OPHIS_* variables, the read-only sys._ophis_config, the
activation from the startup sequence, -E and -I, and how the library options
(the other OPHIS_* variables) are read through ophis.runtime."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test.test_ophis.support import OphisTestCase, requires_workbench

needs_fork = unittest.skipIf(
    not hasattr(sys, "_ophis_config"), "requires the Ophis fork"
)

SWITCHES = {
    # variable, -X name, sys._ophis_config field
    "smart_errors": ("OPHIS_SMART_ERRORS", "ophis_smart_errors"),
    "live_heal": ("OPHIS_LIVE_HEAL", "ophis_live_heal"),
    "workbench": ("OPHIS_WORKBENCH", "ophis_workbench"),
}
SHOW = "import sys; print(','.join(str(int(v)) for v in sys._ophis_config))"
FIELDS = ("smart_errors", "live_heal", "workbench", "disable_workbench")


def run(*args, code=SHOW, env=None, cwd=None, extra_env=None):
    """Run the fork's interpreter with every OPHIS_* variable removed from the
    environment except those given."""
    e = {k: v for k, v in os.environ.items() if not k.startswith("OPHIS_")}
    e.pop("PYTHONBREAKPOINT", None)
    e.update(env or {})
    return subprocess.run([sys.executable, *args, "-c", code], capture_output=True,
                          text=True, env=e, cwd=cwd or tempfile.gettempdir(),
                          stdin=subprocess.DEVNULL, timeout=60)


def config(*args, env=None):
    """sys._ophis_config of a child, as a dict, or the CompletedProcess if it failed."""
    r = run(*args, env=env)
    if r.returncode != 0:
        return r
    return dict(zip(FIELDS, (v == "1" for v in r.stdout.strip().split(","))))


@needs_fork
class ReadingTests(unittest.TestCase):
    def test_everything_is_off_by_default(self):
        self.assertEqual(config(), dict.fromkeys(FIELDS, False))

    def test_each_switch_from_its_variable(self):
        for field, (var, _) in SWITCHES.items():
            got = config(env={var: "1"})
            self.assertEqual(got, {**dict.fromkeys(FIELDS, False), field: True}, var)

    def test_each_switch_from_the_x_option(self):
        for field, (_, xopt) in SWITCHES.items():
            for spelling in (xopt, xopt + "=1", xopt + "=on"):
                got = config("-X", spelling)
                self.assertEqual(got, {**dict.fromkeys(FIELDS, False), field: True}, spelling)

    def test_the_disabling_switch_from_both(self):
        self.assertEqual(config(env={"OPHIS_DISABLE_WORKBENCH": "1"})["disable_workbench"], True)
        self.assertEqual(config("-X", "ophis_disable_workbench")["disable_workbench"], True)

    def test_value_spellings(self):
        for field, (var, xopt) in SWITCHES.items():
            for value in ("1", "true", "YES", "On", "True"):
                self.assertTrue(config(env={var: value})[field], (var, value))
                self.assertTrue(config("-X", f"{xopt}={value}")[field], (xopt, value))
            for value in ("", "0", "false", "NO", "Off"):
                self.assertFalse(config(env={var: value})[field], (var, value))
            for value in ("0", "false", "no", "OFF"):
                self.assertFalse(config("-X", f"{xopt}={value}")[field], (xopt, value))

    def test_an_invalid_value_is_a_startup_error_naming_the_source(self):
        for field, (var, xopt) in SWITCHES.items():
            r = config(env={var: "maybe"})
            self.assertNotEqual(r.returncode, 0, var)
            self.assertIn(f"{var}=maybe: invalid value", r.stderr)
            r = config("-X", f"{xopt}=maybe")
            self.assertNotEqual(r.returncode, 0, xopt)
            self.assertIn(f"-X {xopt}=maybe: invalid value", r.stderr)
            r = config("-X", f"{xopt}=")          # an empty -X value is not a value
            self.assertNotEqual(r.returncode, 0, xopt)

    def test_an_invalid_value_is_shown_bounded_and_escaped(self):
        r = config(env={"OPHIS_LIVE_HEAL": "x\x01\u00e9" + "y" * 200})
        self.assertNotEqual(r.returncode, 0)
        line = [l for l in r.stderr.splitlines() if "OPHIS_LIVE_HEAL=" in l][0]
        self.assertIn("OPHIS_LIVE_HEAL=x??", line)
        self.assertLess(len(line), 200)

    def test_blanks_around_a_value_are_ignored(self):
        for field, (var, xopt) in SWITCHES.items():
            for value in ("1 ", " 1", "  true\t", " On "):
                self.assertTrue(config(env={var: value})[field], (var, value))
                self.assertTrue(config("-X", f"{xopt}={value}")[field], (xopt, value))
            self.assertFalse(config(env={var: " off "})[field])
        self.assertTrue(config(env={"OPHIS_DISABLE_WORKBENCH": "1 "})["disable_workbench"])
        self.assertFalse(config(env={"OPHIS_DISABLE_WORKBENCH": " off "})["disable_workbench"])

    def test_an_invalid_variable_is_an_error_even_with_a_valid_x_option(self):
        # As for PYTHON_GIL and the other variables CPython checks.
        r = config("-X", "ophis_workbench=1", env={"OPHIS_WORKBENCH": "maybe"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("OPHIS_WORKBENCH=maybe", r.stderr)

    def test_the_x_option_wins_over_the_variable(self):
        for field, (var, xopt) in SWITCHES.items():
            self.assertFalse(config("-X", f"{xopt}=0", env={var: "1"})[field], var)
            self.assertTrue(config("-X", xopt, env={var: "0"})[field], var)
            self.assertTrue(config("-X", xopt, env={var: "1"})[field], var)
            # even an invalid variable does not matter... it is still an error
            self.assertNotEqual(config("-X", xopt, env={var: "maybe"}).returncode, 0)

    def test_the_disabling_switch_fails_safe(self):
        for value in ("1", "true", "yes", "on", "anything", "2", "maybe"):
            self.assertTrue(config(env={"OPHIS_DISABLE_WORKBENCH": value})["disable_workbench"], value)
        for value in ("", "0", "false", "no", "off", "OFF"):
            self.assertFalse(config(env={"OPHIS_DISABLE_WORKBENCH": value})["disable_workbench"], value)
        # never a startup error, whatever the value
        self.assertIsInstance(config(env={"OPHIS_DISABLE_WORKBENCH": "maybe"}), dict)
        self.assertIsInstance(config("-X", "ophis_disable_workbench=maybe"), dict)
        self.assertTrue(config("-X", "ophis_disable_workbench=maybe")["disable_workbench"])
        self.assertFalse(config("-X", "ophis_disable_workbench=0")["disable_workbench"])

    def test_when_the_variable_and_the_x_option_disagree_disabled_wins(self):
        self.assertTrue(config("-X", "ophis_disable_workbench=0",
                               env={"OPHIS_DISABLE_WORKBENCH": "1"})["disable_workbench"])
        self.assertTrue(config("-X", "ophis_disable_workbench",
                               env={"OPHIS_DISABLE_WORKBENCH": "0"})["disable_workbench"])

    def test_E_and_I_ignore_the_enabling_variables(self):
        env = {var: "1" for var, _ in SWITCHES.values()}
        self.assertEqual(config(env=env), {**dict.fromkeys(FIELDS, True), "disable_workbench": False})
        for flag in ("-E", "-I"):
            self.assertEqual(config(flag, env=env), dict.fromkeys(FIELDS, False), flag)

    def test_E_and_I_still_honour_the_disabling_variable(self):
        for flag in ("-E", "-I"):
            got = config(flag, env={"OPHIS_DISABLE_WORKBENCH": "1", "OPHIS_WORKBENCH": "1"})
            self.assertEqual(got, {**dict.fromkeys(FIELDS, False), "disable_workbench": True}, flag)

    def test_x_options_are_honoured_under_E_and_I(self):
        for flag in ("-E", "-I"):
            got = config(flag, "-X", "ophis_smart_errors", "-X", "ophis_workbench")
            self.assertEqual(got, {**dict.fromkeys(FIELDS, False), "smart_errors": True, "workbench": True}, flag)

    def test_the_fields_are_in_the_configuration_from_python_too(self):
        code = ("import _testcapi, sys\n"
                "print([int(_testcapi.config_get(n)) for n in ('ophis_smart_errors', 'ophis_live_heal',"
                " 'ophis_workbench', 'ophis_disable_workbench')])")
        r = run("-X", "ophis_live_heal", "-X", "ophis_disable_workbench", code=code)
        self.assertEqual(r.stdout.strip(), "[0, 1, 0, 1]", r.stderr)

    def test_sys_flags_does_not_carry_them(self):
        r = run(code="import sys; print([n for n in dir(sys.flags) if 'ophis' in n])")
        self.assertEqual(r.stdout.strip(), "[]")


@needs_fork
class ReadOnlyTests(unittest.TestCase):
    def test_the_object_cannot_be_written_or_made(self):
        self.assertEqual(type(sys._ophis_config).n_fields, len(FIELDS))
        for name in FIELDS:
            with self.assertRaises(AttributeError):
                setattr(sys._ophis_config, name, True)
            with self.assertRaises(AttributeError):
                delattr(sys._ophis_config, name)
        with self.assertRaises(TypeError):
            type(sys._ophis_config)()
        with self.assertRaises(TypeError):
            sys._ophis_config[0] = True

    def test_the_values_are_booleans(self):
        for v in sys._ophis_config:
            self.assertIsInstance(v, bool)


@needs_fork
class ActivationTests(unittest.TestCase):
    HOOKS = ("import sys\n"
             "print('EXCEPTHOOK', getattr(sys.excepthook, '__module__', '?'))\n"
             "print('RESOLVE', sys._ophis_get_resolve_hook() is not None)\n"
             "print('BREAKPOINT', sys.breakpointhook.__module__)\n"
             "print('OPHIS_IMPORTED', 'ophis' in sys.modules)\n")

    def hooks(self, *args, env=None):
        r = run(*args, code=self.HOOKS, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return dict(line.split(" ", 1) for line in r.stdout.splitlines()), r.stderr

    def test_nothing_is_activated_and_ophis_is_not_imported_by_default(self):
        out, err = self.hooks()
        self.assertEqual(out["EXCEPTHOOK"], "sys")
        self.assertEqual(out["RESOLVE"], "False")
        self.assertEqual(out["BREAKPOINT"], "sys")
        self.assertEqual(err, "")

    @requires_workbench
    def test_each_enabling_switch_installs_only_its_own_thing(self):
        for spelling in ("variable", "x"):
            def args(var, xopt):
                return ((), {var: "1"}) if spelling == "variable" else ((("-X", xopt)), {})
            a, e = args("OPHIS_SMART_ERRORS", "ophis_smart_errors")
            out, _ = self.hooks(*a, env=e)
            self.assertEqual(out["EXCEPTHOOK"], "ophis.harness.apps.smart_errors", spelling)
            self.assertEqual((out["RESOLVE"], out["BREAKPOINT"]), ("False", "sys"), spelling)
            a, e = args("OPHIS_LIVE_HEAL", "ophis_live_heal")
            out, _ = self.hooks(*a, env=e)
            self.assertEqual(out["RESOLVE"], "True", spelling)
            self.assertEqual((out["EXCEPTHOOK"], out["BREAKPOINT"]), ("sys", "sys"), spelling)
            a, e = args("OPHIS_WORKBENCH", "ophis_workbench")
            out, _ = self.hooks(*a, env=e)
            self.assertEqual(out["BREAKPOINT"], "ophis.workbench.entry", spelling)
            self.assertEqual(out["EXCEPTHOOK"], "sys", spelling)

    @requires_workbench
    def test_it_happens_without_the_program_importing_ophis(self):
        code = ("import sys\nprint('BEFORE_ANY_IMPORT', sys.breakpointhook.__module__)\n")
        r = run("-X", "ophis_workbench", code=code)
        self.assertEqual(r.stdout.strip(), "BEFORE_ANY_IMPORT ophis.workbench.entry", r.stderr)

    @requires_workbench
    def test_it_covers_dash_S(self):
        out, err = self.hooks("-S", "-X", "ophis_workbench")
        self.assertEqual(out["BREAKPOINT"], "ophis.workbench.entry", err)
        out, err = self.hooks("-S", env={"OPHIS_SMART_ERRORS": "1"})
        self.assertEqual(out["EXCEPTHOOK"], "ophis.harness.apps.smart_errors", err)

    @requires_workbench
    def test_it_happens_after_site(self):
        code = "import sys; print('SITE', 'site' in sys.modules, sys.breakpointhook.__module__)"
        r = run("-X", "ophis_workbench", code=code)
        self.assertEqual(r.stdout.strip(), "SITE True ophis.workbench.entry")

    def test_a_switch_that_is_off_activates_nothing(self):
        out, err = self.hooks("-X", "ophis_workbench=0", env={"OPHIS_SMART_ERRORS": "no"})
        self.assertEqual((out["EXCEPTHOOK"], out["BREAKPOINT"], out["RESOLVE"]), ("sys", "sys", "False"))

    def test_the_disabling_switch_stops_the_workbench_and_says_so_once(self):
        out, err = self.hooks("-X", "ophis_workbench", env={"OPHIS_DISABLE_WORKBENCH": "1"})
        self.assertEqual(out["BREAKPOINT"], "sys")
        self.assertEqual(err.count("not started"), 1, err)

    @requires_workbench
    def test_the_disabling_switch_cannot_be_undone_from_the_process(self):
        code = ("import os, sys\n"
                "del os.environ['OPHIS_DISABLE_WORKBENCH']\n"
                "sys._xoptions.pop('ophis_disable_workbench', None)\n"
                "from ophis.workbench import enable, WorkbenchDisabled\n"
                "try:\n    enable()\nexcept WorkbenchDisabled as e:\n    print('REFUSED')\n"
                "else:\n    print('ENABLED')\n"
                "print(sys.breakpointhook.__module__)\n")
        r = run(code=code, env={"OPHIS_DISABLE_WORKBENCH": "1"})
        self.assertEqual(r.stdout.split(), ["REFUSED", "sys"], r.stderr)

    def test_with_no_stderr_nothing_reaches_the_program_output(self):
        with tempfile.TemporaryDirectory() as d:
            pkg = Path(d) / "ophis"
            pkg.mkdir()
            (pkg / "__init__.py").write_text("")
            (pkg / "_startup.py").write_text("def activate():\n    raise ValueError('bad')\n")
            # A closed stderr: sys.stderr is None. The real activation module's
            # reporter is tested directly below.
            r = subprocess.run([sys.executable, "-X", "ophis_smart_errors", "-c", "print('RAN')"],
                               capture_output=False, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               env={**{k: v for k, v in os.environ.items() if not k.startswith("OPHIS_")},
                                    "PYTHONPATH": d}, text=True)
        self.assertEqual(r.stdout.strip(), "RAN")
        code = ("import sys, ophis._startup as s\nsys.stderr = None\n"
                "s._report('x', ValueError('boom')); s._say('line'); print('END')")
        r = run(code=code)
        self.assertEqual(r.stdout.strip(), "END")

    def test_a_missing_ophis_package_is_silent(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "ophis").mkdir()
            (Path(d) / "ophis" / "__init__.py").write_text("")      # a package without _startup
            r = run("-X", "ophis_smart_errors", code="print('RAN')", env={"PYTHONPATH": d})
        self.assertEqual((r.returncode, r.stdout.strip(), r.stderr), (0, "RAN", ""))

    def test_any_other_failure_is_one_line_and_startup_continues(self):
        cases = {
            "an error in the package": ("ophis/__init__.py", "raise RuntimeError('boom')\n", "RuntimeError: boom"),
            "a missing dependency": ("ophis/__init__.py", "import no_such_module_xyz\n", "no_such_module_xyz"),
            "an error in the activation": ("ophis/_startup.py", "def activate():\n    raise ValueError('bad')\n",
                                           "ValueError: bad"),
            "no activate function": ("ophis/_startup.py", "x = 1\n", "activate"),
        }
        for what, (name, body, expect) in cases.items():
            with self.subTest(what), tempfile.TemporaryDirectory() as d:
                pkg = Path(d) / "ophis"
                pkg.mkdir()
                (pkg / "__init__.py").write_text("")
                (Path(d) / name).write_text(body)
                r = run("-X", "ophis_smart_errors", code="print('RAN')", env={"PYTHONPATH": d})
                self.assertEqual((r.returncode, r.stdout.strip()), (0, "RAN"), r.stderr)
                lines = r.stderr.strip().splitlines()
                self.assertEqual(len(lines), 1, r.stderr)
                self.assertTrue(lines[0].startswith("ophis: startup activation failed ("), lines[0])
                self.assertIn(expect, lines[0])

    def test_one_failing_switch_does_not_stop_the_others(self):
        with tempfile.TemporaryDirectory() as d:
            pkg = Path(d) / "ophis"
            pkg.mkdir()
            (pkg / "__init__.py").write_text("")
            (pkg / "_startup.py").write_text(
                "import sys\n"
                "def activate():\n"
                "    c = sys._ophis_config\n"
                "    print('SMART', c.smart_errors, 'LIVE', c.live_heal)\n")
            r = run("-X", "ophis_smart_errors", "-X", "ophis_live_heal", code="print('RAN')",
                    env={"PYTHONPATH": d})
        self.assertEqual(r.stdout.split(), ["SMART", "True", "LIVE", "True", "RAN"], r.stderr)

    def test_the_activation_module_is_not_called_when_no_enabling_switch_is_on(self):
        with tempfile.TemporaryDirectory() as d:
            pkg = Path(d) / "ophis"
            pkg.mkdir()
            (pkg / "__init__.py").write_text("raise SystemExit('imported')\n")
            r = run(code="print('RAN')", env={"PYTHONPATH": d, "OPHIS_DISABLE_WORKBENCH": "1"})
        self.assertEqual((r.returncode, r.stdout.strip(), r.stderr), (0, "RAN", ""))

    @requires_workbench
    def test_subinterpreters_are_not_activated(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "out.txt")
            code = ("import _interpreters, sys\n"
                    "i = _interpreters.create()\n"
                    f"src = \"import sys; open({out!r}, 'w').write(sys.breakpointhook.__module__)\"\n"
                    "_interpreters.exec(i, src)\n"
                    f"print(sys.breakpointhook.__module__, open({out!r}).read())\n")
            r = run("-X", "ophis_workbench", code=code)
        self.assertEqual(r.stdout.strip(), "ophis.workbench.entry sys", r.stderr)


@needs_fork
class DistributionTests(unittest.TestCase):
    def test_sitecustomize_is_not_shipped(self):
        self.assertNotIn("sitecustomize", sys.stdlib_module_names)
        self.assertFalse((Path(sys.modules["os"].__file__).parent / "sitecustomize.py").exists())

    def test_the_options_are_in_the_help(self):
        x = run("--help-xoptions", code="pass")
        for name in ("ophis_smart_errors", "ophis_live_heal", "ophis_workbench", "ophis_disable_workbench",
                     "ophis_brain", "ophis_sealed", "ophis_model", "ophis_models_dir", "ophis_persist",
                     "ophis_workbench_wait", "ophis_workbench_timeout", "ophis_workbench_socket",
                     "ophis_workbench_failures", "ophis_workbench_breakpoint"):
            self.assertIn(name, x.stdout, name)
        env = run("--help-env", code="pass")
        for var in ("OPHIS_SMART_ERRORS", "OPHIS_LIVE_HEAL", "OPHIS_WORKBENCH", "OPHIS_DISABLE_WORKBENCH"):
            self.assertIn(var, env.stdout, var)


# -- the library options ----------------------------------------------------------------

needs_env = unittest.skipIf(sys.flags.ignore_environment,
                            "reads the environment; the -E case is covered by subprocess tests")

LIBRARY_OPTIONS = ("BRAIN", "SEALED", "MODEL", "MODELS_DIR", "PERSIST", "WORKBENCH_WAIT",
                   "WORKBENCH_TIMEOUT", "WORKBENCH_SOCKET", "WORKBENCH_FAILURES", "WORKBENCH_BREAKPOINT")


class OptionReadingTests(OphisTestCase):
    """runtime.option / runtime.flag: override, then -X, then the variable
    (unless -E or -I), then the default. These set the real environment."""

    setenv = OphisTestCase._raw_setenv
    delenv = OphisTestCase._raw_delenv

    def setUp(self):
        super().setUp()
        for name in LIBRARY_OPTIONS:
            self.delenv(f"OPHIS_{name}", raising=False)
        self.setattr(sys, "_xoptions", {k: v for k, v in sys._xoptions.items() if not k.startswith("ophis_")})

    @needs_env
    def test_the_four_steps_for_every_option(self):
        from ophis import runtime
        for name in LIBRARY_OPTIONS:
            with self.subTest(name):
                x = "ophis_" + name.lower()
                self.assertEqual(runtime.option(name, "dflt"), "dflt")
                self.setenv(f"OPHIS_{name}", "from-env")
                self.assertEqual(runtime.option(name, "dflt"), "from-env")
                sys._xoptions[x] = "from-x"
                self.assertEqual(runtime.option(name, "dflt"), "from-x")
                with runtime.overriding(name, "from-code"):
                    self.assertEqual(runtime.option(name, "dflt"), "from-code")
                self.assertEqual(runtime.option(name, "dflt"), "from-x")
                del sys._xoptions[x]
                self.assertEqual(runtime.option(name, "dflt"), "from-env")
                self.delenv(f"OPHIS_{name}")
                self.assertEqual(runtime.option(name, "dflt"), "dflt")

    @requires_workbench
    def test_a_bare_x_option_is_on_for_booleans_and_an_error_for_the_rest(self):
        from ophis import runtime
        from ophis.workbench import entry
        booleans = ("SEALED", "PERSIST", "WORKBENCH_FAILURES", "WORKBENCH_BREAKPOINT")
        for name in booleans:
            sys._xoptions["ophis_" + name.lower()] = True
            self.assertIs(runtime.flag(name), True, name)
            self.assertIs(runtime.flag(name, True), True, name)
            del sys._xoptions["ophis_" + name.lower()]
        for name in booleans[2:]:
            sys._xoptions["ophis_" + name.lower()] = True
            self.assertIs(entry._flag_default("OPHIS_" + name, False), True, name)
            del sys._xoptions["ophis_" + name.lower()]
        for name in ("BRAIN", "MODEL", "MODELS_DIR", "WORKBENCH_WAIT", "WORKBENCH_TIMEOUT", "WORKBENCH_SOCKET"):
            sys._xoptions["ophis_" + name.lower()] = True
            with self.assertRaises(runtime.OptionError) as cm:
                runtime.option(name)
            self.assertIn("-X ophis_" + name.lower(), str(cm.exception))
            del sys._xoptions["ophis_" + name.lower()]

    @requires_workbench
    def test_a_bare_x_boolean_turns_the_workbench_features_on_in_a_process(self):
        code = ("from ophis.workbench import entry\n"
                "print(entry._flag_default('OPHIS_WORKBENCH_FAILURES', True),"
                " entry._flag_default('OPHIS_WORKBENCH_BREAKPOINT', True))")
        r = run("-X", "ophis_workbench_failures", "-X", "ophis_workbench_breakpoint", code=code)
        self.assertEqual(r.stdout.strip(), "True True", r.stderr)

    def test_sealed_is_honoured_under_E_and_I_and_nothing_else_is(self):
        code = ("from ophis import runtime\n"
                "print(runtime.flag('SEALED'), runtime.flag('PERSIST'), sorted(runtime.FAIL_SAFE_OPTIONS))")
        env = {"OPHIS_SEALED": "1", "OPHIS_PERSIST": "1"}
        self.assertEqual(run(code=code, env=env).stdout.split(None, 2)[:2], ["True", "True"])
        for flag in ("-E", "-I"):
            r = run(flag, code=code, env=env)
            self.assertEqual(r.stdout.strip(), "True False ['SEALED']", (flag, r.stderr))

    def test_sealed_under_I_really_refuses_posit(self):
        code = ("from ophis.substrate import volition\nvolition.install(None)\n"
                "print(volition._default_engine.sealed)")
        r = run("-I", code=code, env={"OPHIS_SEALED": "true"})
        self.assertEqual(r.stdout.strip(), "True", r.stderr)

    @needs_env
    def test_flag_values(self):
        from ophis import runtime
        for value, expect in (("1", True), ("true", True), (" YES ", True), ("on", True),
                              ("0", False), ("false", False), ("", False), ("whatever", False)):
            self.setenv("OPHIS_PERSIST", value)
            self.assertIs(runtime.flag("PERSIST"), expect, value)
        self.delenv("OPHIS_PERSIST")
        self.assertIs(runtime.flag("PERSIST"), False)
        self.assertIs(runtime.flag("PERSIST", True), True)
        sys._xoptions["ophis_persist"] = "0"
        self.setenv("OPHIS_PERSIST", "1")
        self.assertIs(runtime.flag("PERSIST"), False)          # -X wins over the variable

    @needs_env
    def test_the_startup_switches_ignore_the_environment_and_xoptions_after_startup(self):
        from ophis import runtime
        before = {n: runtime.flag(n) for n in ("SMART_ERRORS", "LIVE_HEAL", "WORKBENCH", "DISABLE_WORKBENCH")}
        for name in before:
            self.setenv(f"OPHIS_{name}", "0" if before[name] else "1")
            sys._xoptions[f"ophis_{name.lower()}"] = (not before[name])
            self.assertEqual(runtime.flag(name), before[name], name)
        for name in before:
            with runtime.overriding(name, not before[name]):
                self.assertEqual(runtime.flag(name), not before[name], name)
            self.assertEqual(runtime.flag(name), before[name], name)

    @needs_env
    def test_the_library_reads_go_through_it(self):
        from ophis import models
        from ophis.substrate import volition
        sys._xoptions["ophis_models_dir"] = str(self.tmp_path)
        self.assertEqual(models.models_dir(), self.tmp_path.resolve())
        sys._xoptions["ophis_model"] = "/x/model.gguf"
        self.assertEqual(str(models.default_model_path()), "/x/model.gguf")
        sys._xoptions["ophis_brain"] = "0"
        self.assertIsNone(volition.resolve_default_brain())
        sys._xoptions["ophis_brain"] = "nonsense"
        with self.assertRaises(volition.VolitionError):
            volition.resolve_default_brain()
        del sys._xoptions["ophis_brain"]
        self.setenv("OPHIS_BRAIN", "0")
        self.assertIsNone(volition.resolve_default_brain())
        sys._xoptions["ophis_sealed"] = True
        volition.install(None)
        self.assertTrue(volition._default_engine.sealed)

    @needs_env
    @requires_workbench
    def test_the_workbench_options_go_through_it(self):
        from ophis.workbench import channel, entry
        sys._xoptions["ophis_workbench_wait"] = "always"
        self.assertEqual(channel.workbench_env("OPHIS_WORKBENCH_WAIT"), "always")
        sys._xoptions["ophis_workbench_socket"] = "relative.sock"
        self.assertEqual(channel.socket_path(), os.path.abspath("relative.sock"))
        sys._xoptions["ophis_workbench_failures"] = "0"
        self.assertIs(entry._flag_default("OPHIS_WORKBENCH_FAILURES", True), False)

    def test_E_and_I_ignore_the_variables_but_not_the_x_options(self):
        code = ("import sys\nfrom ophis import runtime\n"
                "print(runtime.option('MODEL'), runtime.option('BRAIN'), runtime.flag('PERSIST'))")
        env = {"OPHIS_MODEL": "m", "OPHIS_BRAIN": "b", "OPHIS_PERSIST": "1"}
        self.assertEqual(run(code=code, env=env).stdout.split(), ["m", "b", "True"])
        for flag in ("-E", "-I"):
            r = run(flag, code=code, env=env)
            self.assertEqual(r.stdout.split(), ["None", "None", "False"], (flag, r.stderr))
            r = run(flag, "-X", "ophis_model=xm", "-X", "ophis_persist", code=code, env=env)
            self.assertEqual(r.stdout.split(), ["xm", "None", "True"], (flag, r.stderr))
