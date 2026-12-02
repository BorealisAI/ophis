#!/usr/bin/env bash
# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
# Build the Ophis CPython fork.
#
# Run from anywhere: the fork directory is this script's own ../.. .
#
# Usage:
#   Tools/ophis/build.sh
#   OPHIS_FORK_DEBUG=1 Tools/ophis/build.sh
#   Tools/ophis/build.sh --engine-dir /path/to/llama.cpp     # source already on disk
#                                       (must be a clean checkout of the pinned commit;
#                                        --allow-dirty-engine overrides that check)
#   Tools/ophis/build.sh --without-workbench                 # leave ophis.workbench out of the install
#   Tools/ophis/build.sh --prefix DIR --jobs N               # install prefix (default _install) and make -j
#   Tools/ophis/build.sh --print-config                      # print prefix, jobs, openssl, xz; build nothing
#
# --prefix and --jobs default to $FORK_DIR/_install and `sysctl -n hw.ncpu`.
# OpenSSL and xz are located with `brew --prefix openssl@3` / `brew --prefix xz`
# unless OPHIS_OPENSSL_PREFIX / OPHIS_XZ_PREFIX name them.
#
# --without-workbench: passes ./configure --without-ophis-workbench. The
# installed distribution (make install) then contains no ophis.workbench
# package and no tests for it, and importing ophis.workbench raises an
# ImportError that says so. The source tree and the build tree keep the package.
#
# The model engine (llama.cpp) is compiled into the _ophis_llm extension
# module. This script fetches it at a pinned commit, builds its static
# libraries with CMake (bootstrapped with pip if CMake is not installed),
# gathers headers and libraries into a prefix, _ophis_engine/dist/{include,lib},
# and passes that prefix to ./configure --with-ophis-engine=. The engine lives in
# the gitignored directory _ophis_engine/ inside the fork. OPHIS_ENGINE_DIR is
# the environment form of --engine-dir.
#
# Everything this script does for the build is a ./configure option, so the
# same interpreter can be built by hand:
#   Tools/ophis/build.sh --engine-only
#   ./configure --with-ophis-engine=$PWD/_ophis_engine/dist [--without-ophis-workbench] ...
#
# Configures against Homebrew's openssl@3/xz (needed on macOS, where
# configure can't find OpenSSL/liblzma headers without help), regenerates
# the PEG parser + keyword list (required after the posit/given grammar
# edits to Grammar/python.gram) and the interpreter's opcode tables
# (required after the resume-hook edits to Python/bytecodes.c), and builds.

set -euo pipefail

FORK_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

cd "$FORK_DIR"

# The pinned engine commit. The git commit hash is the integrity check: the
# fetch is verified against it, and so is source passed with --engine-dir.
ENGINE_COMMIT=9183a552e5fdcbdb5243f187f3a63204eca7dba9
ENGINE_URL=https://github.com/ggml-org/llama.cpp.git
ENGINE_ROOT="$FORK_DIR/_ophis_engine"
ENGINE_SRC="${OPHIS_ENGINE_DIR:-}"
ENGINE_ONLY=0
ALLOW_DIRTY_ENGINE=0
WITHOUT_WORKBENCH=0
PREFIX="$FORK_DIR/_install"
JOBS=""
PRINT_CONFIG=0

while [ $# -gt 0 ]; do
    case "$1" in
        --engine-dir) ENGINE_SRC="${2:?--engine-dir needs a directory}"; shift 2;;
        --engine-dir=*) ENGINE_SRC="${1#--engine-dir=}"; shift;;
        --engine-only) ENGINE_ONLY=1; shift;;
        --allow-dirty-engine) ALLOW_DIRTY_ENGINE=1; shift;;
        --without-workbench) WITHOUT_WORKBENCH=1; shift;;
        --prefix) PREFIX="${2:?--prefix needs a directory}"; shift 2;;
        --prefix=*) PREFIX="${1#--prefix=}"; shift;;
        --jobs) JOBS="${2:?--jobs needs a number}"; shift 2;;
        --jobs=*) JOBS="${1#--jobs=}"; shift;;
        --print-config) PRINT_CONFIG=1; shift;;
        *) echo "build.sh: unknown argument: $1" >&2; exit 2;;
    esac
