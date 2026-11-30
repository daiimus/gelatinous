#!/usr/bin/env bash
# Run game tests inside the game's container, from a copy of this working
# tree. Nothing is written to the folder the running game loads its code
# from.
#
#   scripts/try_tests.sh <container> <test label> [<test label> ...]
#   scripts/try_tests.sh <container> world.tests.test_foo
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
# The copy is /tmp/try-tests inside the container, and is removed when the
# run ends. One run at a time: a second run refuses to start while the copy
# is there.

set -euo pipefail

COPY=/tmp/try-tests
# Seconds before the runner is stopped from inside the container. A run cut
# off from outside (a shell timeout) would otherwise leave it running there.
CAP="${TRY_TESTS_CAP:-540}"

if [ "$#" -lt 2 ]; then
    echo "usage: $0 <container> <test label> [<test label> ...]" >&2
    echo "Name at least one test label: an empty list runs the whole suite." >&2
    exit 2
fi
container="$1"
shift

cd "$(git rev-parse --show-toplevel)"

if ! docker exec "$container" mkdir "$COPY"; then
    echo "$COPY is already in the container: another run is going, or one" >&2
    echo "was cut off (its runner stops by itself within $CAP seconds)." >&2
    echo "When no run is going, remove it and start again:" >&2
    echo "    docker exec $container rm -rf $COPY" >&2
    exit 3
fi
trap 'docker exec "$container" rm -rf "$COPY"' EXIT

# Tracked files and new files, as they are on disk. A tracked file deleted
# in the working tree is left out.
git ls-files -co --exclude-standard -z \
    | while IFS= read -r -d '' path; do
        if [ -e "$path" ] || [ -L "$path" ]; then
            printf '%s\0' "$path"
        fi
    done \
    | COPYFILE_DISABLE=1 tar --null -T - -cf - \
    | docker exec -i "$container" tar -xf - -C "$COPY"

# The site's templates ask for hashed static file names, which exist only
# once the files have been collected (the pull request checks do the same).
docker exec -w "$COPY" "$container" \
    sh -c 'mkdir -p server/logs && evennia collectstatic --noinput > /dev/null'

docker exec -w "$COPY" "$container" \
    timeout "$CAP" evennia test --settings settings.py "$@"
