#!/usr/bin/env bash
# Tests for scripts/deploy.sh and ops/vm-deploy without a VM.
#
#   tests/deploy/run.sh
#
# Needs Linux with bash 4, git and flock (the CI runner has them). On a Mac:
#   docker run --rm -v "$PWD:/repo:ro" mirror.gcr.io/library/buildpack-deps:24.04-scm /repo/tests/deploy/run.sh
#
# What is real: git (a small throwaway repo with four commits and an origin), flock, the two
# scripts exactly as they are in this tree, the state file and deploys.log they write.
# What is fake: docker (tests/deploy/fake-bin/docker keeps "what runs" in files) and sleep.
# So this checks the decisions the scripts make, not that Docker does what it is told.
# shellcheck disable=SC2329  # the small check functions are called through check()
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
SRC=$(cd "$HERE/../.." && pwd)
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

export FAKE="$WORK/fake"
export STATE_DIR="$WORK/state"
export VM_DEPLOY_ROOT="$WORK/srv"
export GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@example.com
export GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@example.com
export GIT_CONFIG_GLOBAL=/dev/null
REAL_SLEEP=$(command -v sleep)
export PATH="$HERE/fake-bin:$PATH"

APP_DIR="$VM_DEPLOY_ROOT/gateway"
REPO=ghcr.io/raghavendra1729-cell/llm-gateway
FAILED=0
OUT="$WORK/out"
CODE=0

# --- a throwaway origin with four commits, and the "VM" clone of it -------------------------

commit_tree() { # message
  git -C "$WORK/origin" add -A
  git -C "$WORK/origin" commit --quiet -m "$1"
  git -C "$WORK/origin" rev-parse HEAD
}

mkdir -p "$WORK/origin/scripts" "$FAKE" "$STATE_DIR" "$VM_DEPLOY_ROOT"
git -C "$WORK/origin" init --quiet -b main
cp "$SRC/scripts/deploy.sh" "$WORK/origin/scripts/deploy.sh"
echo "services: {}" >"$WORK/origin/docker-compose.yml"
echo "services: {}" >"$WORK/origin/docker-compose.prod.yml"
echo "first Caddyfile" >"$WORK/origin/Caddyfile"
A=$(commit_tree "A")
echo "a change that is not the Caddyfile" >"$WORK/origin/notes.txt"
B=$(commit_tree "B")
echo "second Caddyfile" >"$WORK/origin/Caddyfile"
C=$(commit_tree "C")
for f in monitoring monitoring.prod monitoring.diablo; do echo "services: {}" >"$WORK/origin/docker-compose.$f.yml"; done
D=$(commit_tree "D")

git clone --quiet "$WORK/origin" "$APP_DIR"
git -C "$APP_DIR" checkout --quiet --detach "$A"
printf 'SITE_ADDRESS=example.com\n' >"$APP_DIR/.env"
chmod 600 "$APP_DIR/.env"

# One image per commit, by digest, the way CI hands them to the VM.
digest() { printf '%s@sha256:%064d' "$REPO" "$1"; }
IMG_A=$(digest 1) IMG_B=$(digest 2) IMG_C=$(digest 3) IMG_D=$(digest 4)
{
  echo "$IMG_A ${A:0:7}"
  echo "$IMG_B ${B:0:7}"
  echo "$IMG_C ${C:0:7}"
  echo "$IMG_D ${D:0:7}"
} >"$FAKE/registry"
: >"$FAKE/calls"
: >"$FAKE/bad"

# --- helpers ----------------------------------------------------------------------------------

# Runs the forced command the way sshd does: the app is the argument, the request is in the
# environment. Output goes to $OUT, the exit code to $CODE.
vm_deploy() {
  : >"$FAKE/calls"
  CODE=0
  SSH_ORIGINAL_COMMAND="$*" "$SRC/ops/vm-deploy" gateway >"$OUT" 2>&1 || CODE=$?
  # vm-deploy writes through tee; wait for the last lines.
  "$REAL_SLEEP" 0.2
}

ok() { echo "ok   $1"; }
fail() {
  echo "FAIL $1"
  sed 's/^/     | /' "$OUT"
  FAILED=1
}
check() { # name, then a command that must succeed
  local name=$1
  shift
  if "$@"; then ok "$name"; else fail "$name"; fi
}

