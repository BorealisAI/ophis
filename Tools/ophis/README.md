# Ophis tooling

The `ophis` library lives in this fork as the standard-library package
`Lib/ophis/`. Its tests are in `Lib/test/test_ophis/`.

## Build

Run `Tools/ophis/build.sh` from anywhere. It configures a release build with
the Homebrew OpenSSL and xz paths, builds, regenerates the parser, keyword
list and opcode tables, and builds again. Set `OPHIS_FORK_DEBUG=1` for a
`--with-pydebug` build; the embedded model cannot load there. Run
`make install` afterwards: it puts the interpreter and `ophis` under
`_install/`, and runs `ensurepip`, so `pip` exists.

## Optional packages

The model backends and the MCP and Anthropic clients are imported lazily, so
`import ophis` works without them. To install them, run this after `make install` (which runs `ensurepip`, so
`pip` is available):

    ./python.exe -m pip install -r Tools/ophis/requirements.txt

## Tests

    ./python.exe -m pytest Lib/test/test_ophis -q

The tests still use pytest. `./python.exe -m test test_ophis` reports the
module as skipped, with the message "test_ophis is a pytest suite for now: run
./python.exe -m pytest Lib/test/test_ophis", because the suite is not yet
converted to unittest.

## Models

Set `OPHIS_MODELS_DIR` to the directory that holds local model files.

## Examples and research

Examples and research notes live in a separate repository, not
here.
