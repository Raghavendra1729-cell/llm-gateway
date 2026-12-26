#!/usr/bin/env bash
# scripts/pull-backups.sh with the real rsync and a fake ssh that runs the command on this machine.
set -euo pipefail
cd "$(dirname "$0")/../.."

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/bin" "$tmp/vm/gateway" "$tmp/vm/diablo"
# Skips the options and the host, and runs the rest like a remote shell would.
cat >"$tmp/bin/ssh" <<'EOF'
#!/usr/bin/env bash
while [[ $1 == -* ]]; do case $1 in -i | -o | -l) shift 2 ;; *) shift ;; esac; done
shift
exec sh -c "$*"
EOF
# macOS has shasum but not always sha256sum; the VM has sha256sum.
if ! command -v sha256sum >/dev/null; then
  printf '#!/bin/sh\nexec shasum -a 256 "$@"\n' >"$tmp/bin/sha256sum"
fi
chmod +x "$tmp/bin/"*
export PATH="$tmp/bin:$PATH" BACKUP_SSH=user@vm BACKUP_REMOTE_DIR="$tmp/vm"

fail() { echo "FAIL: $*" >&2; exit 1; }
pull() { scripts/pull-backups.sh "$tmp/mac" >"$tmp/out" 2>&1; }
ok() { echo "ok: $*"; }

pull && fail "no dumps on the VM must be an error"
ok "no dumps is an error"

echo one >"$tmp/vm/gateway/gateway-1.dump"
echo two >"$tmp/vm/diablo/diablo-1.dump"
echo secret >"$tmp/vm/gateway/notes.txt"
pull || fail "first copy: $(cat "$tmp/out")"
cmp -s "$tmp/vm/gateway/gateway-1.dump" "$tmp/mac/gateway/gateway-1.dump" || fail "gateway dump differs"
cmp -s "$tmp/vm/diablo/diablo-1.dump" "$tmp/mac/diablo/diablo-1.dump" || fail "diablo dump differs"
[[ ! -e "$tmp/mac/gateway/notes.txt" ]] || fail "copied more than the dumps"
[[ $(find "$tmp/mac" -maxdepth 0 -perm 700) ]] || fail "the folder is not private"
ok "copies both apps' dumps into a private folder"

rm "$tmp/vm/gateway/gateway-1.dump"
echo three >"$tmp/vm/gateway/gateway-2.dump"
pull || fail "second copy: $(cat "$tmp/out")"
[[ -e "$tmp/mac/gateway/gateway-1.dump" && -e "$tmp/mac/gateway/gateway-2.dump" ]] || fail "a local copy was deleted"
ok "keeps a dump the VM has pruned"

echo damaged >"$tmp/vm/gateway/gateway-2.dump"
pull && fail "a checksum that differs must be an error"
[[ $(cat "$tmp/mac/gateway/gateway-2.dump") == three ]] || fail "a good local copy was replaced"
grep -q "gateway-2.dump: FAILED" "$tmp/out" || fail "does not name the file"
ok "reports a file that differs and leaves the local one alone"
