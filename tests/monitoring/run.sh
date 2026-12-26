#!/usr/bin/env bash
# Starts the real Caddy, Grafana, Prometheus, Loki and Alloy as a throwaway Compose project and checks:
# the public dashboard works through Caddy, everything else in Grafana does not, and logs arrive in
# Loki with only the three labels. Needs Docker and an image of the gateway:
#   docker build -t gateway:obs-test . && tests/monitoring/run.sh
# KEEP=1 leaves the project running to look at it.
set -euo pipefail
cd "$(dirname "$0")/../.."

export COMPOSE_PROJECT_NAME=gwobs CADDY_PORT=18480 GRAFANA_PORT=18431 PROMETHEUS_PORT=18490
export GRAFANA_ADMIN_PASSWORD=test-only-password LOG_PROJECTS=gwobs METRICS_TOKEN=
export ADMIN_KEY=test-only-admin-key-0123456789abcdef
export TEST_IMAGE=${TEST_IMAGE:-gateway:obs-test}
SITE=http://localhost:$CADDY_PORT
GRAFANA=http://localhost:$GRAFANA_PORT/grafana
FAILED=0

files=(-f docker-compose.yml -f docker-compose.monitoring.yml -f tests/monitoring/compose.test.yml)
compose() { docker compose "${files[@]}" "$@"; }
# shellcheck disable=SC2329 # the trap calls it
finish() { if [[ -z ${KEEP:-} ]]; then compose down -v --remove-orphans >/dev/null 2>&1; fi; }
trap finish EXIT

ok() { echo "ok:   $*"; }
bad() { echo "FAIL: $*" >&2; FAILED=1; }
status() { curl -s -o /dev/null -w '%{http_code}' --path-as-is "$@"; }
want() { # expected status, description, curl arguments
  local expected=$1 what=$2 got
  shift 2
  got=$(status "$@")
  if [[ $got == "$expected" ]]; then ok "$got $what"; else bad "$what gave $got, wanted $expected"; fi
}
grafana_api() { curl -s -u "admin:$GRAFANA_ADMIN_PASSWORD" "$GRAFANA$1"; }

for f in metrics_token diablo_token; do
  # The files are ignored by git. Existing ones stay as they are.
  [[ -e monitoring/$f ]] || touch "monitoring/$f"
done
compose up -d --no-build --quiet-pull gateway caddy prometheus grafana loki alloy \
  blackbox-exporter fixtures
scripts/public_dashboard.py --without-diablo
scripts/public_dashboard.py # again, with Diablo's panels: it must update and not fail
page=$(sed -n 's/^ACCESS_TOKEN = "\(.*\)"/\1/p' scripts/public_dashboard.py)
data=/grafana/api/public/dashboards/$page
json=(-H 'Content-Type: application/json' -d '{"intervalMs":60000,"maxDataPoints":1500}')

# Some requests, so the gateway has numbers of its own.
key=$(compose exec -T gateway python -m scripts.seed_key --name test --rpm 600 --tpm 1000000 --daily 10000000 | tail -n1)
ask() {
  curl -s -o /dev/null "$SITE/v1/chat/completions" -H "Authorization: Bearer $key" -H 'Content-Type: application/json' \
    -d '{"model":"demo-failover","max_tokens":5,"messages":[{"role":"user","content":"hi"}]}'
}
ask

echo "-- open through Caddy"
want 200 "the page" "$SITE/grafana/public-dashboards/$page"
want 302 "/grafana leads to it" "$SITE/grafana"
want 200 "its description" "$SITE$data"
want 200 "a panel query" "${json[@]}" "$SITE$data/panels/7/query"
asset=$(curl -s "$SITE/grafana/public-dashboards/$page" | grep -oE 'public/build/[^"]+\.js' | head -n1)
want 200 "a script of the page ($asset)" "$SITE/grafana/$asset"
want 200 "the gateway itself" "$SITE/health"

