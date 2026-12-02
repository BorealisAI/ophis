#!/bin/sh
# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
# Remove an Ophis installation made by install.sh.
#
#   uninstall.sh [--prefix DIR] [--dry-run] [--yes] [--keep-model] [--purge]
#                [--shell-file FILE] [--help]
#
# This script deletes a directory, so it refuses whenever anything is in doubt:
# the directory must exist, must not be "/" or the home directory (or contain
# it), must not contain whitespace, and must hold the `.ophis-install` marker.
# Refusals print `OPHIS-UNINSTALL REFUSED reason=<short>` and exit 2; nothing
# has been changed when they do.  Success ends with `OPHIS-UNINSTALL OK
# prefix=<dir>`, and --dry-run with `OPHIS-UNINSTALL DRY-RUN prefix=<dir>`.  A
# step that fails once removal has begun ends the run with `OPHIS-UNINSTALL
# FAILED reason=<short>` and exit 1; what was done before it stays done.
#
# From the shell file, only the tagged PATH line of this prefix goes: the one
# naming "<prefix>/bin:" in the spelling the prefix was given or in its
# physical one.
#
# The prefix is removed with `rm -rf`, which unlinks symbolic links and never
# follows them: a model linked in from elsewhere loses its link, not its file.
# The whole script is one function called on the last line, so deleting the
# copy of it inside the prefix cannot disturb the run.

set -eu
unset CDPATH

TAG='# added by ophis-install'
MARKER='.ophis-install'

refuse() {
    printf 'OPHIS-UNINSTALL REFUSED reason=%s\n' "$1"
    exit 2
}

failed() {
    printf 'OPHIS-UNINSTALL FAILED reason=%s\n' "$1"
    exit 1
}

# True if $1 is a regular file with a line `state=installing` or
# `state=complete`.
has_marker() {
    [ -f "$1" ] && [ ! -L "$1" ] || return 1
    grep -q -x -e 'state=installing' -e 'state=complete' "$1"
}

has_space() {
    case $1 in
        *[[:space:]]*) return 0 ;;
    esac
    return 1
}

# Print the physical path of existing directory $1, or fail.
physical_dir() {
    (cd -- "$1" 2>/dev/null && pwd -P)
}

# True if line $1 is this prefix's PATH line: it ends with the tag and names
# "<prefix>/bin:" in the given spelling ($given) or the physical one ($prefix).
is_our_line() {
    case $1 in
        *"\"$given/bin:"*"$TAG" | *"\"$prefix/bin:"*"$TAG") return 0 ;;
    esac
    return 1
}

# True if file $1 holds this prefix's PATH line.
has_our_line() {
    [ -f "$1" ] || return 1
    while :; do
        if IFS= read -r line; then :; else [ -n "$line" ] || break; fi
        if is_our_line "$line"; then return 0; fi
    done <"$1"
    return 1
}

# Print $1 without this prefix's PATH line.  Every other byte is kept,
# including a missing final newline.
strip_tagged() {
    while :; do
        if IFS= read -r line; then
            newline=1
        else
            [ -n "$line" ] || break
            newline=0
        fi
        if is_our_line "$line"; then continue; fi
        if [ "$newline" = 1 ]; then
            printf '%s\n' "$line"
        else
            printf '%s' "$line"
        fi
    done <"$1"
}

