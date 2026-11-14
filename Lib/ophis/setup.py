"""One-time setup: put the model weights where Ophis looks for them.

    python -m ophis.setup                 download the recommended model
    python -m ophis.setup --list          show the models and what is installed
    python -m ophis.setup --from FILE     use a file you already have
    python -m ophis.setup --from FILE --link    ... without copying it

Run it once per Python installation; every virtual environment made from that
installation shares the result.  The download is resumable: if it is
interrupted, run the same command again.  `OPHIS_MODELS_DIR` or
`--models-dir` chooses another directory.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from pathlib import Path

from ophis import models
from ophis.models import GiB, CATALOG, CatalogEntry


class _Progress:
    """A one-line progress report: rewritten in place on a terminal, a line
    per 10% otherwise."""

    def __init__(self, label: str, stream) -> None:
        self.label = label
        self.stream = stream
        self.start = time.monotonic()
        self.first = None
        self.last_decile = -1
        self.tty = bool(getattr(stream, "isatty", lambda: False)())
        self.last_draw = 0.0

    def __call__(self, done: int, total: int) -> None:
        if self.first is None:
            self.first = done
        decile = int(10 * done / total) if total else 0
        if self.tty:
            now = time.monotonic()
            if done < total and now - self.last_draw < 0.2:
                return
            self.last_draw = now
            self.stream.write("\r" + self._line(done, total))
            if done >= total:
                self.stream.write("\n")
            self.stream.flush()
        elif decile != self.last_decile:
            self.last_decile = decile
            self.stream.write(self._line(done, total) + "\n")
            self.stream.flush()

    def _line(self, done: int, total: int) -> str:
        elapsed = max(time.monotonic() - self.start, 1e-6)
        rate = (done - (self.first or 0)) / elapsed
        pct = 100 * done / total if total else 100
        text = f"{self.label}: {pct:5.1f}%  {done / GiB:5.2f} of {total / GiB:.2f} GiB"
        if rate > 0 and done < total:
            text += f"  {rate / 1e6:6.1f} MB/s  about {int((total - done) / rate)} s left"
        return text


def _installed(entry: CatalogEntry, directory: Path) -> bool:
    path = directory / entry.filename
    return path.is_file() and path.stat().st_size == entry.size


def _fit(entry: CatalogEntry, memory: int | None) -> bool:
    return memory is None or memory >= entry.min_memory


def _print_list(catalog, directory: Path, memory: int | None, out) -> None:
    if memory is None:
        print("Memory: unknown on this platform", file=out)
    else:
        print(f"Memory: {memory / GiB:.0f} GiB", file=out)
    print(f"Models directory: {directory}", file=out)
    for entry in catalog.values():
        marks = []
        marks.append("installed" if _installed(entry, directory) else "not installed")
        if not _fit(entry, memory):
            marks.append(f"needs {entry.min_memory / GiB:.0f} GiB of memory")
        print(f"  {entry.name}: {entry.description} [{', '.join(marks)}]", file=out)


def _adopt(source: Path, entry: CatalogEntry, directory: Path, *, link: bool,
           verify: bool, out) -> Path:
    if not source.is_file():
        raise SystemExit(f"setup: {source} is not a file")
    if verify:
        print(f"Checking {source} ...", file=out)
        try:
            models.verify(source, entry, _Progress("Checking", out))
        except models.ChecksumError as e:
            raise SystemExit(
                f"setup: {e}\nThat is not the file for {entry.name}. "
                "Use --no-verify to adopt it anyway.") from None
    directory.mkdir(parents=True, exist_ok=True)
    final = directory / entry.filename
    if final.exists() and final.resolve() == source.resolve():
        print(f"{source} is already the installed file", file=out)
        return final
    if final.is_symlink() or final.exists():
        final.unlink()
    if link:
        final.symlink_to(source.resolve())
        print(f"Linked {final} -> {source.resolve()}", file=out)
    else:
        part = final.with_name(final.name + ".part")
        total = source.stat().st_size
        free = shutil.disk_usage(directory).free
        if total > free:
            raise SystemExit(
                f"setup: not enough disk space in {directory}: need "
                f"{total / GiB:.1f} GiB, {free / GiB:.1f} GiB free. "
                "Use --link to avoid copying.")
        progress = _Progress("Copying", out)
        done = 0
        with open(source, "rb") as src, open(part, "wb") as dst:
            while chunk := src.read(1 << 20):
                dst.write(chunk)
                done += len(chunk)
                progress(done, total)
        os.replace(part, final)
        print(f"Copied to {final}", file=out)
    return final


def main(argv=None, *, catalog=None, out=None) -> int:
    out = out or sys.stdout
    catalog = CATALOG if catalog is None else catalog
    parser = argparse.ArgumentParser(
        prog="python -m ophis.setup",
        description="Install the model weights Ophis runs on. Run once per Python installation.")
    parser.add_argument("model", nargs="?", help="catalog name (default: the recommended model)")
    parser.add_argument("--list", action="store_true", help="show the models and what is installed")
    parser.add_argument("--from", dest="source", metavar="FILE",
                        help="use this file instead of downloading")
    parser.add_argument("--link", action="store_true",
                        help="with --from: link to the file instead of copying it")
    parser.add_argument("--no-verify", action="store_true",
                        help="with --from: skip the checksum")
    parser.add_argument("--force", action="store_true",
                        help="install again even if the file is already there")
    parser.add_argument("--models-dir", metavar="DIR",
                        help="install here (default: see ophis.models.models_dir)")
    args = parser.parse_args(argv)

    directory = Path(args.models_dir).expanduser().resolve() if args.models_dir else models.models_dir()
    memory = models.total_memory()
    if args.list:
        _print_list(catalog, directory, memory, out)
        return 0

    if args.model:
        if args.model not in catalog:
            parser.error(f"unknown model {args.model!r}; choose from: {', '.join(catalog)}")
        entry = catalog[args.model]
    else:
        fitting = [e for e in catalog.values() if _fit(e, memory)]
        if not fitting:
            smallest = min(catalog.values(), key=lambda e: e.min_memory)
            print(f"This machine has {memory / GiB:.0f} GiB of memory; the smallest model, "
                  f"{smallest.name}, wants {smallest.min_memory / GiB:.0f} GiB. "
                  f"Name a model to install it anyway: python -m ophis.setup {smallest.name}",
                  file=out)
            return 1
        entry = next((e for e in fitting if e.name == models.DEFAULT_MODEL), fitting[0])
        print(f"Recommended for this machine: {entry.name} - {entry.description}", file=out)
    if not _fit(entry, memory):
        print(f"Warning: {entry.name} wants {entry.min_memory / GiB:.0f} GiB of memory; "
              f"this machine has {memory / GiB:.0f} GiB.", file=out)

    if args.link and not args.source:
        parser.error("--link needs --from")
    final = directory / entry.filename
    if _installed(entry, directory) and not args.force:
        print(f"{entry.name} is already installed at {final}", file=out)
        return 0

    print(f"Models directory: {directory}", file=out)
    try:
        if args.source:
            _adopt(Path(args.source).expanduser(), entry, directory,
                   link=args.link, verify=not args.no_verify, out=out)
        else:
            print(f"Downloading {entry.name} ({entry.size / GiB:.1f} GiB) from {entry.url}", file=out)
            models.download(entry, directory, progress=_Progress("Downloading", out))
            print(f"Installed {final} (checksum verified)", file=out)
    except models.ChecksumError as e:
        print(f"setup: {e}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"setup: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
