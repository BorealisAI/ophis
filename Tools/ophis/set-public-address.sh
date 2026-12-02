#!/bin/sh
# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
# Put the real public address into the files that carry the placeholder.
#
#   set-public-address.sh [--root DIR] OWNER [REPO]
#
# Until the project has a public home, the site, the top-level README, the
# reference page, the tooling README and the two Ophis workflows say `OWNER` where the GitHub account goes:
#
#   https://github.com/OWNER/ophis       https://OWNER.github.io/ophis
#   https://github.com/OWNER/EXAMPLES
#
# This replaces `OWNER` in the forms `github.com/OWNER/` and `OWNER.github.io`
# with the given account name.  With REPO it also renames the repository, in
# `github.com/<owner>/ophis` and `<owner>.github.io/ophis`.  The name of the
# example repository keeps its name, and the word "ophis" is
# changed nowhere else.
#
# It prints the files it changed, one per line, and changes nothing when
# there is nothing to change, so a second run with the same arguments prints
# nothing and exits 0.  OWNER and REPO may contain only A-Za-z0-9._- ; anything
# else is refused (exit 2) before any file is touched.
#
# --root DIR works on a copy of the tree (the tests do); the default is the fork
# root, found from this script's own location.

set -eu

usage() {
    printf 'usage: set-public-address.sh [--root DIR] OWNER [REPO]\n' >&2
    exit 2
}

root=
if [ $# -ge 1 ] && [ "$1" = --root ]; then
    [ $# -ge 2 ] || usage
    root=$2
    shift 2
fi
[ $# -ge 1 ] && [ $# -le 2 ] || usage

owner=$1
repo=${2:-}

valid() {
    case $1 in
        '' | *[!A-Za-z0-9._-]*) return 1 ;;
    esac
    return 0
}

valid "$owner" || { printf 'set-public-address: bad OWNER %s (allowed: A-Za-z0-9._-)\n' "$owner" >&2; exit 2; }
if [ -n "$repo" ]; then
    valid "$repo" || { printf 'set-public-address: bad REPO %s (allowed: A-Za-z0-9._-)\n' "$repo" >&2; exit 2; }
fi

if [ -z "$root" ]; then
    root=$(cd -- "$(dirname -- "$0")/../.." && pwd -P)
fi
[ -d "$root" ] || { printf 'set-public-address: no such directory: %s\n' "$root" >&2; exit 2; }

# Dots in OWNER are literal in the replacement text but must be escaped in a
# pattern.  The repository name is replaced only when it ends there: a following
# letter, digit, `_` or `-` (as in `ophis-x`), or a dot and then one of
# those (as in `ophis.py`), means it is another name; `.git` and a final dot
# do end it.
owner_re=$(printf '%s' "$owner" | sed 's/\./\\./g')
rewrite() {
    sed -E -e "s#github\.com/OWNER/#github.com/$owner/#g" \
           -e "s#OWNER\.github\.io#$owner.github.io#g" \
           ${repo:+-e "s#(github\.com/$owner_re/)ophis(\.git|\.?[^A-Za-z0-9_.-]|\.?\$)#\1$repo\2#g"} \
           ${repo:+-e "s#($owner_re\.github\.io/)ophis(\.git|\.?[^A-Za-z0-9_.-]|\.?\$)#\1$repo\2#g"} \
           "$1"
}

# One work file, outside the tree, reused for every file and removed on exit or
# interrupt.
tmp=$(mktemp "${TMPDIR:-/tmp}/set-public-address.XXXXXX")
trap 'rm -f -- "$tmp"' EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

process() {
    file=$1
    [ -f "$file" ] && [ ! -L "$file" ] || return 0
    if rewrite "$file" >"$tmp" && ! cmp -s "$file" "$tmp"; then
        cat "$tmp" >"$file"          # keeps the file's mode and owner
        printf '%s\n' "${file#"$root"/}"
    fi
}

for f in "$root"/site/* \
         "$root/README.rst" \
         "$root/Doc/using/ophis.rst" \
         "$root/Tools/ophis/README.md" \
         "$root/.github/workflows/ophis-install.yml" \
         "$root/.github/workflows/ophis-pages.yml"; do
    process "$f"
done
exit 0
