#!/usr/bin/env bash
# Check that the newest backup of the gateway database can really be restored.
#
#   scripts/restore-test.sh [dump-file]
#
# Starts a throwaway Postgres with no network, restores the dump into it with pg_restore and
# compares row counts of the main tables with the live database. Nothing in the live database
# is changed. The throwaway container is always removed.
#
# The dump is older than the live data, so the restored count may be lower than the live one
# (new requests since the dump). It must never be higher, except in the two tables the public
# demo deletes its own rows from, and a table that has rows live must not be empty after the restore.
set -euo pipefail
umask 077

APP=gateway
BACKUP_DIR="${BACKUP_DIR:-/srv/backups}"
TABLES=(api_keys usage_records provider_events refused_requests)
# The public demo deletes its own rows after 30 minutes, so these two can be smaller now than they
# were in the dump. The other tables only grow.
SHRINKING=" usage_records refused_requests "

DUMP="${1:-}"
if [ -z "$DUMP" ]; then
  # shellcheck disable=SC2012
  DUMP="$(ls -1t "$BACKUP_DIR/$APP"/"$APP"-*.dump 2>/dev/null | head -n 1 || true)"
fi
[ -n "$DUMP" ] && [ -f "$DUMP" ] || { echo "restore-test: no dump found in $BACKUP_DIR/$APP" >&2; exit 1; }
echo "restore-test: dump $DUMP"

LIVE="$(docker ps -q \
  --filter "label=com.docker.compose.project=$APP" \
  --filter "label=com.docker.compose.service=postgres" | head -n 1)"
[ -n "$LIVE" ] || { echo "restore-test: no running postgres container for project $APP" >&2; exit 1; }
LIVE_USER="$(docker exec "$LIVE" printenv POSTGRES_USER)"
LIVE_DB="$(docker exec "$LIVE" printenv POSTGRES_DB)"

# Same image as the live database, so the restore uses the same Postgres version.
IMAGE="$(docker inspect --format '{{.Config.Image}}' "$LIVE")"
NAME="restore-test-$APP-$$"

cleanup() { docker rm -f "$NAME" >/dev/null 2>&1 || true; }
trap cleanup EXIT

docker run -d --name "$NAME" --network none \
  -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB=restore_test \
  "$IMAGE" >/dev/null

# The image starts a private server first and then the real one. Only the real one listens on
# TCP, so ask over 127.0.0.1.
ready=0
for _ in $(seq 1 60); do
  if docker exec "$NAME" pg_isready -q -h 127.0.0.1 -U postgres -d restore_test; then
    ready=1
    break
  fi
  sleep 1
done
[ "$ready" = 1 ] || { echo "restore-test: throwaway database did not start" >&2; exit 1; }

# The dump goes in on stdin, so the file's mode and owner do not matter.
if ! docker exec -i "$NAME" pg_restore --no-owner -U postgres -d restore_test --exit-on-error <"$DUMP"; then
  echo "restore-test: FAILED, pg_restore could not read or restore the dump" >&2
  exit 1
fi

status=0
printf '%-18s %10s %10s\n' table restored live
for t in "${TABLES[@]}"; do
  restored="$(docker exec "$NAME" psql -U postgres -d restore_test -Atc "select count(*) from $t")" || restored=missing
  live="$(docker exec "$LIVE" psql -U "$LIVE_USER" -d "$LIVE_DB" -Atc "select count(*) from $t")"
  note=""
  if ! [[ "$restored" =~ ^[0-9]+$ ]]; then
    note="MISSING TABLE"; status=1
  elif [ "$restored" -gt "$live" ] && [[ "$SHRINKING" == *" $t "* ]]; then
    note="ahead of live by $((restored - live)) (demo rows deleted after the dump)"
  elif [ "$restored" -gt "$live" ]; then
    note="MORE THAN LIVE"; status=1
  elif [ "$restored" -eq 0 ] && [ "$live" -gt 0 ]; then
    note="EMPTY"; status=1
  elif [ "$restored" -lt "$live" ]; then
    note="behind live by $((live - restored)) (rows added after the dump)"
  fi
  printf '%-18s %10s %10s  %s\n' "$t" "$restored" "$live" "$note"
done

if [ "$status" -ne 0 ]; then
  echo "restore-test: FAILED, row counts do not match" >&2
  exit 1
fi
echo "restore-test: OK, $DUMP restores and the row counts fit"
