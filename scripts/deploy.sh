#!/usr/bin/env bash
# Deploy one image on the VM. Run from anywhere inside the repo folder:
#   scripts/deploy.sh <commit> --image <ref> [--allow-older] [--check-proxy]
# <commit> is the sha the image was built from. <ref> is the image to run, normally
# ghcr.io/raghavendra1729-cell/llm-gateway@sha256:<digest> (CI builds, scans and pushes it).
# The VM never builds: it pulls the image first and only then touches the running stack.
#
# --allow-older  deploy a commit that is older than the one running (rollbacks use this)
# --check-proxy  also asks Caddy on this machine for /health (200) and /metrics (404). It needs
#                SITE_ADDRESS in .env to be a plain host name that resolves to a certificate, so
#                leave it off for IP-only or test setups.
#
# Exit codes: 0 deployed, 1 failed and rolled back, 2 failed and the rollback failed too,
#             3 refused before anything running was touched.
# Test overrides: STATE_DIR (default /srv/deploy), BACKUP_DIR (default /srv/backups, read by backup.sh),
# WAIT_SECONDS (how long to wait for a healthy gateway, default 120), LOCK_WAIT_SECONDS (how long to
# wait for another deploy to finish, default 900). tests/deploy/run.sh uses them.
#
# The whole script sits in main() so that the checkouts below can replace this file while it runs.
set -euo pipefail
trap '' HUP

APP=gateway
REPO=ghcr.io/raghavendra1729-cell/llm-gateway
BASE_FILES=(-f docker-compose.yml -f docker-compose.prod.yml)
FILES=()
COMPOSE_BIN=(docker compose)
WAIT_SECONDS="${WAIT_SECONDS:-120}"
LOCK_WAIT_SECONDS="${LOCK_WAIT_SECONDS:-900}"
STATE_DIR="${STATE_DIR:-/srv/deploy}"
STATE_FILE=""
START_SECONDS=$SECONDS
CHECK_PROXY=0
# What was running before this deploy (from the state file, or from the container on a first deploy).
CUR_SHA="" CUR_REF="" PREV_SHA="" PREV_REF=""
TARGET=""
TARGET_REF=""

say() { printf '%s\n' "$*"; }

# Refusals happen before anything running is touched.
die() {
  printf 'deploy: %s\n' "$*" >&2
  exit 3
}

compose() { "${COMPOSE_BIN[@]}" "${FILES[@]}" "$@"; }

monitoring_on() { [ -n "$(env_get GRAFANA_ADMIN_PASSWORD)" ]; }

diablo_dir() {
  local dir
  dir=$(env_get DIABLO_DIR)
  printf '%s' "${dir:-/srv/diablo}"
}

diablo_installed() { [ -f "$(diablo_dir)/monitoring/alerts.yml" ]; }

# The compose files of the commit that is checked out now. Called again after every checkout, because
# an older commit may not have docker-compose.monitoring.diablo.yml.
choose_compose_files() {
  FILES=("${BASE_FILES[@]}")
  monitoring_on || return 0
  FILES+=(-f docker-compose.monitoring.yml -f docker-compose.monitoring.prod.yml)
  if diablo_installed && [ -f docker-compose.monitoring.diablo.yml ]; then
    FILES+=(-f docker-compose.monitoring.diablo.yml)
  fi
}

# Reads one value from .env without sourcing it and without printing it.
env_get() {
  { grep -E "^$1=" .env || true; } | tail -n1 | cut -d= -f2- | sed -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'\$//"
}

file_hash() { { sha256sum "$1" 2>/dev/null || shasum -a 256 "$1"; } | cut -d' ' -f1; }

file_mode() { stat -c '%a' "$1" 2>/dev/null || stat -f '%Lp' "$1"; }

gateway_container() { compose ps -q gateway 2>/dev/null | head -n1 || true; }

