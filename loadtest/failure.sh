#!/usr/bin/env bash
# Failure runs against the Compose stack. Each run sends steady traffic to the `mock` alias
# (providers mock, then mock-b) for 30 s and breaks one thing 10 s in, then counts what the
# clients saw and checks the usage rows.
# COMPOSE_PROJECT_NAME, COMPOSE_FILE and the port variables of docker-compose.yml point it at another stack.
# Usage: loadtest/failure.sh [provider_killed|provider_hang|redis_down|postgres_down ...]
set -euo pipefail
cd "$(dirname "$0")/.."

RUNS=${*:-"provider_killed provider_hang redis_down postgres_down"}
RATE=${RATE:-50}
MAX_VUS=${MAX_VUS:-1000}
GATEWAY=localhost:${GATEWAY_PORT:-8100}
MOCK=localhost:${MOCK_PORT:-9100}
MOCK_B=localhost:${MOCK_B_PORT:-9101}
OUT=loadtest/results/failure-$(date +%Y%m%d-%H%M%S).jsonl
mkdir -p loadtest/results

psql_gateway() {
  docker compose exec -T postgres psql -U gateway -d gateway -tAc "$1"
}

wait_for() {
  for _ in $(seq 60); do curl -fsS --max-time 2 "$@" >/dev/null 2>&1 && return; sleep 1; done
  echo "gave up waiting for $*" >&2; exit 1
}

# Bring everything back and restart the gateway, so breaker and fallback-limiter state
# (kept in process memory) does not carry over from the previous run.
reset_stack() {
  docker compose up -d >/dev/null 2>&1
  docker compose restart gateway >/dev/null 2>&1
  wait_for "$GATEWAY/ready"
  for mock in "$MOCK" "$MOCK_B"; do wait_for -X POST "$mock/_mock/reset"; done
  sleep 6
}

break_it() {
  case "$1" in
    provider_killed) docker compose kill mock >/dev/null ;;
    provider_hang) curl -fsS -X POST "$MOCK/_mock/behaviour" \
        -H 'Content-Type: application/json' -d '{"hang": true}' >/dev/null ;;
    redis_down) docker compose stop redis >/dev/null ;;
    postgres_down) docker compose stop postgres >/dev/null ;;
    *) echo "unknown run: $1" >&2; return 1 ;;
  esac
}

for run in $RUNS; do
  case "$run" in provider_killed|provider_hang|redis_down|postgres_down) ;; *)
    echo "unknown run: $run" >&2; exit 1 ;; esac
done

break_pid=""
cleanup() {
  [[ -n $break_pid ]] && kill "$break_pid" 2>/dev/null
  docker compose up -d >/dev/null 2>&1
}
trap cleanup EXIT

reset_stack
KEY=$(docker compose exec -T gateway python -m scripts.seed_key --name "failure-$(date +%s)" \
  --rpm 10000000 --tpm 1000000000 --daily 2000000000 | tail -1)

for run in $RUNS; do
  reset_stack
  since=$(psql_gateway "select now()")
  ( sleep 10; break_it "$run"; echo "broke $run at $(date +%T)" >&2 ) &
  break_pid=$!
  result=$(k6 run --quiet -e TARGET=gateway -e RATE="$RATE" -e MAX_VUS="$MAX_VUS" \
    -e DURATION=30s -e GATEWAY_KEY="$KEY" -e GATEWAY_URL="http://$GATEWAY" loadtest/chat.js | tail -1)
  wait "$break_pid"
  break_pid=""
  reset_stack
  sleep 3
  rows=$(psql_gateway "select json_build_object('rows', coalesce(sum(n), 0),
      'by_provider_status', coalesce(json_object_agg(k, n), '{}'::json)) from (select coalesce(provider, 'none') || ':' || status as k,
      count(*) as n from usage_records where created_at >= '$since' group by 1) t")
  echo "{\"run\": \"$run\", \"clients\": $result, \"usage\": $rows}" | tee -a "$OUT"
done

echo "results in $OUT"
