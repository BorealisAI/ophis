"""The public page in site/, held to the scripts it describes.

The page and install.md are read by people and by coding agents, who run the
commands they show without checking them first.  These tests tie every option,
stage, exit code, reason and check name on the page to the scripts and modules
that define them, so the page cannot drift from the code unnoticed."""
import ast
import html
import os
import re
import subprocess
import sysconfig
import unittest
from html.parser import HTMLParser
from pathlib import Path

import ophis
from test.test_ophis.support import OphisTestCase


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
        # uninstall.sh has no --help: what it accepts is its case arms.
        uninstall_src = (self.tools / "uninstall.sh").read_text(encoding="utf-8")
        uninstall = set(re.findall(r"(?m)^\s*(--[a-z][a-z-]*)\)", uninstall_src))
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
                        self.assertRegex(rest, r"^/OWNER/(ophis|EXAMPLES)(/|$|\.git$)")
                    else:
                        self.assertEqual(host, "OWNER.github.io")
                        self.assertRegex(rest, r"^/ophis(/|$)")
        self.assertGreater(seen, 3)

    def test_bootstrap_is_valid_sh_and_pins_the_release_tag(self):
        out = subprocess.run(["sh", "-n", str(self.site / "install.sh")],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("ophis-" + ophis.__version__, self.bootstrap)
        self.assertIn("https://github.com/OWNER/ophis", self.bootstrap)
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
                     "https://github.com/OWNER/EXAMPLES"):
            self.assertIn(link, self.page.links)

    def test_index_states_the_requirements(self):
        for text in ("16 GB", "12 GB", "Apple", "20 to 40 minutes",
                     "1.3 GB", "8.5 GB",
                     "Install Ophis by following https://OWNER.github.io/ophis/install.md",
                     "curl -fsSL https://OWNER.github.io/ophis/install.sh | sh"):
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
        self.assertEqual(links[0], "https://OWNER.github.io/ophis/install.md")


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
                    "PATH": path or f"{self.bin}:/usr/bin:/bin"}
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
                          "https://github.com/OWNER/ophis", str(src)])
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
        out = self.run_bootstrap(path="/bin")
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
                         r'ophis-[0-9.]+ https://github.com/OWNER/ophis [^"]+"$')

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
        (self.home / ".ophis" / "src").mkdir(parents=True)
        out = self.run_bootstrap()
        self.assertEqual(out.returncode, 10)
        self.assertIn("reason=incomplete-checkout", out.stdout)


if __name__ == "__main__":
    unittest.main()
