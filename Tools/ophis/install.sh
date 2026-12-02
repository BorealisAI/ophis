#!/bin/sh
# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
# Build, install and verify Ophis under one directory (default ~/.ophis).
#
#   install.sh [--prefix DIR] [--model FILE] [--no-model] [--force-model]
#              [--add-to-path] [--shell-file FILE] [--without-workbench]
#              [--jobs N] [--preflight-only] [--help]
#
# Made to be run unattended by a coding agent: it never prompts, never reads
# standard input, and writes nothing outside the prefix unless --add-to-path
# is given (then it appends one line to the shell file).  Every failure ends
# with exactly one line
#
#   OPHIS-INSTALL FAILED stage=<name> reason=<short> fix="<command>"
#
# and a success ends with
#
#   OPHIS-INSTALL OK prefix=<dir> version=0.7.0 model=<installed|skipped>
#
# Stages (exit code on failure): 1 preflight (10), 2 build (20), 3 install
# (30), 4 model (40), 5 verify (50), 6 report (60: the shell file could not
# be written).  A finished stage leaves a
# stamp in PREFIX/.stamps, so running the same command again resumes where the
# last run stopped.  Everything is also appended to PREFIX/install.log (opened
# once preflight has passed).  An interrupt (INT, TERM or HUP) ends the run
# with the failure line of the current stage and reason=interrupted.  The fix=
# of a failure that a rerun resolves is the same command, with this script's
# absolute path and every option that was given.
#
# This script builds in the checkout it lives in; it does not copy it.
#
# Test-only environment variables (not for users):
#   OPHIS_INSTALL_BUILD_CMD  replaces Tools/ophis/build.sh (given --prefix ...)
#   OPHIS_INSTALL_MAKE_CMD   replaces `make`; called as `<cmd> install` in the
#                            checkout, with OPHIS_INSTALL_PYTHON_PREFIX set to
#                            PREFIX/python
#
# Other environment: OPHIS_HOME (default prefix); OPHIS_OPENSSL_PREFIX,
# OPHIS_XZ_PREFIX, OPHIS_ENGINE_DIR and OPHIS_FORK_DEBUG (as for build.sh).  The interpreter's own run-time variables (OPHIS_MODEL,
# OPHIS_MODELS_DIR, OPHIS_SEALED, OPHIS_LIVE_HEAL, OPHIS_SMART_ERRORS,
# OPHIS_WORKBENCH, OPHIS_DISABLE_WORKBENCH, OPHIS_PERSIST, OPHIS_BRAIN) are
# unset, so the build, the model and the checks are not changed by them; one
# line names those that were set.

set -eu
unset CDPATH

# The run-time switches of the interpreter would put the model outside the
# prefix (OPHIS_MODELS_DIR), make the verify stage fail (OPHIS_SEALED, a
# missing OPHIS_MODEL), or act inside the build's own python.
IGNORED_VARS=
for var in OPHIS_MODEL OPHIS_MODELS_DIR OPHIS_SEALED OPHIS_LIVE_HEAL \
           OPHIS_SMART_ERRORS OPHIS_WORKBENCH OPHIS_DISABLE_WORKBENCH \
           OPHIS_PERSIST OPHIS_BRAIN; do
    if eval "[ -n \"\${$var+set}\" ]"; then
        IGNORED_VARS="$IGNORED_VARS $var"
        unset "$var"
    fi
done

VERSION=0.7.0
TAG='# added by ophis-install'
DEFAULT_MODEL=gemma-4-12b
MIN_MEM_BYTES=17179869184          # 16 GB
MIN_DISK_KB_MODEL=12582912         # 12 GB
MIN_DISK_KB_NO_MODEL=3145728       # 3 GB

SELF=$(cd -- "$(dirname -- "$0")" && pwd)/$(basename -- "$0")
FORK_DIR=$(cd -- "$(dirname -- "$0")/../.." && pwd)