echo "-- closed through Caddy"
for path in / /login /api/health /api/org /api/user /api/datasources /api/search /api/admin/settings /api/snapshots \
  /explore /dashboards /d/overview /d/logs /metrics /api/dashboards/uid/overview /api/live/ws /apis /swagger \
  /api/datasources/proxy/uid/prometheus/api/v1/query /public-dashboards/00000000000000000000000000000000 \
  "/api/public/dashboards/$page/annotations" "/public/../api/datasources" "/public/%2e%2e/api/datasources" \
  "/public/..%2fapi/datasources" "/public/..%2fapi/org" "/public/../login" "/public/%2e%2e/api/health" \
  "/public/%252e%252e/api/health" "/public/nothing.js" "/public//../api/org" "/public-dashboards/$page/../../login"; do
  want 404 "GET $path" "$SITE/grafana$path"
  want 404 "GET $path with the admin login" -u "admin:$GRAFANA_ADMIN_PASSWORD" "$SITE/grafana$path"
done
want 404 "POST /api/ds/query" "${json[@]}" "$SITE/grafana/api/ds/query"
want 404 "POST /login" "${json[@]}" "$SITE/grafana/login"
want 404 "POST a query of a panel id that is not a number" "${json[@]}" "$SITE$data/panels/x/query"
want 404 "GET //grafana/login" "$SITE//grafana/login"
want 404 "POST a query of a panel that does not exist" "${json[@]}" "$SITE$data/panels/9999/query"
want 404 "POST a query of another dashboard" "${json[@]}" "$SITE/grafana/api/public/dashboards/00000000000000000000000000000000/panels/2/query"
want 404 "POST to change the shared dashboard" "${json[@]}" "$SITE/grafana/api/dashboards/uid/overview/public-dashboards"
want 404 "/metrics of the gateway" "$SITE/metrics"

echo "-- what a visitor can read"
description=$(curl -s "$SITE$data")
html=$(curl -s "$SITE/grafana/public-dashboards/$page")
if grep -qE '"expr"|prometheus:9090|loki:3100' <<<"$description"; then bad "the description shows a query or an internal address"; else ok "no query and no internal address in the description"; fi
# Grafana itself puts the address of the Prometheus data source into the page and has no switch for it.
# It is the service name from this public repository, and nobody outside the server can reach it.
found=$(grep -oE '[a-z-]+:(9090|3100|3000|5432|6379|12345|9093|8100)\b' <<<"$html" | sort -u | xargs)
if [[ $found == prometheus:9090 ]]; then ok "the only internal address in the page is $found"; else bad "internal addresses in the page: $found"; fi
if grep -q '"buildInfo":{"hideVersion":[a-z]*,"version":""' <<<"$html"; then ok "the Grafana version is hidden"; else bad "the page names the Grafana version"; fi

echo "-- every panel has data"
# Prometheus needs a few scrapes, 15 s apart, before a rate or an increase exists.
last_values() { jq -c '[.results[].frames[]?.data.values[1]? | select(length > 0) | last | select(. != null)]' <<<"$1"; }
for _ in $(seq 50); do
  ask
  # 102 needs two scrapes, 12 needs a full minute of them.
  tools=$(curl -s "${json[@]}" "$SITE$data/panels/102/query")
  server=$(curl -s "${json[@]}" "$SITE$data/panels/12/query")
  if [[ $(last_values "$tools") != "[]" && $(last_values "$server") == *,*,* ]]; then break; fi
  sleep 3
done
for id in $(jq '.panels[] | select(.type != "text") | .id' monitoring/grafana/public/overview.json); do
  answer=$(curl -s "${json[@]}" "$SITE$data/panels/$id/query")
  # 5 needs a certificate, and there is none on plain http.
  if jq -e '[.results[] | select(.error)] | length == 0' <<<"$answer" >/dev/null && { [[ $id == 5 ]] || [[ $(last_values "$answer") != "[]" ]]; }; then
    ok "panel $id: $(last_values "$answer")"
  else
    bad "panel $id: $(cut -c1-300 <<<"$answer")"
  fi
  if grep -qE 'executedQueryString":"[^"]' <<<"$answer"; then bad "panel $id shows its query"; fi
  # Key names and prefixes, request ids, addresses with a port or an IP, container ids.
  if grep -oE 'gw_[A-Za-z0-9]+|req_[a-z0-9]+|"(instance|id|name|image|user)":"[^"]+"|([0-9]{1,3}\.){3}[0-9]{1,3}|[a-z-]+:[0-9]{4,5}|[0-9a-f]{12,}' <<<"$(jq -c '[.results[].frames[]?.schema.fields[]? | {name, labels, config}]' <<<"$answer")" |
    grep -vE '^"name":"(Time|Value)"$'; then bad "panel $id shows more than it should"; fi