# Remove this prefix's PATH line from shell file $1, via a temporary file
# beside it.  Returns non-zero, leaving the file as it was, if that fails.
clean_shell_file() {
    target=$1
    if [ -L "$target" ]; then
        link=$(readlink "$target")
        case $link in
            /*) target=$link ;;
            *) target=$(dirname -- "$target")/$link ;;
        esac
    fi
    has_our_line "$target" || return 0
    tmp=$(mktemp "$target.XXXXXX" 2>/dev/null) || return 1   # unpredictable name, same directory
    # cp -p first, for the same permissions as the original.
    if cp -p -- "$target" "$tmp" && strip_tagged "$target" >"$tmp" \
        && mv -f -- "$tmp" "$target"; then
        return 0
    fi
    rm -f -- "$tmp"
    return 1
}

# For the models directory $1 outside the prefix: say what --purge would do
# with each *.gguf, or (with $2 = remove) do it.  A model is Ophis's own, and
# so removable, only when its verification record (the file's name plus
# ".verified", as Lib/ophis/models.py writes it) sits beside it; the directory
# may be shared with other tools.  Paths are globbed here and used here, never
# passed through a list, so a file name can contain anything.  With remove,
# returns non-zero if a removal fails.
outside_models() {
    for f in "$1"/*.gguf; do
        [ -e "$f" ] || [ -L "$f" ] || continue
        if [ ! -f "$f" ]; then
            if [ "$2" != remove ]; then
                printf '  %s (not removed (not a file))\n' "$f"
            fi
        elif [ -f "$f.verified" ]; then
            if [ "$2" = remove ]; then
                rm -f -- "$f" "$f.verified" || return 1
            elif [ "$2" = purge ]; then
                printf '  %s (will be removed with its record)\n' "$f"
            else
                printf '  %s (kept; --purge removes it)\n' "$f"
            fi
        elif [ "$2" != remove ]; then
            printf '  %s (not removed (no Ophis record))\n' "$f"
        fi
    done
}

usage() {
    cat <<'EOF_USAGE'
usage: uninstall.sh [options]

Removes an Ophis installation made by install.sh.

  --prefix DIR          remove this installation (default: the one this script
                        sits in, else $OPHIS_HOME, else ~/.ophis)
  --dry-run             show what would be removed, change nothing
  --yes                 do not ask (needed when there is no terminal)
  --keep-model          move the model to <prefix>-models-kept first
  --purge               also remove Ophis's models kept outside the prefix
  --shell-file FILE     the shell file to clean (default: ~/.zshrc); only
                        the PATH line the installer added for this prefix goes
  --help                show this text

Ends with one of these lines:
  OPHIS-UNINSTALL OK prefix=<dir>
  OPHIS-UNINSTALL DRY-RUN prefix=<dir>       (--dry-run; nothing was changed)
  OPHIS-UNINSTALL REFUSED reason=<short>     (exit 2; nothing was changed)
  OPHIS-UNINSTALL FAILED reason=<short>      (exit 1; a step of the removal failed)
EOF_USAGE
}

main() {
    prefix=
    prefix_given=0
    dry_run=0
    yes=0
    keep_model=0
    purge=0
    shell_file=

    while [ $# -gt 0 ]; do
        case $1 in
            --prefix)
                [ $# -ge 2 ] || refuse bad-usage
                prefix=$2
                prefix_given=1
                shift 2 ;;
            --prefix=*)
                prefix=${1#--prefix=}
                prefix_given=1
                shift ;;
            --shell-file)
                [ $# -ge 2 ] || refuse bad-usage
                shell_file=$2
                shift 2 ;;
            --shell-file=*)
                shell_file=${1#--shell-file=}
                shift ;;
            --dry-run) dry_run=1; shift ;;
            --yes) yes=1; shift ;;
            --keep-model) keep_model=1; shift ;;
            --purge) purge=1; shift ;;
            --help | -h) usage; exit 0 ;;
            *) refuse bad-usage ;;
        esac
    done

    home=${HOME:-}

    # The default prefix: the parent of our own bin/ when installed as
    # <prefix>/bin/ophis-uninstall, else $OPHIS_HOME, else ~/.ophis.
    if [ "$prefix_given" = 0 ]; then
        self_dir=$(dirname -- "$0")
        if [ "$(basename -- "$0")" = ophis-uninstall ] &&
           [ "$(basename -- "$(physical_dir "$self_dir" || echo .)")" = bin ]; then
            # The spelling the installer saw, without resolving links.
            prefix=$(cd -- "$self_dir/.." 2>/dev/null && pwd) || refuse unsafe-prefix
        elif [ -n "${OPHIS_HOME:-}" ]; then
            prefix=$OPHIS_HOME
        elif [ -n "$home" ]; then
            prefix=$home/.ophis
        else
            refuse unsafe-prefix
        fi
    fi

    # Safety checks on the prefix, before anything else.
    [ -n "$prefix" ] || refuse unsafe-prefix
    has_space "$prefix" && refuse unsafe-prefix
    [ -d "$prefix" ] || refuse unsafe-prefix
    # The prefix as given (made absolute, trailing slashes dropped), the way
    # the installer wrote it into the PATH line.
    case $prefix in
        /*) given=$prefix ;;
        *) given=$PWD/$prefix ;;
    esac
    while :; do
        case $given in
            ?*/) given=${given%/} ;;
            *) break ;;
        esac
    done
    prefix=$(physical_dir "$prefix") || refuse unsafe-prefix
    [ -n "$prefix" ] || refuse unsafe-prefix
    has_space "$prefix" && refuse unsafe-prefix
    [ "$prefix" != / ] || refuse unsafe-prefix
    if [ -z "$home" ]; then
        refuse unsafe-prefix
    fi
    real_home=$(physical_dir "$home") || refuse unsafe-prefix
    case $real_home in
        "$prefix" | "$prefix"/*) refuse unsafe-prefix ;;   # home, or above it
    esac
    has_marker "$prefix/$MARKER" || refuse no-marker

    models=$prefix/python/share/ophis/models

    # Models inside the prefix: links (target stays) and real files.
    linked=
    real_models=
    # Only a models directory that really is inside the prefix is read: if the
    # directory (or a parent of it) is itself a link, its files are not ours.
    # Paths are globbed where they are used (never joined into a list), so a
    # file name may hold any character.
    real_models_dir=$(physical_dir "$models" || true)
    case $real_models_dir in
        "$prefix"/*) ;;
        *) real_models_dir= ;;
    esac

    kept_dir=$prefix-models-kept
    if [ "$keep_model" = 1 ] && [ -n "$real_models_dir" ]; then
        [ ! -L "$kept_dir" ] || refuse keep-conflict
        if [ -e "$kept_dir" ] && [ ! -d "$kept_dir" ]; then
            refuse keep-conflict
        fi
        for f in "$real_models_dir"/*.gguf; do
            [ -f "$f" ] && [ ! -L "$f" ] || continue
            if [ -e "$kept_dir/${f##*/}" ] || [ -L "$kept_dir/${f##*/}" ]; then
                refuse keep-conflict
            fi
        done
    fi

    # Model directories outside the prefix; only --purge touches them.  Made
    # absolute and physical here, before we leave the working directory.
    out_a=
    out_b=
    add_outside() {
        [ -d "$1" ] || return 0
        dir=$(physical_dir "$1") || return 0
        case $dir in
            "$prefix" | "$prefix"/*) return 0 ;;
        esac
        [ "$dir" != "$out_a" ] || return 0
        if [ -z "$out_a" ]; then out_a=$dir; else out_b=$dir; fi
    }
    if [ -n "${OPHIS_MODELS_DIR:-}" ]; then
        add_outside "$OPHIS_MODELS_DIR"
    fi
    if [ "$(uname -s)" = Darwin ]; then
        add_outside "$home/Library/Application Support/ophis/models"
    else
        add_outside "${XDG_DATA_HOME:-$home/.local/share}/ophis/models"
    fi

    shell_file=${shell_file:-$home/.zshrc}
    case $shell_file in
        /*) ;;
        *) shell_file=$PWD/$shell_file ;;
    esac

    # From here on every path is absolute: nothing can resolve against the
    # caller's working directory, and we are not standing inside the prefix.
    cd /

    # The plan.
    if [ "$dry_run" = 1 ]; then
        printf 'Dry run: nothing will be removed.\n'
    fi
    printf 'Will remove: %s\n' "$prefix"
    if [ -n "$real_models_dir" ]; then
        header=0
        for f in "$real_models_dir"/*.gguf; do
            [ -L "$f" ] || continue
            [ "$header" = 1 ] || printf 'Linked models (the link goes, the file it points to stays):\n'
            header=1
            printf '  %s -> %s\n' "$f" "$(readlink "$f")"
        done
        header=0
        for f in "$real_models_dir"/*.gguf; do
            [ -f "$f" ] && [ ! -L "$f" ] || continue
            if [ "$header" = 0 ]; then
                if [ "$keep_model" = 1 ]; then
                    printf 'Models moved to %s first:\n' "$kept_dir"
                else
                    printf 'Models inside the prefix, removed with it (use --keep-model to save them):\n'
                fi
            fi
            header=1
            printf '  %s\n' "$f"
        done
    fi
    if has_our_line "$shell_file"; then
        printf 'Will remove the PATH line tagged "%s" for this prefix from: %s\n' "$TAG" "$shell_file"
    fi
    mode=keep
    [ "$purge" = 0 ] || mode=purge
    for d in "$out_a" "$out_b"; do
        [ -n "$d" ] || continue
        printf 'Models outside the prefix, in %s:\n' "$d"
        outside_models "$d" "$mode"
    done
    printf 'Virtual environments made from %s/python will stop working.\n' "$prefix"

    if [ "$dry_run" = 1 ]; then
        printf 'OPHIS-UNINSTALL DRY-RUN prefix=%s\n' "$prefix"
        return 0
    fi

    if [ "$yes" = 0 ]; then
        [ -t 0 ] || refuse needs-yes
        printf 'Remove %s? [y/N] ' "$prefix"
        answer=
        read -r answer || answer=
        case $answer in
            y | Y | yes | YES | Yes) ;;
            *) refuse declined ;;
        esac
    fi

    # Act.  Models to keep move first; the prefix goes with one rm -rf, which
    # unlinks symbolic links instead of following them.
    if [ "$keep_model" = 1 ] && [ -n "$real_models_dir" ]; then
        moved=0
        for f in "$real_models_dir"/*.gguf; do
            [ -f "$f" ] && [ ! -L "$f" ] || continue
            if [ "$moved" = 0 ]; then
                mkdir -p -- "$kept_dir" || failed keep-model-failed
                moved=1
            fi
            mv -- "$f" "$kept_dir/" || failed keep-model-failed
        done
        if [ "$moved" = 1 ]; then
            printf 'Kept models in: %s\n' "$kept_dir"
        fi
    fi

    clean_shell_file "$shell_file" || failed shell-file-failed

    case $prefix in
        "" | / | *[[:space:]]*) refuse unsafe-prefix ;;
    esac
    rm -rf -- "$prefix" || failed remove-failed

    if [ "$purge" = 1 ]; then
        for d in "$out_a" "$out_b"; do
            [ -n "$d" ] || continue
            outside_models "$d" remove || failed purge-failed
        done
    fi

    printf 'OPHIS-UNINSTALL OK prefix=%s\n' "$prefix"
}

main "$@"
exit
