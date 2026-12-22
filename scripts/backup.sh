#!/usr/bin/env bash
# Dump the gateway Postgres database to $BACKUP_DIR/gateway/.
#
#   scripts/backup.sh [--tag pre-deploy]
#
# File name: gateway-YYYYmmddTHHMMSSZ.dump, or gateway-YYYYmmddTHHMMSSZ-<tag>.dump with --tag.
# Daily dumps (no tag) are kept 14 days, "-pre-deploy" dumps 30 days. Redis is not backed up:
# everything in it can be rebuilt from Postgres.
# After a good dump it also writes $BACKUP_DIR/metrics/backup_gateway.prom, which node_exporter
# hands to Prometheus, so an alert can tell when the nightly dump stops working.
# Exits non-zero on any failure, so cron and deploy.sh can tell.
set -euo pipefail
umask 077

APP=gateway
BACKUP_DIR="${BACKUP_DIR:-/srv/backups}"
OUT_DIR="$BACKUP_DIR/$APP"
LOG="$BACKUP_DIR/backups.log"
METRICS_DIR="$BACKUP_DIR/metrics"
TAG=""

while [ $# -gt 0 ]; do
  case "$1" in
    --tag)
      [ $# -ge 2 ] || { echo "backup: --tag needs a value" >&2; exit 64; }
      TAG="$2"
      shift 2
      ;;
    *)
      echo "usage: $0 [--tag <name>]" >&2
      exit 64
      ;;
  esac
done

if [ -n "$TAG" ] && ! [[ "$TAG" =~ ^[a-z0-9][a-z0-9-]*$ ]]; then
  echo "backup: tag may only have lowercase letters, digits and dashes" >&2
  exit 64
fi

mkdir -p "$OUT_DIR"
chmod 700 "$OUT_DIR"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
NAME="$APP-$STAMP${TAG:+-$TAG}.dump"
TMP="$OUT_DIR/.$NAME.tmp"
FINAL="$OUT_DIR/$NAME"

log_line() { # result, detail
  printf '%s\t%s\t%s\t%s\t%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$APP" "$NAME" "$1" "$2" >>"$LOG" || true
}

# The time and size of this dump, in the text format node_exporter reads. Written to a temp file and
# renamed, so a scrape never sees half a file. The dump itself is already safe, so a problem here
# only warns.
write_metrics() { # size in bytes
  local tmp="$METRICS_DIR/.backup_$APP.prom.tmp"
  mkdir -p "$METRICS_DIR" && chmod 755 "$METRICS_DIR" || return 1
  {
    echo "# HELP backup_last_success_timestamp_seconds When the last good database dump finished."
    echo "# TYPE backup_last_success_timestamp_seconds gauge"
    echo "backup_last_success_timestamp_seconds{app=\"$APP\"} $(date +%s)"
    echo "# HELP backup_last_size_bytes Size of the last good database dump."
    echo "# TYPE backup_last_size_bytes gauge"
    echo "backup_last_size_bytes{app=\"$APP\"} $1"
  } >"$tmp" || return 1
  # The dumps stay private (umask 077); these two numbers are for the exporter, which is another user.
  chmod 644 "$tmp" && mv -f "$tmp" "$METRICS_DIR/backup_$APP.prom"
}

fail() {
  echo "backup: $1" >&2
  rm -f "$TMP"
  log_line FAILED "$1"
  exit 1
}

# The Postgres container of this project, found by its compose labels.
CONTAINER="$(docker ps -q \
  --filter "label=com.docker.compose.project=$APP" \
  --filter "label=com.docker.compose.service=postgres" | head -n 1)"
[ -n "$CONTAINER" ] || fail "no running postgres container for compose project $APP"

# User and database come from the container's own environment, not from this repo's .env.
DB_USER="$(docker exec "$CONTAINER" printenv POSTGRES_USER)" || fail "cannot read POSTGRES_USER"
DB_NAME="$(docker exec "$CONTAINER" printenv POSTGRES_DB)" || DB_NAME="$DB_USER"
[ -n "$DB_USER" ] && [ -n "$DB_NAME" ] || fail "empty database user or name"

docker exec "$CONTAINER" pg_dump -Fc -U "$DB_USER" -d "$DB_NAME" >"$TMP" || fail "pg_dump failed"
[ -s "$TMP" ] || fail "dump file is empty"

# A dump that cannot be listed is not a backup.
docker exec -i "$CONTAINER" pg_restore --list <"$TMP" >/dev/null || fail "pg_restore --list rejected the dump"

mv "$TMP" "$FINAL"
SIZE="$(wc -c <"$FINAL" | tr -d ' ')"

# Retention. Hidden temp files from a killed run are removed after a day.
find "$OUT_DIR" -maxdepth 1 -type f -name "$APP-*-pre-deploy.dump" -mtime +30 -delete
find "$OUT_DIR" -maxdepth 1 -type f -name "$APP-*.dump" ! -name '*-pre-deploy.dump' -mtime +14 -delete
find "$OUT_DIR" -maxdepth 1 -type f -name ".$APP-*.tmp" -mtime +1 -delete

log_line OK "$SIZE bytes"
write_metrics "$SIZE" || echo "backup: could not write the metrics file in $METRICS_DIR" >&2
echo "backup: wrote $FINAL ($SIZE bytes)"
