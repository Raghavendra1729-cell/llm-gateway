#!/usr/bin/env bash
# Two gateway images under the same load, in the order old, new, new, old, so that a slow drift of
# the laptop hits both. Postgres, Redis and the mock are the same containers for every turn.
# Each turn: fresh gateway container, 3 s of warm-up that is not counted, then each rate.
# It is its own Compose project on its own ports and removes itself at the end.
# Usage: loadtest/compare.sh <old image> <new image> [rates] [duration]
#        loadtest/compare.sh gateway:old gateway:new "400 600" 8s
set -euo pipefail
cd "$(dirname "$0")/.."

OLD=${1:?old image}
NEW=${2:?new image}
RATES=${3:-"400 600"}
DURATION=${4:-8s}
OUT=loadtest/results/compare-$(date +%Y%m%d-%H%M%S).jsonl

if command -v pmset >/dev/null && [[ $(pmset -g batt) != *"AC Power"* ]]; then
  echo "on battery: plug in first, the CPU runs slower and the numbers mean nothing" >&2
  exit 1
fi

export GATEWAY_PORT=18100 POSTGRES_PORT=15533 REDIS_PORT=16480 MOCK_PORT=19100 MOCK_B_PORT=19101
export BENCH_IMAGE=$OLD BENCH_MOCK_IMAGE=${BENCH_MOCK_IMAGE:-gateway-mock}
compose() { docker compose -p gwbench -f docker-compose.yml -f loadtest/compose.bench.yml "$@"; }
trap 'compose down -v >/dev/null 2>&1' EXIT

# CPU time the gateway container has used so far, in milliseconds.
# shellcheck disable=SC2016
cpu_ms() { compose exec -T gateway awk '/^usage_usec/ {print int($2 / 1000)}' /sys/fs/cgroup/cpu.stat; }
load_average() { uptime | sed 's/.*averages*: //; s/[ ,].*//'; }

k6_step() { # target rate duration
  k6 run --quiet -e TARGET="$1" -e RATE="$2" -e DURATION="$3" -e GATEWAY_KEY="${KEY:-}" \
    -e GATEWAY_URL="http://localhost:$GATEWAY_PORT" -e MOCK_URL="http://localhost:$MOCK_PORT" \
    -e GRACEFUL_STOP=5s loadtest/chat.js | tail -1
}

turn() { # label image
  local before after load refused result
  BENCH_IMAGE=$2 compose up -d --no-deps --force-recreate --wait gateway >/dev/null 2>&1
  KEY=$(compose exec -T gateway python -m scripts.seed_key --name "bench-$RANDOM$RANDOM" \
    --rpm 10000000 --tpm 1000000000 --daily 2000000000 | tail -1)
  k6_step gateway 100 3s >/dev/null
  for rate in $RATES; do
    load=$(load_average)
    before=$(cpu_ms)
    result=$(k6_step gateway "$rate" "$DURATION")
    after=$(cpu_ms)
    refused=$(curl -fsS "localhost:$GATEWAY_PORT/metrics" \
      | awk '/^gateway_refused_total/ {n += $2} END {print n + 0}')
    jq -c --arg build "$1" --argjson cpu "$((after - before))" --argjson load "$load" \
      --argjson refused "$refused" \
      '{build: $build} + . + {cpu_ms_per_request: ($cpu / ([.requests, 1] | max) * 100 | round / 100),
        refused_since_start: $refused, load_average_before: $load}' <<<"$result" | tee -a "$OUT"
  done
}

mkdir -p loadtest/results
jq -nc --arg old "$OLD $(docker image inspect -f '{{.Id}}' "$OLD")" \
  --arg new "$NEW $(docker image inspect -f '{{.Id}}' "$NEW")" --arg when "$(date -u +%FT%TZ)" \
  '{old: $old, new: $new, when: $when, power: "AC"}' | tee -a "$OUT"
compose up -d --wait postgres redis mock mock-b >/dev/null 2>&1
# The containers just started, and other programs may be running: wait up to 3 minutes for a calm machine.
for _ in $(seq 36); do
  awk -v load="$(load_average)" 'BEGIN {exit !(load < 4)}' && break
  sleep 5
done
echo "load average $(load_average)"
for rate in $RATES; do
  direct=$(k6_step direct "$rate" "$DURATION")
  jq -c '{build: "none"} + .' <<<"$direct" | tee -a "$OUT"
  if jq -e '.p99_ms > 60' <<<"$direct" >/dev/null; then
    echo "the mock alone is slow, so something else is using this machine: result thrown away" >&2
    rm "$OUT"
    exit 1
  fi
done
turn old "$OLD"
turn new "$NEW"
turn new "$NEW"
turn old "$OLD"
echo "results in $OUT"