exit_is() { [ "$CODE" = "$1" ]; }
running_is() { [ "$(cat "$FAKE/running" 2>/dev/null)" = "$1" ]; }
state_is() { # current sha, previous sha (or none)
  local cur prev
  cur=$(sed -n 's/^current=\([0-9a-f]*\) .*/\1/p' "$STATE_DIR/gateway.state" 2>/dev/null)
  prev=$(sed -n 's/^previous=\([0-9a-f]*\) .*/\1/p' "$STATE_DIR/gateway.state" 2>/dev/null)
  [ "$cur" = "$1" ] && [ "${prev:-none}" = "$2" ]
}
tree_is() { [ "$(git -C "$APP_DIR" rev-parse HEAD)" = "$1" ]; }
called() { grep -qF -- "$1" "$FAKE/calls"; }
not_called() { ! grep -qF -- "$1" "$FAKE/calls"; }
called_before() { # first call, later call
  local first later
  first=$(grep -nF -- "$1" "$FAKE/calls" | head -n1 | cut -d: -f1)
  later=$(grep -nF -- "$2" "$FAKE/calls" | head -n1 | cut -d: -f1)
  [ -n "$first" ] && [ -n "$later" ] && [ "$first" -lt "$later" ]
}
last_result_is() { [ "$(tail -n1 "$STATE_DIR/deploys.log" | cut -f5)" = "$1" ]; }
output_has() { grep -qF -- "$1" "$OUT"; }

# --- what the deploy key may ask for ----------------------------------------------------------

echo "# vm-deploy: requests it turns away before doing anything"
vm_deploy "deploy $A $IMG_A; id"
check "a shell metacharacter is refused (exit 2)" exit_is 2
vm_deploy "deploy ${A:0:7} $IMG_A"
check "a short sha is refused (exit 2)" exit_is 2
vm_deploy "deploy $A docker.io/library/nginx@sha256:$(printf '%064d' 9)"
check "an image from another registry is refused (exit 2)" exit_is 2
vm_deploy "deploy $A $REPO:sha-$B"
check "a sha- tag of another commit is refused (exit 2)" exit_is 2
vm_deploy "status now"
check "status with an argument is refused (exit 2)" exit_is 2
vm_deploy "ls /"
check "any other command is refused (exit 2)" exit_is 2
vm_deploy "rollback"
check "rollback with no state file is refused (exit 3)" exit_is 3
vm_deploy "deploy $(printf '%040d' 7) $IMG_A"
check "a sha that is not on origin/main is refused (exit 3)" exit_is 3
check "none of these touched docker" test ! -s "$FAKE/calls"

# --- deploys -----------------------------------------------------------------------------------

echo "# first deploy"
vm_deploy "deploy $A $IMG_A"
check "exit 0" exit_is 0
check "the image was pulled by digest and started" called "up $IMG_A"
check "state file: current A, no previous" state_is "$A" none
check "deploys.log says ok" last_result_is ok
check "caddy is created with the Caddyfile of the tree" called "recreate caddy"

echo "# next commit, Caddyfile unchanged"
vm_deploy "deploy $B $IMG_B"
check "exit 0" exit_is 0
check "B runs" running_is "$IMG_B"
check "state file: current B, previous A" state_is "$B" "$A"
check "caddy is left alone" not_called "recreate caddy"

echo "# an older commit"
vm_deploy "deploy $A $IMG_A"
check "refused with exit 3" exit_is 3
check "nothing was started" not_called "up "
check "B still runs" running_is "$IMG_B"
check "state file unchanged" state_is "$B" "$A"
check "deploys.log says refused" last_result_is refused

echo "# an image that was built from another commit"
vm_deploy "deploy $C $IMG_A"
check "refused with exit 3" exit_is 3
check "nothing was started" not_called "up "
check "the tree is back on B" tree_is "$B"
check "state file unchanged" state_is "$B" "$A"

echo "# an image that cannot be pulled"
vm_deploy "deploy $C $(digest 404)"
check "refused with exit 3" exit_is 3
check "B still runs" running_is "$IMG_B"

echo "# a new image that never becomes healthy"
echo "$IMG_C" >"$FAKE/bad"
vm_deploy "deploy $C $IMG_C"
check "exit 1 (failed and rolled back)" exit_is 1
check "the new image was tried" called "up $IMG_C"
check "B runs again" running_is "$IMG_B"
check "the tree is back on B" tree_is "$B"
check "state file unchanged" state_is "$B" "$A"
check "deploys.log says rolled-back" last_result_is rolled-back
check "caddy went back to the old Caddyfile too" called "recreate caddy"
: >"$FAKE/bad"

