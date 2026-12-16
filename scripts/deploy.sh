#!/usr/bin/env bash
# Deploy one commit on the VM. Run from anywhere inside the repo folder:
#   scripts/deploy.sh <commit> [--check-proxy]
# <commit> is a full or short sha that exists on origin.
# --check-proxy also asks Caddy on this machine for /health (200) and /metrics (404). It needs
# SITE_ADDRESS in .env to be a plain host name that resolves to a certificate, so leave it off
# for IP-only or test setups.
# The whole script sits in main() so that the checkout below can replace this file while it runs.
set -euo pipefail

BASE_FILES=(-f docker-compose.yml -f docker-compose.prod.yml)
FILES=()
COMPOSE_BIN=(docker compose)
CADDY_HASH=""
WAIT_SECONDS="${WAIT_SECONDS:-120}"

say() { printf '%s\n' "$*"; }
die() { printf 'deploy: %s\n' "$*" >&2; exit 1; }

compose() { "${COMPOSE_BIN[@]}" "${FILES[@]}" "$@"; }

# Reads one value from .env without sourcing it and without printing it.
env_get() {
  { grep -E "^$1=" .env || true; } | tail -n1 | cut -d= -f2- | sed -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'\$//"
}

file_hash() { { sha256sum "$1" 2>/dev/null || shasum -a 256 "$1"; } | cut -d' ' -f1; }

file_mode() { stat -c '%a' "$1" 2>/dev/null || stat -f '%Lp' "$1"; }

gateway_container() { compose ps -q gateway 2>/dev/null | head -n1 || true; }

# Healthy, running container -> prints its image tag. Anything else prints nothing.
running_tag() {
  local cid health image
  cid=$(gateway_container)
  [ -n "$cid" ] || return 0
  health=$(docker inspect -f '{{.State.Health.Status}}' "$cid" 2>/dev/null || true)
  [ "$health" = healthy ] || return 0
  image=$(docker inspect -f '{{.Config.Image}}' "$cid")
  printf '%s' "${image##*:}"
}

wait_healthy() {
  local deadline=$((SECONDS + WAIT_SECONDS)) cid state health
  while [ "$SECONDS" -lt "$deadline" ]; do
    cid=$(gateway_container)
    if [ -n "$cid" ]; then
      state=$(docker inspect -f '{{.State.Status}}' "$cid")
      health=$(docker inspect -f '{{.State.Health.Status}}' "$cid")
      [ "$health" = healthy ] && return 0
      case "$state" in
        exited | dead | restarting) say "gateway container is $state"; return 1 ;;
      esac
    fi
    sleep 2
  done
  say "gateway was not healthy after ${WAIT_SECONDS}s"
  return 1
}

# GET from inside the gateway container, because the prod file publishes no gateway port.
gateway_ok() {
  local path=$1
  for _ in 1 2 3 4 5; do
    if compose exec -T gateway python -c \
      "import sys, urllib.request as u; u.urlopen('http://localhost:8100' + sys.argv[1], timeout=5)" \
      "$path" >/dev/null 2>&1; then
      say "ok  $path"
      return 0
    fi
    sleep 2
  done
  say "FAIL $path"
  return 1
}

proxy_status() {
  curl -sk -o /dev/null -w '%{http_code}' --max-time 5 \
    --resolve "$SITE:$HTTPS_PORT:127.0.0.1" "https://$SITE:$HTTPS_PORT$1" || true
}

proxy_expect() {
  local path=$1 want=$2 got
  for _ in $(seq 1 30); do
    got=$(proxy_status "$path")
    if [ "$got" = "$want" ]; then
      say "ok  caddy $path -> $got"
      return 0
    fi
    sleep 2
  done
  say "FAIL caddy $path -> ${got:-none}, wanted $want"
  return 1
}

# Behind Caddy the login limiter needs the forwarded address, or all visitors share one bucket.
check_forwarded_header() {
  local line
  line=$(compose logs gateway 2>/dev/null | { grep 'admin API on' || true; } | tail -n1)
  if [ -z "$line" ]; then
    say "skip trust_x_forwarded_for check: no 'admin API on' line (ADMIN_KEY too short?)"
  elif [[ "$line" == *'"trust_x_forwarded_for": true'* ]]; then
    say "ok  trust_x_forwarded_for is true"
  else
    say "FAIL trust_x_forwarded_for is not true"
    return 1
  fi
}

smoke_test() {
  gateway_ok /health || return 1
  check_forwarded_header || return 1
  gateway_ok /ready || return 1
  gateway_ok /v1/status || return 1
  if [ "$CHECK_PROXY" = 1 ]; then
    proxy_expect /health 200 || return 1
    proxy_expect /metrics 404 || return 1
  fi
}

# A git checkout replaces Caddyfile with a new file, and the container keeps the old one
# until it is recreated.
recreate_caddy_if_changed() {
  local now
  now=$(file_hash Caddyfile)
  if [ "$now" != "$CADDY_HASH" ]; then
    compose up -d --force-recreate --no-deps caddy || return 1
    CADDY_HASH=$now
  fi
}

# $1 is the name from .env (may be empty), $2 the default.
ensure_network() {
  local name=${1:-$2}
  docker network inspect "$name" >/dev/null 2>&1 || docker network create "$name" >/dev/null
}

