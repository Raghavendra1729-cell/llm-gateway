#!/usr/bin/env bash
# Load test against the Compose stack: for each rate, hit the mock directly, then the gateway
# in front of it, then read the gateway's own added time (gateway_ms) from the usage rows.
# Usage: loadtest/run.sh [rates] [duration]     e.g. loadtest/run.sh "50 100 200" 30s
set -euo pipefail
cd "$(dirname "$0")/.."

RATES=${1:-"50 100 200 400"}
DURATION=${2:-30s}
MOCK_LATENCY_MS=${MOCK_LATENCY_MS:-20}
OUT=loadtest/results/$(date +%Y%m%d-%H%M%S).jsonl
mkdir -p loadtest/results

psql_gateway() {
  docker compose exec -T postgres psql -U gateway -d gateway -tAc "$1"
}

curl -fsS localhost:8100/ready >/dev/null || { echo "gateway is not ready: docker compose up -d"; exit 1; }
for port in 9100 9101; do
  curl -fsS -X POST "localhost:$port/_mock/reset" >/dev/null
  curl -fsS -X POST "localhost:$port/_mock/behaviour" -H 'Content-Type: application/json' \
    -d "{\"latency_ms\": $MOCK_LATENCY_MS}" >/dev/null
done

KEY=$(docker compose exec -T gateway python -m scripts.seed_key --name "loadtest-$(date +%s)" \
  --rpm 10000000 --tpm 1000000000 --daily 2000000000 | tail -1)

for rate in $RATES; do
  [[ $rate =~ ^[0-9]+$ ]] || { echo "rate must be a number: $rate"; exit 1; }
  k6 run --quiet -e TARGET=direct -e RATE="$rate" -e DURATION="$DURATION" \
    loadtest/chat.js | tail -1 | tee -a "$OUT"
  since=$(psql_gateway "select now()")
  k6 run --quiet -e TARGET=gateway -e RATE="$rate" -e DURATION="$DURATION" \
    -e GATEWAY_KEY="$KEY" loadtest/chat.js | tail -1 | tee -a "$OUT"
  sleep 2
  psql_gateway "select json_build_object('target', 'gateway_ms', 'rate', $rate,
      'rows', count(*),
      'p50_ms', percentile_cont(0.5) within group (order by gateway_ms),
      'p99_ms', percentile_cont(0.99) within group (order by gateway_ms))
    from usage_records where created_at >= '$since'" | tee -a "$OUT"
done

echo "results in $OUT"
