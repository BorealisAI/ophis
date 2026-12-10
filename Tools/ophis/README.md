# Ophis tooling

The `ophis` library lives in this fork as the standard-library package
`Lib/ophis/`. Its tests are in `Lib/test/test_ophis/`.

## Install, check and remove

`Tools/ophis/install.sh` builds, installs and verifies Ophis under one
directory, `~/.ophis` by default (macOS on Apple silicon only; no `sudo`, no
prompts). It calls `build.sh` for the build, runs `make install`, fetches the
model, and runs `ophis.doctor`. It ends with `OPHIS-INSTALL OK prefix=<dir>
version=0.7.0 model=<installed or skipped>`, or with one `OPHIS-INSTALL FAILED
stage=<name> reason=<short> fix="<command>"` line and an exit status that names
the stage (preflight 10, build 20, install 30, model 40, verify 50, report 60).
`--help` lists the options; `--preflight-only` changes nothing. An interrupt
ends the run with `reason=interrupted`, and the `fix` of any failure a rerun
resolves is the same command with every option given. The run takes minutes
(longer with the model download), so an agent should give it a long timeout or
run it in the background. The interpreter's run-time `OPHIS_*` variables
(`OPHIS_MODELS_DIR`, `OPHIS_SEALED` and the rest) are unset for the install.

    git clone --depth 1 --branch ophis-0.7.0 https://github.com/OWNER/ophis ~/.ophis/src
    ~/.ophis/src/Tools/ophis/install.sh --preflight-only
    ~/.ophis/src/Tools/ophis/install.sh

The same through the bootstrap script, `bootstrap.sh` in this directory:

    curl -fsSL https://raw.githubusercontent.com/OWNER/ophis/ophis-0.7.0/Tools/ophis/bootstrap.sh | sh

Use it with uv by giving the path to the interpreter:

    uv venv --python ~/.ophis/bin/ophis
    uv run --python ~/.ophis/bin/ophis app.py
    export UV_PYTHON=~/.ophis/bin/ophis

Check an installation, then remove it:

    ~/.ophis/bin/ophis -m ophis.doctor
    ~/.ophis/bin/ophis-uninstall --dry-run
    ~/.ophis/bin/ophis-uninstall --yes

`uninstall.sh` (installed as `~/.ophis/bin/ophis-uninstall`; `--help` lists its
options) ends with one of `OPHIS-UNINSTALL OK prefix=<dir>`,
`OPHIS-UNINSTALL DRY-RUN prefix=<dir>` (`--dry-run`, nothing changed),
`OPHIS-UNINSTALL REFUSED reason=<short>` (exit 2, nothing changed) or
`OPHIS-UNINSTALL FAILED reason=<short>` (exit 1, a step of the removal
failed). It removes only the shell-file PATH line of the prefix it removes.
The reference page is
`Doc/using/ophis.rst`; `INSTALL.md` in this directory is the install step by
step, for people and for coding agents.

## The public address

Until the project is public, the account name in its address is a placeholder;
`set-public-address.sh ACCOUNT [REPO]` replaces it in `README.rst`,
`Doc/using/ophis.rst`, this file, `INSTALL.md`, `bootstrap.sh` and the workflow
`.github/workflows/ophis-install.yml`, which installs Ophis on a macOS runner.
It prints the files it changed and is safe to run twice. `--from CURRENT` moves
a tree that already names an account to another one.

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
3. Gathers the engine's headers and static libraries into one prefix,
   `_ophis_engine/dist/include` and `_ophis_engine/dist/lib`.
4. Runs `./configure --with-ophis-engine=_ophis_engine/dist` (plus
   `--without-ophis-workbench` if you passed `--without-workbench`) for a
   release build with the Homebrew OpenSSL and xz paths (asked of `brew --prefix`,
   or taken from `OPHIS_OPENSSL_PREFIX` and `OPHIS_XZ_PREFIX`), builds, regenerates
   the parser, keyword list and opcode tables, and builds again.

`build.sh` is a convenience: it fetches and builds the engine, then calls
`configure`. The two switches are ordinary `configure` options, so you can
also run `Tools/ophis/build.sh --engine-only` once and configure by hand:

    ./configure --with-ophis-engine=$PWD/_ophis_engine/dist
    ./configure --with-ophis-engine=PREFIX --without-ophis-workbench

- `--with-ophis-engine=PREFIX`: build `_ophis_llm`, linking the static llama.cpp
  libraries under `PREFIX/lib` (headers in `PREFIX/include`). `configure`
  checks the prefix and stops with a message naming what is missing. Without
  the option, or with `--without-ophis-engine`, `_ophis_llm` is not built and
  everything else is. The macOS link line is tested; the line for other
  platforms is a generic equivalent that has not been tested.
