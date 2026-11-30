#!/usr/bin/env bash
# Run game tests inside the game's container, from a copy of this working
# tree. Nothing is written to the folder the running game loads its code
# from.
#
#   scripts/try_tests.sh <container> <test label> [<test label> ...]
#   scripts/try_tests.sh <container> world.tests.test_foo
#   scripts/try_tests.sh <container> world.tests.test_foo.TestFoo.test_bar
#
# Every argument after the container is a dotted test label, and nothing
# else is passed on. With no label the whole suite would run, and an option
# can end the run green with no test run at all (`-v` makes the launcher
# print its version and stop).
#
# Why a copy (#3957): much of the game imports inside functions, so a module
# nobody has needed since the last reload is read from disk the first time
# the running game needs it. A changed file in the live folder, even for the
# minute a test run takes, can be loaded into the running game, and stays
# loaded until the next reload.
#
# What is copied is the working tree this is run from, as it stands: the
# tracked files as they are on disk, and new files git does not ignore. So
# the run is a clean install, like the one a pull request gets
# (DEVELOPMENT_GUIDE.md, Tests on a pull request): default settings, an
# in-memory test database, no secret_settings.py and no live data.
#
# The copy is /tmp/try-tests inside the container. One run at a time: a
# second run refuses to start while the copy is there. When the run ends,
# however it ends, whatever it left going in the copy is stopped first and
# the copy is removed after. A run killed too hard to tidy up leaves the
# copy; the message of the next run says what to do.

set -euo pipefail

COPY=/tmp/try-tests
# Seconds before the runner is stopped from inside the container. A run cut
# off from outside (a shell timeout) would otherwise leave it running there.
CAP="${TRY_TESTS_CAP:-540}"

usage() {
    echo "usage: $0 <container> <test label> [<test label> ...]" >&2
    echo "Every argument after the container must be a dotted test label," >&2
    echo "such as world.tests.test_foo. Options are not passed on, and the" >&2
    echo "whole suite runs on the pull request, not here." >&2
    exit 2
}

[ "$#" -ge 2 ] || usage
container="$1"
shift

label='^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)+$'
for arg in "$@"; do
    [[ "$arg" =~ $label ]] || usage
done

cd "$(git rev-parse --show-toplevel)"

if ! docker exec "$container" true; then
    echo "Cannot run a command in the container '$container'." >&2
    exit 3
fi
if ! docker exec "$container" mkdir "$COPY" 2> /dev/null; then
    echo "$COPY is already in the container: another run is going, or one" >&2
    echo "was killed before it could tidy up (its runner stops by itself" >&2
    echo "at its cap, $CAP seconds unless it was given another). When no" >&2
    echo "run is going, remove it and start again:" >&2
    echo "    docker exec $container rm -rf $COPY" >&2
    exit 3
fi

# The copy is also the guard against a second run, so it must not go while
# anything of this run is alive: stop every process whose working folder is
# in the copy, and only then remove it.
cleanup() {
    docker exec "$container" sh -c '
        in_copy() {
            for proc in /proc/[0-9]*; do
                case "$(readlink "$proc/cwd" 2> /dev/null)" in
                    "$0" | "$0"/*) echo "${proc#/proc/}" ;;
                esac
            done
        }
        tries=0
        while pids="$(in_copy)" && [ -n "$pids" ] && [ "$tries" -lt 20 ]; do
            if [ "$tries" -lt 10 ]; then
                kill $pids 2> /dev/null
            else
                kill -9 $pids 2> /dev/null
            fi
            tries=$((tries + 1))
            sleep 1
        done
        if [ -n "$(in_copy)" ]; then
            echo "A process is still running in $0. The copy is left there." >&2
            exit 1
        fi
        rm -rf "$0"' "$COPY"
}
trap cleanup EXIT

# Tracked files and new files, as they are on disk. A tracked file deleted
# in the working tree is left out.
git ls-files -co --exclude-standard -z \
    | while IFS= read -r -d '' path; do
        if [ -e "$path" ] || [ -L "$path" ]; then
            printf '%s\0' "$path"
        fi
    done \
    | COPYFILE_DISABLE=1 tar --no-xattrs --null -T - -cf - \
    | docker exec -i "$container" tar -xf - -C "$COPY"

# The site's templates ask for hashed static file names, which exist only
# once the files have been collected (the pull request checks do the same).
docker exec -w "$COPY" "$container" \
    sh -c 'mkdir -p server/logs && evennia collectstatic --noinput > /dev/null'

docker exec -w "$COPY" "$container" \
    timeout "$CAP" evennia test --settings settings.py "$@"
