#!/bin/sh
# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# LICENSE file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
# Put the real public address into the files that carry the placeholder.
#
#   set-public-address.sh [--root DIR] [--from CURRENT] OWNER [REPO]
#
# Until the project has a public home, the top-level README, the reference
# page, the tooling README, the install guide, the bootstrap script and the
# Ophis workflow say `OWNER` where the GitHub account goes:
#
#   https://github.com/OWNER/ophis
#   https://raw.githubusercontent.com/OWNER/ophis
#
# This replaces `OWNER` in the forms `github.com/OWNER/` and
# `raw.githubusercontent.com/OWNER/` with the given account name.  With REPO it
# also renames the repository, in `github.com/<owner>/ophis` and
# `raw.githubusercontent.com/<owner>/ophis`.  The word "ophis" is changed
# nowhere else.
#
# --from CURRENT replaces the account CURRENT where the files already name one,
# in place of the placeholder: use it to move the tree from one account to
# another, or back to the placeholder (`--from CURRENT OWNER`).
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
    printf 'usage: set-public-address.sh [--root DIR] [--from CURRENT] OWNER [REPO]\n' >&2
    exit 2
}

root=
from=OWNER
while [ $# -ge 1 ]; do
    case $1 in
        --root) [ $# -ge 2 ] || usage; root=$2; shift 2 ;;
        --from) [ $# -ge 2 ] || usage; from=$2; shift 2 ;;
        *) break ;;
    esac
done
[ $# -ge 1 ] && [ $# -le 2 ] || usage

owner=$1
repo=${2:-}

valid() {
    case $1 in
        '' | *[!A-Za-z0-9._-]*) return 1 ;;
    esac
    return 0
}

valid "$from" || { printf 'set-public-address: bad --from %s (allowed: A-Za-z0-9._-)\n' "$from" >&2; exit 2; }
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
# letter, digit, `_` or `-` (as in `ophis-next`), or a dot and then one of
# those (as in `ophis.py`), means it is another name; `.git` and a final dot
# do end it.
owner_re=$(printf '%s' "$owner" | sed 's/\./\\./g')
from_re=$(printf '%s' "$from" | sed 's/\./\\./g')
rewrite() {
    sed -E -e "s#github\.com/$from_re/#github.com/$owner/#g" \
           -e "s#raw\.githubusercontent\.com/$from_re/#raw.githubusercontent.com/$owner/#g" \
           ${repo:+-e "s#(github\.com/$owner_re/)ophis(\.git|\.?[^A-Za-z0-9_.-]|\.?\$)#\1$repo\2#g"} \
           ${repo:+-e "s#(raw\.githubusercontent\.com/$owner_re/)ophis(\.git|\.?[^A-Za-z0-9_.-]|\.?\$)#\1$repo\2#g"} \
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

for f in "$root/README.rst" \
         "$root/Doc/using/ophis.rst" \
         "$root/Tools/ophis/README.md" \
         "$root/Tools/ophis/INSTALL.md" \
         "$root/Tools/ophis/bootstrap.sh" \
         "$root/.github/workflows/ophis-install.yml"; do
    process "$f"
done
exit 0
