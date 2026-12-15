#!/usr/bin/env bash
# Seeds the Medplum test database once per snapshot and saves it as the image ergo-pg-seeded:<parent12>,
# so every run starts from an identical, freshly seeded database.
#
# Usage: sandbox/seed_db.sh <parent12>
set -euo pipefail

short=${1:?parent12, as printed by build_snapshot.sh}
here=$(cd "$(dirname "$0")" && pwd)
src="$here/build/$short/src"
name="ergo-seed-$short"

cleanup() { docker rm -f "$name-pg" "$name-redis" >/dev/null 2>&1 || true; }
trap cleanup EXIT
cleanup

# PGDATA outside the image's declared volume, so docker commit captures the data.
docker run -d --name "$name-pg" \
  -e POSTGRES_DB=medplum -e POSTGRES_USER=medplum -e POSTGRES_PASSWORD=medplum -e PGDATA=/pgdata \
  postgres:18 >/dev/null

until docker logs "$name-pg" 2>&1 | grep -q 'PostgreSQL init process complete'; do sleep 1; done
until docker exec "$name-pg" pg_isready -U medplum -h 127.0.0.1 >/dev/null 2>&1; do sleep 1; done
echo "postgres ready"

docker exec -i "$name-pg" psql -v ON_ERROR_STOP=1 -U medplum -d medplum < "$src/postgres/init_test.sql"

docker run -d --name "$name-redis" --network "container:$name-pg" redis:7 redis-server --requirepass medplum >/dev/null

start=$(date +%s)
docker run --rm --network "container:$name-pg" -w /workspace/packages/server "ergo-medplum:$short" \
  npx vitest run --config vite.seed.config.ts --testTimeout=400000
echo "seed test took $(( $(date +%s) - start ))s"

docker stop "$name-pg" >/dev/null
docker commit "$name-pg" "ergo-pg-seeded:$short" >/dev/null
echo "saved ergo-pg-seeded:$short"