done

die() { echo "build.sh: $*" >&2; exit 1; }

# The module's build line is split on whitespace by makesetup, so a path with a
# space cannot be used. Say so now, not after a build.
case "$FORK_DIR" in
    *[[:space:]]*) die "the fork directory path contains whitespace ($FORK_DIR); move it to a path without spaces";;
esac

# Where Homebrew keeps openssl@3 and xz: OPHIS_OPENSSL_PREFIX / OPHIS_XZ_PREFIX
# if set, else whatever `brew --prefix` says (not a hard-coded /opt/homebrew).
brew_prefix() {
    local override="$1" formula="$2" found
    if [ -n "$override" ]; then
        found="$override"
    else
        # `brew --prefix` prints the would-be path even for a formula that is
        # not installed, so the directory is checked below.
        found="$(brew --prefix "$formula" 2>/dev/null || true)"
    fi
    [ -n "$found" ] && [ -d "$found" ] \
        || die "cannot find $formula${found:+ (no directory $found)}: install it with: brew install openssl@3 xz (or set OPHIS_OPENSSL_PREFIX and OPHIS_XZ_PREFIX to existing directories)"
    printf '%s\n' "$found"
}

if [ -z "$JOBS" ]; then
    # sysctl lives in /usr/sbin, which a minimal PATH may lack.
    JOBS="$(PATH="$PATH:/usr/sbin:/sbin" sysctl -n hw.ncpu)"
fi
case "$JOBS" in
    ''|*[!0-9]*|0) die "--jobs needs a positive number, got: $JOBS";;
esac

# An engine-only run never configures, so it does not need the libraries.
if [ "$ENGINE_ONLY" = "0" ] || [ "$PRINT_CONFIG" = "1" ]; then
    OPENSSL_PREFIX="$(brew_prefix "${OPHIS_OPENSSL_PREFIX:-}" openssl@3)"
    XZ_PREFIX="$(brew_prefix "${OPHIS_XZ_PREFIX:-}" xz)"
fi

if [ "$PRINT_CONFIG" = "1" ]; then
    printf 'prefix=%s\njobs=%s\nopenssl=%s\nxz=%s\n' "$PREFIX" "$JOBS" "$OPENSSL_PREFIX" "$XZ_PREFIX"
    exit 0
fi

engine_fetch() {
    if [ -n "$ENGINE_SRC" ]; then
        [ -f "$ENGINE_SRC/include/llama.h" ] || die "$ENGINE_SRC is not a llama.cpp source tree"
        ENGINE_SRC="$(cd "$ENGINE_SRC" && pwd)"
        case "$ENGINE_SRC" in
            *[[:space:]]*) die "the engine directory path contains whitespace ($ENGINE_SRC)";;
        esac
        # The pinned commit is the integrity check, so source on disk must be a
        # git checkout of exactly that commit with nothing modified or added.
        local have dirty
        have="$(git -C "$ENGINE_SRC" rev-parse HEAD 2>/dev/null || true)"
        if [ "$ALLOW_DIRTY_ENGINE" = "1" ]; then
            echo "==> WARNING: --allow-dirty-engine: not verifying $ENGINE_SRC against $ENGINE_COMMIT"
        elif [ -z "$have" ]; then
            die "$ENGINE_SRC is not a git checkout, so it cannot be verified as $ENGINE_COMMIT (override with --allow-dirty-engine)"
        elif [ "$have" != "$ENGINE_COMMIT" ]; then
            die "$ENGINE_SRC is at $have, not the pinned $ENGINE_COMMIT (override with --allow-dirty-engine)"
        else
            dirty="$(git -C "$ENGINE_SRC" status --porcelain)"
            [ -z "$dirty" ] || die "$ENGINE_SRC has local changes, so it is not the pinned commit (override with --allow-dirty-engine):