# Healthy, running container -> prints the image it was started from. Anything else prints nothing.
running_image() {
  local cid health
  cid=$(gateway_container)
  [ -n "$cid" ] || return 0
  health=$(docker inspect -f '{{.State.Health.Status}}' "$cid" 2>/dev/null || true)
  [ "$health" = healthy ] || return 0
  docker inspect -f '{{.Config.Image}}' "$cid"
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

# $1 is the version the running gateway must report in /v1/status. Only the forward deploy of a
# new image passes one. A rollback passes nothing: an older image has no version field and is
# healthy as long as /health, /ready and /v1/status answer 200.
check_version() {
  local want=$1 got=""
  for _ in 1 2 3 4 5; do
    got=$(compose exec -T gateway python -c \
      "import json, urllib.request as u; print(json.load(u.urlopen('http://localhost:8100/v1/status', timeout=5)).get('version', ''))" \
      2>/dev/null | tr -d '\r\n' || true)
    if [ "$got" = "$want" ]; then
      say "ok  /v1/status version $got"
      return 0
    fi
    sleep 2
  done
  say "FAIL /v1/status version is '${got:-none}', wanted $want"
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

# $1: the version to require in /v1/status, empty to skip that check (rollbacks).
smoke_test() {
  local want_version=${1:-}
  gateway_ok /health || return 1
  check_forwarded_header || return 1
  gateway_ok /ready || return 1
  gateway_ok /v1/status || return 1
  if [ -n "$want_version" ]; then check_version "$want_version" || return 1; fi
  if [ "$CHECK_PROXY" = 1 ]; then
    proxy_expect /health 200 || return 1
    proxy_expect /metrics 404 || return 1
  fi
}

# A git checkout replaces Caddyfile with a new file, and the container keeps reading the old one
# until it is recreated. So compare the file in the tree with the one the container sees.
recreate_caddy_if_changed() {
  local want have
  want=$(file_hash Caddyfile)
  have=$(compose exec -T caddy sha256sum /etc/caddy/Caddyfile 2>/dev/null | cut -d' ' -f1 || true)
  if [ "$want" != "$have" ]; then
    say "Caddyfile changed, recreating caddy"
    compose up -d --force-recreate --no-deps caddy || return 1
  fi
}

# Caddy first, while the old app still answers. The other way round it would close its ports and then wait for
# requests that only the new app can answer.
replace_containers() {
  recreate_caddy_if_changed || return 1
  compose up -d --no-build --pull never --remove-orphans
}

# $1 is the name from .env (may be empty), $2 the default.
ensure_network() {
  local name=${1:-$2}
  docker network inspect "$name" >/dev/null 2>&1 || docker network create "$name" >/dev/null
}

# Prometheus and Alertmanager read their secrets from files, not from .env: the metrics token, and
# the address alerts are sent to (ALERT_WEBHOOK_URL, empty until a receiver is chosen).
prepare_monitoring() {
  local metrics_dir=${BACKUP_DIR:-/srv/backups}/metrics
  (
    umask 077
    # After a rollback to a commit from before Alertmanager this folder may be gone.
    mkdir -p monitoring/alertmanager
    rm -f monitoring/metrics_token monitoring/alertmanager/webhook_url
    env_get METRICS_TOKEN | tr -d '\n' >monitoring/metrics_token
    env_get ALERT_WEBHOOK_URL | tr -d '\n' >monitoring/alertmanager/webhook_url
    [ -e monitoring/diablo_token ] || touch monitoring/diablo_token
  )
  hand_secret_files_to_monitoring
  # node_exporter mounts this folder, and scripts/backup.sh writes the time of the last good dump
  # into it. It has to exist before the container starts, or Docker creates it owned by root.
  if ! { mkdir -p "$metrics_dir" && chmod 755 "$metrics_dir"; }; then
    say "WARN could not create $metrics_dir, the backup metric will be missing"
  fi
}

# The Prometheus and Alertmanager images run as the user nobody (65534), which cannot read a mode 600
# file that belongs to us. So the files change owner to 65534 and stay mode 600: nobody else can read
# them. Needs sudo without a password, which the Oracle Ubuntu image gives the ubuntu user.
hand_secret_files_to_monitoring() {
  sudo -n chown 65534:65534 monitoring/metrics_token monitoring/diablo_token \
    monitoring/alertmanager/webhook_url 2>/dev/null ||
    say "WARN could not change the owner of the secret files (needs sudo without a password), Prometheus may not be able to read them"
}

# These read their config files only when they start, and Compose does not notice that a mounted file
# changed. Restarting them is quick and their data is in volumes.
restart_monitoring() {
  local services=()
  mapfile -t services < <(compose config --services | grep -xE 'prometheus|grafana|loki|alloy|alertmanager|blackbox-exporter')
  if [ -n "$(compose ps -q prometheus 2>/dev/null)" ]; then
    compose restart "${services[@]}" >/dev/null && say "restarted ${services[*]} so they read their config files"
  fi
}

# The app is already up at this point, so a problem here only gives a warning.
publish_dashboard() {
  local options=()
  [ -x scripts/public_dashboard.py ] || return 0
  diablo_installed || options=(--without-diablo)
  GRAFANA_ADMIN_PASSWORD=$(env_get GRAFANA_ADMIN_PASSWORD) GRAFANA_PORT=$(env_get GRAFANA_PORT) \
    scripts/public_dashboard.py ${options[@]+"${options[@]}"}
}

utc_now() { date -u +%Y-%m-%dT%H:%M:%SZ; }

# deploys.log, tab separated: utc app sha ref result seconds commit_time. result is one of ok,
# rolled-back, rollback-failed, refused (the same words as Diablo's deploy.sh); a missing value is -.
log_result() {
  local result=$1 sha=$2 ref=$3 ctime=""
  ctime=$(git show -s --format=%cI "$sha" 2>/dev/null || true)
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$(utc_now)" "$APP" "$sha" "$ref" "$result" \
    "$((SECONDS - START_SECONDS))" "${ctime:--}" >>"$STATE_DIR/deploys.log" 2>/dev/null || true
}

read_state() {
  local line
  [ -f "$STATE_FILE" ] || return 0
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in
      current=*) read -r CUR_SHA CUR_REF <<<"${line#current=}" || true ;;
      previous=*) read -r PREV_SHA PREV_REF <<<"${line#previous=}" || true ;;
    esac
  done <"$STATE_FILE"
}