usage() {
    cat <<'EOF'
usage: install.sh [options]

Builds, installs and verifies Ophis under one directory.

  --prefix DIR          install here (default: $OPHIS_HOME, else ~/.ophis)
  --model FILE          link this existing GGUF file instead of downloading
  --no-model            do not fetch a model
  --force-model         fetch the default model even with under 16 GB of memory
  --add-to-path         append one PATH line to the shell file (once)
  --shell-file FILE     the shell file for --add-to-path (default: ~/.zshrc)
  --without-workbench   leave ophis.workbench out of the install
  --jobs N              parallel build jobs (default: the CPU count)
  --preflight-only      check this machine, change nothing, exit
  --help                show this text

Stages and exit codes on failure: preflight 10, build 20, install 30,
model 40, verify 50, report 60 (the shell file could not be written).

Rerunning the same command resumes after a failure, or after an interrupt
(reason=interrupted).  The build takes minutes and the model download longer:
give the command a long timeout, or run it in the background.
Failures end with: OPHIS-INSTALL FAILED stage=<name> reason=<short> fix="<command>"
EOF
}

# ---------------------------------------------------------------- output

LOG=
say() {
    printf '%s\n' "$*" || :
    if [ -n "$LOG" ]; then printf '%s\n' "$*" >>"$LOG" 2>/dev/null || :; fi
}

# fail STAGE CODE REASON FIX: print the one failure line and exit.
fail() {
    say "OPHIS-INSTALL FAILED stage=$1 reason=$3 fix=\"$4\""
    exit "$2"
}

STAGE=preflight
stage_banner() { say "==> [$1/6] $2"; }

# ------------------------------------------------------------- arguments

PREFIX=${OPHIS_HOME:-}
if [ -z "$PREFIX" ] && [ -n "${HOME:-}" ]; then PREFIX=$HOME/.ophis; fi
PREFIX_GIVEN=0
MODEL_FILE=
NO_MODEL=0
FORCE_MODEL=0
ADD_TO_PATH=0
SHELL_FILE=
WITHOUT_WORKBENCH=0
JOBS=
PREFLIGHT_ONLY=0

bad_args() {
    printf 'install.sh: %s\n' "$1" >&2
    fail preflight 10 bad-arguments "sh $SELF --help"
}

need_value() { [ $# -ge 2 ] || bad_args "$1 needs a value"; }

while [ $# -gt 0 ]; do
    case $1 in
        --prefix) need_value "$@"; PREFIX=$2; PREFIX_GIVEN=1; shift 2 ;;
        --prefix=*) PREFIX=${1#--prefix=}; PREFIX_GIVEN=1; shift ;;
        --model) need_value "$@"; MODEL_FILE=$2; shift 2 ;;
        --model=*) MODEL_FILE=${1#--model=}; shift ;;
        --no-model) NO_MODEL=1; shift ;;
        --force-model) FORCE_MODEL=1; shift ;;
        --add-to-path) ADD_TO_PATH=1; shift ;;
        --shell-file) need_value "$@"; SHELL_FILE=$2; shift 2 ;;
        --shell-file=*) SHELL_FILE=${1#--shell-file=}; shift ;;
        --without-workbench) WITHOUT_WORKBENCH=1; shift ;;
        --jobs) need_value "$@"; JOBS=$2; shift 2 ;;
        --jobs=*) JOBS=${1#--jobs=}; shift ;;
        --preflight-only) PREFLIGHT_ONLY=1; shift ;;
        --help|-h) usage; exit 0 ;;
        *) bad_args "unknown argument: $1" ;;
    esac
done

case $JOBS in
    *[!0-9]*) bad_args "--jobs needs a number" ;;
esac
if [ "$NO_MODEL" = 1 ] && { [ -n "$MODEL_FILE" ] || [ "$FORCE_MODEL" = 1 ]; }; then
    bad_args "--no-model cannot be combined with --model or --force-model"
fi

