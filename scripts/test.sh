#!/bin/sh
# Lint and test the Python code in Docker, in parallel. Run from the repository root.
cd "$(dirname "$0")/.." || exit 1
export MSYS_NO_PATHCONV=1
root=$(pwd -W 2>/dev/null || pwd)
docker build -q -f deploy/docker/test.Dockerfile -t dps-test:local . >/dev/null || exit 1
run() { docker run --rm -v "$root:/w:ro" "$@"; }
# A throw-away database for the backend tests, kept in memory
net=dps-test-$$
docker network create $net >/dev/null
db=$(docker run -d --rm --network $net --network-alias test-db --tmpfs /var/lib/postgresql/data \
  -e POSTGRES_PASSWORD=test -e POSTGRES_DB=test postgres:16-alpine -c fsync=off)
trap 'docker stop -t 1 $db >/dev/null; docker network rm $net >/dev/null' EXIT
until docker exec $db pg_isready -q -h 127.0.0.1 -U postgres -d test; do sleep 1; done
out=$(mktemp -d)
run dps-test:local sh -c "ruff check --no-cache . && ruff format --no-cache --check ." >"$out/lint" 2>&1 & a=$!
api=""
for part in api platform assets flow projects; do # each file has its own database, so they can run together
  docker exec $db createdb -h 127.0.0.1 -U postgres "$part"
  run --network $net -e PYTHONPATH=backend:backend/tests \
    -e DPS_TEST_DATABASE_URL="postgresql+psycopg://postgres:test@test-db/$part" \
    dps-test:local pytest -p no:cacheprovider "backend/tests/test_$part.py" >"$out/api-$part" 2>&1 &
  api="$api $!"
done
run -e PYTHONPATH=hub-ui/gateway dps-test:local pytest -p no:cacheprovider hub-ui/gateway/tests >"$out/hub" 2>&1 & c=$!
status=0
for job in $a $api $c; do wait "$job" || status=1; done
cat "$out/lint" "$out"/api-* "$out/hub"
rm -r "$out"
exit $status
