#!/usr/bin/env bash
# Bring the live checkout to the merged master, as the last step before a
# reload, and wait until the game's container sees the merged files.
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
# with the same file read inside the container, and returns only when every
# one agrees. The container's working folder is the live folder, as for
# every `docker exec <container> evennia ...` in AGENTS.md.
#
# It only ever moves the live checkout forward, and never discards anything:
# it stops if the checkout holds a change that is not in git, or a commit
# master does not have.

set -euo pipefail

# Seconds to wait for the container to see the merged files.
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

paths="$(git -C "$live" -c core.quotepath=off diff --no-renames --name-only "$old" "$new")"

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

echo "Live checkout ${old:0:8} -> ${new:0:8}. What changes:"
git -C "$live" -c core.quotepath=off diff --no-renames --name-status "$old" "$new"

git -C "$live" merge --ff-only --quiet "$new"

want="$(host_view)"
waited=0
until [ "$(container_view)" = "$want" ]; do
    waited=$((waited + 1))
    if [ "$waited" -ge "$WAIT" ]; then
        echo "After $WAIT seconds the container still does not read the" >&2
        echo "merged files. DO NOT RELOAD: the game would start on old" >&2
        echo "files. The live checkout is at ${new:0:8}; the game is running" >&2
        echo "${old:0:8}. To put the checkout back:" >&2
        echo "    git -C $live reset --hard $old" >&2
        exit 4
    fi
    sleep 1
done

echo "The container reads master (${new:0:8}). Send the reload now."
