#!/usr/bin/env bash
# Runs schema.sql, the guarantee checks and the contention test in a throwaway PostgreSQL container.
# No network, no published port, nothing left behind.
set -euo pipefail
export MSYS_NO_PATHCONV=1   # keep Git Bash on Windows from rewriting container paths
cd "$(dirname "$0")"
c="nexus-schema-check-$$"
trap 'docker rm -fv "$c" >/dev/null 2>&1' EXIT
docker run -d --name "$c" --network none --memory 1g --tmpfs /var/lib/postgresql \
  -e POSTGRES_HOST_AUTH_METHOD=trust postgres:18.7-alpine >/dev/null
q() { docker exec -i "$c" psql -U postgres -v ON_ERROR_STOP=1 -qAt "$@"; }
# During initialization the server listens on its socket only, so TCP means it is really ready.
for _ in $(seq 60); do docker exec "$c" pg_isready -q -h 127.0.0.1 && break; sleep 0.5; done
docker exec "$c" mkdir /tmp/v
tar cf - schema.sql schema_checks.sql contention_setup.sql contention.pgbench | docker exec -i "$c" tar xf - -C /tmp/v
# Roles belong to the server, not to a database, so create them before the parallel part.
q -c 'CREATE ROLE nexus_api LOGIN NOBYPASSRLS' -c 'CREATE ROLE nexus_system LOGIN BYPASSRLS' \
  -c 'CREATE DATABASE checks' -c 'CREATE DATABASE contention'

guarantees() {
  q -d checks -f /tmp/v/schema.sql >/dev/null
  q -d checks -f /tmp/v/schema_checks.sql 2>&1 | sed 's/^.*NOTICE:  //' | grep -v '^$'
}
contention() {
  q -d contention -f /tmp/v/schema.sql -f /tmp/v/contention_setup.sql >/dev/null
  docker exec "$c" pgbench -U postgres -n -c 32 -j 4 -t 400 -f /tmp/v/contention.pgbench contention 2>&1 |
    grep -E 'actually processed|number of failed|latency average'
  # independent checks on the final ledger
  q -d contention <<'SQL'
SELECT 'outcome ' || result || ': ' || count(*) FROM outcome GROUP BY result;
SELECT 'GPUs held twice: ' || count(*) FROM (SELECT gpu_id FROM nexus.allocation_gpus
  WHERE released_at IS NULL GROUP BY gpu_id HAVING count(*) > 1) x;
SELECT 'nodes that differ from the ledger: ' || count(*) FROM nexus.nodes n WHERE cpu_allocated_millis <>
  (SELECT coalesce(sum(cpu_millis),0) FROM nexus.allocations a WHERE a.node_id = n.id AND state <> 'RELEASED');
SQL
}
out=$(mktemp); contention >"$out" 2>&1 & p=$!     # separate databases, so both can run at once
r=0; guarantees || r=1; wait $p || r=1; cat "$out"
grep -q 'GPUs held twice: 0' "$out" && grep -q 'differ from the ledger: 0' "$out" || r=1
rm -f "$out"; exit $r
