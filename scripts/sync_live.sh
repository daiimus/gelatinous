#!/usr/bin/env bash
# Bring the live checkout to the merged master, as the last step before a
# reload, and wait until the game's container reads the merged files.
#
#   scripts/sync_live.sh <live dir> <container>
#
# When to run it (#3957): only when the reload is about to be sent, with the
# go for that reload already given. Much of the game imports inside
# functions, so a module nobody has needed since the last reload is read from
# disk the first time the running game needs it. Merged files that sit in
# the live folder while a reload waits can be loaded into the old process,
# which then runs a mix of old and new code. Until this is run, the live
# checkout stays on the commit the game was last reloaded on. A merge that
# needs no reload (documents, tests) needs no run of this either: it reaches
# the live folder with the next reload.
#
# The wait: a file changed on the host can read as its old content inside
# the container for some seconds. A reload sent in that time starts the game
# on old files. So this compares the hash of each changed file on the host
# with the same file read inside the container, and goes on only when every
# one agrees. It then removes the compiled copy of each changed Python file,
# because Python trusts a compiled copy by the time and size of its source,
# not by its content: the reload compiles from the source just compared.
# The container's working folder is the live folder, as for every
# `docker exec <container> evennia ...` in AGENTS.md.
#
# It ends one of two ways. Either the container reads master, and the reload
# is sent at once; or it could not show that (or was stopped part-way), the
# checkout is put back where it was, and nothing is reloaded.
#
# It only moves the checkout forward and discards nothing. It stops before
# changing anything if `git status` shows a change in the checkout, if the
# checkout holds a commit master does not have, or if the move would
# overwrite a file git ignores (by default git overwrites those silently).

set -euo pipefail

# Seconds to wait for the container to read the merged files.
WAIT="${SYNC_LIVE_WAIT:-60}"

if [ "$#" -ne 2 ]; then
    echo "usage: $0 <live dir> <container>" >&2
    exit 2
fi
live="$1"
container="$2"

if [ -n "$(git -C "$live" status --porcelain)" ]; then
    echo "The live checkout holds changes that are not in git. Nothing was" >&2
    echo "changed. Look at them first:" >&2
    git -C "$live" status --short >&2
    exit 3
fi

git -C "$live" fetch origin --quiet
old="$(git -C "$live" rev-parse HEAD)"
new="$(git -C "$live" rev-parse origin/master)"

if [ "$old" = "$new" ]; then
    echo "The live checkout is already at master (${new:0:8}). Nothing to do."
    exit 0
fi
if ! git -C "$live" merge-base --is-ancestor "$old" "$new"; then
    echo "The live checkout (${old:0:8}) holds commits that master" >&2
    echo "(${new:0:8}) does not have. Nothing was changed." >&2
    exit 3
fi

# The changed paths, one to a line, exactly as they are on disk (-z keeps
# git from quoting them). A name with a line break in it cannot be handled
# that way, and is refused.
changed() {
    git -C "$live" diff --no-renames --name-only -z "$@" "$old" "$new"
}
paths="$(changed | tr '\0' '\n')"
files="$(changed | tr -cd '\0' | wc -c | tr -d ' ')"
lines=0
if [ -n "$paths" ]; then
    lines="$(printf '%s\n' "$paths" | wc -l | tr -d ' ')"
fi
if [ "$files" != "$lines" ]; then
    echo "A changed file has a line break in its name. Nothing was changed." >&2
    exit 3
fi

sha256() {
    if command -v sha256sum > /dev/null 2>&1; then
        sha256sum
    else
        shasum -a 256
    fi | cut -d' ' -f1
}

# One line for each changed file: its hash, or "absent" for a file the merge
# removed. Once as the host reads the live folder, once as the container does.
host_view() {
    printf '%s\n' "$paths" | while IFS= read -r path; do
        if [ -f "$live/$path" ]; then
            printf '%s  %s\n' "$(sha256 < "$live/$path")" "$path"
        else
            printf 'absent  %s\n' "$path"
        fi
    done
}
container_view() {
    printf '%s\n' "$paths" | docker exec -i "$container" sh -c '
        while IFS= read -r path; do
            if [ -f "$path" ]; then
                printf "%s  %s\n" "$(sha256sum < "$path" | cut -d" " -f1)" "$path"
            else
                printf "absent  %s\n" "$path"
            fi
        done'
}
drop_compiled() {
    printf '%s\n' "$paths" | docker exec -i "$container" sh -c '
        while IFS= read -r path; do
            case "$path" in
                *.py)
                    dir="$(dirname "$path")"
                    base="$(basename "$path" .py)"
                    rm -f "$dir/__pycache__/$base".*.pyc
                    ;;
            esac
        done'
}

# From the move until the container is shown to read master, any way out of
# this script (a failed step, a signal, a shell timeout) puts the checkout
# back where it was.
moved=no
finish() {
    status=$?
    set +e
    if [ "$moved" = yes ]; then
        echo "DO NOT RELOAD: the game would start on old files." >&2
        if git -C "$live" reset --hard --quiet "$old"; then
            echo "The live checkout was put back to ${old:0:8}, the commit the" >&2
            echo "game is running. Nothing was reloaded." >&2
        else
            echo "The live checkout could NOT be put back: it is at ${new:0:8}" >&2
            echo "and the game is running ${old:0:8}. Put it back by hand:" >&2
            echo "    git -C $live reset --hard $old" >&2
        fi
        [ "$status" -ne 0 ] || status=4
    fi
    exit "$status"
}
trap finish EXIT

echo "Live checkout ${old:0:8} -> ${new:0:8}. What changes:"
git -C "$live" -c core.quotepath=off diff --no-renames --name-status "$old" "$new"

moved=yes
if ! git -C "$live" merge --ff-only --no-overwrite-ignore --quiet "$new"; then
    moved=no
    echo "git would not move the live checkout forward (above). Nothing was" >&2
    echo "changed." >&2
    exit 3
fi

want="$(host_view)"
waited=0
until [ "$(container_view)" = "$want" ]; do
    waited=$((waited + 1))
    if [ "$waited" -ge "$WAIT" ]; then
        echo "After $WAIT seconds the container still does not read the merged files." >&2
        exit 4
    fi
    sleep 1
done

if ! drop_compiled; then
    echo "The compiled copies of the changed files could not be removed." >&2
    exit 4
fi

moved=no
echo "The container reads master (${new:0:8}). Send the reload now."
