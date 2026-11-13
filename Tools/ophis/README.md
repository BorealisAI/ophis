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

    ./python.exe -m test test_ophis

Four tests are skipped by default: three need downloaded model weights and one
needs an `ANTHROPIC_API_KEY`. To run them, set `OPHIS_TEST_MODELS=1` and `OPHIS_MODELS_DIR`:

    OPHIS_TEST_MODELS=1 OPHIS_MODELS_DIR=/path/to/models ./python.exe -m test test_ophis

## Models

Set `OPHIS_MODELS_DIR` to the directory that holds local model files.

## Examples and research

Examples and research notes live in a separate repository, not
here.
