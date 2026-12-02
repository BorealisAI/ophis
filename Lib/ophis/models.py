# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Where the model weights are kept, which models there are, and how they are
fetched.

The weights are a file of several gigabytes, so they are not part of the
Python distribution.  Everything else needed to run them is.  One command,
run once per install, puts the file in place:

    python -m ophis.setup

Nothing downloads implicitly: a model class asked for weights that are not
there raises `ModelNotInstalled`, which names that command.  Nothing in the
library touches the network at run time.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import shutil
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from ophis import runtime

__all__ = [
    "CatalogEntry", "CATALOG", "DEFAULT_MODEL", "ModelNotInstalled", "ChecksumError",
    "models_dir", "default_model_path", "installed_path", "require_installed",
    "total_memory", "sha256_file", "verify", "record_verified", "is_verified", "download",
]

GiB = 1024 ** 3


@dataclass(frozen=True)
class CatalogEntry:
    """One model the library knows how to run and where to get it."""
    name: str            # short name used on the command line
    filename: str        # the file inside the models directory
    url: str             # a download address pinned to one revision
    sha256: str          # of the whole file
    size: int            # bytes
    min_memory: int      # bytes of RAM below which it is not worth trying
    n_ctx: int           # default context size, in tokens
    prompt_format: str   # which prompt format renders conversations for it
    description: str = ""


# Gemma-4-12B, 4-bit (Q4_K_M).  The revision in the URL and the SHA-256 are
# the repository's own listing of the file (the LFS object id) and match the
# weights this project was developed with.
CATALOG: dict[str, CatalogEntry] = {
    "gemma-4-12b": CatalogEntry(
        name="gemma-4-12b",
        filename="gemma-4-12b-it-Q4_K_M.gguf",
        url=("https://huggingface.co/unsloth/gemma-4-12b-it-GGUF/resolve/"
             "fc034cfff751157913579611efad8462ac1be606/gemma-4-12b-it-Q4_K_M.gguf"),
        sha256="0a270ec9fe6b34f4a0d33992b6135117b484ebc4766ab76b51d4ae8c457e4c42",
        size=7121861440,
        min_memory=16 * GiB,
        n_ctx=16384,
        prompt_format="gemma",
        description="Gemma-4-12B instruction-tuned, 4-bit quantized (7.1 GB download)",
    ),
}
DEFAULT_MODEL = "gemma-4-12b"


class ModelNotInstalled(FileNotFoundError):
    """The model weights file does not exist.  Nothing downloads implicitly;
    the one-time setup command fetches the weights."""


class ChecksumError(OSError):
    """A downloaded or adopted file is not the file the catalog describes."""


# -- where things live --------------------------------------------------------

def _user_data_dir() -> Path:
    home = Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "ophis"
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local") / "ophis"
    return Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share") / "ophis"


def _writable_or_creatable(path: Path) -> bool:
    for candidate in (path, *path.parents):
        if candidate.exists():
            return os.access(candidate, os.W_OK | os.X_OK)
    return False


def models_dir() -> Path:
    """The directory the weights live in; first match wins:

    1. `OPHIS_MODELS_DIR`, if set and not empty;
    2. `<sys.base_prefix>/share/ophis/models`, shared by every virtual
       environment made from this installation -- used when it already exists
       or can be created;
    3. a per-user directory, for an installation that is not writable.
    """
    override = runtime.option("MODELS_DIR")
    if override:
        return Path(override).expanduser().resolve()
    shared = Path(sys.base_prefix) / "share" / "ophis" / "models"
    if shared.is_dir() or _writable_or_creatable(shared):
        return shared
    return _user_data_dir() / "models"


def installed_path(entry: CatalogEntry) -> Path:
    """Where `entry`'s file is (or would be installed)."""
    return models_dir() / entry.filename


def default_model_path() -> Path:
    """The model file `LocalModel` and `GemmaModel` use: `OPHIS_MODEL` (a path
    to a GGUF file) if set, else the default catalog entry's file."""
    override = runtime.option("MODEL")
    return Path(override) if override else installed_path(CATALOG[DEFAULT_MODEL])


def require_installed(path) -> Path:
    """`path` as a Path, or ModelNotInstalled naming the setup command."""
    path = Path(path)
    if not path.is_file():
        raise ModelNotInstalled(
            f"The model file {path} is not installed. Run `python -m ophis.setup` "
            "once to download it, or `python -m ophis.setup --from FILE` to use a "
            "file you already have. (To keep models somewhere else, set "
            "OPHIS_MODELS_DIR, or OPHIS_MODEL to a GGUF file.)")
    return path


def total_memory() -> int | None:
    """Physical memory in bytes, or None if this platform cannot say."""
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (AttributeError, ValueError, OSError):
        pass
    if sys.platform == "win32":
        try:
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
                            ("total", ctypes.c_ulonglong), ("avail", ctypes.c_ulonglong),
                            ("tpf", ctypes.c_ulonglong), ("apf", ctypes.c_ulonglong),
                            ("tvirt", ctypes.c_ulonglong), ("avirt", ctypes.c_ulonglong),
                            ("ext", ctypes.c_ulonglong)]

            status = MemoryStatus()
            status.length = ctypes.sizeof(MemoryStatus)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
            return int(status.total)
        except Exception:
            return None
    return None


# -- checking and fetching ----------------------------------------------------

_CHUNK = 1 << 20
_RETRYABLE_HTTP = (408, 429, 500, 502, 503, 504)


