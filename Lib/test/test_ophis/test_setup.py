# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""The catalog, the downloader and `python -m ophis.setup`.

Downloads come from a small HTTP server on 127.0.0.1 serving a made-up file;
no test touches the real network or the real weights."""
import hashlib
import http.server
import io
import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path

from ophis import models, setup
from ophis.models import CATALOG, CatalogEntry, ChecksumError

from test.test_ophis.support import OphisTestCase

DATA = bytes((i * 7 + i // 251) % 256 for i in range(3 * (1 << 20) + 12345))
SHA = hashlib.sha256(DATA).hexdigest()


class _Handler(http.server.BaseHTTPRequestHandler):
    """Serves DATA at /model.gguf, with Range support and optional faults:
    server.cut_after: close the connection after this many body bytes, once;
    server.status_first: answer this status code once before serving;
    server.ignore_range: always answer 200 with the whole body;
    server.payload: the bytes to serve."""

    def log_message(self, *args):
        pass

    def do_GET(self):
        try:
            self._get()
        except (BrokenPipeError, ConnectionResetError):
            pass          # the client hung up on purpose

    def _get(self):
        server = self.server
        server.requests.append(dict(self.headers))
        if server.status_first:
            code, server.status_first = server.status_first, None
            self.send_response(code)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path != "/model.gguf":
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        payload = server.payload
        start = 0
        rng = self.headers.get("Range")
        if rng and not server.ignore_range:
            start = int(rng.split("=")[1].split("-")[0])
            if start >= len(payload):
                self.send_response(416)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(206)
            shown = start + 1 if server.bad_content_range else start
            server.bad_content_range = False
            self.send_header("Content-Range", f"bytes {shown}-{len(payload) - 1}/{len(payload)}")
        else:
            self.send_response(200)
        body = payload[start:]
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if server.cut_after is not None or server.cuts:
            if server.cuts:
                cut = server.cuts.pop(0)
            else:
                cut, server.cut_after = server.cut_after, None
            self.wfile.write(body[:cut])
            self.wfile.flush()
            self.close_connection = True
            return
        self.wfile.write(body)


class _Server(http.server.ThreadingHTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.requests = []
        self.cut_after = None
        self.cuts = []                 # cut each request after these many bytes, in turn
        self.bad_content_range = False
        self.status_first = None
        self.ignore_range = False
        self.payload = DATA

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_address[1]}/model.gguf"


class _NetworkCase(OphisTestCase):
    def setUp(self):
        super().setUp()
        self.server = _Server()
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.entry = CatalogEntry(
            name="fake", filename="fake-Q4.gguf", url=self.server.url, sha256=SHA,
            size=len(DATA), min_memory=0, n_ctx=2048, prompt_format="gemma")
        self.dest = self.tmp_path / "models"


class CatalogTests(OphisTestCase):
    def test_the_catalog_has_one_entry_gemma(self):
        self.assertEqual(list(CATALOG), ["gemma-4-12b"])
        entry = CATALOG["gemma-4-12b"]
        self.assertEqual(entry.filename, "gemma-4-12b-it-Q4_K_M.gguf")
        self.assertEqual(entry.prompt_format, "gemma")
        self.assertEqual(entry.size, 7121861440)
        self.assertEqual(entry.sha256,
                         "0a270ec9fe6b34f4a0d33992b6135117b484ebc4766ab76b51d4ae8c457e4c42")
        self.assertRegex(entry.sha256, r"^[0-9a-f]{64}$")
        self.assertEqual(models.DEFAULT_MODEL, "gemma-4-12b")

    def test_the_url_is_pinned_to_a_revision(self):
        url = CATALOG["gemma-4-12b"].url
        self.assertTrue(url.startswith("https://huggingface.co/"))
        self.assertRegex(url, r"/resolve/[0-9a-f]{40}/gemma-4-12b-it-Q4_K_M\.gguf$")
        self.assertNotIn("/main/", url)

    def test_entries_name_a_known_prompt_format(self):
        for entry in CATALOG.values():
            self.assertEqual(entry.prompt_format, "gemma")

    def test_total_memory_is_a_positive_number_here(self):
        self.assertGreater(models.total_memory(), 1 << 28)

    def test_require_installed(self):
        with self.assertRaisesRegex(models.ModelNotInstalled, "python -m ophis.setup"):
            models.require_installed(self.tmp_path / "nope.gguf")
        f = self.tmp_path / "there.gguf"
        f.write_bytes(b"x")
        self.assertEqual(models.require_installed(f), f)

    def test_the_error_is_a_file_not_found_error(self):
        self.assertTrue(issubclass(models.ModelNotInstalled, FileNotFoundError))


class DownloadTests(_NetworkCase):
    def test_download_installs_a_verified_file(self):
        seen = []
        path = models.download(self.entry, self.dest, progress=lambda d, t: seen.append((d, t)))
        self.assertEqual(path, self.dest / "fake-Q4.gguf")
        self.assertEqual(path.read_bytes(), DATA)
        self.assertFalse((self.dest / "fake-Q4.gguf.part").exists())
        self.assertEqual(seen[-1], (len(DATA), len(DATA)))
        self.assertTrue(all(t == len(DATA) for _, t in seen))
        self.assertEqual([d for d, _ in seen], sorted(d for d, _ in seen))

    def test_the_request_names_a_generic_client(self):
        models.download(self.entry, self.dest)
        self.assertEqual(self.server.requests[0]["User-Agent"], "ophis-setup")

    def test_an_interrupted_download_resumes_from_the_part_file(self):
        part = self.dest / "fake-Q4.gguf.part"
        self.dest.mkdir()
        part.write_bytes(DATA[:1_000_000])
        models.download(self.entry, self.dest)
        self.assertEqual((self.dest / "fake-Q4.gguf").read_bytes(), DATA)
        self.assertEqual(self.server.requests[0]["Range"], "bytes=1000000-")

    def test_a_dropped_connection_is_retried_and_resumed(self):
        self.server.cut_after = 700_000
        models.download(self.entry, self.dest, backoff=0)
        self.assertEqual((self.dest / "fake-Q4.gguf").read_bytes(), DATA)
        self.assertEqual(len(self.server.requests), 2)
        self.assertEqual(self.server.requests[1]["Range"], "bytes=700000-")

    def test_giving_up_keeps_the_part_file_for_the_next_run(self):
        self.dest.mkdir()
        part = self.dest / "fake-Q4.gguf.part"
        part.write_bytes(DATA[:500_000])
        self.server.cuts = [0, 0, 0]               # three attempts with no progress
        with self.assertRaisesRegex(OSError, "resume"):
            models.download(self.entry, self.dest, retries=1, backoff=0)
        self.assertEqual(part.stat().st_size, 500_000)
        self.assertFalse((self.dest / "fake-Q4.gguf").exists())
        models.download(self.entry, self.dest)
        self.assertEqual((self.dest / "fake-Q4.gguf").read_bytes(), DATA)

    def test_retries_count_only_attempts_without_progress(self):
        self.server.cuts = [600_000, 600_000, 600_000, 600_000]
        models.download(self.entry, self.dest, retries=1, backoff=0)
        self.assertEqual((self.dest / "fake-Q4.gguf").read_bytes(), DATA)
        self.assertEqual(len(self.server.requests), 5)

    def test_a_content_range_for_another_offset_restarts_from_zero(self):
        self.dest.mkdir()
        (self.dest / "fake-Q4.gguf.part").write_bytes(DATA[:1_000_000])
        self.server.bad_content_range = True
        models.download(self.entry, self.dest)
        self.assertEqual((self.dest / "fake-Q4.gguf").read_bytes(), DATA)
        self.assertNotIn("Range", self.server.requests[-1])

    def test_a_transient_server_error_is_retried(self):
        self.server.status_first = 503
        models.download(self.entry, self.dest, backoff=0)
        self.assertEqual(len(self.server.requests), 2)
        self.assertEqual((self.dest / "fake-Q4.gguf").read_bytes(), DATA)

    def test_a_missing_file_is_an_error_without_retries(self):
        entry = CatalogEntry(**{**self.entry.__dict__, "url": self.server.url + ".missing"})
        with self.assertRaisesRegex(OSError, "404"):
            models.download(entry, self.dest, backoff=0)
        self.assertEqual(len(self.server.requests), 1)

    def test_a_server_that_ignores_range_restarts_the_file(self):
        self.dest.mkdir()
        (self.dest / "fake-Q4.gguf.part").write_bytes(DATA[:100_000])
        self.server.ignore_range = True
        models.download(self.entry, self.dest)
        self.assertEqual((self.dest / "fake-Q4.gguf").read_bytes(), DATA)

    def test_a_part_file_longer_than_the_file_is_discarded(self):
        self.dest.mkdir()
        (self.dest / "fake-Q4.gguf.part").write_bytes(DATA + b"extra")
        models.download(self.entry, self.dest)
        self.assertEqual((self.dest / "fake-Q4.gguf").read_bytes(), DATA)

    def test_a_wrong_checksum_is_refused_and_nothing_is_installed(self):
        self.server.payload = DATA[:-1] + bytes([DATA[-1] ^ 1])
        with self.assertRaisesRegex(ChecksumError, "SHA-256"):
            models.download(self.entry, self.dest)
        self.assertEqual(sorted(p.name for p in self.dest.iterdir()), [])

    def test_a_wrong_size_is_refused(self):
        self.server.payload = DATA + b"more"
        with self.assertRaisesRegex(ChecksumError, "bytes"):
            models.download(self.entry, self.dest)
        self.assertFalse((self.dest / "fake-Q4.gguf").exists())
        self.assertFalse((self.dest / "fake-Q4.gguf.part").exists())

    def test_not_enough_disk_space_is_reported_before_downloading(self):
        self.setattr("shutil.disk_usage",
                     lambda path: type("U", (), {"free": 10, "total": 100, "used": 90})())
        with self.assertRaisesRegex(OSError, "disk space"):
            models.download(self.entry, self.dest)
        self.assertEqual(self.server.requests, [])

    def test_sha256_and_verify(self):
        f = self.tmp_path / "f.bin"
        f.write_bytes(DATA)
        self.assertEqual(models.sha256_file(f), SHA)
        models.verify(f, self.entry)
        f.write_bytes(DATA[:10])
        with self.assertRaises(ChecksumError):
            models.verify(f, self.entry)


class SetupCommandTests(_NetworkCase):
    def run_setup(self, *args, catalog=None):
        out = io.StringIO()
        code = setup.main(["--models-dir", str(self.dest), *args],
                          catalog=catalog or {"fake": self.entry}, out=out)
        return code, out.getvalue()

    def test_default_run_downloads_the_recommended_model(self):
        code, text = self.run_setup()
        self.assertEqual(code, 0, text)
        self.assertEqual((self.dest / "fake-Q4.gguf").read_bytes(), DATA)
        self.assertIn("Recommended for this machine: fake", text)
        self.assertIn("checksum verified", text)
        self.assertIn("100.0%", text)

    def test_running_again_does_nothing(self):
        self.run_setup()
        requests = len(self.server.requests)
        code, text = self.run_setup()
        self.assertEqual(code, 0)
        self.assertIn("already installed", text)
        self.assertEqual(len(self.server.requests), requests)

    def test_force_installs_again(self):
        self.run_setup()
        code, _ = self.run_setup("--force")
        self.assertEqual(code, 0)
        self.assertEqual(len(self.server.requests), 2)

    def test_a_corrupt_download_is_a_failure_with_a_message(self):
        self.server.payload = bytes(len(DATA))
        out = io.StringIO()
        err = io.StringIO()
        self.setattr("sys.stderr", err)
        code = setup.main(["--models-dir", str(self.dest)], catalog={"fake": self.entry}, out=out)
        self.assertEqual(code, 1)
        self.assertIn("SHA-256", err.getvalue())
        self.assertFalse((self.dest / "fake-Q4.gguf").exists())

    def test_from_copies_a_local_file_after_checking_it(self):
        src = self.tmp_path / "mine.gguf"
        src.write_bytes(DATA)
        code, text = self.run_setup("--from", str(src))
        self.assertEqual(code, 0, text)
        final = self.dest / "fake-Q4.gguf"
        self.assertEqual(final.read_bytes(), DATA)
        self.assertFalse(final.is_symlink())
        self.assertEqual(self.server.requests, [])    # no network

    def test_a_forced_adopt_that_fails_leaves_the_installed_file_alone(self):
        self.run_setup()
        final = self.dest / "fake-Q4.gguf"
        bad = self.tmp_path / "bad.gguf"
        bad.write_bytes(bytes(len(DATA)))
        with self.assertRaises(SystemExit):
            self.run_setup("--from", str(bad), "--force")
        self.assertEqual(final.read_bytes(), DATA)
        self.assertEqual(sorted(p.name for p in self.dest.iterdir()),
                         ["fake-Q4.gguf", "fake-Q4.gguf.verified"])

    def test_not_enough_disk_space_for_a_forced_copy_keeps_the_installed_file(self):
        self.run_setup()
        src = self.tmp_path / "mine.gguf"
        src.write_bytes(DATA)
        self.setattr("shutil.disk_usage",
                     lambda path: type("U", (), {"free": 10, "total": 100, "used": 90})())
        with self.assertRaisesRegex(SystemExit, "disk space"):
            self.run_setup("--from", str(src), "--force")
        self.assertEqual((self.dest / "fake-Q4.gguf").read_bytes(), DATA)

    def test_an_interrupted_forced_copy_leaves_no_temporary_and_no_part(self):
        self.run_setup()
        src = self.tmp_path / "mine.gguf"
        src.write_bytes(DATA)
        real = setup._Progress.__call__

        def interrupt(progress, done, total):
            if progress.label == "Copying" and done > 1_000_000:
                raise KeyboardInterrupt
            return real(progress, done, total)

        self.setattr("ophis.setup._Progress.__call__", interrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.run_setup("--from", str(src), "--force")
        self.assertEqual(sorted(p.name for p in self.dest.iterdir()),
                         ["fake-Q4.gguf", "fake-Q4.gguf.verified"])
        self.assertEqual((self.dest / "fake-Q4.gguf").read_bytes(), DATA)

    def test_the_copy_is_checked_not_only_the_source(self):
        src = self.tmp_path / "mine.gguf"
        src.write_bytes(DATA)
        real_verify = models.verify
        # corrupt the temporary after it is written but before it is checked
        def verify_after_damage(path, entry, progress=None):
            if str(path).endswith(".tmp"):
                Path(path).write_bytes(bytes(len(DATA)))
            return real_verify(path, entry, progress)

        self.setattr("ophis.models.verify", verify_after_damage)
        with self.assertRaises(SystemExit):
            self.run_setup("--from", str(src))
        self.assertFalse(self.dest.exists() and any(self.dest.iterdir()))

    def test_a_file_of_the_right_size_but_other_content_is_not_installed(self):
        self.dest.mkdir()
        (self.dest / "fake-Q4.gguf").write_bytes(bytes(len(DATA)))
        _, text = self.run_setup("--list")
        self.assertIn("present but not the right file", text)
        code, text = self.run_setup()
        self.assertEqual(code, 0, text)
        self.assertEqual((self.dest / "fake-Q4.gguf").read_bytes(), DATA)

    def test_a_changed_file_loses_its_verified_note(self):
        self.run_setup()
        final = self.dest / "fake-Q4.gguf"
        self.assertTrue(models.is_verified(self.entry, final))
        final.write_bytes(bytes(len(DATA)))     # same size, new content and time
        self.assertFalse(models.is_verified(self.entry, final))

    def test_from_with_link_leaves_the_file_where_it_is(self):
        src = self.tmp_path / "mine.gguf"
        src.write_bytes(DATA)
        code, text = self.run_setup("--from", str(src), "--link")
        self.assertEqual(code, 0, text)
        final = self.dest / "fake-Q4.gguf"
        self.assertTrue(final.is_symlink())
        self.assertEqual(final.resolve(), src.resolve())
        self.assertEqual(self.server.requests, [])
        # and the setup then sees it as installed
        code, text = self.run_setup()
        self.assertIn("already installed", text)

    def test_from_a_file_with_the_wrong_checksum_is_refused(self):
        src = self.tmp_path / "other.gguf"
        src.write_bytes(bytes(len(DATA)))
        with self.assertRaises(SystemExit) as cm:
            self.run_setup("--from", str(src))
        self.assertIn("SHA-256", str(cm.exception))
        self.assertFalse((self.dest / "fake-Q4.gguf").exists())

    def test_no_verify_adopts_any_file(self):
        src = self.tmp_path / "other.gguf"
        src.write_bytes(b"whatever")
        code, _ = self.run_setup("--from", str(src), "--no-verify", "--link")
        self.assertEqual(code, 0)
        self.assertTrue((self.dest / "fake-Q4.gguf").is_symlink())

    def test_from_a_missing_file(self):
        with self.assertRaisesRegex(SystemExit, "not a file"):
            self.run_setup("--from", str(self.tmp_path / "none.gguf"))

    def test_adopting_the_installed_file_itself_keeps_it(self):
        self.run_setup()
        final = self.dest / "fake-Q4.gguf"
        code, text = self.run_setup("--from", str(final), "--force")
        self.assertEqual(code, 0)
        self.assertEqual(final.read_bytes(), DATA)

    def test_link_needs_from(self):
        self.setattr("sys.stderr", io.StringIO())
        with self.assertRaises(SystemExit):
            self.run_setup("--link")

    def test_unknown_model_is_an_argument_error(self):
        self.setattr("sys.stderr", io.StringIO())
        with self.assertRaises(SystemExit):
            self.run_setup("no-such-model")

    def test_list_shows_models_and_status(self):
        code, text = self.run_setup("--list")
        self.assertEqual(code, 0)
        self.assertIn("fake", text)
        self.assertIn("not installed", text)
        self.run_setup()
        _, text = self.run_setup("--list")
        self.assertNotIn("not installed", text)
        self.assertIn("[installed]", text)

    def test_a_model_that_does_not_fit_is_not_recommended(self):
        big = CatalogEntry(**{**self.entry.__dict__, "name": "big", "min_memory": 1 << 60})
        self.setattr("ophis.models.total_memory", lambda: 8 << 30)
        code, text = self.run_setup(catalog={"big": big})
        self.assertEqual(code, 1)
        self.assertIn("wants", text)
        self.assertEqual(self.server.requests, [])
        # naming it installs it anyway, with a warning
        code, text = self.run_setup("big", catalog={"big": big})
        self.assertEqual(code, 0)
        self.assertIn("Warning", text)

    def test_the_recommendation_skips_models_that_do_not_fit(self):
        big = CatalogEntry(**{**self.entry.__dict__, "name": "big", "filename": "big.gguf",
                              "min_memory": 1 << 60})
        self.setattr("ophis.models.total_memory", lambda: 8 << 30)
        code, text = self.run_setup(catalog={"big": big, "fake": self.entry})
        self.assertEqual(code, 0, text)
        self.assertIn("Recommended for this machine: fake", text)
        self.assertTrue((self.dest / "fake-Q4.gguf").exists())
        self.assertFalse((self.dest / "big.gguf").exists())

    def test_it_runs_as_a_module(self):
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        p = subprocess.run([sys.executable, "-m", "ophis.setup", "--list",
                            "--models-dir", str(self.dest)],
                           capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("gemma-4-12b", p.stdout)
        self.assertIn(str(self.dest), p.stdout)


class ProgressTests(OphisTestCase):
    def test_off_a_terminal_it_prints_a_line_per_decile(self):
        out = io.StringIO()
        progress = setup._Progress("Downloading", out)
        for done in range(0, 101, 1):
            progress(done * (1 << 20), 100 * (1 << 20))
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 11)
        self.assertNotIn("\r", out.getvalue())
        self.assertIn("100.0%", lines[-1])


if __name__ == "__main__":
    unittest.main()