prepare_monitoring() {
  # Prometheus reads the metrics token from a file, not from .env.
  umask 077
  rm -f monitoring/metrics_token
  { grep '^METRICS_TOKEN=' .env || true; } | cut -d= -f2- | tr -d '\n' >monitoring/metrics_token
  [ -e monitoring/diablo_token ] || touch monitoring/diablo_token
  hand_tokens_to_prometheus
}

# The Prometheus image runs as the user nobody (65534), which cannot read a mode 600 file that belongs
# to us. So the two token files change owner to 65534 and stay mode 600: nobody else can read them.
# Needs sudo without a password, which the Oracle Ubuntu image gives the ubuntu user.
hand_tokens_to_prometheus() {
  sudo -n chown 65534:65534 monitoring/metrics_token monitoring/diablo_token 2>/dev/null ||
    say "WARN could not change the owner of the token files (needs sudo without a password), Prometheus may not be able to read them"
}

# Prometheus mounts the token files one by one, so it keeps reading the old copy when a file was
# replaced. Restarting it is quick and its data stays in the promdata volume.
restart_prometheus() {
  if [ -n "$(compose ps -q prometheus 2>/dev/null)" ]; then
    compose restart prometheus >/dev/null && say "restarted prometheus so it reads the token files"
  fi
}

start_new() {
  compose build || return 1
  compose up -d --remove-orphans || return 1
  recreate_caddy_if_changed || return 1
  wait_healthy || return 1
  smoke_test
}

roll_back() {
  local previous_tag=$1 previous_rev=$2
  if [ -z "$previous_tag" ]; then
    say "nothing to roll back to: no healthy gateway was running before this deploy"
    return 1
  fi
  say "rolling back to image tag $previous_tag"
  git checkout --quiet --detach "$previous_rev"
  export GATEWAY_TAG=$previous_tag
  compose up -d --no-build --remove-orphans || return 1
  recreate_caddy_if_changed || return 1
  wait_healthy || return 1
  smoke_test
}

main() {
  local target="" previous_tag="" previous_rev="" commit tag
  CHECK_PROXY=0
  for arg in "$@"; do
    case "$arg" in
      --check-proxy) CHECK_PROXY=1 ;;
      -*) die "unknown option $arg" ;;
      *) [ -z "$target" ] || die "only one commit"; target=$arg ;;
    esac
  done
  [[ "$target" =~ ^[0-9a-f]{7,40}$ ]] || die "usage: scripts/deploy.sh <commit sha> [--check-proxy]"

  cd "$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"

  [ -f .env ] || die ".env is missing"
  [ "$(file_mode .env)" = 600 ] || die ".env must have mode 600 (chmod 600 .env)"
  command -v docker >/dev/null || die "docker is not installed"
  git diff --quiet HEAD || die "tracked files have local changes, commit or discard them first"

  # Shared with Diablo on this VM; the compose files expect both networks to exist already.
  # edge: Caddy and Diablo. monitor: Prometheus and Diablo.
  ensure_network "$(env_get EDGE_NETWORK)" edge
  ensure_network "$(env_get MONITOR_NETWORK)" monitor

  FILES=("${BASE_FILES[@]}")
  if [ -n "$(env_get GRAFANA_ADMIN_PASSWORD)" ]; then
    FILES+=(-f docker-compose.monitoring.yml -f docker-compose.monitoring.prod.yml)
    say "monitoring: on (GRAFANA_ADMIN_PASSWORD is set)"
  else
    say "monitoring: off"
  fi
  SITE=$(env_get SITE_ADDRESS)
  HTTPS_PORT=$(env_get CADDY_HTTPS_PORT)
  HTTPS_PORT=${HTTPS_PORT:-443}
  if [ "$CHECK_PROXY" = 1 ] && [ -z "$SITE" ]; then die "--check-proxy needs SITE_ADDRESS in .env"; fi

  previous_rev=$(git rev-parse HEAD)
  previous_tag=$(running_tag)
  CADDY_HASH=$(file_hash Caddyfile)
  if [ -n "$previous_tag" ]; then
    say "running now: gateway-local:$previous_tag"
    # The tag is a commit when this script made it, "local" when someone started it by hand.
    if git rev-parse --verify --quiet "$previous_tag^{commit}" >/dev/null; then
      previous_rev=$(git rev-parse "$previous_tag^{commit}")
    fi
  else
    say "no healthy gateway is running (first deploy), so there is nothing to roll back to"
  fi

  git fetch --quiet origin
  commit=$(git rev-parse --verify --quiet "$target^{commit}") || die "commit $target not found after fetch"
  git checkout --quiet --detach "$commit"
  tag=$(git rev-parse --short=7 "$commit")
  export GATEWAY_TAG=$tag
  say "deploying $tag"

  if [ -n "$(env_get GRAFANA_ADMIN_PASSWORD)" ]; then prepare_monitoring; fi

  if start_new; then
    if [ -n "$(env_get GRAFANA_ADMIN_PASSWORD)" ]; then restart_prometheus || say "WARN prometheus did not restart"; fi
    say "deployed gateway-local:$tag"
    return 0
  fi

  say "deploy of $tag failed"
  if roll_back "$previous_tag" "$previous_rev"; then
    say "rolled back to $previous_tag, it answers"
  else
    say "rollback did not complete, check: docker compose logs gateway"
  fi
  exit 1
}

main "$@"