# New state after a successful deploy of $1 (sha) $2 (ref). The version that was running becomes
# previous, unless this was a redeploy of the same sha: then the old previous stays.
write_state() {
  local sha=$1 ref=$2 tmp prev_sha=$PREV_SHA prev_ref=$PREV_REF
  if [ -n "$CUR_SHA" ] && [ "$CUR_SHA" != "$sha" ]; then
    prev_sha=$CUR_SHA
    prev_ref=$CUR_REF
  fi
  tmp=$(mktemp "$STATE_DIR/.$APP.state.XXXXXX")
  {
    printf 'current=%s %s\n' "$sha" "$ref"
    if [ -n "$prev_sha" ]; then printf 'previous=%s %s\n' "$prev_sha" "$prev_ref"; fi
  } >"$tmp"
  chmod 644 "$tmp"
  mv -f "$tmp" "$STATE_FILE"
}

# GHCR images are pulled (a digest or sha tag never changes, so this is cheap when it is there already);
# anything else, like an old gateway-local tag, has to be on the host.
pull_image() {
  local ref=$1
  case "$ref" in
    ghcr.io/*)
      docker pull --quiet "$ref" >/dev/null || return 1
      ;;
    *) docker image inspect "$ref" >/dev/null 2>&1 ;;
  esac
}

# The GIT_SHA the image was built with (the Dockerfile bakes it in as an env var). A digest on its own
# does not say which commit it was built from, so a pulled image has to carry the commit being deployed.
image_version() {
  docker image inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$1" 2>/dev/null | sed -n 's/^GIT_SHA=//p' | head -n1
}

# For a rollback: the image is probably on the host still, so use that and only pull when it is not.
have_image() {
  docker image inspect "$1" >/dev/null 2>&1 || pull_image "$1"
}

# Third-party images are pinned in the compose files. The stack starts with --pull never, so they
# have to be on the host before anything is touched. Every service of the compose files in use is
# pulled except the gateway itself, so a new service needs no change here.
pull_other_images() {
  local services=()
  mapfile -t services < <(compose config --services | grep -vx gateway)
  [ "${#services[@]}" -gt 0 ] || return 1
  compose pull --quiet "${services[@]}"
}

# Tag what is running now, then keep the three newest images of the repo (never the current or
# previous one) and drop dangling layers.
tidy_images() {
  local cid image_id
  cid=$(gateway_container)
  if [ -n "$cid" ]; then
    image_id=$(docker inspect -f '{{.Image}}' "$cid")
    docker tag "$image_id" gateway:current || say "WARN could not tag gateway:current"
  fi
  case "$TARGET_REF" in "$REPO"[@:]*) ;; *) return 0 ;; esac
  local keep_ids=" " seen=" " n=0 id tag digest ref protect=""
  for ref in "$TARGET_REF" "$CUR_REF" "$PREV_REF"; do
    [ -n "$ref" ] || continue
    id=$(docker image inspect -f '{{.Id}}' "$ref" 2>/dev/null || true)
    [ -z "$id" ] || protect="$protect$id "
  done
  while read -r id tag digest; do
    [ -n "$id" ] || continue
    case "$seen" in *" $id "*) ;; *) seen="$seen$id "; n=$((n + 1)) ;; esac
    if [ "$n" -le 3 ]; then keep_ids="$keep_ids$id "; fi
  done < <(docker image ls "$REPO" --digests --no-trunc --format '{{.ID}} {{.Tag}} {{.Digest}}')
  while read -r id tag digest; do
    [ -n "$id" ] || continue
    case "$keep_ids$protect" in *" $id "*) continue ;; esac
    if [ "$tag" != "<none>" ]; then ref="$REPO:$tag"; else ref="$REPO@$digest"; fi
    docker rmi "$ref" >/dev/null 2>&1 || true
  done < <(docker image ls "$REPO" --digests --no-trunc --format '{{.ID}} {{.Tag}} {{.Digest}}')
  docker image prune -f >/dev/null 2>&1 || true
}

start_new() {
  local want=""
  export GATEWAY_IMAGE=$TARGET_REF
  case "$TARGET_REF" in
    # Every ghcr.io image has GIT_SHA baked in, so it must report its commit.
    ghcr.io/*) want=${TARGET:0:7} ;;
    # An old gateway-local:<sha7> image (a rollback with --allow-older): its tree's compose file uses
    # GATEWAY_TAG, and the image has no version field in /v1/status.
    *) export GATEWAY_TAG=${TARGET_REF##*:} ;;
  esac
  replace_containers || return 1
  wait_healthy || return 1
  smoke_test "$want"
}

# Back to what was running before this deploy. The tree goes back to its commit too, because the
# compose files and the Caddyfile come from it. No version check: an older image may not report one.
roll_back() {
  if [ -z "$CUR_REF" ]; then
    say "nothing to roll back to: no healthy gateway was running before this deploy"
    return 1
  fi
  say "rolling back to $CUR_REF"
  if [ -n "$CUR_SHA" ]; then git checkout --quiet --detach "$CUR_SHA" || return 1; fi
  choose_compose_files
  have_image "$CUR_REF" || return 1
  # A local ghcr.io image must still be the commit it claims to be; if not, get it from the registry again.
  if [[ "$CUR_REF" == ghcr.io/* ]] && [ -n "$CUR_SHA" ] && [ "$(image_version "$CUR_REF")" != "${CUR_SHA:0:7}" ]; then
    pull_image "$CUR_REF" || return 1
    [ "$(image_version "$CUR_REF")" = "${CUR_SHA:0:7}" ] || { say "$CUR_REF was not built from ${CUR_SHA:0:7}"; return 1; }
  fi
  export GATEWAY_IMAGE=$CUR_REF
  # Trees from before the registry used gateway-local:${GATEWAY_TAG}.
  export GATEWAY_TAG=${CUR_REF##*:}
  replace_containers || return 1
  wait_healthy || return 1
  smoke_test ""
}

# Put the tree back on the commit that is running, after a refusal that came after the checkout.
restore_tree() {
  if [ -n "$CUR_SHA" ]; then git checkout --quiet --detach "$CUR_SHA" 2>/dev/null || true; fi
}

refuse() {
  restore_tree
  log_result refused "${TARGET:-unknown}" "${TARGET_REF:-none}"
  printf 'deploy: %s\n' "$*" >&2
  exit 3
}

main() {
  local arg allow_older=0 first_image tag

  while [ "$#" -gt 0 ]; do
    arg=$1
    shift
    case "$arg" in
      --check-proxy) CHECK_PROXY=1 ;;
      --allow-older) allow_older=1 ;;
      --image)
        [ "$#" -gt 0 ] || die "--image needs a value"
        TARGET_REF=$1
        shift
        ;;
      -*) die "unknown option $arg" ;;
      *) [ -z "$TARGET" ] || die "only one commit"; TARGET=$arg ;;
    esac
  done
  [[ "$TARGET" =~ ^[0-9a-f]{7,40}$ ]] || die "usage: scripts/deploy.sh <commit sha> --image <ref> [--allow-older] [--check-proxy]"
  [[ "$TARGET_REF" =~ ^[A-Za-z0-9._/:@-]+$ ]] || die "--image <ref> is required (like $REPO@sha256:...)"

  cd "$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"

  [ -f .env ] || die ".env is missing"
  [ "$(file_mode .env)" = 600 ] || die ".env must have mode 600 (chmod 600 .env)"
  command -v docker >/dev/null || die "docker is not installed"
  command -v flock >/dev/null || die "flock is not installed (util-linux)"
  git diff --quiet HEAD || die "tracked files have local changes, commit or discard them first"

  # One deploy at a time on this host, Diablo's included.
  mkdir -p "$STATE_DIR" || die "cannot create $STATE_DIR"
  STATE_FILE="$STATE_DIR/$APP.state"
  exec 9>"$STATE_DIR/deploy.lock"
  flock -w "$LOCK_WAIT_SECONDS" 9 || die "another deploy held the lock for $LOCK_WAIT_SECONDS s"

  if ! git cat-file -e "$TARGET^{commit}" 2>/dev/null; then git fetch --quiet origin || true; fi
  TARGET=$(git rev-parse --verify --quiet "$TARGET^{commit}") || die "commit $TARGET not found, even after a fetch"

  choose_compose_files
  if monitoring_on; then
    say "monitoring: on (GRAFANA_ADMIN_PASSWORD is set)"
  else
    say "monitoring: off"
  fi
  SITE=$(env_get SITE_ADDRESS)
  HTTPS_PORT=$(env_get CADDY_HTTPS_PORT)
  HTTPS_PORT=${HTTPS_PORT:-443}
  if [ "$CHECK_PROXY" = 1 ] && [ -z "$SITE" ]; then die "--check-proxy needs SITE_ADDRESS in .env"; fi

  # What runs now. The state file knows; on a first deploy (no state file) the running container does,
  # and its tag (gateway-local:<sha7>) names the commit.
  read_state
  if [ -z "$CUR_REF" ]; then
    first_image=$(running_image)
    if [ -n "$first_image" ]; then
      CUR_REF=$first_image
      tag=${first_image##*:}
      if [[ "$first_image" != *@* && "$tag" =~ ^[0-9a-f]{7,40}$ ]]; then
        CUR_SHA=$(git rev-parse --verify --quiet "$tag^{commit}" || true)
      fi
      say "running now (no state file yet): $CUR_REF"
    else
      say "no healthy gateway is running (first deploy), so there is nothing to roll back to"
    fi
  else
    say "running now: $CUR_SHA $CUR_REF"
  fi

  if [ "$allow_older" = 0 ] && [ -n "$CUR_SHA" ] && [ "$CUR_SHA" != "$TARGET" ] &&
    git cat-file -e "$CUR_SHA^{commit}" 2>/dev/null && git merge-base --is-ancestor "$TARGET" "$CUR_SHA"; then
    refuse "${TARGET:0:7} is older than the running ${CUR_SHA:0:7}; use --allow-older to go back on purpose"
  fi

  # Nothing running has been touched up to here, so a failed pull leaves production as it was.
  say "pulling $TARGET_REF"
  pull_image "$TARGET_REF" || refuse "could not get image $TARGET_REF"
  case "$TARGET_REF" in
    ghcr.io/*)
      built_from=$(image_version "$TARGET_REF")
      [ "$built_from" = "${TARGET:0:7}" ] || refuse "image $TARGET_REF was built from '${built_from:-unknown}', not ${TARGET:0:7}"
      # Only now that the image is known to be this commit: an image pulled by digest has no tag, and
      # "docker image prune" would remove it once it stops running. The sha- tag keeps it as a rollback target.
      if [[ "$TARGET_REF" == *@sha256:* ]]; then docker tag "$TARGET_REF" "$REPO:sha-$TARGET"; fi
      ;;
  esac

  ensure_network "$(env_get EDGE_NETWORK)" edge
  ensure_network "$(env_get MONITOR_NETWORK)" monitor
  git checkout --quiet --detach "$TARGET"
  choose_compose_files
  say "deploying ${TARGET:0:7}"

  if ! pull_other_images; then
    refuse "could not pull the other images (postgres, redis, caddy, ...)"
  fi

  # A migration changes the data in place, so take a dump first.
  if [ -n "$CUR_SHA" ] && git cat-file -e "$CUR_SHA^{commit}" 2>/dev/null &&
    ! git diff --quiet "$CUR_SHA" "$TARGET" -- app/db/migrations && [ -x scripts/backup.sh ]; then
    say "migrations changed since ${CUR_SHA:0:7}: backing up first"
    if ! scripts/backup.sh --tag pre-deploy; then
      refuse "pre-deploy backup failed, nothing was deployed"
    fi
  fi

  if monitoring_on; then prepare_monitoring; fi

  if start_new; then
    if monitoring_on; then
      restart_monitoring || say "WARN the monitoring containers did not restart"
      publish_dashboard || say "WARN the public dashboard was not updated"
    fi
    write_state "$TARGET" "$TARGET_REF"
    log_result ok "$TARGET" "$TARGET_REF"
    tidy_images || say "WARN tidying old images failed"
    say "deployed ${TARGET:0:7} ($TARGET_REF)"
    return 0
  fi

  say "deploy of ${TARGET:0:7} failed"
  if roll_back; then
    say "rolled back to ${CUR_REF}, it answers"
    log_result rolled-back "$TARGET" "$TARGET_REF"
    exit 1
  fi
  say "rollback did not complete, check: docker compose logs gateway"
  log_result rollback-failed "$TARGET" "$TARGET_REF"
  exit 2
}

main "$@"; exit $?
