# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# LICENSE file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""The licence of the distribution, as the tree states it.

Ophis is under the GNU Lesser General Public License, version 3; the Python it
is built on stays under the Python Software Foundation's licence.  These tests
hold the tree to that: the licence texts are present and unaltered, every file
that Ophis added names the licence, and the README and the installed
LICENSE.txt tell a reader which terms cover what."""
import hashlib
import re
import subprocess
import sysconfig
import unittest
from pathlib import Path

from test.test_ophis.support import OphisTestCase

SPDX = "SPDX-License-Identifier: LGPL-3.0-only"

# The texts as the Free Software Foundation publishes them
# (https://www.gnu.org/licenses/gpl-3.0.txt and lgpl-3.0.txt).
SHA256 = {
    "LICENSE.GPL": "3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986",
    "LICENSE": "e3a994d82e644b03a792a930f574002658412f62407f5fee083f2555c5f23118",
}

# Files that Ophis added and that cannot carry a comment, or that are data
# whose every byte is read by something else.
NO_HEADER = {
    "Lib/test/test_ophis/gemma_prompts.json",   # JSON has no comments
}
# Prose: covered by the README and NOTICE, not by a header in each file.
PROSE = (".md", ".rst")

OWN_HEADER = ("Copyright (c) 2026-present, Royal Bank of Canada.",
              "All rights reserved.",
              "LICENSE file in the root directory of this source tree.",
              SPDX)

# Python's own files that Ophis changed by hand: they name both owners.
TANGLED = (
    "Include/cpython/initconfig.h", "Include/internal/pycore_ceval.h",
    "Include/internal/pycore_interp_structs.h",
    "Lib/test/test_capi/test_config.py", "Lib/test/test_embed.py",
    "Makefile.pre.in", "Modules/Setup.stdlib.in", "Modules/getbuildinfo.c",
    "Parser/action_helpers.c", "Parser/pegen.h", "Python/bltinmodule.c",
    "Python/bytecodes.c", "Python/ceval.c", "Python/initconfig.c",
    "Python/pylifecycle.c", "Python/pystate.c", "Python/sysmodule.c",
    "configure.ac", "Grammar/python.gram",
)
# Changed files with no header: generated from the files above (a header
# would be lost at the next regeneration), or data.  NOTICE covers them.
GENERATED_OR_DATA = {
    "Parser/parser.c", "Python/executor_cases.c.h", "Python/generated_cases.c.h",
    "Python/stdlib_module_names.h", "Lib/keyword.py", "configure",
    "Tools/c-analyzer/cpython/globals-to-fix.tsv", ".gitignore",
    # Licence texts: Python's moved to LICENSE-PYTHON, and LICENSE now holds
    # the LGPL, so git reports LICENSE as changed.
    "LICENSE", "LICENSE-PYTHON",
}


@unittest.skipUnless(sysconfig.is_python_build(), "needs the source tree")
class LicenceTests(OphisTestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.fork = Path(sysconfig.get_config_var("srcdir")).resolve()

    def read(self, name):
        return (self.fork / name).read_text(encoding="utf-8")

    def prose(self, name):
        """The text of a file with every run of white space as one space, so
        a phrase is found wherever the lines happen to break."""
        return " ".join(self.read(name).split())

    def test_the_gnu_licence_texts_are_the_published_ones(self):
        for name, digest in SHA256.items():
            with self.subTest(file=name):
                data = (self.fork / name).read_bytes()
                self.assertEqual(hashlib.sha256(data).hexdigest(), digest)

    def test_pythons_licence_is_kept_whole_under_its_own_name(self):
        text = self.read("LICENSE-PYTHON")
        for part in ("PYTHON SOFTWARE FOUNDATION LICENSE VERSION 2",
                     "BEOPEN.COM LICENSE AGREEMENT FOR PYTHON 2.0",
                     "CNRI LICENSE AGREEMENT FOR PYTHON 1.6.1",
                     "CWI LICENSE AGREEMENT FOR PYTHON 0.9.0 THROUGH 1.2",
                     "ZERO-CLAUSE BSD LICENSE FOR CODE IN THE PYTHON DOCUMENTATION",
                     "Python Software Foundation; All Rights Reserved"):
            with self.subTest(part=part):
                self.assertIn(part, text)
        # LICENSE is the licence of the whole, the LGPL; Python's is beside it.
        self.assertNotIn("PYTHON SOFTWARE FOUNDATION",
                         self.read("LICENSE"))

    def test_notice_says_which_terms_cover_what(self):
        text = self.prose("NOTICE")
        for part in ("LGPL-3.0-only", "LICENSE ", "LICENSE.GPL",
                     "LICENSE-PYTHON", "Python Software Foundation",
                     "Copyright (c) 2026-present, Royal Bank of Canada",
                     "Summary of the changes made to Python"):
            with self.subTest(part=part):
                self.assertIn(part, text)
        self.assertNotIn("or any later version", text)
        self.assertNotIn("or (at your option)", text)

    def added_files(self):
        """The files in the tree that upstream CPython 3.14.7 does not have."""
        try:
            out = subprocess.run(
                ["git", "diff", "--name-only", "--diff-filter=A", "v3.14.7", "HEAD"],
                cwd=self.fork, capture_output=True, text=True, timeout=60)
        except OSError:
            self.skipTest("git is not available")
        if out.returncode != 0:
            self.skipTest("no git history with the tag v3.14.7 here")
        return [name for name in out.stdout.split("\n") if name]

    def test_every_file_ophis_added_names_its_owner_and_licence(self):
        licence_files = {"LICENSE", "LICENSE.GPL", "LICENSE-PYTHON",
                         "LICENSE-THIRD-PARTY", "NOTICE"}
        checked = 0
        for name in self.added_files():
            path = self.fork / name
            if (name in NO_HEADER or name in licence_files
                    or name.endswith(PROSE) or not path.is_file()):
                continue
            checked += 1
            with self.subTest(file=name):
                # Seven lines, after a `#!` or doctype line and a comment opener.
                head = "\n".join(path.read_text(encoding="utf-8").split("\n")[:9])
                for part in OWN_HEADER:
                    self.assertIn(part, head, f"{name}: header lacks {part!r}")
                self.assertNotIn("Python Software Foundation", head)
        self.assertGreater(checked, 100)

    def test_the_python_files_ophis_changed_by_hand_name_both_owners(self):
        for name in TANGLED:
            with self.subTest(file=name):
                # The header as running text, without the comment marks.
                lines = self.read(name).split("\n")[:22]
                head = " ".join(re.sub(r"^(dnl| \*|#)( |$)", "", line).strip()
                                for line in lines)
                for part in ("Copyright (c) 2026-present, Royal Bank of Canada.",
                             "Copyright (c) 2001-present, Python Software Foundation.",
                             "LICENSE and LICENSE-PYTHON",
                             "Code is based on CPython 3.14.7",
                             "Python Software Foundation License Version 2",
                             "https://docs.python.org/3.14/license.html"):
                    self.assertIn(part, head, f"{name}: header lacks {part!r}")

    def test_every_changed_python_file_has_a_header_or_a_reason(self):
        try:
            out = subprocess.run(
                ["git", "diff", "--name-only", "--diff-filter=M", "v3.14.7", "HEAD"],
                cwd=self.fork, capture_output=True, text=True, timeout=60)
        except OSError:
            self.skipTest("git is not available")
        if out.returncode != 0:
            self.skipTest("no git history with the tag v3.14.7 here")
        changed = {name for name in out.stdout.split("\n") if name}
        self.assertTrue(changed)
        unaccounted = {name for name in changed
                       if name not in TANGLED and name not in GENERATED_OR_DATA
                       and not name.endswith(PROSE)}
        self.assertEqual(unaccounted, set())

    def test_the_files_without_a_header_exist(self):
        for name in NO_HEADER:
            with self.subTest(file=name):
                self.assertTrue((self.fork / name).is_file())

    def test_readme_is_about_ophis_and_states_the_licence(self):
        # The title is the line above the first `====` rule.
        lines = self.read("README.rst").split("\n")
        rule = next(i for i, line in enumerate(lines) if re.fullmatch(r"=+", line))
        self.assertRegex(lines[rule - 1], r"^Ophis\b")
        text = self.prose("README.rst")
        for part in ("fork of CPython 3.14.7",
                     "GNU Lesser General Public License",
                     "version 3 only",
                     "``LICENSE``", "``LICENSE.GPL``", "LICENSE-PYTHON", "NOTICE",
                     "Python Software Foundation",
                     "Changes from CPython"):
            with self.subTest(part=part):
                self.assertIn(part, text)
        self.assertRegex(text, r"curl -fsSL https://raw\.githubusercontent\.com/"
                               r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+/ophis-[0-9.]+/"
                               r"Tools/ophis/bootstrap\.sh \| sh")

    def test_readme_table_names_real_switches_and_real_sections(self):
        text = self.read("README.rst")
        table = text.split("\nEvery tool and its switch\n~~~", 1)[1] \
                    .split("\n\nInstall\n---", 1)[0]
        cmdline = self.read("Doc/using/cmdline.rst")
        library = self.read("Doc/library/ophis.rst")
        switches = set(re.findall(r"-X (ophis_\w+)|\b(OPHIS_[A-Z_]+)", table))
        self.assertGreaterEqual(len(switches), 10)
        for option, variable in switches:
            with self.subTest(switch=option or variable):
                self.assertIn(option or variable, cmdline)
        for module in re.findall(r"ophis -m (ophis[\w.]*)", table):
            with self.subTest(module=module):
                path = self.fork / "Lib" / Path(*module.split("."))
                self.assertTrue(path.with_suffix(".py").is_file()
                                or (path / "__main__.py").is_file(), module)
        # The last cell of each row is a section title of the reference.
        rows = table.split("\n   * - ")[2:]
        self.assertGreaterEqual(len(rows), 10)
        titles = set(library.split("\n"))
        for row in rows:
            name = " ".join(row.split("\n     - ")[-1].split())
            with self.subTest(reference=name):
                self.assertIn(name, titles)

    def test_every_python_example_in_the_readme_is_valid_ophis(self):
        import textwrap
        text = self.read("README.rst")
        blocks = re.findall(r"\.\. code-block:: python\n\n((?:   .*\n|\n)+)", text)
        self.assertGreaterEqual(len(blocks), 8)
        for block in blocks:
            source = textwrap.dedent(block)
            with self.subTest(example=source.strip().split("\n")[0]):
                compile(source, "<README.rst>", "exec")
        self.assertGreaterEqual(sum("posit " in block for block in blocks), 4)

    def test_readme_says_how_the_model_weights_are_fetched(self):
        install = self.read("README.rst").split("\nInstall\n---", 1)[1] \
                                          .split("\n\nGoing further\n---", 1)[0]
        for part in ("**The model weights.**", "downloads them for you",
                     "--no-model", "ophis -m ophis.setup", "--model ",
                     "--from FILE --link", "--force-model", "checksum",
                     "unsloth/gemma-4-12b-it-GGUF"):
            with self.subTest(part=part):
                self.assertIn(part, install)
        setup = self.read("Lib/ophis/setup.py")
        installer = self.read("Tools/ophis/install.sh")
        for option in ("--from", "--link"):
            self.assertIn(f'"{option}"', setup)
        for option in ("--no-model", "--model", "--force-model"):
            self.assertIn(f"{option})", installer)

    def test_the_pages_the_readme_links_to_exist(self):
        text = self.read("README.rst")
        targets = dict(re.findall(r"(?m)^\.\. _([^:\n]+): (\S+)$", text))
        self.assertGreaterEqual(len(targets), 6)
        for name, path in targets.items():
            with self.subTest(link=name):
                self.assertEqual(name, path)
                self.assertTrue((self.fork / path).is_file(), path)
                self.assertIn(f"`{name}`_", text)
        # The two pages the README hands over to: their links lead to files.
        for name in ("design.md", "models.md"):
            page = self.read("Doc/ophis/" + name)
            for link in re.findall(r"\]\(([^)#]+)\)", page):
                with self.subTest(page=name, link=link):
                    self.assertTrue((self.fork / "Doc" / "ophis" / link).resolve().is_file())

    def test_readme_does_not_pass_ophis_off_as_python(self):
        text = self.prose("README.rst")
        self.assertRegex(text, r"not (endorsed|affiliated)")
        self.assertIn("Gemma", text)

    def test_the_install_puts_every_licence_text_in_license_txt(self):
        text = self.read("Makefile.pre.in")
        match = re.search(r"(?m)^\tcat (.+?) \\\n\t\t> \$\(DESTDIR\)\$\(LIBDEST\)/LICENSE\.txt",
                          text, re.S)
        self.assertIsNotNone(match, "no rule writing LICENSE.txt")
        sources = match.group(1).replace("\\\n", " ").split()
        self.assertEqual(sources, ["$(srcdir)/NOTICE", "$(srcdir)/LICENSE",
                                   "$(srcdir)/LICENSE.GPL", "$(srcdir)/LICENSE-PYTHON",
                                   "$(srcdir)/LICENSE-THIRD-PARTY"])

    def test_the_license_txt_rule_is_a_command_of_its_own(self):
        # A recipe line that ends with a backslash goes on to the next line,
        # so a comment placed after it is handed to the shell as a command
        # and `make install` stops there.
        lines = self.read("Makefile.pre.in").split("\n")
        rule = next(i for i, line in enumerate(lines)
                    if line.startswith("\tcat $(srcdir)/NOTICE"))
        self.assertTrue(lines[rule - 1].startswith("\t@ #"), lines[rule - 1])
        self.assertFalse(lines[rule - 2].endswith("\\"), lines[rule - 2])

    def test_the_engine_compiled_into_a_build_has_its_notices(self):
        # llama.cpp is not in the tree, but a build contains it: its MIT
        # notices are kept here and go into the installed LICENSE.txt.
        text = self.prose("LICENSE-THIRD-PARTY")
        build = self.read("Tools/ophis/build.sh")
        commit = re.search(r"(?m)^ENGINE_COMMIT=([0-9a-f]{40})$", build).group(1)
        # A new engine commit means reading its licence files again.
        self.assertIn(commit, text)
        for part in ("https://github.com/ggml-org/llama.cpp",
                     "MIT License",
                     "Copyright (c) 2023-2026 The ggml authors",
                     "Copyright 2024 Mozilla Foundation",
                     "Copyright (c) 2023 Jeffrey Quesnelle and Bowen Peng",
                     "The above copyright notice and this permission notice shall "
                     "be included in all copies or substantial portions of the "
                     "Software."):
            with self.subTest(part=part):
                self.assertIn(part, text)
        self.assertIn("LICENSE-THIRD-PARTY", self.prose("NOTICE"))

    def test_the_source_and_licence_of_the_model_weights_are_named(self):
        models = self.read("Lib/ophis/models.py")
        repo = re.search(r"https://huggingface\.co/([\w.-]+/[\w.-]+)/resolve/", models).group(1)
        for name in ("NOTICE", "README.rst"):
            text = self.prose(name)
            with self.subTest(file=name):
                self.assertIn(repo, text)                 # where the file comes from
                self.assertIn("google/gemma-4-12B-it", text)   # what it converts
                self.assertIn("Apache License, Version 2.0", text)
                self.assertNotIn("where Google publishes", text)
        self.assertIn("https://ai.google.dev/gemma/docs/gemma_4_license",
                      self.prose("NOTICE"))

    def test_using_doc_has_a_licence_section(self):
        text = self.prose("Doc/using/ophis.rst")
        self.assertIn(".. _ophis-licence:", text)
        self.assertIn("GNU Lesser General Public License", text)
        self.assertIn("LICENSE-PYTHON", text)


if __name__ == "__main__":
    unittest.main()
