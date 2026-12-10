#!/bin/sh
# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# LICENSE file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
# Ophis bootstrap: fetch the release source, then run its installer.
#
#   curl -fsSL https://raw.githubusercontent.com/BorealisAI/ophis/ophis-0.7.0/Tools/ophis/bootstrap.sh | sh
#   curl -fsSL https://raw.githubusercontent.com/BorealisAI/ophis/ophis-0.7.0/Tools/ophis/bootstrap.sh | sh -s -- --no-model
#
# Clones https://github.com/BorealisAI/ophis at tag ophis-0.7.0 (shallow) into
# PREFIX/src, unless a checkout is already there, then runs
# PREFIX/src/Tools/ophis/install.sh with the same arguments.  PREFIX is the
# value of --prefix if one is given, else $OPHIS_HOME, else ~/.ophis.
# Nothing is written outside PREFIX; nothing is asked.  A machine that is not
# macOS on Apple silicon is refused before anything is cloned.  A failure here
# ends with the installer's own failure line, at stage preflight (exit 10).
#
# The whole script is one function called on the last line, so a download
# cut short runs nothing.

main() {
    unset CDPATH
    tag=ophis-0.7.0
    repo=https://github.com/BorealisAI/ophis
    retry='curl -fsSL https://raw.githubusercontent.com/BorealisAI/ophis/ophis-0.7.0/Tools/ophis/bootstrap.sh | sh -s --'

    fail() {  # fail REASON FIX
        printf 'OPHIS-INSTALL FAILED stage=preflight reason=%s fix="%s"\n' "$1" "$2"
        exit 10
    }

    prefix=${OPHIS_HOME:-}
    [ -n "$prefix" ] || prefix=${HOME:-}/.ophis
    expect_value=0
    for arg in "$@"; do
        if [ "$expect_value" = 1 ]; then
            prefix=$arg
            expect_value=0
            continue
        fi
        case $arg in
            --prefix) expect_value=1 ;;
            --prefix=*) prefix=${arg#--prefix=} ;;
        esac
    done
    case $prefix in
        /*) ;;
        *) prefix=$PWD/$prefix ;;
    esac
    while :; do
        case $prefix in
            ?*/) prefix=${prefix%/} ;;
            *) break ;;
        esac
    done

    # The same rules as the installer's preflight, checked before anything
    # is written.
    case $prefix in
        *[!A-Za-z0-9/._+@-]*)
            fail unsafe-prefix "$retry --prefix \$HOME/.ophis" ;;
    esac
    if [ "$prefix" = / ] || [ "$prefix" = "${HOME:-/}" ]; then
        fail unsafe-prefix "$retry --prefix \$HOME/.ophis"
    fi
    if [ -e "$prefix" ] || [ -L "$prefix" ]; then
        if [ ! -d "$prefix" ]; then
            fail not-an-ophis-directory "$retry --prefix \$HOME/.ophis"
        fi
        if [ ! -f "$prefix/.ophis-install" ]; then
            contents=$(ls -A "$prefix")
            if [ -n "$contents" ] && [ "$contents" != src ]; then
                fail not-an-ophis-directory "$retry --prefix \$HOME/.ophis"
            fi
        fi
    fi

    # The installer's own platform check, made before the clone: a checkout
    # left on a machine that can never install would have no install record,
    # so the uninstaller would not remove it.
    if [ "$(uname -s 2>/dev/null)" != Darwin ] || [ "$(uname -m 2>/dev/null)" != arm64 ]; then
        fail not-apple-silicon "use a Mac with an Apple silicon chip"
    fi

    src=$prefix/src
    if [ -e "$src" ] || [ -L "$src" ]; then
        printf 'using the existing checkout in %s\n' "$src"
    else
        command -v git >/dev/null 2>&1 || fail missing-tools "xcode-select --install"
        printf 'fetching Ophis %s into %s\n' "$tag" "$src"
        mkdir -p "$prefix" || fail unwritable-prefix "mkdir -p $prefix"
        if ! git clone --depth 1 --branch "$tag" "$repo" "$src" </dev/null; then
            fail clone-failed "git clone --depth 1 --branch $tag $repo $src"
        fi
    fi
    if [ ! -f "$src/Tools/ophis/install.sh" ]; then
        # Only a git checkout (a clone cut short) is ours to remove; any other
        # src belongs to someone else, so the install goes elsewhere.
        if [ -e "$src/.git" ]; then
            fail incomplete-checkout "rm -rf $src"
        fi
        fail not-an-ophis-directory "$retry --prefix \$HOME/ophis"
    fi
    exec sh "$src/Tools/ophis/install.sh" "$@"
}

main "$@"
