# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""The public page in site/, held to the scripts it describes.

The page and install.md are read by people and by coding agents, who run the
commands they show without checking them first.  These tests tie every option,
stage, exit code, reason and check name on the page to the scripts and modules
that define them, so the page cannot drift from the code unnoticed."""
import ast
import html
import os
import re
import shutil
import subprocess
import sysconfig
import unittest
from html.parser import HTMLParser
from pathlib import Path

import ophis
from test.test_ophis.support import OphisTestCase


def _address():
    """The (owner, repository) the tree names: the placeholders before
    set-public-address.sh has run, the real ones after.  Read from the clone
    line of site/install.md; test_one_public_address_everywhere checks that
    every other file agrees."""
    srcdir = sysconfig.get_config_var("srcdir")
    if sysconfig.is_python_build() and srcdir:
        text = (Path(srcdir) / "site" / "install.md").read_text(encoding="utf-8")
        match = re.search(r"git clone [^\n]*? https://github\.com/"
                          r"([A-Za-z0-9._-]+)/([A-Za-z0-9._-]+) ", text)
        if match:
            return match.groups()
    return "OWNER", "ophis"


OWNER, REPO = _address()
GIT = f"https://github.com/{OWNER}/{REPO}"
PAGES = f"https://{OWNER}.github.io/{REPO}"
EXAMPLE = f"https://github.com/{OWNER}/EXAMPLES"


def fenced_blocks(text, language):
    """The bodies of the ```language fenced blocks of a Markdown text."""
    pattern = re.compile(r"^```" + re.escape(language) + r"[ \t]*\n(.*?)^```",
                         re.S | re.M)
    return pattern.findall(text)


def section(text, heading):
    """The Markdown text from the `## heading` line to the next `## ` line."""
    match = re.search(r"(?m)^## " + re.escape(heading) + r"[ \t]*\n(.*?)(?=^## |\Z)",
                      text, re.S)
    if match is None:
        raise AssertionError(f"install.md has no section '## {heading}'")
    return match.group(1)


def command_lines(block):
    """The shell command lines of a block: continuations joined, comments and
    blank lines dropped."""
    joined = re.sub(r"\\\n\s*", " ", block)
    lines = []
    for line in joined.splitlines():
        line = line.strip()
        if line.startswith("$ "):
            line = line[2:]
        if line and not line.startswith("#"):
            lines.append(line.split(" #")[0])
    return lines


class _PageParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.ids = set()
        self.code = []
        self._in_pre = 0
        self._buffer = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "id" in attrs:
            self.ids.add(attrs["id"])
        for name in ("href", "src"):
            if name in attrs:
                self.links.append(attrs[name])
        if tag == "pre":
            self._in_pre += 1
            self._buffer = []

    def handle_endtag(self, tag):
        if tag == "pre" and self._in_pre:
            self._in_pre -= 1
            self.code.append("".join(self._buffer))

    def handle_data(self, data):
        if self._in_pre:
            self._buffer.append(data)


@unittest.skipUnless(sysconfig.is_python_build(),
                     "the site is only in a source tree, "
                     "and this Python is not running from one")
