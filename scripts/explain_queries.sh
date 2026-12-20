#!/usr/bin/env bash
# Run database/analytics_queries.sql against the seeded demo database and save the output (results + EXPLAIN ANALYZE)
# to reports/sql/explain_analyze.txt. Parameters cover the last 60 days.
set -euo pipefail
cd "$(dirname "$0")/.."
{
  echo "-- generated $(date -u +%Y-%m-%dT%H:%M:%SZ) on the seeded demo database (synthetic data)"
  sed -e "s/:start/(now() - interval '60 days')/g" -e "s/:end/now()/g" -e "s/:queue/NULL/g" database/analytics_queries.sql |
    docker compose exec -T postgres psql -U "${POSTGRES_USER:-resolveai}" -d "${POSTGRES_DB:-resolveai}" -X -q -P pager=off -c "SET enable_seqscan = on" -f -
} > reports/sql/explain_analyze.txt 2>&1
echo "wrote reports/sql/explain_analyze.txt"