done
# A visitor may not choose the time range: asking for a year must give the dashboard's own day.
year=$(curl -s -H 'Content-Type: application/json' -d '{"intervalMs":60000,"maxDataPoints":100,"timeRange":{"from":"now-1y","to":"now"}}' "$SITE$data/panels/11/query")
hours=$(jq '[.results[].frames[]?.data.values[0]? | (last - first) / 3600000] | max | floor' <<<"$year")
if [[ $hours -le 24 ]]; then ok "the time range stays within 24 h ($hours h of data)"; else bad "a visitor got $hours h of data"; fi

echo "-- dashboards and logs inside"
for uid in logs slo llm-gateway host-containers; do
  title=$(grafana_api "/api/dashboards/uid/$uid" | jq -r '.dashboard.title // empty')
  if [[ -n $title ]]; then ok "dashboard: $title"; else bad "dashboard $uid is not there"; fi
done
compose exec -T gateway python -c "import sys; open('/proc/1/fd/1','w').write('{\"level\": \"ERROR\", \"msg\": \"made by the test\", \"request_id\": \"req_obstest0001\"}\n')"
loki() { # path, then name=value parameters
  local path=$1 args=()
  shift
  for p in "$@"; do args+=(--data-urlencode "$p"); done
  curl -s -G -u "admin:$GRAFANA_ADMIN_PASSWORD" "$GRAFANA/api/datasources/proxy/uid/loki/loki/api/v1/$path" ${args[@]+"${args[@]}"}
}
found=0
for _ in $(seq 20); do
  found=$(loki query_range 'query={service="gateway",level="error"} |= "req_obstest0001" | json | request_id="req_obstest0001"' | jq '[.data.result[]?.values[]?] | length' || echo 0)
  if [[ $found -ge 1 ]]; then break; fi
  sleep 2
done
if [[ $found -ge 1 ]]; then ok "the line with the request id is in Loki as level=error"; else bad "the line did not arrive in Loki"; fi
# The queries of the Logs dashboard, with its variables filled in.
for id in $(jq '.panels[].id' monitoring/grafana/dashboards/logs.json); do
  # shellcheck disable=SC2016 # these are Grafana variables
  query=$(jq -r ".panels[] | select(.id == $id) | .targets[0].expr" monitoring/grafana/dashboards/logs.json |
    sed -e 's/\$project/.+/; s/\$service/.+/; s/\$__auto/1m/; s/\$request_id/req_obstest0001/g')
  lines=$(loki query_range "query=$query" | jq '[.data.result[]?.values[]?] | length' || echo 0)
  if [[ $lines -ge 1 ]]; then ok "logs panel $id: $lines"; else bad "logs panel $id found nothing: $query"; fi
done
labels=$(loki labels | jq -rc '.data | map(select(startswith("__") | not)) | sort | join(",")')
if [[ $labels == level,project,service ]]; then ok "labels: $labels"; else bad "labels are: $labels"; fi
echo "      lines by service and level: $(loki query 'query=sum by (service, level) (count_over_time({project="gwobs"}[10m]))' | jq -c '[.data.result[] | "\(.metric.service) \(.metric.level) \(.value[1])"]')"

for _ in $(seq 20); do
  up=$(curl -s "http://localhost:$PROMETHEUS_PORT/api/v1/query?query=up" | jq -r '.data.result[] | select(.metric.job == "loki" or .metric.job == "alloy") | "\(.metric.job)=\(.value[1])"' | sort | xargs)
  if [[ $up == "alloy=1 loki=1" ]]; then break; fi
  sleep 2
done
if [[ $up == "alloy=1 loki=1" ]]; then ok "Prometheus scrapes both: $up"; else bad "scrape state: $up"; fi
docker stats --no-stream --format '      {{.Name}} {{.MemUsage}}' | grep gwobs || true
exit "$FAILED"
