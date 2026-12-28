#!/usr/bin/env bash
# Starts the gateway behind the real Caddyfile as a throwaway Compose project and checks what Caddy does for a
# visitor: a request sent while the gateway is away waits for it, and the page files are compressed and may be kept.
# Needs Docker and an image of the gateway:
#   docker build -t gateway:obs-test . && tests/deploy/caddy.sh
# shellcheck disable=SC2317,SC2329  # the small check functions are called through check()
set -euo pipefail
cd "$(dirname "$0")/../.."

export COMPOSE_PROJECT_NAME=gwcaddy CADDY_PORT=18481 PROMETHEUS_PORT=18491
export TEST_IMAGE=${TEST_IMAGE:-gateway:obs-test}
SITE=http://localhost:$CADDY_PORT
FAILED=0

compose() {
  docker compose -f docker-compose.yml -f docker-compose.monitoring.yml -f tests/monitoring/compose.test.yml "$@"
}
trap 'compose down -v >/dev/null 2>&1' EXIT

check() { # description, then a command that must succeed
  local what=$1
  shift
  if "$@"; then echo "ok:   $what"; else echo "FAIL: $what" >&2; FAILED=1; fi
}
status() { curl -s -o /dev/null -w '%{http_code}' "$@" || true; }
headers() { curl -s -o /dev/null -D - -H 'Accept-Encoding: gzip' "$@" | tr -d '\r'; }
has() { grep -qi -- "$2" <<<"$1"; }
has_not() { ! has "$@"; }
rows() { # client request id
  compose exec -T postgres psql -U gateway -d gateway -tAc "select count(*) from usage_records where client_request_id = '$1'"
}

start() { compose up -d --no-build --no-deps "$@" 2>/dev/null; } # --no-deps: the mocks are not needed
compose up -d --quiet-pull --wait postgres redis 2>/dev/null
start gateway caddy
check "the gateway answers through Caddy" [ "$(status --retry 20 --retry-delay 1 --retry-all-errors "$SITE/health")" = 200 ]
key=$(compose exec -T gateway python -m scripts.seed_key --name test --rpm 100 --tpm 1000000 --daily 1000000 | tail -n1)
chat=("$SITE/v1/chat/completions" -H "Authorization: Bearer $key" -H 'Content-Type: application/json')
question='"model":"demo-fast","max_tokens":5,"messages":[{"role":"user","content":"hi"}]'

echo "-- page files"
script=$(curl -s "$SITE/dashboard/" | grep -oE '/dashboard/assets/[^"]+\.js' | head -n1)
got=$(headers "$SITE$script")
check "the script of the page is compressed" has "$got" '^content-encoding: gzip'
check "a browser may keep it for a year" has "$got" '^cache-control: public, max-age=31536000, immutable'
got=$(headers "$SITE/dashboard/assets/gone.js")
check "a file that does not exist is a 404" has "$got" '^HTTP/1.1 404'
check "and nobody keeps that answer" has_not "$got" '^cache-control'
check "the page itself is asked for again every time" has "$(headers "$SITE/dashboard/")" '^cache-control: no-cache'
got=$(headers "${chat[@]}" -d "{\"stream\":true,$question}")
check "an answer comes as an event stream" has "$got" '^content-type: text/event-stream'
check "and never waits in a compressor" has_not "$got" '^content-encoding'

echo "-- the gateway is away for 3 seconds, as in a deploy"
compose stop gateway 2>/dev/null
(sleep 3 && start gateway) &
status "${chat[@]}" -H 'X-Request-Id: sent-while-away' -d "{$question}" >/dev/null &
check "a request sent in that time waits and gets its answer" [ "$(status "$SITE/health")" = 200 ]
wait
sleep 2 # usage rows are written in the background
check "a question sent in that time ran exactly once" [ "$(rows sent-while-away)" = 1 ]

exit "$FAILED"