# The command that repeats this run: this script by its absolute path, and
# every option that was given (the paths in it pass the safe-character rule
# by the time a stage after preflight prints it).
resume_command() {
    cmd="sh $SELF --prefix $PREFIX"
    if [ -n "$MODEL_FILE" ]; then cmd="$cmd --model $MODEL_FILE"; fi
    if [ "$NO_MODEL" = 1 ]; then cmd="$cmd --no-model"; fi
    if [ "$FORCE_MODEL" = 1 ]; then cmd="$cmd --force-model"; fi
    if [ "$WITHOUT_WORKBENCH" = 1 ]; then cmd="$cmd --without-workbench"; fi
    if [ -n "$JOBS" ]; then cmd="$cmd --jobs $JOBS"; fi
    if [ "$ADD_TO_PATH" = 1 ]; then
        cmd="$cmd --add-to-path"
        if [ -n "$SHELL_FILE" ]; then cmd="$cmd --shell-file $SHELL_TARGET"; fi
    fi
    printf '%s' "$cmd"
}
SHELL_TARGET=$SHELL_FILE
RESUME=$(resume_command)

# An interrupt ends with the failure line of the stage that was running.
on_signal() {
    trap - INT TERM HUP
    trap '' PIPE     # a closed terminal must not stop the line reaching the log
    case $STAGE in
        preflight) fail preflight 10 interrupted "$RESUME" ;;
        build) fail build 20 interrupted "$RESUME" ;;
        install) fail install 30 interrupted "$RESUME" ;;
        model) fail model 40 interrupted "$RESUME" ;;
        verify) fail verify 50 interrupted "$RESUME" ;;
        *) fail report 60 interrupted "$RESUME" ;;
    esac
}
trap on_signal INT TERM HUP

BUILD_CMD=${OPHIS_INSTALL_BUILD_CMD:-$FORK_DIR/Tools/ophis/build.sh}
MAKE_CMD=${OPHIS_INSTALL_MAKE_CMD:-make}

# ------------------------------------------------------------- preflight

PROBLEMS=0
LAST_REASON=
LAST_FIX=

# problem REASON "what is wrong" "fix command"
problem() {
    PROBLEMS=$((PROBLEMS + 1))
    LAST_REASON=$1
    LAST_FIX=$3
    say "problem: $2"
    say "  fix: $3"
}

# True if $1 has a character outside A-Za-z0-9/._+@- (whitespace, quotes,
# $, backticks ...): such a path would break the PATH line and fix="..." text.
has_unsafe_char() {
    case $1 in
        *[!A-Za-z0-9/._+@-]*) return 0 ;;
    esac
    return 1
}

# Remove trailing slashes, but keep a lone "/".
strip_slashes() {
    p=$1
    while :; do
        case $p in
            ?*/) p=${p%/} ;;
            *) break ;;
        esac
    done
    printf '%s' "$p"
}

lib_prefix() {  # lib_prefix FORMULA OVERRIDE
    if [ -n "$2" ]; then dir=$2; else dir=$(brew --prefix "$1" 2>/dev/null) || return 1; fi
    [ -n "$dir" ] && [ -d "$dir" ]
}

