from ophis.heal.source_edit import restore, rewrite_function, rotate_backups

from test.test_ophis.support import OphisTestCase


class SourceEditTests(OphisTestCase):
    def test_rotate_backups_snapshots_current_file_to_brk(self):
        f = self.tmp_path / "m.py"
        f.write_text("v1")
        rotate_backups(f)
        self.assertEqual((self.tmp_path / "m.py.brk").read_text(), "v1")

    def test_rotate_backups_shifts_the_chain_down(self):
        f = self.tmp_path / "m.py"
        f.write_text("v1"); rotate_backups(f)   # .brk = v1
        f.write_text("v2"); rotate_backups(f)   # .brk = v2, .brk.1 = v1
        f.write_text("v3"); rotate_backups(f)   # .brk = v3, .brk.1 = v2, .brk.2 = v1
        self.assertEqual((self.tmp_path / "m.py.brk").read_text(), "v3")
        self.assertEqual((self.tmp_path / "m.py.brk.1").read_text(), "v2")
        self.assertEqual((self.tmp_path / "m.py.brk.2").read_text(), "v1")

    def test_rewrite_function_replaces_the_def_and_preserves_the_rest(self):
        f = self.tmp_path / "m.py"
        f.write_text("HEADER = 1\n\ndef foo(x):\n    return x + 0  # bug\n\nFOOTER = 2\n")
        result = rewrite_function(f, "foo", "def foo(x):\n    return x + 1\n", marker="# healed\n")
        self.assertTrue(result.ok)
        text = f.read_text()
        self.assertIn("HEADER = 1", text)
        self.assertIn("FOOTER = 2", text)
        self.assertIn("return x + 1", text)
        self.assertIn("# healed", text)
        self.assertNotIn("# bug", text)

    def test_rewrite_function_includes_decorators_in_the_replaced_span(self):
        f = self.tmp_path / "m.py"
        f.write_text("import functools\n\n@functools.cache\ndef foo(x):\n    return x\n")
        result = rewrite_function(f, "foo", "def foo(x):\n    return x + 1\n", marker="")
        self.assertTrue(result.ok)
        # the old decorated definition is gone, replaced by the plain new one
        self.assertNotIn("@functools.cache", f.read_text())
        self.assertIn("return x + 1", f.read_text())

    def test_rewrite_function_rejects_a_result_that_does_not_parse(self):
        f = self.tmp_path / "m.py"
        original = "def foo(x):\n    return x\n"
        f.write_text(original)
        result = rewrite_function(f, "foo", "def foo(x):\n    return (  # unbalanced\n", marker="")
        self.assertFalse(result.ok)
        self.assertEqual(f.read_text(), original)  # file untouched on a bad rewrite

    def test_rewrite_function_missing_target_is_a_clean_error(self):
        f = self.tmp_path / "m.py"
        f.write_text("def other():\n    pass\n")
        result = rewrite_function(f, "foo", "def foo():\n    pass\n", marker="")
        self.assertFalse(result.ok)
        self.assertIn("foo", result.error)

    def test_restore_brings_back_the_brk_backup(self):
        f = self.tmp_path / "m.py"
        f.write_text("v1"); rotate_backups(f)
        f.write_text("v2")
        restore(f)  # restore .brk (v1)
        self.assertEqual(f.read_text(), "v1")
