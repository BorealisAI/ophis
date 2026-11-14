# Ophis tooling

The `ophis` library lives in this fork as the standard-library package
`Lib/ophis/`. Its tests are in `Lib/test/test_ophis/`.

## Build

Run `Tools/ophis/build.sh` from anywhere. It does these things, in order:

1. Fetches the model engine, `llama.cpp`, at a pinned commit into the ignored
   directory `_ophis_engine/` (the git commit hash is the integrity check).
   If you already have that exact commit on disk, pass
   `--engine-dir /path/to/llama.cpp` (or set `OPHIS_ENGINE_DIR`) to build
   offline; a checkout at any other commit is refused.
2. Builds the engine's static libraries with CMake. If `cmake` is not on your
   `PATH`, the script installs it with `pip` into `_ophis_engine/tools/`; this
   is the only time the build needs `pip`, and CMake is needed at build time
   only, never to run Ophis.
3. Writes the extension module `_ophis_llm` into `Modules/Setup.local`, with
   the engine's include paths and libraries. (`configure.ac` is not changed.)
4. Configures a release build with the Homebrew OpenSSL and xz paths, builds,
   regenerates the parser, keyword list and opcode tables, and builds again.

The result is one extension module with the engine inside it; it depends only
on macOS system frameworks. A plain `./configure && make` without the engine
still works: `_ophis_llm` is simply absent, and `import ophis` and the tests
that do not run a model do not need it.

Set `OPHIS_FORK_DEBUG=1` for a `--with-pydebug` build (assertions, for C-level
development). The model runs there too; the engine's own libraries are always
release builds.

Run `make install` afterwards: it puts the interpreter and `ophis` under
`_install/`, and runs `ensurepip`, so `pip` exists.

## Model weights

The weights are a 7 GB file and are not part of the distribution. Fetch them
once per Python installation:

    ./python.exe -m ophis.setup

That downloads Gemma-4-12B (4-bit), resumes if interrupted, and checks the
SHA-256 before installing the file. If you already have the file, use it
instead of downloading:

    ./python.exe -m ophis.setup --from /path/to/gemma-4-12b-it-Q4_K_M.gguf --link

(`--link` makes a symbolic link instead of a copy.) `--list` shows what is
installed.

The weights go in `<sys.base_prefix>/share/ophis/models`, which every virtual
environment made from the installation shares; in this build tree that is
`_install/share/ophis/models`. If the installation is not writable, they go in
a per-user directory instead. `OPHIS_MODELS_DIR` chooses another directory, and
`OPHIS_MODEL` names a single GGUF file to use in place of the default. A program
that asks for the model before the weights are installed gets an error naming
`python -m ophis.setup`; nothing downloads on its own, and nothing uses the
network at run time.

## The workbench

The workbench lets an outside operator answer for a live Ophis process that is
parked at a breakpoint or at a failing operation. Nothing listens inside the
process: when it parks, it connects out over a Unix socket to a tool (in the
examples repository, `scripts/workbench_mcp.py`) and answers one JSON request
per line until it is released. The wire format is described at the top of
`Lib/ophis/workbench/channel.py`. `OPHIS_WORKBENCH=1`, `python -m ophis.workbench
run script.py` or `ophis.workbench.enable()` install the breakpoint hook and the
failure handler, and that is all they do.

The workbench can be ruled out of a deployment:

- `OPHIS_DISABLE_WORKBENCH=1` in the environment: the process never parks or
  connects, whatever else is set. It is honoured even under `-E` and `-I`.
- `python -X ophis_disable_workbench`: the same.
- `Tools/ophis/build.sh --without-workbench`: the installed distribution has no
  `ophis.workbench` package and no tests for it, and importing it raises an
  `ImportError` that says so. The option leaves a marker,
  `_ophis_engine/without-workbench`, that `make install` reads (a build without
  the option removes it); `make install OPHIS_WITHOUT_WORKBENCH=1` does the same
  for one install. The source tree and the build tree always keep the package.

The socket is `OPHIS_WORKBENCH_SOCKET`, else `.ophis/workbench.sock` under the
directory the workbench was enabled in. A Unix socket path is limited to about
100 bytes, so when that default is too long both the process and the tool use
`<temporary directory>/ophis-<uid>/<first 16 hex digits of sha256 of the project
directory>.sock` instead. The process connects only to a socket and directory
that belong to its user and that others cannot write to, and after connecting it
checks the peer's user id (`SO_PEERCRED`, or `LOCAL_PEERCRED` on macOS).

Under `-E` and `-I` the workbench's own variables (`OPHIS_WORKBENCH` and
`OPHIS_WORKBENCH_*`) are ignored; the other `OPHIS_*` flags are not.

## Packages

Nothing the library does needs a pip package, at build time (apart from CMake,
above) or at run time. `requirements.txt` lists only `pytest`, which the lab
tests in the examples repository use:

    ./python.exe -m pip install -r Tools/ophis/requirements.txt

## Tests

    ./python.exe -m test test_ophis

The tests that load the model (20 of them) are skipped by default, and two more
are always skipped. To run the model tests, install the weights as above and
set `OPHIS_TEST_MODELS=1`:

    OPHIS_TEST_MODELS=1 ./python.exe -m test test_ophis

The tests of the prompt format, the engine's error handling and the setup
command need no weights and no network (downloads are tested against a local
server).

## Examples and research

Examples and research notes live in a separate repository, not
here.
