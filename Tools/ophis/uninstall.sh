#!/bin/sh
# Remove an Ophis installation made by install.sh.
#
#   uninstall.sh [--prefix DIR] [--dry-run] [--yes] [--keep-model] [--purge]
#                [--shell-file FILE]
#
# This script deletes a directory, so it refuses whenever anything is in doubt:
# the directory must exist, must not be "/" or the home directory (or contain
# it), must not contain whitespace, and must hold the `.ophis-install` marker.
# Refusals print `OPHIS-UNINSTALL REFUSED reason=<short>` and exit 2; nothing
# has been changed when they do.  Success ends with `OPHIS-UNINSTALL OK
# prefix=<dir>`.
#
# The prefix is removed with `rm -rf`, which unlinks symbolic links and never
# follows them: a model linked in from elsewhere loses its link, not its file.
# The whole script is one function called on the last line, so deleting the
# copy of it inside the prefix cannot disturb the run.

set -eu

TAG='# added by ophis-install'
MARKER='.ophis-install'

refuse() {
    printf 'OPHIS-UNINSTALL REFUSED reason=%s\n' "$1"
    exit 2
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

# Print $1 without the lines that end with the tag.  Every other byte is kept,
# including a missing final newline.
strip_tagged() {
    while :; do
        if IFS= read -r line; then
            newline=1
        else
            [ -n "$line" ] || break
            newline=0
        fi
        case $line in
            *"$TAG") continue ;;
        esac
        if [ "$newline" = 1 ]; then
            printf '%s\n' "$line"
        else
            printf '%s' "$line"
        fi
    done <"$1"
}

# Remove the tagged PATH line from shell file $1, via a temporary file beside it.
clean_shell_file() {
    target=$1
    if [ -L "$target" ]; then
        link=$(readlink "$target")
        case $link in
            /*) target=$link ;;
            *) target=$(dirname -- "$target")/$link ;;
        esac
    fi
    [ -f "$target" ] || return 0
    grep -q -e "$TAG\$" "$target" || return 0
    tmp=$target.ophis-uninstall.$$
    cp -p -- "$target" "$tmp"          # same permissions as the original
    if strip_tagged "$target" >"$tmp"; then
        mv -f -- "$tmp" "$target"
    else
        rm -f -- "$tmp"
        return 1
    fi
}

# Print the *.gguf files (and their .verified records) directly in $1.
# `-L` is never used: a link is a file here, and is listed as itself.
model_files() {
    for f in "$1"/*.gguf; do
        if [ -e "$f" ] || [ -L "$f" ]; then
            printf '%s\n' "$f"
            if [ -e "$f.verified" ] || [ -L "$f.verified" ]; then
                printf '%s\n' "$f.verified"
            fi
        fi
    done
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
            --shell-file)
                [ $# -ge 2 ] || refuse bad-usage
                shell_file=$2
                shift 2 ;;
            --dry-run) dry_run=1; shift ;;
            --yes) yes=1; shift ;;
            --keep-model) keep_model=1; shift ;;
            --purge) purge=1; shift ;;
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
            prefix=$(physical_dir "$self_dir/..") || refuse unsafe-prefix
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
    real_models_dir=$(physical_dir "$models" || true)
    case $real_models_dir in
        "$prefix"/*) ;;
        *) real_models_dir= ;;
    esac
    if [ -n "$real_models_dir" ]; then
        for f in "$models"/*.gguf; do
            if [ -L "$f" ]; then
                linked="$linked$f
"
            elif [ -f "$f" ]; then
                real_models="$real_models$f
"
            fi
        done
    fi

    kept_dir=$prefix-models-kept
    if [ "$keep_model" = 1 ] && [ -n "$real_models" ]; then
        [ ! -L "$kept_dir" ] || refuse keep-conflict
        printf '%s' "$real_models" | while IFS= read -r f; do
            if [ -e "$kept_dir/$(basename -- "$f")" ] ||
               [ -L "$kept_dir/$(basename -- "$f")" ]; then
                exit 1
            fi
        done || refuse keep-conflict
    fi

    # Model directories outside the prefix; only --purge touches them.
    outside=
    add_outside() {
        [ -d "$1" ] || return 0
        dir=$(physical_dir "$1") || return 0
        case $dir in
            "$prefix" | "$prefix"/*) return 0 ;;
        esac
        [ -n "$(model_files "$dir")" ] || return 0
        case "
$outside" in
            *"
$dir
"*) return 0 ;;
        esac
        outside="$outside$dir
"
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

    # The plan.
    if [ "$dry_run" = 1 ]; then
        printf 'Dry run: nothing will be removed.\n'
    fi
    printf 'Will remove: %s\n' "$prefix"
    if [ -n "$linked" ]; then
        printf 'Linked models (the link goes, the file it points to stays):\n'
        printf '%s' "$linked" | while IFS= read -r f; do
            printf '  %s -> %s\n' "$f" "$(readlink "$f")"
        done
    fi
    if [ -n "$real_models" ]; then
        if [ "$keep_model" = 1 ]; then
            printf 'Models moved to %s first:\n' "$kept_dir"
        else
            printf 'Models inside the prefix, removed with it (use --keep-model to save them):\n'
        fi
        printf '%s' "$real_models" | while IFS= read -r f; do
            printf '  %s\n' "$f"
        done
    fi
    if [ -f "$shell_file" ] && grep -q -e "$TAG\$" "$shell_file"; then
        printf 'Will remove the line tagged "%s" from: %s\n' "$TAG" "$shell_file"
    fi
    if [ -n "$outside" ]; then
        if [ "$purge" = 1 ]; then
            printf 'Will remove the .gguf files (and their .verified records) from:\n'
        else
            printf 'Models outside the prefix, kept (use --purge to remove them):\n'
        fi
        printf '%s' "$outside" | while IFS= read -r d; do
            printf '  %s\n' "$d"
        done
    fi
    printf 'Virtual environments made from %s/python will stop working.\n' "$prefix"

    if [ "$dry_run" = 1 ]; then
        printf 'OPHIS-UNINSTALL OK prefix=%s\n' "$prefix"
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
    if [ "$keep_model" = 1 ] && [ -n "$real_models" ]; then
        mkdir -p -- "$kept_dir"
        printf '%s' "$real_models" | while IFS= read -r f; do
            mv -- "$f" "$kept_dir/"
        done
        printf 'Kept models in: %s\n' "$kept_dir"
    fi

    clean_shell_file "$shell_file"

    cd /
    case $prefix in
        "" | / | *[[:space:]]*) refuse unsafe-prefix ;;
    esac
    rm -rf -- "$prefix"

    if [ "$purge" = 1 ] && [ -n "$outside" ]; then
        printf '%s' "$outside" | while IFS= read -r d; do
            model_files "$d" | while IFS= read -r f; do
                rm -f -- "$f"
            done
        done
    fi

    printf 'OPHIS-UNINSTALL OK prefix=%s\n' "$prefix"
}

main "$@"
exit