def sha256_file(path, progress=None) -> str:
    """The SHA-256 of a file, hex.  `progress(done, total)` is called as it reads."""
    path = Path(path)
    total = path.stat().st_size
    digest = hashlib.sha256()
    done = 0
    with open(path, "rb") as f:
        while chunk := f.read(_CHUNK):
            digest.update(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    return digest.hexdigest()


def verify(path, entry: CatalogEntry, progress=None) -> None:
    """Raise ChecksumError unless `path` is the file `entry` describes."""
    path = Path(path)
    size = path.stat().st_size
    if size != entry.size:
        raise ChecksumError(
            f"{path} is {size} bytes; {entry.name} should be {entry.size} bytes")
    actual = sha256_file(path, progress)
    if actual != entry.sha256:
        raise ChecksumError(
            f"{path} has SHA-256 {actual}; {entry.name} should be {entry.sha256}")


def _record_path(path: Path) -> Path:
    return path.with_name(path.name + ".verified")


def _stamp(path: Path) -> dict:
    st = path.resolve().stat()    # the file itself, through a link
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns}


def record_verified(entry: CatalogEntry, path) -> None:
    """Write a note beside `path` saying it was checked against `entry`'s
    SHA-256, with the size and modification time it had.  If the file later
    changes, the note no longer matches and the file is hashed again."""
    path = Path(path)
    try:
        _record_path(path).write_text(json.dumps(
            {"sha256": entry.sha256, **_stamp(path)}), encoding="utf-8")
    except OSError:
        pass          # a read-only directory just means hashing again next time


def is_verified(entry: CatalogEntry, path, progress=None) -> bool:
    """True if `path` is the file `entry` describes, by checksum -- not by size
    alone.  A matching note left by `record_verified` is trusted while the file's
    size and modification time are unchanged; otherwise the file is hashed (and
    a note written if it matches)."""
    path = Path(path)
    if not path.is_file():
        return False
    try:
        note = json.loads(_record_path(path).read_text(encoding="utf-8"))
        if note == {"sha256": entry.sha256, **_stamp(path)}:
            return True
    except (OSError, ValueError):
        pass
    try:
        verify(path, entry, progress)
    except ChecksumError:
        return False
    record_verified(entry, path)
    return True


def download(entry: CatalogEntry, dest_dir, *, progress=None, retries: int = 5,
             backoff: float = 2.0, timeout: float = 60.0) -> Path:
    """Download `entry` into `dest_dir` and return the installed path.

    The bytes go to `<file>.part` next to the final name; an interrupted
    transfer is resumed from there (on the next attempt, or the next run).
    The finished file is checked against the entry's size and SHA-256 and
    only then renamed into place.  `progress(done, total)` is called as bytes
    arrive.  A dropped connection is retried `retries` times, waiting
    `backoff` seconds longer each time."""
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    final = dest_dir / entry.filename
    part = final.with_name(final.name + ".part")

    have = part.stat().st_size if part.exists() else 0
    if have > entry.size:
        part.unlink()
        have = 0
    free = shutil.disk_usage(dest_dir).free
    if entry.size - have > free:
        raise OSError(
            f"Not enough disk space in {dest_dir}: need {(entry.size - have) / GiB:.1f} GiB "
            f"more, {free / GiB:.1f} GiB free.")

    failures = 0
    while (part.stat().st_size if part.exists() else 0) < entry.size:
        have = part.stat().st_size if part.exists() else 0
        try:
            _fetch_into(entry, part, have, progress, timeout)
        except urllib.error.HTTPError as e:
            if e.code not in _RETRYABLE_HTTP:
                raise OSError(f"Download failed: {e} ({entry.url})") from e
            error = e
        except (urllib.error.URLError, http.client.HTTPException, ConnectionError,
                TimeoutError) as e:
            error = e
        else:
            continue
        # An attempt that got somewhere does not count against the limit: only
        # a run of attempts with no progress gives up.
        failures = 0 if (part.stat().st_size if part.exists() else 0) > have else failures + 1
        if failures > retries:
            raise OSError(
                f"Download interrupted ({error}). Run the same command again to "
                f"resume from {part}.") from error
        time.sleep(backoff * failures)

    try:
        verify(part, entry)
    except ChecksumError:
        part.unlink(missing_ok=True)   # a bad file must not be resumed
        raise
    os.replace(part, final)
    record_verified(entry, final)
    return final


def _resumes_at(response, offset: int) -> bool:
    """True if `response` is a 206 whose Content-Range starts at `offset`."""
    if getattr(response, "status", 200) != 206:
        return False
    header = response.headers.get("Content-Range", "")
    try:
        unit, _, rest = header.partition(" ")
        start = int(rest.split("-", 1)[0])
    except ValueError:
        return False
    return unit == "bytes" and start == offset


def _fetch_into(entry, part: Path, have: int, progress, timeout) -> None:
    request = urllib.request.Request(entry.url, headers={"User-Agent": "ophis-setup"})
    if have:
        request.add_header("Range", f"bytes={have}-")
    try:
        response = urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as e:
        if e.code == 416 and have:       # the range starts past the end: start over
            part.unlink()
            return _fetch_into(entry, part, 0, progress, timeout)
        raise
    with response:
        if have and not _resumes_at(response, have):
            # The server ignored the range, or answered for a different
            # offset: appending would corrupt the file, so take it all again.
            response.close()
            part.unlink()
            return _fetch_into(entry, part, 0, progress, timeout)
        done = have
        with open(part, "ab" if have else "wb") as out:
            if progress:
                progress(done, entry.size)
            while chunk := response.read(_CHUNK):
                out.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, entry.size)
    if done < entry.size:
        raise ConnectionError(
            f"the server closed the connection after {done} of {entry.size} bytes")