$dirty"
        fi
        return
    fi
    ENGINE_SRC="$ENGINE_ROOT/src"
    if [ "$(git -C "$ENGINE_SRC" rev-parse HEAD 2>/dev/null || true)" = "$ENGINE_COMMIT" ]; then
        echo "==> engine source already at $ENGINE_COMMIT"
        return
    fi
    echo "==> fetching engine $ENGINE_COMMIT from $ENGINE_URL"
    rm -rf "$ENGINE_SRC"
    mkdir -p "$ENGINE_SRC"
    git -C "$ENGINE_SRC" init -q
    git -C "$ENGINE_SRC" fetch -q --depth 1 "$ENGINE_URL" "$ENGINE_COMMIT" \
        || die "could not fetch the engine; rerun with --engine-dir for an offline build"
    git -C "$ENGINE_SRC" checkout -q FETCH_HEAD
    [ "$(git -C "$ENGINE_SRC" rev-parse HEAD)" = "$ENGINE_COMMIT" ] \
        || die "fetched engine is not the pinned commit $ENGINE_COMMIT"
}

engine_cmake() {
    if command -v cmake >/dev/null 2>&1; then
        CMAKE="$(command -v cmake)"
        return
    fi
    local venv="$ENGINE_ROOT/tools"
    if [ ! -x "$venv/bin/cmake" ]; then
        echo "==> cmake not found; installing it with pip into $venv (build-time only)"
        python3 -m venv "$venv" || die "python3 -m venv failed; install CMake and rerun"
        "$venv/bin/pip" install -q --disable-pip-version-check --no-cache-dir cmake || die "pip install cmake failed; install CMake and rerun"
    fi
    CMAKE="$venv/bin/cmake"
}

engine_build() {
    # One build directory per source directory, so pointing --engine-dir at a
    # different tree never reuses (or mixes with) another tree's CMake cache.
    ENGINE_BUILD="$ENGINE_ROOT/build-$(printf '%s' "$ENGINE_SRC" | cksum | cut -d' ' -f1)"
    echo "==> building the engine's static libraries (CMake: $CMAKE)"
    "$CMAKE" -S "$ENGINE_SRC" -B "$ENGINE_BUILD" \
        -DBUILD_SHARED_LIBS=OFF -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_POSITION_INDEPENDENT_CODE=ON \
        -DGGML_METAL=ON -DGGML_METAL_EMBED_LIBRARY=ON \
        -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_TOOLS=OFF \
        -DLLAMA_BUILD_SERVER=OFF -DLLAMA_BUILD_COMMON=OFF -DLLAMA_CURL=OFF \
        > "$ENGINE_ROOT/configure.log" 2>&1 || { tail -30 "$ENGINE_ROOT/configure.log"; die "engine configure failed"; }
    # Only the llama target: the default target fails on an unrelated app target.
    "$CMAKE" --build "$ENGINE_BUILD" --target llama -j "$(sysctl -n hw.ncpu)" \
        > "$ENGINE_ROOT/build.log" 2>&1 || { tail -30 "$ENGINE_ROOT/build.log"; die "engine build failed"; }
}

