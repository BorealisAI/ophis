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
    "COPYING": "3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986",
    "COPYING.LESSER": "e3a994d82e644b03a792a930f574002658412f62407f5fee083f2555c5f23118",
}

# Files that Ophis added and that cannot carry a comment, or that are data
# whose every byte is read by something else.
NO_HEADER = {
    "Lib/test/test_ophis/gemma_prompts.json",   # JSON has no comments
    "Tools/ophis/requirements.txt",             # pinned hashes, read by pip
    "site/llms.txt",                            # an index read by agents
}
# Prose: covered by the README and NOTICE, not by a header in each file.
PROSE = (".md", ".rst")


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
        # A file called LICENSE would be read as the licence of the whole.
        self.assertFalse((self.fork / "LICENSE").exists())

    def test_notice_says_which_terms_cover_what(self):
        text = self.prose("NOTICE")
        for part in ("LGPL-3.0-only", "COPYING.LESSER", "COPYING",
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

    def test_every_file_ophis_added_names_its_licence(self):
        licence_files = {"COPYING", "COPYING.LESSER", "LICENSE-PYTHON", "NOTICE"}
        checked = 0
        for name in self.added_files():
            path = self.fork / name
            if (name in NO_HEADER or name in licence_files
                    or name.endswith(PROSE) or not path.is_file()):
                continue
            checked += 1
            with self.subTest(file=name):
                head = path.read_text(encoding="utf-8").split("\n")[:3]
                self.assertTrue(any(SPDX in line for line in head),
                                f"{name}: no '{SPDX}' in its first three lines")
        self.assertGreater(checked, 100)

    def test_the_files_without_a_header_exist(self):
        for name in NO_HEADER:
            with self.subTest(file=name):
                self.assertTrue((self.fork / name).is_file())

    def test_readme_is_about_ophis_and_states_the_licence(self):
        self.assertRegex(self.read("README.rst").split("\n")[0], r"^Ophis\b")
        text = self.prose("README.rst")
        for part in ("fork of CPython 3.14.7",
                     "GNU Lesser General Public License",
                     "version 3 only",
                     "COPYING.LESSER", "LICENSE-PYTHON", "NOTICE",
                     "Python Software Foundation",
                     "Changes from CPython"):
            with self.subTest(part=part):
                self.assertIn(part, text)
        self.assertRegex(text, r"curl -fsSL https://[A-Za-z0-9-]+\.github\.io/"
                               r"[A-Za-z0-9._-]+/install\.sh \| sh")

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
        self.assertEqual(sources, ["$(srcdir)/NOTICE", "$(srcdir)/COPYING.LESSER",
                                   "$(srcdir)/COPYING", "$(srcdir)/LICENSE-PYTHON"])
        self.assertNotIn("$(srcdir)/LICENSE ", text)

    def test_using_doc_has_a_licence_section(self):
        text = self.prose("Doc/using/ophis.rst")
        self.assertIn(".. _ophis-licence:", text)
        self.assertIn("GNU Lesser General Public License", text)
        self.assertIn("LICENSE-PYTHON", text)

    def test_the_page_names_the_licence(self):
        text = self.prose("site/index.html")
        self.assertIn("LGPL-3.0", text)


if __name__ == "__main__":
    unittest.main()