class SiteTests(OphisTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.fork = Path(sysconfig.get_config_var("srcdir")).resolve()
        cls.site = cls.fork / "site"
        cls.tools = cls.fork / "Tools" / "ophis"
        cls.install_md = (cls.site / "install.md").read_text(encoding="utf-8")
        cls.index = (cls.site / "index.html").read_text(encoding="utf-8")
        cls.installer = (cls.tools / "install.sh").read_text(encoding="utf-8")
        cls.bootstrap = (cls.site / "install.sh").read_text(encoding="utf-8")
        parser = _PageParser()
        parser.feed(cls.index)
        cls.page = parser

    # ------------------------------------------------------------ helpers

    def help_flags(self, *argv):
        out = subprocess.run(argv, capture_output=True, text=True, timeout=60,
                             cwd=self.fork)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        return set(re.findall(r"(?<![\w-])--[a-z][a-z-]*", out.stdout))

    def known_flags(self):
        """Every long option, keyed by the command that takes it."""
        exe = str(self.fork / "python.exe")
        install = self.help_flags("sh", str(self.tools / "install.sh"), "--help")
        uninstall = self.help_flags("sh", str(self.tools / "uninstall.sh"), "--help")
        doctor = self.help_flags(exe, "-B", "-m", "ophis.doctor", "--help")
        setup = self.help_flags(exe, "-B", "-m", "ophis.setup", "--help")
        return {"install": install, "uninstall": uninstall,
                "doctor": doctor, "setup": setup}

    def check_flags(self, lines, known, where):
        checked = 0
        for line in lines:
            if "uninstall" in line:
                command = "uninstall"
            elif "install.sh" in line:
                command = "install"
            elif "ophis.doctor" in line:
                command = "doctor"
            elif "ophis.setup" in line:
                command = "setup"
            else:
                continue          # git, uv, brew: not ours to check
            for flag in re.findall(r"(?<![\w-])--[a-z][a-z-]*", line):
                checked += 1
                with self.subTest(where=where, line=line, flag=flag):
                    self.assertIn(flag, known[command])
        return checked

    def installer_failures(self):
        """Every (stage, exit code, reason) the installer can end with.

        Three shapes of `fail` call exist, and any other shape fails the
        test rather than being skipped:
          fail STAGE CODE REASON ...        literal stage, code and reason
          fail preflight 10 "$LAST_REASON"  the reason of a `problem` call
          fail "$1" "$2" REASON ...         inside stamp(); the stage and code
                                            are those of each `stamp STAGE CODE`
        """
        failures = set()
        stamp_reasons = set()
        problems = set(re.findall(r"\bproblem ([a-z][a-z-]*) ", self.installer))
        self.assertTrue(problems)
        for line in self.installer.splitlines():
            if line.lstrip().startswith("#") or re.search(r"\bfail\(\)", line):
                continue
            for call in re.finditer(r"\bfail\s+(\S+)\s+(\S+)\s+(\S+)", line):
                stage, code, reason = call.groups()
                if re.fullmatch(r"[a-z]+", stage) and code.isdigit():
                    if reason == '"$LAST_REASON"':
                        failures |= {(stage, code, p) for p in problems}
                    elif re.fullmatch(r"[a-z][a-z-]*", reason):
                        failures.add((stage, code, reason))
                    else:
                        self.fail(f"unexpected fail reason shape: {line.strip()}")
                elif (stage, code) == ('"$1"', '"$2"') and "stamp()" in line \
                        and re.fullmatch(r"[a-z][a-z-]*", reason):
                    stamp_reasons.add(reason)
                else:
                    self.fail(f"unexpected fail call shape: {line.strip()}")
        stamps = set(re.findall(r"(?m)^\s*stamp ([a-z]+) (\d+)\s*$", self.installer))
        if stamp_reasons:
            self.assertTrue(stamps, "stamp() can fail but no `stamp STAGE CODE` call found")
        for stage, code in stamps:
            failures |= {(stage, code, r) for r in stamp_reasons}
        return failures

    def table_rows(self):
        """{stage: (exit code, row text)} of the failure table."""
        table = section(self.install_md, "If it fails")
        return {m.group(1): (m.group(2), m.group(0)) for m in
                re.finditer(r"(?m)^\| `([a-z]+)` \| (\d+) \|.*$", table)}

    # -------------------------------------------------------------- tests

    def test_every_flag_shown_in_install_md_exists_in_the_scripts(self):
        known = self.known_flags()
        lines = [line for block in fenced_blocks(self.install_md, "sh")
                 for line in command_lines(block)]
        self.assertGreater(self.check_flags(lines, known, "install.md"), 3)

    def test_every_flag_named_anywhere_in_install_md_exists(self):
        known = set().union(*self.known_flags().values())
        # Options of other programs that install.md shows: git clone, uv,
        # brew list, xcode-select, and the interpreter's --version and --help-*.
        others = {"--depth", "--branch", "--python", "--versions", "--install",
                  "--version", "--help-env", "--help-xoptions"}
        named = set(re.findall(r"(?<![\w-])--[a-z][a-z-]*", self.install_md))
        self.assertGreater(len(named & known), 10)
        self.assertEqual(named - known - others, set())

    def test_every_flag_shown_in_index_html_exists_in_the_scripts(self):
        known = self.known_flags()
        lines = [line for block in self.page.code
                 for line in command_lines(html.unescape(block))]
        self.assertGreater(self.check_flags(lines, known, "index.html"), 3)

    def test_failure_table_matches_the_installer(self):
        documented = {(stage, code) for stage, (code, _) in self.table_rows().items()}
        from_script = {(stage, code) for stage, code, _ in self.installer_failures()}
        self.assertEqual(documented, from_script)
        for stage in ("preflight", "build", "install", "model", "verify", "report"):
            self.assertIn(stage, {s for s, _ in documented})

    def test_failure_table_names_every_reason_in_its_stages_row(self):
        rows = self.table_rows()
        failures = self.installer_failures()
        failures |= {("preflight", "10", r) for r in
                     re.findall(r"\bfail ([a-z][a-z-]*) ", self.bootstrap)}
        self.assertGreater(len({r for _, _, r in failures}), 8)
        for stage, code, reason in sorted(failures):
            with self.subTest(stage=stage, reason=reason):
                self.assertIn(stage, rows)
                self.assertEqual(rows[stage][0], code)
                self.assertIn(f"`{reason}`", rows[stage][1])

    def test_success_line_matches_the_installer(self):
        template = re.search(r'say "(OPHIS-INSTALL OK [^"]*)"', self.installer).group(1)
        pattern = re.escape(template)
        pattern = re.sub(r"\\\$[A-Z_]+", r"\\S+", pattern)
        self.assertRegex(section(self.install_md, "What success looks like"),
                         "(?m)^" + pattern + "$")
        self.assertIn(f"version={ophis.__version__}", self.install_md)

    def test_the_uninstallers_final_lines_are_documented(self):
        out = subprocess.run(["sh", str(self.tools / "uninstall.sh"), "--help"],
                             capture_output=True, text=True, timeout=60)
        lines = set(re.findall(r"OPHIS-UNINSTALL [A-Z-]+ [a-z]+=<[a-z]+>", out.stdout))
        self.assertEqual({l.split()[1] for l in lines},
                         {"OK", "DRY-RUN", "REFUSED", "FAILED"})
        uninstall = section(self.install_md, "Uninstall")
        using = (self.fork / "Doc" / "using" / "ophis.rst").read_text(encoding="utf-8")
        readme = (self.tools / "README.md").read_text(encoding="utf-8")
        for line in sorted(lines):
            with self.subTest(line=line):
                self.assertIn(line, uninstall)
                self.assertIn(line, using)
                self.assertIn(line, readme)

    def test_doctor_sample_uses_the_doctors_check_names(self):
        doctor_src = (self.fork / "Lib" / "ophis" / "doctor.py").read_text(encoding="utf-8")
        names = set(re.findall(r'Check\("([a-z]+)"', doctor_src))
        sample = section(self.install_md, "What success looks like")
        shown = set(re.findall(r"(?m)^(?:ok|warn|fail)\s+([a-z]+)\s", sample))
        self.assertEqual(shown, names - {"posit"})
        self.assertIn("ophis doctor: ok", sample)

    def test_every_setting_has_its_x_option(self):
        configure = section(self.install_md, "Configure")
        exe = str(self.fork / "python.exe")
        out = subprocess.run([exe, "--help-xoptions"], capture_output=True,
                             text=True, timeout=60)
        for name in ("MODEL", "MODELS_DIR", "SMART_ERRORS", "LIVE_HEAL",
                     "PERSIST", "SEALED", "WORKBENCH"):
            option = "ophis_" + name.lower()
            with self.subTest(name=name):
                self.assertRegex(configure, rf"`OPHIS_{name}[`=]")
                self.assertIn(f"-X {option}", configure)
                self.assertRegex(out.stdout, r"(?<![\w])" + option + r"(?![a-z_])")

    def test_install_md_sections_are_in_order(self):
        headings = re.findall(r"(?m)^## (.+)$", self.install_md)
        wanted = ["Requirements", "Install", "What success looks like",
                  "Time and disk", "If it fails", "Configure", "uv",
                  "First program", "Uninstall", "Do not"]
        self.assertEqual([h for h in headings if h in wanted], wanted)

    def test_uv_section_states_the_tested_commands(self):
        uv = section(self.install_md, "uv")
        for text in ("uv venv --python ~/.ophis/bin/ophis",
                     "uv run --python ~/.ophis/bin/ophis app.py",
                     "export UV_PYTHON=~/.ophis/bin/ophis",
                     "uv python list"):
            with self.subTest(text=text):
                self.assertIn(text, uv)

    def test_first_program_in_install_md_compiles(self):
        blocks = fenced_blocks(section(self.install_md, "First program"), "python")
        self.assertTrue(blocks, "no python block under '## First program'")
        source = blocks[0]
        self.assertLessEqual(len(source.rstrip("\n").splitlines()), 10)
        compile(source, "first.py", "exec")
        # An annotated assignment whose value is a posit: the annotation is
        # the contract.
        self.assertRegex(source, r'(?m)^\w+: [\w\[\], |]+ = posit "')

    def test_placeholders_are_the_only_form_of_the_public_address(self):
        url = re.compile(r"https?://([^/\s\"'<>)`]+)(/[^\s\"'<>)`]*)?")
        seen = 0
        for path in sorted(self.site.rglob("*")):
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8")
            for host, rest in url.findall(text):
                if "github" not in host:
                    continue
                seen += 1
                with self.subTest(file=path.name, url=host + rest):
                    if host == "github.com":
                        self.assertRegex(rest, "^/" + re.escape(OWNER) + "/(" + re.escape(REPO)
                                         + r"|EXAMPLES)(/|$|\.git$)")
                    else:
                        self.assertEqual(host, f"{OWNER}.github.io")
                        self.assertRegex(rest, "^/" + re.escape(REPO) + "(/|$)")
        self.assertGreater(seen, 3)

    def test_bootstrap_is_valid_sh_and_pins_the_release_tag(self):
        out = subprocess.run(["sh", "-n", str(self.site / "install.sh")],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("ophis-" + ophis.__version__, self.bootstrap)
        self.assertIn(GIT, self.bootstrap)
        self.assertIn("ophis-" + ophis.__version__, self.install_md)

    def test_index_links_resolve_to_files_in_site(self):
        relative = 0
        for link in self.page.links:
            with self.subTest(link=link):
                if link.startswith("#"):
                    self.assertIn(link[1:], self.page.ids)
                elif re.match(r"^[a-z]+:", link):
                    self.assertRegex(link, r"^https://")
                else:
                    relative += 1
                    target = link.split("#")[0]
                    self.assertTrue((self.site / target).is_file(), link)
        self.assertGreaterEqual(relative, 2)   # style.css, install.md
        for link in ("install.md", "llms.txt", "style.css",
                     EXAMPLE):
            self.assertIn(link, self.page.links)

    def test_index_states_the_requirements(self):
        # The time and sizes are replaced by measured ones on publish day,
        # so only their shape is fixed here.
        self.assertRegex(self.index, r"\d+ to \d+ minutes")
        self.assertRegex(self.index, r"\d+(\.\d+)? GB without the model")
        for text in ("16 GB", "12 GB", "Apple",
                     f"Install Ophis by following {PAGES}/install.md",
                     f"curl -fsSL {PAGES}/install.sh | sh"):
            with self.subTest(text=text):
                self.assertIn(text, self.index)

    def test_index_has_the_sections(self):
        headings = [html.unescape(h) for h in
                    re.findall(r"<h2[^>]*>(.*?)</h2>", self.index, re.S)]
        for name in ("Install", "Configure", "Use", "Remove", "uv"):
            with self.subTest(name=name):
                self.assertIn(name, headings)

    def test_index_has_no_script_and_no_outside_resources(self):
        self.assertNotIn("<script", self.index.lower())
        css = (self.site / "style.css").read_text(encoding="utf-8")
        self.assertNotIn("@import", css)
        self.assertNotRegex(css, r"url\(")
        for link in self.page.links:
            if link.startswith("https://"):
                # Only <a href> may point outside; nothing is loaded from there.
                self.assertNotRegex(self.index, r'<(link|img|script)[^>]+'
                                    + re.escape(link))

    def test_llms_txt_points_at_install_md_first(self):
        text = (self.site / "llms.txt").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# Ophis\n"))
        self.assertRegex(text, r"(?m)^> ")
        links = re.findall(r"\]\(([^)]+)\)", text)
        self.assertTrue(links)
        self.assertEqual(links[0], f"{PAGES}/install.md")


@unittest.skipUnless(sysconfig.is_python_build(),
                     "the site is only in a source tree, "
                     "and this Python is not running from one")
class BootstrapTests(OphisTestCase):
    """site/install.sh, run with a stub git and a stub checkout."""

    def setUp(self):
        super().setUp()
        self.fork = Path(sysconfig.get_config_var("srcdir")).resolve()
        self.home = self.tmp_path / "home"
        self.home.mkdir()
        self.bin = self.tmp_path / "bin"
        self.bin.mkdir()
        self.uname_bin = self.tmp_path / "uname-bin"
        self.uname_bin.mkdir()
        self.stub_uname("Darwin", "arm64")

    def stub_uname(self, system, machine):
        uname = self.uname_bin / "uname"
        uname.write_text("#!/bin/sh\n"
                         f'[ "$1" = -s ] && echo {system} && exit 0\n'
                         f'[ "$1" = -m ] && echo {machine} && exit 0\n'
                         f"echo {system}\n")
        uname.chmod(0o755)

    def stub_checkout(self, src):
        """A checkout whose installer prints its arguments."""
        script = src / "Tools" / "ophis" / "install.sh"
        script.parent.mkdir(parents=True)
        script.write_text('#!/bin/sh\necho "installer ran with: $*"\n')
        script.chmod(0o755)

    def stub_git(self):
        """A git that logs its arguments and makes a stub checkout."""
        log = self.tmp_path / "git.log"
        git = self.bin / "git"
        git.write_text(
            "#!/bin/sh\n"
            f'echo "$*" >>"{log}"\n'
            'for last; do :; done\n'
            'mkdir -p "$last/Tools/ophis"\n'
            'printf \'#!/bin/sh\\necho "installer ran with: $*"\\n\' '
            '>"$last/Tools/ophis/install.sh"\n'
            'chmod 755 "$last/Tools/ophis/install.sh"\n')
        git.chmod(0o755)
        return log

    def run_bootstrap(self, *args, env=None, path=None):
        full_env = {"HOME": str(self.home),
                    "PATH": path or f"{self.uname_bin}:{self.bin}:/usr/bin:/bin"}
        full_env.update(env or {})
        return subprocess.run(["sh", str(self.fork / "site" / "install.sh"), *args],
                              env=full_env, capture_output=True, text=True,
                              timeout=60, stdin=subprocess.DEVNULL)

    def test_clones_the_tag_shallowly_into_the_default_prefix_and_runs_it(self):
        log = self.stub_git()
        out = self.run_bootstrap("--no-model")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        src = self.home / ".ophis" / "src"
        self.assertEqual(log.read_text().split(),
                         ["clone", "--depth", "1", "--branch",
                          "ophis-" + ophis.__version__,
                          GIT, str(src)])
        self.assertIn("installer ran with: --no-model", out.stdout)

    def test_uses_ophis_home(self):
        self.stub_git()
        prefix = self.tmp_path / "elsewhere"
        out = self.run_bootstrap(env={"OPHIS_HOME": str(prefix)})
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertTrue((prefix / "src" / "Tools" / "ophis" / "install.sh").is_file())

    def test_a_prefix_option_chooses_where_the_checkout_goes(self):
        self.stub_git()
        prefix = self.tmp_path / "p"
        for args in (("--prefix", str(prefix)), (f"--prefix={prefix}",)):
            with self.subTest(args=args):
                out = self.run_bootstrap(*args)
                self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
                self.assertTrue((prefix / "src").is_dir())
                self.assertIn("installer ran with: " + " ".join(args), out.stdout)

    def test_an_existing_checkout_is_used_without_cloning(self):
        log = self.stub_git()
        self.stub_checkout(self.home / ".ophis" / "src")
        out = self.run_bootstrap("--preflight-only")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertFalse(log.exists())
        self.assertIn("installer ran with: --preflight-only", out.stdout)

    def test_refuses_a_directory_that_is_not_an_ophis_install(self):
        log = self.stub_git()
        (self.home / ".ophis").mkdir()
        (self.home / ".ophis" / "notes.txt").write_text("mine\n")
        out = self.run_bootstrap()
        self.assertEqual(out.returncode, 10)
        self.assertRegex(out.stdout, r'(?m)^OPHIS-INSTALL FAILED stage=preflight '
                         r'reason=not-an-ophis-directory fix="[^"]+"$')
        self.assertFalse(log.exists())
        self.assertEqual(os.listdir(self.home / ".ophis"), ["notes.txt"])

    def test_without_git_it_names_the_fix(self):
        out = self.run_bootstrap(path=f"{self.uname_bin}:/bin")
        self.assertEqual(out.returncode, 10)
        self.assertIn('OPHIS-INSTALL FAILED stage=preflight reason=missing-tools '
                      'fix="xcode-select --install"', out.stdout)

    def test_a_failed_clone_names_the_command_to_run(self):
        git = self.bin / "git"
        git.write_text("#!/bin/sh\nexit 128\n")
        git.chmod(0o755)
        out = self.run_bootstrap()
        self.assertEqual(out.returncode, 10)
        self.assertRegex(out.stdout, r'(?m)^OPHIS-INSTALL FAILED stage=preflight '
                         r'reason=clone-failed fix="git clone --depth 1 --branch '
                         r'ophis-[0-9.]+ ' + re.escape(GIT) + r' [^"]+"$')

    def test_refuses_a_prefix_with_characters_outside_the_safe_set(self):
        log = self.stub_git()
        for prefix in (self.tmp_path / "with space", self.tmp_path / "a$b",
                       self.tmp_path / "q'uote"):
            with self.subTest(prefix=prefix):
                out = self.run_bootstrap(env={"OPHIS_HOME": str(prefix)})
                self.assertEqual(out.returncode, 10)
                self.assertIn("stage=preflight reason=unsafe-prefix", out.stdout)
                self.assertFalse(prefix.exists())
        self.assertFalse(log.exists())

    def test_a_checkout_without_the_installer_is_refused(self):
        self.stub_git()
        src = self.home / ".ophis" / "src"
        (src / ".git").mkdir(parents=True)
        out = self.run_bootstrap()
        self.assertEqual(out.returncode, 10)
        self.assertIn(f'reason=incomplete-checkout fix="rm -rf {src}"', out.stdout)

    def test_a_src_that_is_not_a_checkout_is_not_ours_to_remove(self):
        log = self.stub_git()
        src = self.home / ".ophis" / "src"
        src.mkdir(parents=True)
        (src / "main.c").write_text("mine\n")
        out = self.run_bootstrap()
        self.assertEqual(out.returncode, 10)
        last = out.stdout.splitlines()[-1]
        self.assertRegex(last, r'^OPHIS-INSTALL FAILED stage=preflight '
                               r'reason=not-an-ophis-directory fix="[^"]*--prefix [^"]+"$')
        self.assertNotIn("rm -rf", last)
        self.assertFalse(log.exists())
        self.assertEqual(os.listdir(src), ["main.c"])

    def test_another_machine_is_refused_before_anything_is_cloned(self):
        log = self.stub_git()
        self.stub_uname("Linux", "x86_64")
        out = self.run_bootstrap()
        self.assertEqual(out.returncode, 10)
        self.assertEqual(out.stdout.splitlines()[-1],
                         'OPHIS-INSTALL FAILED stage=preflight reason=not-apple-silicon '
                         'fix="use a Mac with an Apple silicon chip"')
        self.assertFalse(log.exists())
        self.assertFalse((self.home / ".ophis").exists())
        self.stub_uname("Darwin", "x86_64")
        out = self.run_bootstrap()
        self.assertIn("reason=not-apple-silicon", out.stdout)
        self.assertFalse((self.home / ".ophis").exists())


@unittest.skipUnless(sysconfig.is_python_build(),
                     "the site is only in a source tree, "
                     "and this Python is not running from one")
class PublishingTests(OphisTestCase):
    """The reference pages, the workflows and set-public-address.sh."""

    # Every file the script may change, relative to the fork root.
    COPIED = ("site", "README.rst", "Doc/using/ophis.rst",
              "Tools/ophis/README.md",
              ".github/workflows/ophis-install.yml",
              ".github/workflows/ophis-pages.yml")

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.fork = Path(sysconfig.get_config_var("srcdir")).resolve()
        cls.script = cls.fork / "Tools" / "ophis" / "set-public-address.sh"
        cls.workflows = cls.fork / ".github" / "workflows"
        cls.install_md = (cls.fork / "site" / "install.md").read_text(encoding="utf-8")
        cls.using = (cls.fork / "Doc" / "using" / "ophis.rst").read_text(encoding="utf-8")

    def copy_tree(self):
        """A copy of the files the script edits, under tmp_path; its root."""
        root = self.tmp_path / "copy"
        for name in self.COPIED:
            source = self.fork / name
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if source.is_dir():
                shutil.copytree(source, target)
            else:
                shutil.copy2(source, target)
        self.restore_placeholders(root)
        return root

    def restore_placeholders(self, root):
        """After set-public-address.sh has run on the real tree, put the
        placeholders back in the copy so the script has work to do."""
        if (OWNER, REPO) == ("OWNER", "ophis"):
            return
        owner = re.escape(OWNER)
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8")
            text = re.sub(rf"(github\.com/){owner}/", r"\1OWNER/", text)
            text = re.sub(rf"{owner}(\.github\.io)", r"OWNER\1", text)
            if REPO != "ophis":
                end = r"(\.git|\.?[^A-Za-z0-9_.-]|\.?$)"
                text = re.sub(rf"(OWNER/){re.escape(REPO)}{end}", r"\1ophis\2",
                              text, flags=re.M)
                text = re.sub(rf"(OWNER\.github\.io/){re.escape(REPO)}{end}",
                              r"\1ophis\2", text, flags=re.M)
            path.write_text(text, encoding="utf-8")

    def run_script(self, *args, tmpdir=None):
        env = dict(os.environ)
        if tmpdir is not None:
            env["TMPDIR"] = str(tmpdir)
        return subprocess.run(["sh", str(self.script), *args], env=env,
                              capture_output=True, text=True, timeout=60)

    def snapshot(self, root):
        return {str(p.relative_to(root)): p.read_bytes()
                for p in sorted(root.rglob("*")) if p.is_file()}

    # --------------------------------------------- set-public-address.sh

    def test_set_public_address_replaces_every_placeholder(self):
        root = self.copy_tree()
        before = self.snapshot(root)
        self.assertIn(b"OWNER", b"".join(before.values()))
        out = self.run_script("--root", str(root), "acme")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        after = self.snapshot(root)
        for name, data in after.items():
            with self.subTest(file=name):
                self.assertTrue(b"OWNER" not in data, name)
        joined = b"".join(after.values())
        self.assertIn(b"https://acme.github.io/ophis/install.md", joined)
        self.assertIn(b"https://github.com/acme/ophis", joined)
        self.assertIn(b"https://github.com/acme/EXAMPLES", joined)
        changed = set(out.stdout.split())
        self.assertEqual(changed, {n for n in after if after[n] != before[n]})
        self.assertIn("site/index.html", changed)
        self.assertIn("Doc/using/ophis.rst", changed)

    def test_set_public_address_renames_the_repository_but_not_the_example(self):
        root = self.copy_tree()
        out = self.run_script("--root", str(root), "acme", "lab.py")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        joined = b"".join(self.snapshot(root).values()).decode("utf-8")
        self.assertIn("https://acme.github.io/lab.py/install.md", joined)
        self.assertIn("https://github.com/acme/lab.py", joined)
        self.assertIn("https://github.com/acme/EXAMPLES", joined)
        self.assertNotRegex(joined, r"acme(\.github\.io|/)ophis(?![\w-])")
        # The word "ophis" is untouched everywhere else.
        site = self.snapshot(root)["site/install.md"].decode("utf-8")
        self.assertIn("~/.ophis/bin/ophis", site)
        self.assertIn("ophis-0.7.0", site)

    def test_set_public_address_is_idempotent(self):
        for args in (("acme",), ("acme", "lab"), ("acme", "ophis.py")):
            with self.subTest(args=args):
                root = self.copy_tree()
                self.assertNotEqual(self.run_script("--root", str(root), *args).stdout, "")
                once = self.snapshot(root)
                again = self.run_script("--root", str(root), *args)
                self.assertEqual(again.returncode, 0, again.stderr)
                self.assertEqual(again.stdout, "")
                self.assertEqual(self.snapshot(root), once)
                shutil.rmtree(root)

    def test_set_public_address_refuses_bad_names_and_touches_nothing(self):
        root = self.copy_tree()
        before = self.snapshot(root)
        for args in (("a b",), ("a/b",), ("a&b",), ("a\\b",), ("acme", "r e"),
                     ("acme", "r/s"), ("acme", "r#"), ("",), (), ("a", "b", "c")):
            with self.subTest(args=args):
                out = self.run_script("--root", str(root), *args)
                self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
                self.assertEqual(out.stdout, "")
                self.assertEqual(self.snapshot(root), before)

    def test_set_public_address_leaves_no_temporary_files(self):
        root = self.copy_tree()
        scratch = self.tmp_path / "scratch"
        scratch.mkdir()
        for run in ("changes files", "changes nothing"):
            with self.subTest(run=run):
                out = self.run_script("--root", str(root), "acme", "lab",
                                      tmpdir=scratch)
                self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
                self.assertEqual(bool(out.stdout), run == "changes files")
                self.assertEqual(os.listdir(scratch), [])
        # the tree itself holds no stray files either
        self.assertEqual([p for p in root.rglob("set-public-address.*")], [])

    def test_set_public_address_keeps_file_modes(self):
        root = self.copy_tree()
        path = root / "site" / "install.sh"
        mode = path.stat().st_mode
        self.run_script("--root", str(root), "acme")
        self.assertEqual(path.stat().st_mode, mode)

    def test_one_public_address_everywhere(self):
        """Before and after set-public-address.sh, every address names one
        owner and one repository (and the examples repository, which keeps its name)."""
        owners, repos, pages = set(), set(), set()
        for name in self.COPIED:
            source = self.fork / name
            paths = [p for p in sorted(source.rglob("*")) if p.is_file()] \
                if source.is_dir() else [source]
            for path in paths:
                text = path.read_text(encoding="utf-8")
                for owner, repo in re.findall(
                        r"github\.com/([A-Za-z0-9._-]+)/([A-Za-z0-9._-]+)", text):
                    owners.add(owner)
                    if not repo.startswith("EXAMPLES"):
                        repos.add(re.sub(r"\.git$", "", repo).rstrip("."))
                for owner, repo in re.findall(
                        r"https://([A-Za-z0-9-]+)\.github\.io/([A-Za-z0-9._-]+)", text):
                    owners.add(owner)
                    pages.add(repo.rstrip("."))
        self.assertEqual(owners, {OWNER})
        self.assertEqual(repos, {REPO})
        self.assertEqual(pages, {REPO})

    # ------------------------------------------------ the reference page

    def test_using_doc_shows_the_same_install_command_as_install_md(self):
        for text in (f"curl -fsSL {PAGES}/install.sh | sh",
                     "git clone --depth 1 --branch ophis-0.7.0 "
                     f"{GIT} ~/.ophis/src",
                     "~/.ophis/src/Tools/ophis/install.sh --preflight-only",
                     "uv venv --python ~/.ophis/bin/ophis",
                     "uv run --python ~/.ophis/bin/ophis app.py",
                     "export UV_PYTHON=~/.ophis/bin/ophis",
                     "~/.ophis/bin/ophis -m ophis.doctor",
                     "~/.ophis/bin/ophis-uninstall --dry-run",
                     "~/.ophis/bin/ophis-uninstall --yes"):
            with self.subTest(text=text):
                self.assertTrue(text in self.install_md, "install.md")
                self.assertTrue(text in self.using, "Doc/using/ophis.rst")

    def test_using_doc_sections_come_before_the_weights_and_name_the_scripts(self):
        titles = re.findall(r"(?m)^(\S.*)\n={4,}$", self.using)
        wanted = ["Installing", "Using with uv", "Checking an installation",
                  "Removing", "One-time setup of the weights"]
        self.assertEqual([t for t in titles if t in wanted], wanted)
        building = self.using[self.using.index("\nBuilding\n"):]
        self.assertIn("Tools/ophis/install.sh", building.split("\nDeployment\n")[0])
        readme = (self.fork / "Tools" / "ophis" / "README.md").read_text(encoding="utf-8")
        for name in ("install.sh", "uninstall.sh", "set-public-address.sh"):
            with self.subTest(name=name):
                self.assertIn(name, readme)

    def test_using_doc_options_exist_in_the_scripts(self):
        known = set()
        for script in ("install.sh", "uninstall.sh"):
            out = subprocess.run(["sh", str(self.fork / "Tools" / "ophis" / script),
                                  "--help"], capture_output=True, text=True,
                                 timeout=60)
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
            known |= set(re.findall(r"(?<![\w-])--[a-z][a-z-]*", out.stdout))
        block = self.using[self.using.index("\nInstalling\n"):
                           self.using.index("\nOne-time setup of the weights\n")]
        named = set(re.findall(r"(?<![\w-])--[a-z][a-z-]*", block))
        others = {"--depth", "--branch", "--python", "--version", "--json",
                  "--verify", "--run"}
        self.assertGreater(len(named & known), 6)
        self.assertEqual(named - known - others, set())

    # ------------------------------------------------------ the workflows

    ACTION = re.compile(r"(?m)^\s*-?\s*uses:\s*(\S+)\s*$")

    def workflow(self, name):
        return (self.workflows / name).read_text(encoding="utf-8")

    def check_actions(self, text):
        uses = self.ACTION.findall(text)
        self.assertEqual(len(uses), len(re.findall(r"\buses:", text)))
        self.assertTrue(uses)
        for use in uses:
            with self.subTest(uses=use):
                self.assertRegex(use, r"^actions/[a-z-]+@v\d+$")
        return uses

    def test_workflows_are_valid_yaml_with_the_expected_triggers(self):
        install = self.workflow("ophis-install.yml")
        pages = self.workflow("ophis-pages.yml")
        for text in (install, pages):
            self.assertNotIn("\t", text)
            self.assertRegex(text, r"(?m)^name: \S")
            self.assertRegex(text, r"(?m)^on:$")
            self.assertRegex(text, r"(?m)^jobs:$")
        # install: by hand, and on a release tag
        self.assertRegex(install, r"(?m)^  workflow_dispatch:")
        self.assertRegex(install, r"(?m)^  push:\n    tags:\n      - 'ophis-\*'")
        self.assertRegex(install, r"(?m)^    runs-on: macos-15$")
        self.assertIn('Tools/ophis/install.sh --no-model --prefix "$RUNNER_TEMP/ophis"',
                      install)
        for command in ("brew install openssl@3 xz",
                        '"$RUNNER_TEMP/ophis/bin/ophis" -m ophis.doctor --json',
                        '"$RUNNER_TEMP/ophis/bin/ophis" -m test test_ophis',
                        '--python "$RUNNER_TEMP/ophis/bin/ophis"',
                        '"$RUNNER_TEMP/ophis/bin/ophis-uninstall" --yes'):
            with self.subTest(command=command):
                self.assertIn(command, install)
        self.assertIn("uv venv", install)
        self.assertRegex(install, r'(?m)^\s+test ! -e "\$RUNNER_TEMP/ophis"')
        # ... and that the uninstaller left the home directory as it found it.
        uninstall = install[install.index("name: Uninstall"):]
        self.assertIn('test ! -e "$HOME/Library/Application Support/ophis"', uninstall)
        self.assertIn("zshrc", install[:install.index("name: Install\n")])
        self.assertIn('cmp "$RUNNER_TEMP/zshrc.before" "$RUNNER_TEMP/zshrc.after"',
                      uninstall)
        # pages: the default branch, only when site/ changes, or by hand
        self.assertRegex(pages, r"(?m)^  workflow_dispatch:")
        self.assertRegex(pages, r"(?m)^  push:\n    branches: \[v3.14.7-ophis\]\n"
                                r"    paths:\n      - 'site/\*\*'")
        self.assertRegex(pages, r"(?m)^permissions:\n  contents: read\n"
                                r"  pages: write\n  id-token: write$")
        self.assertRegex(pages, r"(?m)^\s+name: github-pages$")
        self.assertRegex(pages, r"(?m)^\s+path: site$")
        uses = self.check_actions(pages)
        for action in ("checkout", "configure-pages", "upload-pages-artifact",
                       "deploy-pages"):
            self.assertTrue(any(u.startswith(f"actions/{action}@") for u in uses), action)
        self.check_actions(install)

    def test_the_workflows_do_not_run_on_every_push_or_pull_request(self):
        for name in ("ophis-install.yml", "ophis-pages.yml"):
            text = self.workflow(name)
            with self.subTest(name=name):
                self.assertNotIn("pull_request", text)
                self.assertNotIn("schedule:", text)
                self.assertNotRegex(text, r"(?m)^  push:\n    branches:\s*\[\s*\*")


if __name__ == "__main__":
    unittest.main()
