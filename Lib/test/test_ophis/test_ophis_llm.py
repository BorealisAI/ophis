"""Tests for the _ophis_llm engine module.

The first group needs no weights.  The second (`requires_models`) loads the
Gemma file and so needs `OPHIS_TEST_MODELS=1` and the weights installed with
`python -m ophis.setup`."""
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

import importlib
import atexit
import json

from test.support import import_helper

from test.test_ophis.support import OphisTestCase, requires_models, gemma_path

_ophis_llm = import_helper.import_module("_ophis_llm")

# Gemma's generation prompt: the empty thought channel means "answer directly".
GEN = "<|turn>model\n<|channel>thought\n<channel|>"
PROMPT = "<bos><|turn>user\nReply with exactly one word: pong<turn|>\n" + GEN


class EngineNoWeightsTests(OphisTestCase):
    def test_the_module_is_listed_as_standard_library(self):
        self.assertIn("_ophis_llm", sys.stdlib_module_names)

    def test_devices_describes_each_device(self):
        devices = _ophis_llm.devices()
        self.assertIsInstance(devices, list)
        self.assertTrue(devices)
        for d in devices:
            self.assertEqual(
                set(d), {"name", "description", "type", "memory_total", "memory_free"})
            self.assertIn(d["type"], {"cpu", "gpu", "igpu", "accel", "other"})
        self.assertIn("cpu", {d["type"] for d in devices})

    def test_missing_file_is_a_file_not_found_error(self):
        path = self.tmp_path / "nothing.gguf"
        with self.assertRaises(FileNotFoundError) as cm:
            _ophis_llm.Model(path)
        self.assertEqual(cm.exception.filename, path)

    def test_a_directory_is_an_error(self):
        with self.assertRaises(IsADirectoryError):
            _ophis_llm.Model(self.tmp_path)

    def test_a_file_that_is_not_gguf_is_a_clear_value_error(self):
        path = self.tmp_path / "text.gguf"
        path.write_text("this is not a model")
        with self.assertRaisesRegex(ValueError, "not a GGUF model file"):
            _ophis_llm.Model(path)

    def test_an_empty_file_is_a_value_error(self):
        path = self.tmp_path / "empty.gguf"
        path.write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "not a GGUF model file"):
            _ophis_llm.Model(path)

    def test_a_corrupt_gguf_is_a_value_error(self):
        path = self.tmp_path / "corrupt.gguf"
        path.write_bytes(b"GGUF" + bytes(64))
        with self.assertRaisesRegex(ValueError, "could not load the model"):
            _ophis_llm.Model(path)

    def test_paths_may_be_str_bytes_or_pathlike(self):
        path = self.tmp_path / "x.gguf"
        path.write_text("nope")
        for p in (str(path), os.fsencode(path), path):
            with self.assertRaises(ValueError):
                _ophis_llm.Model(p)

    def test_bad_arguments(self):
        path = self.tmp_path / "x.gguf"
        path.write_text("nope")
        with self.assertRaises(TypeError):
            _ophis_llm.Model()
        with self.assertRaises(TypeError):
            _ophis_llm.Model(123.5)
        with self.assertRaises(TypeError):
            _ophis_llm.Model(path, 4096)       # n_ctx is keyword-only
        for bad in (0, -1, 1 << 30):
            with self.subTest(n_ctx=bad), self.assertRaisesRegex(ValueError, "n_ctx"):
                _ophis_llm.Model(path, n_ctx=bad)
        with self.assertRaises(ValueError):
            _ophis_llm.Model("a\0b")

    def test_importing_again_makes_no_new_types_and_one_exit_handler(self):
        import sys
        before_types = (_ophis_llm.Model, _ophis_llm.GenerateResult)
        before_handlers = atexit._ncallbacks()
        saved = sys.modules.pop("_ophis_llm")
        try:
            again = importlib.import_module("_ophis_llm")
            self.assertIs(again.Model, before_types[0])
            self.assertIs(again.GenerateResult, before_types[1])
            self.assertEqual(atexit._ncallbacks(), before_handlers)
        finally:
            sys.modules["_ophis_llm"] = saved

    def test_the_result_type_unpacks_as_text_and_reason(self):
        self.assertEqual(_ophis_llm.GenerateResult.n_sequence_fields, 2)
        self.assertEqual(_ophis_llm.GenerateResult.n_fields, 4)


FIXTURES = json.loads(
    (Path(__file__).parent / "gemma_prompts.json").read_text(encoding="utf-8"))["cases"]