echo "# the rollback has nothing healthy to go back to"
printf '%s\n%s\n' "$IMG_C" "$IMG_B" >"$FAKE/bad"
vm_deploy "deploy $C $IMG_C"
check "exit 2 (rollback failed)" exit_is 2
check "deploys.log says rollback-failed" last_result_is rollback-failed
: >"$FAKE/bad"
# Put B back the way an operator would, so the next cases start from a healthy B.
git -C "$APP_DIR" checkout --quiet --detach "$B"
echo "$IMG_B" >"$FAKE/running"

echo "# next commit, Caddyfile changed"
vm_deploy "deploy $C $IMG_C"
check "exit 0" exit_is 0
check "C runs" running_is "$IMG_C"
check "state file: current C, previous B" state_is "$C" "$B"
check "caddy is recreated, before the gateway is replaced" called_before "recreate caddy" "up $IMG_C"
check "it reports the version it checked" output_has "ok  /v1/status version ${C:0:7}"

echo "# the same commit again"
vm_deploy "deploy $C $IMG_C"
check "exit 0" exit_is 0
check "previous stays B" state_is "$C" "$B"

echo "# rollback"
vm_deploy "rollback"
check "exit 0" exit_is 0
check "B runs" running_is "$IMG_B"
check "the tree is on B" tree_is "$B"
check "state file: current B, previous C" state_is "$B" "$C"
check "caddy got B's Caddyfile" called "recreate caddy"

echo "# the third-party images cannot be pulled"
touch "$FAKE/fail_compose_pull"
vm_deploy "deploy $C $IMG_C"
check "refused with exit 3" exit_is 3
check "nothing was started" not_called "up "
check "the tree is back on B" tree_is "$B"
rm "$FAKE/fail_compose_pull"

echo "# monitoring on, first without Diablo on the machine"
BASE="files docker-compose.yml docker-compose.prod.yml"
MONITORING="$BASE docker-compose.monitoring.yml docker-compose.monitoring.prod.yml"
printf 'GRAFANA_ADMIN_PASSWORD=x\nDIABLO_DIR=%s\n' "$WORK/diablo" >>"$APP_DIR/.env"
vm_deploy "deploy $D $IMG_D"
check "exit 0" exit_is 0
check "Diablo's compose file is left out" grep -qxF "$MONITORING" "$FAKE/calls"
check "what reads its config only at the start is restarted" called "restart alertmanager alloy blackbox-exporter grafana loki prometheus"
mkdir -p "$WORK/diablo/monitoring" && touch "$WORK/diablo/monitoring/alerts.yml"
vm_deploy "deploy $D $IMG_D"
check "with Diablo installed it is used" grep -qxF "$MONITORING docker-compose.monitoring.diablo.yml" "$FAKE/calls"
printf 'SITE_ADDRESS=example.com\n' >"$APP_DIR/.env"
git -C "$APP_DIR" checkout --quiet --detach "$B"
# Put B back for the next cases.
echo "$IMG_B" >"$FAKE/running"
printf 'current=%s %s\nprevious=%s %s\n' "$B" "$IMG_B" "$C" "$IMG_C" >"$STATE_DIR/gateway.state"

echo "# .env that others can read"
chmod 644 "$APP_DIR/.env"
vm_deploy "deploy $C $IMG_C"
check "refused with exit 3" exit_is 3
check "nothing was started" not_called "up "
chmod 600 "$APP_DIR/.env"
git -C "$APP_DIR" checkout --quiet --detach "$B"

# --- one deploy at a time ----------------------------------------------------------------------

echo "# another deploy holds the host lock"
flock "$STATE_DIR/deploy.lock" "$REAL_SLEEP" 3 &
holder=$!
"$REAL_SLEEP" 0.3
LOCK_WAIT_SECONDS=1 vm_deploy "deploy $C $IMG_C"
check "gives up after LOCK_WAIT_SECONDS with exit 3" exit_is 3
check "nothing was started" not_called "up "
started=$SECONDS
vm_deploy "deploy $C $IMG_C"
check "with the default wait it deploys once the lock is free" exit_is 0
check "and it really waited for the other one" test $((SECONDS - started)) -ge 1
wait "$holder"

echo
if [ "$FAILED" = 0 ]; then
  echo "all deploy script checks passed"
else
  echo "some deploy script checks FAILED"
fi
exit "$FAILED"
