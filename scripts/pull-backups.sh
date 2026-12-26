#!/usr/bin/env bash
# Run on my Mac: copy the database dumps from the VM and check every one against its sha256 there.
# Local copies are never deleted or replaced, so a damaged file on the VM cannot spread to them.
# Usage: BACKUP_SSH=user@host [BACKUP_KEY=file] [BACKUP_KNOWN_HOSTS=file] scripts/pull-backups.sh [folder]
set -euo pipefail

: "${BACKUP_SSH:?set BACKUP_SSH to user@host}"
DEST=${1:-$HOME/Backups/oracle-vm}
REMOTE_DIR=${BACKUP_REMOTE_DIR:-/srv/backups}

ssh_command=(ssh -o BatchMode=yes)
if [[ -n ${BACKUP_KEY:-} ]]; then ssh_command+=(-i "$BACKUP_KEY" -o IdentitiesOnly=yes); fi
if [[ -n ${BACKUP_KNOWN_HOSTS:-} ]]; then
  ssh_command+=(-o "UserKnownHostsFile=$BACKUP_KNOWN_HOSTS" -o StrictHostKeyChecking=yes)
fi
# rsync takes the ssh command as one string and splits it at spaces.
if [[ "${BACKUP_KEY:-}${BACKUP_KNOWN_HOSTS:-}" == *" "* ]]; then
  echo "the key and known_hosts paths must not contain spaces" >&2
  exit 1
fi

umask 077
mkdir -p "$DEST"
chmod 700 "$DEST"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

"${ssh_command[@]}" "$BACKUP_SSH" \
  "cd '$REMOTE_DIR' && find gateway diablo -type f -name '*.dump' -exec sha256sum {} +" >"$work/sums"
# A name is app/file.dump and nothing else, so the list cannot point outside the folder.
if grep -qvE '^[0-9a-f]{64}  (gateway|diablo)/[A-Za-z0-9._-]+\.dump$' "$work/sums"; then
  echo "unexpected line in the checksum list from the VM" >&2
  exit 1
fi
count=$(wc -l <"$work/sums" | tr -d ' ')
if [[ $count == 0 ]]; then
  echo "no dumps found on the VM" >&2
  exit 1
fi

cut -c67- "$work/sums" >"$work/files"
rsync -t --ignore-existing --files-from="$work/files" -e "${ssh_command[*]}" "$BACKUP_SSH:$REMOTE_DIR/" "$DEST/"

if ! (cd "$DEST" && shasum -a 256 -c "$work/sums") >"$work/result" 2>&1; then
  grep -v ': OK$' "$work/result" >&2
  echo "some local copies do not match the VM; nothing was deleted" >&2
  exit 1
fi
echo "$count dumps on the VM, all in $DEST with the same sha256"