# Fixtures whose whole-string tokens differ from the segmented ones.  The first
# spells control tokens in its content on purpose, so it must differ.  The rest
# carry tool-call arguments as a JSON string: the whole string merges the `{`
# of the call and the `"` that opens the first key into one token, and two
# separately tokenized segments cannot.
SEGMENTED_DIFFERS = {
    "chat_system_whitespace_unicode",
    "step_after_tool_call_int_arg_string_result", "step_two_calls_multi_arg",
    "step_tool_error_result", "step_tool_result_none_and_dict",
    "step_unicode_args_and_result", "step_rich_schema_after_call",
}


@requires_models
class EngineWithWeightsTests(OphisTestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = _ophis_llm.Model(gemma_path(), n_ctx=2048)

    @classmethod
    def tearDownClass(cls):
        cls.model.close()

    def test_a_gpu_device_is_listed(self):
        self.assertTrue(
            {d["type"] for d in _ophis_llm.devices()} & {"gpu", "igpu"},
            _ophis_llm.devices())

    def test_attributes_and_metadata(self):
        m = self.model
        self.assertGreaterEqual(m.n_ctx, 2048)
        self.assertGreater(m.n_vocab, 1000)
        self.assertEqual(m.path, str(gemma_path()))
        self.assertFalse(m.closed)
        self.assertEqual(m.metadata("general.architecture"), "gemma4")
        self.assertIn("<|turn>", m.metadata("tokenizer.chat_template"))
        self.assertIsNone(m.metadata("no.such.key"))

    def test_tokenize(self):
        m = self.model
        plain = m.tokenize("hello world", add_bos=False)
        self.assertTrue(plain)
        self.assertEqual(m.tokenize(b"hello world", add_bos=False), plain)
        with_bos = m.tokenize("hello world", add_bos=True)
        self.assertEqual(with_bos[1:], plain)
        self.assertEqual(with_bos[0], 2)
        special = m.tokenize("<turn|>", add_bos=False, special=True)
        self.assertEqual(special, [106])
        self.assertGreater(len(m.tokenize("<turn|>", add_bos=False, special=False)), 1)
        self.assertEqual(m.tokenize("", add_bos=False), [])
        with self.assertRaises(TypeError):
            m.tokenize(5)

    def test_generate_greedy_answers_and_stops_on_end_of_turn(self):
        r = self.model.generate(PROMPT, max_tokens=20, temperature=0)
        self.assertEqual(r.text.strip().lower(), "pong")
        self.assertEqual(r.stop_reason, "eos")
        text, reason = r
        self.assertEqual((text, reason), (r.text, r.stop_reason))
        self.assertGreater(r.prompt_tokens, 10)
        self.assertEqual(r.completion_tokens, 1)

    def test_generate_is_deterministic_for_a_seed(self):
        kw = dict(max_tokens=12, temperature=0.9, seed=1234)
        prompt = "<bos><|turn>user\nName three colours.<turn|>\n" + GEN
        a = self.model.generate(prompt, **kw)
        b = self.model.generate(prompt, **kw)
        self.assertEqual(a.text, b.text)

    def test_generate_max_tokens(self):
        prompt = "<bos><|turn>user\nCount from 1 to 100.<turn|>\n" + GEN
        r = self.model.generate(prompt, max_tokens=7, temperature=0)
        self.assertEqual(r.stop_reason, "length")
        self.assertEqual(r.completion_tokens, 7)
        r = self.model.generate(prompt, max_tokens=0)
        self.assertEqual((r.text, r.stop_reason, r.completion_tokens), ("", "length", 0))

    def test_generate_stop_strings(self):
        prompt = "<bos><|turn>user\nCount from 1 to 20, separated by commas.<turn|>\n" + GEN
        full = self.model.generate(prompt, max_tokens=60, temperature=0)
        self.assertIn("5", full.text)
        for stop in ("5", ["zzz", "5"], ("5",)):
            r = self.model.generate(prompt, max_tokens=60, temperature=0, stop=stop)
            self.assertEqual(r.stop_reason, "stop")
            self.assertEqual(r.text, full.text[:full.text.index("5")])

    def test_the_next_call_reuses_the_cached_prefix_without_changing_output(self):
        base = "<bos><|turn>user\nName a fruit.<turn|>\n" + GEN
        first = self.model.generate(base, max_tokens=8, temperature=0)
        again = self.model.generate(base, max_tokens=8, temperature=0)
        extended = self.model.generate(base + first.text + "<turn|>\n<|turn>user\nAnd another.<turn|>\n" + GEN,
                                       max_tokens=8, temperature=0)
        self.assertEqual(first.text, again.text)
        fresh = _ophis_llm.Model(gemma_path(), n_ctx=2048)
        self.addCleanup(fresh.close)
        self.assertEqual(
            fresh.generate(base + first.text + "<turn|>\n<|turn>user\nAnd another.<turn|>\n" + GEN,
                           max_tokens=8, temperature=0).text,
            extended.text)

    def test_a_non_integer_seed_is_a_type_error(self):
        with self.assertRaises(TypeError):
            self.model.generate(PROMPT, seed=1.5)
        with self.assertRaises(ValueError):
            self.model.generate(PROMPT, seed=-1)

    def test_a_reply_cut_inside_a_character_has_no_replacement_character(self):
        prompt = "<bos><|turn>user\nWrite 你好世界 (Chinese) ten times.<turn|>\n" + GEN
        for n in range(1, 25):
            with self.subTest(max_tokens=n):
                r = self.model.generate(prompt, max_tokens=n, temperature=0)
                self.assertNotIn("\ufffd", r.text)

    def test_close_from_inside_argument_conversion_is_refused(self):
        model = self.model

        class Stops:
            def __iter__(self):
                model.close()          # runs while generate() is converting arguments
                return iter(())

            def __len__(self):
                return 0

            def __getitem__(self, i):
                raise IndexError

        with self.assertRaisesRegex(RuntimeError, "in use"):
            model.generate(PROMPT, max_tokens=1, stop=Stops())
        self.assertFalse(model.closed)
        self.assertEqual(model.generate(PROMPT, max_tokens=20, temperature=0).text.strip().lower(), "pong")

    def test_a_prompt_can_be_token_ids_and_pairs(self):
        m = self.model
        base = m.tokenize_prompt(PROMPT)
        self.assertEqual(base, m.tokenize(PROMPT, add_bos=False, special=True))
        self.assertEqual(m.tokenize_prompt(base), base)
        self.assertEqual(m.tokenize_prompt([(PROMPT, True)]), base)
        mixed = m.tokenize_prompt([2, ("hello", False), 106])
        self.assertEqual(mixed[0], 2)
        self.assertEqual(mixed[-1], 106)
        r = m.generate(m.tokenize_prompt([(PROMPT, True)]), max_tokens=20, temperature=0)
        self.assertEqual(r.text.strip().lower(), "pong")
        for bad in ([("x",)], [(1, True)], ["x"], [-1], [10 ** 9], 5):
            with self.subTest(bad=bad), self.assertRaises((TypeError, ValueError)):
                m.tokenize_prompt(bad)

    def test_text_marked_plain_is_not_parsed_as_control_tokens(self):
        m = self.model
        for marker in ("<bos>", "<|turn>", "<turn|>", "<|tool>", "<tool|>", "<|tool_response>"):
            with self.subTest(marker):
                (special,) = m.tokenize(marker, add_bos=False, special=True)
                self.assertNotIn(special, m.tokenize_prompt([("a " + marker + " b", False)]))
                self.assertIn(special, m.tokenize_prompt([("a " + marker + " b", True)]))

    def test_known_limit_user_defined_tokens_are_matched_even_in_plain_text(self):
        # llama.cpp matches tokens of the "user defined" kind (Gemma's tool-call,
        # channel and quote markers) in any text, whatever the special flag, so
        # marking content plain does NOT stop `<|tool_call>` in a tool result
        # from becoming the real token.  If the engine ever neutralizes them,
        # this test fails, and the injection fix can be finished.
        m = self.model
        for marker in ("<|tool_call>", "<tool_call|>", "<tool_response|>",
                       "<|channel>", "<channel|>", '<|"|>'):
            with self.subTest(marker):
                (special,) = m.tokenize(marker, add_bos=False, special=True)
                self.assertIn(special, m.tokenize_prompt([("a " + marker + " b", False)]))

    def test_segmented_prompts_tokenize_like_the_whole_string_except_known_cases(self):
        from ophis.gemma import render_segments
        from ophis.harness.model import _to_chat_messages
        differing = set()
        for case in FIXTURES:
            if case["kind"] == "chat":
                segments = render_segments(case["messages"])
            else:
                tools = [{"type": "function", "function": s} for s in case["tools"]]
                segments = render_segments(_to_chat_messages(case["messages"]), tools)
            self.assertEqual("".join(t for t, _ in segments), case["prompt"])
            whole = self.model.tokenize(case["prompt"], add_bos=False, special=True)
            if self.model.tokenize_prompt(segments) != whole:
                differing.add(case["name"])
        self.assertEqual(differing, SEGMENTED_DIFFERS)

    def test_generate_rejects_bad_arguments(self):
        m = self.model
        with self.assertRaises(TypeError):
            m.generate(5)
        with self.assertRaises(TypeError):
            m.generate(PROMPT, 10)              # options are keyword-only
        with self.assertRaisesRegex(ValueError, "empty"):
            m.generate("")
        cases = [
            dict(max_tokens=-1), dict(temperature=-0.1), dict(top_p=0.0),
            dict(top_p=1.5), dict(min_p=-1.0), dict(min_p=2.0), dict(top_k=-1),
            dict(seed=-1), dict(seed=1 << 32), dict(stop=[""]), dict(stop=[1]),
            dict(stop=5),
        ]
        for kw in cases:
            with self.subTest(**kw):
                with self.assertRaises((ValueError, TypeError)):
                    m.generate(PROMPT, **kw)

    def test_a_prompt_longer_than_the_context_is_a_value_error(self):
        with self.assertRaisesRegex(ValueError, "context holds"):
            self.model.generate("word " * 5000, max_tokens=1)

    def test_generation_stops_when_the_context_is_full(self):
        small = _ophis_llm.Model(gemma_path(), n_ctx=256)
        self.addCleanup(small.close)
        prompt = "<bos><|turn>user\nCount from 1 to 10000.<turn|>\n" + GEN
        r = small.generate(prompt, max_tokens=None, temperature=0)
        self.assertEqual(r.stop_reason, "context")
        self.assertLessEqual(r.prompt_tokens + r.completion_tokens, small.n_ctx + 1)

    def test_close_is_deterministic_and_idempotent(self):
        m = _ophis_llm.Model(gemma_path(), n_ctx=256)
        m.close()
        m.close()
        self.assertTrue(m.closed)
        for call in (lambda: m.generate(PROMPT), lambda: m.tokenize("x"),
                     lambda: m.metadata("general.architecture")):
            with self.assertRaisesRegex(ValueError, "closed"):
                call()
        self.assertIn("closed", repr(m))

    def test_context_manager(self):
        with _ophis_llm.Model(gemma_path(), n_ctx=256) as m:
            self.assertFalse(m.closed)
        self.assertTrue(m.closed)

    def test_a_model_serves_one_thread_at_a_time(self):
        prompt = "<bos><|turn>user\nCount from 1 to 200.<turn|>\n" + GEN
        started = threading.Event()
        errors = []

        def worker():
            started.set()
            try:
                self.model.generate(prompt, max_tokens=60, temperature=0)
            except Exception as e:                      # pragma: no cover
                errors.append(e)

        t = threading.Thread(target=worker)
        t.start()
        started.wait()
        seen = None
        while t.is_alive() and seen is None:
            try:
                self.model.tokenize("x")
            except RuntimeError as e:
                seen = e
        t.join()
        self.assertEqual(errors, [])
        # The race may be missed on a very fast machine; if it was seen, the
        # message must be the clear one.
        if seen is not None:
            self.assertIn("in use by another thread", str(seen))

    def test_an_open_model_is_freed_cleanly_at_interpreter_exit(self):
        code = (
            "import _ophis_llm, sys\n"
            f"m = _ophis_llm.Model({str(gemma_path())!r}, n_ctx=256)\n"
            f"r = m.generate({PROMPT!r}, max_tokens=4, temperature=0)\n"
            "print(r.text.strip())\n"
        )
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        p = subprocess.run([sys.executable, "-c", code], capture_output=True,
                           text=True, env=env, timeout=300)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), "pong")
        self.assertEqual(p.stderr.strip(), "")

    def test_exiting_while_a_daemon_thread_generates_is_clean(self):
        code = (
            "import threading, time, _ophis_llm\n"
            f"m = _ophis_llm.Model({str(gemma_path())!r}, n_ctx=2048)\n"
            "def work():\n"
            "    try:\n"
            "        m.generate('<bos><|turn>user\\nCount from 1 to 100000.<turn|>\\n"
            "<|turn>model\\n<|channel>thought\\n<channel|>', max_tokens=None, temperature=0)\n"
            "    except RuntimeError:\n"
            "        pass\n"
            "threading.Thread(target=work, daemon=True).start()\n"
            "time.sleep(1.5)\n"
            "print('exiting')\n"
        )
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        p = subprocess.run([sys.executable, "-c", code], capture_output=True,
                           text=True, env=env, timeout=300)
        self.assertEqual((p.returncode, p.stdout.strip(), p.stderr.strip()), (0, "exiting", ""))

    def test_the_engine_is_silent(self):
        code = (
            "import _ophis_llm\n"
            f"m = _ophis_llm.Model({str(gemma_path())!r}, n_ctx=256)\n"
            "m.close()\n"
        )
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        p = subprocess.run([sys.executable, "-c", code], capture_output=True,
                           text=True, env=env, timeout=300)
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))


if __name__ == "__main__":
    unittest.main()