preflight() {
    SAFE=1
    MODEL_SKIPPED=
    if [ -z "$PREFIX" ]; then
        SAFE=0
        problem unsafe-prefix "the install directory is empty" "sh $SELF --prefix \$HOME/.ophis"
    else
        PREFIX=$(strip_slashes "$PREFIX")
        case $PREFIX in
            /*) ;;
            *) PREFIX=$(strip_slashes "$PWD/$PREFIX") ;;
        esac
        if has_unsafe_char "$PREFIX"; then
            SAFE=0
            problem unsafe-prefix "the install directory has a character outside A-Za-z0-9/._+@-: $PREFIX" "sh $SELF --prefix \$HOME/.ophis"
        elif [ "$PREFIX" = / ] || [ "$PREFIX" = "$(strip_slashes "${HOME:-/}")" ]; then
            SAFE=0
            problem unsafe-prefix "refusing to install into $PREFIX" "sh $SELF --prefix \$HOME/.ophis"
        fi
    fi

    if [ "$(uname -s 2>/dev/null)" != Darwin ] || [ "$(uname -m 2>/dev/null)" != arm64 ]; then
        problem not-apple-silicon "Ophis is tested only on macOS on Apple silicon (found $(uname -s 2>/dev/null) $(uname -m 2>/dev/null))" "use a Mac with an Apple silicon chip"
    fi
    if ! xcode-select -p >/dev/null 2>&1; then
        problem missing-tools "the Xcode command line tools are not installed" "xcode-select --install"
    fi
    if ! command -v git >/dev/null 2>&1; then
        problem missing-tools "git is not installed" "xcode-select --install"
    fi
    if ! lib_prefix openssl@3 "${OPHIS_OPENSSL_PREFIX:-}" || ! lib_prefix xz "${OPHIS_XZ_PREFIX:-}"; then
        problem missing-tools "Homebrew openssl@3 and xz are not both installed" "brew install openssl@3 xz"
    fi

    if [ "$ADD_TO_PATH" = 1 ]; then
        SHELL_TARGET=${SHELL_FILE:-${HOME:+$HOME/.zshrc}}
        if [ -z "$SHELL_TARGET" ]; then
            problem bad-arguments "--add-to-path needs --shell-file when HOME is empty" "sh $SELF --add-to-path --shell-file FILE"
        else
            case $SHELL_TARGET in
                /*) ;;
                *) SHELL_TARGET=$PWD/$SHELL_TARGET ;;
            esac
            if has_unsafe_char "$SHELL_TARGET"; then
                problem unsafe-shell-file "the shell file has a character outside A-Za-z0-9/._+@-: $SHELL_TARGET" "sh $SELF --add-to-path --shell-file \$HOME/.zshrc"
            fi
        fi
    fi

    if [ -n "$MODEL_FILE" ]; then
        case $MODEL_FILE in
            /*) ;;
            *) MODEL_FILE=$PWD/$MODEL_FILE ;;
        esac
        if has_unsafe_char "$MODEL_FILE"; then
            problem unsafe-model-path "the model path has a character outside A-Za-z0-9/._+@-: $MODEL_FILE" "link the file from a path made of A-Za-z0-9/._+@- and give that path to --model"
        elif [ ! -f "$MODEL_FILE" ]; then
            problem model-file-missing "the model file does not exist: $MODEL_FILE" "sh $SELF --no-model"
        fi
    fi

    mem=$(sysctl -n hw.memsize 2>/dev/null || echo 0)
    case $mem in *[!0-9]*|'') mem=0 ;; esac
    if [ "$NO_MODEL" = 1 ]; then
        MODEL_SKIPPED="--no-model"
    elif [ "$mem" -lt "$MIN_MEM_BYTES" ] && [ "$FORCE_MODEL" = 0 ]; then
        MODEL_SKIPPED="under 16 GB of memory; rerun with --force-model to fetch the model anyway"
        say "warning: this Mac has under 16 GB of memory, so the model stage will be skipped"
    fi

    if [ "$SAFE" = 1 ]; then
        d=$PREFIX
        while [ ! -d "$d" ]; do d=$(dirname -- "$d"); done
        need=$MIN_DISK_KB_MODEL
        need_gb=12
        if [ -n "$MODEL_SKIPPED" ]; then need=$MIN_DISK_KB_NO_MODEL; need_gb=3; fi
        free=$(df -k "$d" 2>/dev/null | awk 'END { print $4 }')
        case $free in *[!0-9]*|'') free=0 ;; esac
        if [ "$free" -lt "$need" ]; then
            problem low-disk "less than $need_gb GB free at $d" "free up disk space, or choose another place with --prefix DIR"
        fi

        if [ -e "$PREFIX" ] || [ -L "$PREFIX" ]; then
            if [ ! -d "$PREFIX" ]; then
                problem not-an-ophis-directory "$PREFIX exists and is not a directory" "sh $SELF --prefix \$HOME/.ophis"
            elif [ -f "$PREFIX/.ophis-install" ]; then
                :
            elif [ -z "$(ls -A "$PREFIX")" ]; then
                :
            elif [ "$(ls -A "$PREFIX")" = src ] && [ -f "$PREFIX/src/Tools/ophis/install.sh" ]; then
                :   # the bootstrap's checkout
            else
                problem not-an-ophis-directory "$PREFIX exists and is not an Ophis install" "sh $SELF --prefix \$HOME/.ophis"
            fi
        fi
    fi

    if [ "$PROBLEMS" -eq 1 ]; then
        fail preflight 10 "$LAST_REASON" "$LAST_FIX"
    elif [ "$PROBLEMS" -gt 1 ]; then
        fail preflight 10 preflight-failed "see the lines above"
    fi
}

stage_banner 1 preflight
if [ -n "$IGNORED_VARS" ]; then
    say "note: ignored from the environment, so they cannot change the install:$IGNORED_VARS"
fi
preflight
RESUME=$(resume_command)

if [ "$PREFLIGHT_ONLY" = 1 ]; then
    say "OPHIS-INSTALL PREFLIGHT OK prefix=$PREFIX"
    exit 0
fi

# ------------------------------------------------- the directory and log

STAMPS=$PREFIX/.stamps
MARKER=$PREFIX/.ophis-install
mkdir -p "$STAMPS" || fail preflight 10 unwritable-prefix "mkdir -p $PREFIX"
LOG=$PREFIX/install.log
say "log: $LOG"
say "$(date -u +%Y-%m-%dT%H:%M:%SZ) install.sh --prefix $PREFIX"

commit=$(git -C "$FORK_DIR" rev-parse --short HEAD 2>/dev/null || echo unknown)

# write_marker STATE
write_marker() {
    {
        printf 'version=%s\n' "$VERSION"
        printf 'commit=%s\n' "$commit"
        printf 'date=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
        printf 'state=%s\n' "$1"
    } >"$MARKER.tmp" && mv -f "$MARKER.tmp" "$MARKER"
}
if [ ! -f "$MARKER" ]; then
    write_marker installing || fail preflight 10 unwritable-prefix "mkdir -p $PREFIX"
fi

# run_logged DESCRIBE CMD ARGS...: run with stdin closed, output to terminal
# and log; return the command's status.
run_logged() {
    say "+ $*"
    rcfile=$PREFIX/.rc.$$
    {
        if "$@" 2>&1 </dev/null; then echo 0 >"$rcfile"; else echo $? >"$rcfile"; fi
    } | tee -a "$LOG"
    rc=$(cat "$rcfile" 2>/dev/null || echo 1)
    rm -f "$rcfile"
    return "$rc"
}

stamped() { [ -f "$STAMPS/$1" ]; }
# stamp STAGE CODE: record that STAGE finished (printf, because a failed
# redirection on the `:` special builtin would end the shell silently).
stamp() { printf '' >"$STAMPS/$1" || fail "$1" "$2" stamp-failed "$RESUME"; }

# ----------------------------------------------------------------- build

if stamped build; then
    stage_banner 2 "build: already done"
else
    STAGE=build
    stage_banner 2 build
    set -- --prefix "$PREFIX/python"
    if [ -n "$JOBS" ]; then set -- "$@" --jobs "$JOBS"; fi
    if [ "$WITHOUT_WORKBENCH" = 1 ]; then set -- "$@" --without-workbench; fi
    if ! (cd "$FORK_DIR" && run_logged "$BUILD_CMD" "$@"); then
        say "The build failed; see $LOG. Rerunning the same command resumes."
        fail build 20 build-failed "$RESUME"
    fi
    stamp build 20
fi

# --------------------------------------------------------------- install

if stamped install; then
    stage_banner 3 "install: already done"
else
    STAGE=install
    stage_banner 3 install
    OPHIS_INSTALL_PYTHON_PREFIX=$PREFIX/python
    export OPHIS_INSTALL_PYTHON_PREFIX
    if ! (cd "$FORK_DIR" && run_logged $MAKE_CMD install); then
        fail install 30 make-install-failed "$RESUME"
    fi
    if [ ! -x "$PREFIX/python/bin/python3.14" ]; then
        say "make install did not produce $PREFIX/python/bin/python3.14"
        fail install 30 make-install-failed "$RESUME"
    fi
    mkdir -p "$PREFIX/bin" \
        && rm -f "$PREFIX/bin/ophis" "$PREFIX/bin/ophis-uninstall" \
        && ln -s "$PREFIX/python/bin/python3.14" "$PREFIX/bin/ophis" \
        || fail install 30 bin-setup-failed "$RESUME"
    if ! cp "$FORK_DIR/Tools/ophis/uninstall.sh" "$PREFIX/bin/ophis-uninstall" \
        || ! chmod 755 "$PREFIX/bin/ophis-uninstall"; then
        fail install 30 uninstaller-copy-failed "$RESUME"
    fi
    write_marker complete || fail install 30 marker-write-failed "$RESUME"
    stamp install 30
fi

OPHIS=$PREFIX/bin/ophis

# ----------------------------------------------------------------- model

MODEL_STATE=skipped
if stamped model; then
    stage_banner 4 "model: already done"
    MODEL_STATE=installed
elif [ -n "$MODEL_SKIPPED" ]; then
    stage_banner 4 "model: skipped ($MODEL_SKIPPED)"
else
    STAGE=model
    stage_banner 4 model
    if [ -n "$MODEL_FILE" ]; then
        set -- -m ophis.setup --from "$MODEL_FILE" --link
    elif [ "$FORCE_MODEL" = 1 ]; then
        set -- -m ophis.setup "$DEFAULT_MODEL"
    else
        set -- -m ophis.setup
    fi
    if ! run_logged "$OPHIS" "$@"; then
        if [ -n "$MODEL_FILE" ]; then
            say "The model file was not accepted; the lines above say why."
            fail model 40 model-file-rejected "$OPHIS -m ophis.setup --from $MODEL_FILE --link"
        fi
        say "The model step failed; rerunning the same command resumes (a download continues where it stopped)."
        fail model 40 model-download-failed "$RESUME"
    fi
    rm -f "$STAMPS/verify" || :   # a new model must be run by verify
    stamp model 40
    MODEL_STATE=installed
fi

# ---------------------------------------------------------------- verify

if stamped verify; then
    stage_banner 5 "verify: already done"
else
    STAGE=verify
    stage_banner 5 verify
    if ! run_logged "$OPHIS" -m ophis.doctor --json; then
        fail verify 50 doctor-failed "$OPHIS -m ophis.doctor"
    fi
    if [ "$MODEL_STATE" = installed ]; then
        if ! run_logged "$OPHIS" -m ophis.doctor --run; then
            fail verify 50 doctor-failed "$OPHIS -m ophis.doctor --run"
        fi
    fi
    if command -v uv >/dev/null 2>&1; then
        uvdir=$(mktemp -d "$PREFIX/.uvcheck.XXXXXX") \
            || fail verify 50 uv-check-failed "$OPHIS -m ophis.doctor"
        if run_logged env UV_CACHE_DIR="$uvdir/cache" UV_NO_CONFIG=1 \
                uv venv --python "$OPHIS" "$uvdir/venv" \
            && run_logged "$uvdir/venv/bin/python" -c 'import ophis'; then
            rm -rf "$uvdir"
        else
            rm -rf "$uvdir"
            fail verify 50 uv-venv-failed "uv venv --python $OPHIS $(dirname -- "$PREFIX")/ophis-venv"
        fi
    fi
    stamp verify 50
fi

# ---------------------------------------------------------------- report

STAGE=report
stage_banner 6 report
PATH_LINE="export PATH=\"$PREFIX/bin:\$PATH\" $TAG"
if [ "$ADD_TO_PATH" = 1 ]; then
    target=$SHELL_TARGET
    if [ -f "$target" ] && grep -q -x -F -e "$PATH_LINE" "$target"; then
        say "PATH line already in $target"
    else
        if {
            if [ -s "$target" ] && [ -n "$(tail -c 1 "$target")" ]; then
                printf '\n'
            fi
            printf '%s\n' "$PATH_LINE"
        } >>"$target"; then
            say "added to $target: $PATH_LINE"
        else
            fail report 60 shell-file-unwritable "touch $target"
        fi
    fi
else
    say "to put ophis on your PATH, add this line to your shell file:"
    say "  export PATH=\"$PREFIX/bin:\$PATH\""
fi
if [ "$MODEL_STATE" = skipped ]; then
    say "no model installed; run: $OPHIS -m ophis.setup   (or rerun with --force-model)"
fi
say "to remove everything: $PREFIX/bin/ophis-uninstall --yes"
say "OPHIS-INSTALL OK prefix=$PREFIX version=$VERSION model=$MODEL_STATE"