# Gather the engine's headers and static libraries into one prefix,
# _ophis_engine/dist/{include,lib}: the directory ./configure --with-ophis-engine
# takes. Replaced as a whole each time, so it always matches the build.
engine_install() {
    local b="$ENGINE_BUILD" d="$ENGINE_ROOT/dist" f lib
    rm -rf "$d"
    mkdir -p "$d/include" "$d/lib"
    cp "$ENGINE_SRC"/include/*.h "$ENGINE_SRC"/ggml/include/*.h "$d/include/"
    for lib in ggml/src/libggml.a src/libllama.a ggml/src/ggml-metal/libggml-metal.a \
               ggml/src/ggml-blas/libggml-blas.a ggml/src/libggml-cpu.a \
               ggml/src/libggml-base.a vendor/hash/libvendor-hash.a; do
        [ -f "$b/$lib" ] && cp "$b/$lib" "$d/lib/"
    done
    ENGINE_PREFIX="$d"
    echo "==> engine prefix: $d"
}

# Earlier versions of this script wired the module through a block in
# Modules/Setup.local (gitignored) and a marker file. configure does that now;
# remove the old block so the module is not declared twice, keeping anything
# else a developer put in Setup.local.
migrate_old_wiring() {
    local setup="$FORK_DIR/Modules/Setup.local"
    rm -f "$ENGINE_ROOT/without-workbench"
    [ -f "$setup" ] || return 0
    grep -q '^# BEGIN ophis engine' "$setup" || return 0
    # A BEGIN without its END would make sed delete to the end of the file, so
    # refuse to touch such a file.
    grep -q '^# END ophis engine' "$setup" \
        || die "$setup has '# BEGIN ophis engine' but no '# END ophis engine'; fix or remove that block and rerun"
    sed '/^# BEGIN ophis engine/,/^# END ophis engine/d' "$setup" > "$setup.new"
    mv "$setup.new" "$setup"
    echo "==> removed the old _ophis_llm block from Modules/Setup.local (./configure declares the module now)"
}

mkdir -p "$ENGINE_ROOT"
migrate_old_wiring
engine_fetch
engine_cmake
engine_build
engine_install
[ "$ENGINE_ONLY" = "1" ] && exit 0

# Release build by default. Set OPHIS_FORK_DEBUG=1 for a --with-pydebug build
# (assertions, for C-level development). The model engine is compiled into
# _ophis_llm, so the real model runs in either build; the engine's own
# libraries are always release builds.
if [ "${OPHIS_FORK_DEBUG:-0}" = "1" ]; then
    DEBUG_FLAG="--with-pydebug"
    echo "==> configuring DEBUG (--with-pydebug)"
else
    DEBUG_FLAG=""
    echo "==> configuring RELEASE"
fi
WORKBENCH_FLAG=""
if [ "$WITHOUT_WORKBENCH" = "1" ]; then
    WORKBENCH_FLAG="--without-ophis-workbench"
    echo "==> ophis.workbench will be left out of the installed distribution"
fi
CPPFLAGS="-I$XZ_PREFIX/include -I$OPENSSL_PREFIX/include" \
LDFLAGS="-L$XZ_PREFIX/lib -L$OPENSSL_PREFIX/lib" \
./configure $DEBUG_FLAG --prefix="$PREFIX" \
    --with-openssl="$OPENSSL_PREFIX" \
    --with-ophis-engine="$ENGINE_PREFIX" $WORKBENCH_FLAG

echo "==> make pybuilddir.txt (restore build-tree landmark; ./configure invalidates it,"
echo "    and without it python.exe can't find its stdlib to run the regen-cases scripts)"
make pybuilddir.txt

echo "==> make -j (full build FIRST, then regen, then rebuild)"
echo "    On 3.14 the regen tools import stdlib modules (tempfile -> random -> math)"
echo "    that a freshly-bootstrapped python.exe does not yet have as built extension"
echo "    modules; a complete build first gives regen a python.exe that can run them."
make -j"$JOBS"

echo "==> make regen-pegen (regenerates Parser/parser.c from Grammar/python.gram --"
echo "    the posit/given soft keywords live there)"
make regen-pegen PYTHON_FOR_REGEN="$PWD/python.exe"

echo "==> make regen-keyword (regenerates Lib/keyword.py's softkwlist from the grammar)"
make regen-keyword PYTHON_FOR_REGEN="$PWD/python.exe"

echo "==> make regen-cases (regenerates Python/generated_cases.c.h etc. from bytecodes.c)"
make regen-cases PYTHON_FOR_REGEN="$PWD/python.exe"

echo "==> make -j"
make -j"$JOBS"

echo "==> build complete"
./python.exe --version