- `--without-ophis-workbench`: the install leaves out `ophis.workbench` and its
  tests (see below). The default is with.

`./configure --help` lists both, and `sysconfig.get_config_var("OPHIS_WITH_ENGINE")`
(the prefix, or `no`) and `sysconfig.get_config_var("OPHIS_WITH_WORKBENCH")`
(`yes` or `no`) report them.

If a tree was built with an earlier `build.sh` (which wrote the module into
`Modules/Setup.local`), the next `build.sh` run removes that block; if you
configure by hand, delete the block from `Modules/Setup.local` yourself, or
the module is declared twice.

The result is one extension module with the engine inside it; it depends only
on macOS system frameworks. A plain `./configure && make` without the engine
still works: `_ophis_llm` is simply absent, and `import ophis` and the tests
that do not run a model do not need it.

`--prefix DIR` sets where `make install` will put the interpreter (default
`_install/` in the checkout) and `--jobs N` the parallelism of `make` (default:
the number of CPUs). `--print-config` prints the prefix, job count and the
OpenSSL and xz locations it resolved, one `name=value` per line, and exits
without fetching or building anything. If Homebrew's `openssl@3` and `xz` are
missing and not overridden, the script stops and tells you to run
`brew install openssl@3 xz`.

Set `OPHIS_FORK_DEBUG=1` for a `--with-pydebug` build (assertions, for C-level
development). The model runs there too; the engine's own libraries are always
release builds.

Run `make install` afterwards: it puts the interpreter and `ophis` under
the prefix (`_install/` by default), and runs `ensurepip`, so `pip` exists.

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

## Startup configuration

Four switches are interpreter configuration, like `-X faulthandler`: fields of
`PyConfig`, read by the interpreter at startup from a `-X` option or a variable
(the option wins), fixed for the life of the process, and visible read-only as
`sys._ophis_config`.

| Variable | `-X` option | Effect |
|---|---|---|
| `OPHIS_SMART_ERRORS` | `-X ophis_smart_errors` | install the smart-errors exception hook |
| `OPHIS_LIVE_HEAL` | `-X ophis_live_heal` | install the model-backed resolve handler |
| `OPHIS_WORKBENCH` | `-X ophis_workbench` | install the workbench's breakpoint hook and failure handler |
| `OPHIS_DISABLE_WORKBENCH` | `-X ophis_disable_workbench` | the workbench cannot be enabled by any means |

The first three take `1`/`true`/`yes`/`on` or `0`/`false`/`no`/`off` in any
letter case; unset or empty is off; a `-X` option with no value is on; any
other value is a startup error that names it. The last fails safe: any value
except empty, `0`, `false`, `no` or `off` disables the workbench, and if the
variable and the option disagree, disabled wins. Under `-E` and `-I` the three
enabling variables are ignored (the `-X` options are not, being on the command
line), but `OPHIS_DISABLE_WORKBENCH` is still read, so that the off switch fails
safe. The start-up error shows the offending value; blanks around a value are ignored. A program that embeds Python reads the environment like `python` does with
the normal configuration; the isolated configuration leaves all four off.

