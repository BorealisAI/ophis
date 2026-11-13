#!/usr/bin/env bash
# Build the Ophis CPython fork.
#
# Run from anywhere: the fork directory is this script's own ../.. .
#
# Usage:
#   Tools/ophis/build.sh
#   OPHIS_FORK_DEBUG=1 Tools/ophis/build.sh
#
# Configures against Homebrew's openssl@3/xz (needed on macOS, where
# configure can't find OpenSSL/liblzma headers without help), regenerates
# the PEG parser + keyword list (required after the posit/given grammar
# edits to Grammar/python.gram) and the interpreter's opcode tables
# (required after the resume-hook edits to Python/bytecodes.c), and builds.

set -euo pipefail

FORK_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

cd "$FORK_DIR"

# Release build by default so the embedded model works: llama_cpp (a C
# extension) has no debug-ABI wheel, so a --with-pydebug fork cannot import it
# and the real model can only run in a release build. Set OPHIS_FORK_DEBUG=1 for
# a --with-pydebug build (assertions, for C-level development; scripted models
# only).
if [ "${OPHIS_FORK_DEBUG:-0}" = "1" ]; then
    DEBUG_FLAG="--with-pydebug"
    echo "==> configuring DEBUG (--with-pydebug; llama_cpp will NOT load here)"
else
    DEBUG_FLAG=""
    echo "==> configuring RELEASE (real model can run in-process)"
fi
CPPFLAGS="-I/opt/homebrew/opt/xz/include -I/opt/homebrew/opt/openssl@3/include" \
LDFLAGS="-L/opt/homebrew/opt/xz/lib -L/opt/homebrew/opt/openssl@3/lib" \
./configure $DEBUG_FLAG --prefix="$PWD/_install" \
    --with-openssl=/opt/homebrew/opt/openssl@3

echo "==> make pybuilddir.txt (restore build-tree landmark; ./configure invalidates it,"
echo "    and without it python.exe can't find its stdlib to run the regen-cases scripts)"
make pybuilddir.txt

echo "==> make -j (full build FIRST, then regen, then rebuild)"
echo "    On 3.14 the regen tools import stdlib modules (tempfile -> random -> math)"
echo "    that a freshly-bootstrapped python.exe does not yet have as built extension"
echo "    modules; a complete build first gives regen a python.exe that can run them."
make -j"$(sysctl -n hw.ncpu)"

echo "==> make regen-pegen (regenerates Parser/parser.c from Grammar/python.gram --"
echo "    the posit/given soft keywords live there)"
make regen-pegen PYTHON_FOR_REGEN="$PWD/python.exe"

echo "==> make regen-keyword (regenerates Lib/keyword.py's softkwlist from the grammar)"
make regen-keyword PYTHON_FOR_REGEN="$PWD/python.exe"

echo "==> make regen-cases (regenerates Python/generated_cases.c.h etc. from bytecodes.c)"
make regen-cases PYTHON_FOR_REGEN="$PWD/python.exe"

echo "==> make -j"
make -j"$(sysctl -n hw.ncpu)"

echo "==> build complete"
./python.exe --version
