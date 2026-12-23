#!/usr/bin/env bash
# Who waits for whom on the server, with the real flock and real second processes (docker, GitHub and update.sh are stubs):
# the owner's `recover.sh --accept | --restore` waits for the 2-minute timer and names it, the timer steps aside, the owner's
# command outlives its terminal, a request that comes while a run is on gets a run of its own, an approval never goes to a
# scheduled run, and what the owner decided while an update was waiting for the lock counts.
#   bash test/deploy/locks.test.sh      without flock (Git Bash) it is skipped and says so; in CI it is mandatory
set -uo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
stubs=$(cd "$(dirname "$0")/stubs" && pwd)
if ! command -v flock >/dev/null 2>&1; then
  echo "locks.test.sh: SKIPPED — no flock here (the server and CI have it)"
  [ "${CI:-}" != true ]; exit
fi
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
passed=0 failed=0
check() {  # description condition...
  local what=$1; shift
  if "$@"; then passed=$((passed + 1)); else
    failed=$((failed + 1)); echo "FAIL [$case_name] $what"; tail -20 "$ERP_HOME"/*.out "$ERP_HOME/status/"*.log 2>/dev/null; echo ---
  fi
}
holder() {  # lock-file seconds [command at the end] — another process that has the lock
  mkdir -p "$ERP_HOME/status"
  ( exec 8>>"$1"; flock 8; echo "проверка, PID 1, с 02:00" > "$ERP_HOME/status/update.who"; : > "$ERP_HOME/held"; sleep "$2"; eval "${3:-:}" ) &
  until [ -e "$ERP_HOME/held" ]; do sleep 0.1; done; rm -f "$ERP_HOME/held"
}
mark() { cut -d' ' -f1 "$ERP_HOME/status/update-switch" 2>/dev/null; }

# --- recover.sh ------------------------------------------------------------------------------------------------------
waiting() {  # name — an installed version whose red check waits for the owner
  export ERP_HOME=$work/$1
  mkdir -p "$ERP_HOME/app" "$ERP_HOME/status" "$ERP_HOME/config" "$ERP_HOME/backups" "$ERP_HOME/stub" "$ERP_HOME/units"
  cp -R "$repo/deploy" "$ERP_HOME/app/deploy"; echo new5678 > "$ERP_HOME/app/REVISION"; : > "$ERP_HOME/config/.env"
  export STUB_STATE=$ERP_HOME/stub STUB_LOG=$ERP_HOME/docker.log STUB_HEAD=0089_y ERP_LAN_UNIT_DIR=$ERP_HOME/units
  export ERP_RECOVER_SECONDS=0 ERP_HEALTH_SECONDS=0 ERP_DB_SECONDS=0
  : > "$STUB_LOG"; echo 0089_y > "$STUB_STATE/db_rev"; echo down > "$STUB_STATE/site"; echo new > "$STUB_STATE/image_latest"
  echo "hold new5678 0089_y old1234 0088_x old old1234 0088_x $ERP_HOME/dump old 0 0" > "$ERP_HOME/status/update-switch"
}
recover() { PATH="$stubs:$PATH" bash "$ERP_HOME/app/deploy/recover.sh" "$@"; }

case_name="the owner's command while the timer is busy"
waiting busy; holder "$ERP_HOME/status/update.lock" 4
before=$SECONDS; recover --accept > "$ERP_HOME/owner.out" 2>&1; rc=$?
check "it waited" [ $((SECONDS - before)) -ge 2 ]
check "it said for whom" grep -q 'сервер занят: проверка, PID 1, с 02:00 — жду до 15 мин' "$ERP_HOME/owner.out"
check "and did its work: exit 0" [ "$rc" = 0 ]
check "the new version is up" [ "$(cat "$STUB_STATE/site")" = up ]
check "nothing waits any more" [ -z "$(mark)" ]
wait

case_name="the timer while the owner's command is busy"
waiting aside; holder "$ERP_HOME/status/update.lock" 5
before=$SECONDS; recover > "$ERP_HOME/timer.out" 2>&1; rc=$?
check "it does not wait" [ $((SECONDS - before)) -le 3 ]
check "exit 0" [ "$rc" = 0 ]
check "docker is not asked for anything" [ ! -s "$STUB_LOG" ]
wait

case_name="the terminal of the owner's command is gone"
waiting terminal; export STUB_MIGRATION_SECONDS=4
PATH="$stubs:$PATH" bash "$ERP_HOME/app/deploy/recover.sh" --accept > "$ERP_HOME/owner.out" 2>&1 & terminal=$!
until grep -qs 'name erp-migrate' "$STUB_LOG"; do sleep 0.1; done
kill -9 "$terminal"; wait "$terminal" 2>/dev/null
check "it was in the middle" [ "$(mark)" = hold ]
finished() { grep -q 'работает новая версия new5678' "$ERP_HOME/status/recover-owner.log"; }
for _ in $(seq 1 150); do finished && break; sleep 0.2; done   # its last words come after the mark is gone
unset STUB_MIGRATION_SECONDS
check "it went on to the end" [ -z "$(mark)" ]
check "the site is up" [ "$(cat "$STUB_STATE/site")" = up ]
check "what it did can be read" finished

# --- auto-update.sh --------------------------------------------------------------------------------------------------
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.autocrlf GIT_CONFIG_VALUE_0=false
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t
mkdir -p "$work/bin"
printf '#!/usr/bin/env bash\nexit 0\n' > "$work/bin/systemctl"; chmod +x "$work/bin/systemctl"
installed() {  # name seconds — main has a new version whose update.sh takes so long and notes what it was given
  export ERP_HOME=$work/$1 ERP_GIT_REPO=$work/$1.git
  mkdir -p "$ERP_HOME/app/deploy" "$ERP_HOME/status" "$ERP_HOME/config" "$ERP_GIT_REPO/deploy"
  cp "$repo"/deploy/{auto-update,update-request,common}.sh "$ERP_HOME/app/deploy/"
  printf '#!/usr/bin/env bash\nexit 0\n' > "$ERP_HOME/app/deploy/recover.sh"
  echo key > "$ERP_HOME/config/github-deploy-key"; echo 0000000 > "$ERP_HOME/app/REVISION"
  cat > "$ERP_GIT_REPO/deploy/update.sh" <<S
echo "[\$ERP_APPROVED_MIGRATION]" >> "\$ERP_HOME/given"; sleep $2
S
  git -C "$ERP_GIT_REPO" init -q -b main; git -C "$ERP_GIT_REPO" add deploy/update.sh; git -C "$ERP_GIT_REPO" commit -qm c1
}
auto() { PATH="$work/bin:$PATH" bash "$ERP_HOME/app/deploy/auto-update.sh" "$@"; }
given() { { tr '\n' ' ' < "$ERP_HOME/given"; } 2>/dev/null; }
ask() { touch "$ERP_HOME/update-now"; [ -z "${1:-}" ] || echo "$1" > "$ERP_HOME/status/migration-approved"; }

case_name="the button with an approval while a scheduled run is on"
installed joined 4
auto > "$ERP_HOME/scheduled.out" 2>&1 & scheduled=$!
until [ -s "$ERP_HOME/given" ]; do sleep 0.1; done
ask 0300_x
auto --asked > "$ERP_HOME/asked.out" 2>&1; rc=$?
wait "$scheduled"
check "the scheduled run went without it, its own run right after got it" [ "$(given)" = "[] [0300_x] " ]
check "exit 0" [ "$rc" = 0 ]
check "the request is answered" [ ! -e "$ERP_HOME/update-now" ]
check "the approval is spent" [ ! -e "$ERP_HOME/status/migration-approved" ]
auto > "$ERP_HOME/night.out" 2>&1
check "the night run has nothing to use" [ "$(given)" = "[] [0300_x] [] " ]

case_name="a second request while the first one runs"
installed second 3; ask
auto --asked > "$ERP_HOME/asked.out" 2>&1 & first=$!
until [ -s "$ERP_HOME/given" ]; do sleep 0.1; done
ask 0301_y; wait "$first"
check "it is carried out right after, by the same unit" [ "$(given)" = "[] [0301_y] " ]
check "nothing is left" [ ! -e "$ERP_HOME/update-now" ]

case_name="the owner goes back from a version while its update waits for the lock"
installed banned 0
full=$(git -C "$ERP_GIT_REPO" rev-parse --short=7 HEAD)
holder "$ERP_HOME/status/update.lock" 4 "echo $full > '$ERP_HOME/status/banned-revision'"
auto > "$ERP_HOME/scheduled.out" 2>&1; rc=$?
check "it is not installed" [ -z "$(given)" ]
check "exit 0" [ "$rc" = 0 ]
check "the banner says why" grep -q 'отменена владельцем' "$ERP_HOME/status/update-status.json"
wait

case_name="the same version is installed another way while its update waits"
installed pushed 0
holder "$ERP_HOME/status/update.lock" 4 "echo $(git -C "$ERP_GIT_REPO" rev-parse --short=7 HEAD) > '$ERP_HOME/app/REVISION'"
auto > "$ERP_HOME/scheduled.out" 2>&1
check "it is not installed twice" [ -z "$(given)" ]
wait

case_name="a scheduled run while the timer repairs the site"
installed repair 0; holder "$ERP_HOME/status/auto-update.lock" 4
before=$SECONDS; auto > "$ERP_HOME/scheduled.out" 2>&1; rc=$?
check "it waits instead of giving up" [ $((SECONDS - before)) -ge 2 ]
check "and does its work" [ "$(given)" = "[] " ]
wait

case_name="the server stays busy"
installed stuck 0; ask; holder "$ERP_HOME/status/auto-update.lock" 6
ERP_AUTO_LOCK_WAIT=1 auto --asked > "$ERP_HOME/asked.out" 2>&1; rc=$?
check "exit 1, without going round and round" [ "$rc" = 1 ]
check "the request waits for the next try" [ -e "$ERP_HOME/update-now" ]
wait

echo "locks.test.sh: $passed passed, $failed failed"
[ "$failed" = 0 ]