When an enabling switch is on, the interpreter imports the private module
`ophis._startup` and calls its `activate()` once the main interpreter has
finished starting (after `site`, or at the same point under `-S`). No `import
ophis` is needed, and there is no `sitecustomize`: that name belongs to whoever
administers an installation. Subinterpreters are not activated. A failure
prints one line to standard error and the program runs on; if the `ophis`
package cannot be found at all (the build's bootstrap tools), nothing is
printed.

The other `OPHIS_*` variables are library options, read when used through
`ophis.runtime.option` / `flag`, in this order: a scoped override made in code
(`ophis.runtime.overriding`); the `-X` option `ophis_<name>` (`-X
ophis_brain=...`, `-X ophis_workbench_socket=...`); the variable, unless the
interpreter was started with `-E` or `-I`; the default. They are `OPHIS_BRAIN`,
`OPHIS_SEALED`, `OPHIS_MODEL`, `OPHIS_MODELS_DIR`, `OPHIS_PERSIST` and the
workbench's `OPHIS_WORKBENCH_WAIT`, `_TIMEOUT`, `_SOCKET`, `_FAILURES` and
`_BREAKPOINT`. `./python.exe --help-xoptions` and `--help-env` list them.

A bare `-X ophis_<name>` means on for the boolean options (`sealed`, `persist`,
`workbench_failures`, `workbench_breakpoint`) and is an error for the others
(`brain`, `model`, `models_dir`, `workbench_wait`, `workbench_timeout`,
`workbench_socket`), raised where the option is read and naming it. One library
option fails safe: `OPHIS_SEALED` is honoured even under `-E` and `-I`, like
`OPHIS_DISABLE_WORKBENCH`; no other variable is.

## The workbench

The workbench lets an outside operator answer for a live Ophis process that is
parked at a breakpoint or at a failing operation. Nothing listens inside the
process: when it parks, it connects out over a Unix socket to a tool and
answers one JSON request per line until it is released. The wire format is
described at the top of `Lib/ophis/workbench/channel.py`. `OPHIS_WORKBENCH=1` (or `-X ophis_workbench`),
`python -m ophis.workbench run script.py` or `ophis.workbench.enable()` install
the breakpoint hook and the failure handler, and that is all they do.

Ophis does not ship a tool. This is a whole one, for the `app.py` example in the
top-level `README.rst`: it waits for the program to park, prints where it
stopped and two of its values, and releases it with `4` for the missing price.

    # tool.py
    import json, os, socket
    from ophis.workbench.channel import socket_path

    path = socket_path()                      # where the program will look for a tool
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    server = socket.socket(socket.AF_UNIX)
    server.bind(path)
    os.chmod(path, 0o600)
    server.listen()
    conn, _ = server.accept()                 # the program connects when it parks
    channel = conn.makefile("rw")

    def ask(op, **args):
        channel.write(json.dumps({"id": 1, "op": op, "args": args}) + "\n")
        channel.flush()
        return json.loads(channel.readline())["result"]

    hello = json.loads(channel.readline())
    print("parked:", hello["kind"], "in", hello["qualname"], "line", hello["line"])
    print("item is", ask("evaluate", frame_index=0, expr="item")["value"])
    print("amount is", ask("evaluate", frame_index=0, expr="amount")["value"])
    ask("finish", action="resolve", value="4")    # a kiwi costs 4; carry on
    os.unlink(path)

Start `ophis tool.py` in one terminal and `ophis -X ophis_workbench app.py` in
another, in the same directory.

The workbench can be ruled out of a deployment:

- `OPHIS_DISABLE_WORKBENCH=1` in the environment: the process never parks or
  connects, whatever else is set. It is honoured even under `-E` and `-I`. It is
  read once, at startup; code in the process cannot undo it by changing
  `os.environ`. The switch protects against the
  environment, the command line and library code that calls the workbench; it
  does not protect against arbitrary code already running in the process, which
  can replace Python-level objects.
- `python -X ophis_disable_workbench`: the same.
- `./configure --without-ophis-workbench` (`Tools/ophis/build.sh
  --without-workbench` passes it): the installed distribution has no
  `ophis.workbench` package and no tests for it, and importing it raises an
  `ImportError` that says so. The choice is fixed when you run `configure`
  (re-run it and `make install` to change it). The source tree and the build
  tree always keep the package.

The socket is `OPHIS_WORKBENCH_SOCKET`, else `.ophis/workbench.sock` under the
directory the workbench was enabled in. A Unix socket path is limited to about
100 bytes, so when that default is too long both the process and the tool use
`<temporary directory>/ophis-<uid>/<first 16 hex digits of sha256 of the project
directory>.sock` instead. `ophis.workbench.channel.socket_path()` returns the
path either way, which is why the tool above asks it. The process connects only to a socket and directory
that belong to its user and that others cannot write to, and after connecting it
checks the peer's user id (`SO_PEERCRED`, or `LOCAL_PEERCRED` on macOS).

Under `-E` and `-I` the workbench's variables (`OPHIS_WORKBENCH` and
`OPHIS_WORKBENCH_*`) are ignored, like every other `OPHIS_*` variable except
`OPHIS_DISABLE_WORKBENCH`.

## Packages

Nothing the library does needs a pip package, at build time (apart from CMake,
above) or at run time. The tests in `test_ophis` use only `unittest`.

## Tests

    ./python.exe -m test test_ophis

The tests that load the model (20 of them) are skipped by default, and two more
are always skipped. To run the model tests, install the weights as above and
set `OPHIS_TEST_MODELS=1`:

    OPHIS_TEST_MODELS=1 ./python.exe -m test test_ophis

The tests of the prompt format, the engine's error handling and the setup
command need no weights and no network (downloads are tested against a local
server).

## Examples

The top-level `README.rst` has an example of each feature.
