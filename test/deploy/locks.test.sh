#!/usr/bin/env bash
# Who waits for whom on the server, with the real flock, the real serverstate.py and real second processes (docker, GitHub and
# update.sh are stubs): the owner's `recover.sh --accept | --restore` waits for the 2-minute timer and names it, the timer steps
# aside, the owner's command outlives its terminal and is not wiped out by a second one, a request that comes while a run is on
# gets a run of its own, an approval never goes to a scheduled run, and what the owner decided while an update was waiting counts.
# Nothing here is timed: the one that holds the lock lets go only after the other one has said «сервер занят».
#   bash test/deploy/locks.test.sh      without flock (Git Bash) it is skipped and says so; in CI it is mandatory
set -uo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
stubs=$(cd "$(dirname "$0")/stubs" && pwd)
if ! command -v flock >/dev/null 2>&1; then
  echo "locks.test.sh: SKIPPED — no flock here (the server and CI have it)"
  [ "${CI:-}" != true ]; exit
fi
work=$(mktemp -d); work=$(cygpath -m "$work" 2>/dev/null || echo "$work")
trap 'rm -rf "$work"' EXIT
# shellcheck source=test/deploy/python.sh
. "$repo/test/deploy/python.sh" || exit
passed=0 failed=0
check() {  # description condition...
  local what=$1; shift
  if "$@"; then passed=$((passed + 1)); else
    failed=$((failed + 1)); echo "FAIL [$case_name] $what"; tail -20 "$ERP_HOME"/*.out "$ERP_HOME/status/"*.log 2>/dev/null; echo ---
  fi
}
until_true() {  # condition... — a state, not a time; two minutes only so that a broken test ends
  local end=$((SECONDS + 120))
  until "$@"; do [ "$SECONDS" -lt "$end" ] || { echo "waited in vain [$case_name]: $*"; return 1; }; sleep 0.1; done
}
busy() { grep -qs 'сервер занят: проверка, PID 1, с 02:00 — жду до 15 мин' "$1"; }
holder() {  # [command at the end] — another process that has the lock until `let_go`
  rm -f "$ERP_HOME/held" "$ERP_HOME/let-go"
  ( exec 8>>"$ERP_HOME/status/update.lock"; flock 8; echo "проверка, PID 1, с 02:00" > "$ERP_HOME/status/update.who"; : > "$ERP_HOME/held"
    until_true [ -e "$ERP_HOME/let-go" ]; eval "${1:-:}" ) & holds=$!
  until_true [ -e "$ERP_HOME/held" ]
}
let_go() { : > "$ERP_HOME/let-go"; wait "$holds"; }
state() { sed -n 's/.*"state": "\([a-z]*\)".*/\1/p' "$ERP_HOME/status/update-switch" 2>/dev/null; }
settled() { [ -z "$(state)" ]; }

server() {  # name revision — an installed version
  export ERP_HOME=$work/$1
  mkdir -p "$ERP_HOME/app" "$ERP_HOME/status" "$ERP_HOME/config" "$ERP_HOME/backups" "$ERP_HOME/stub" "$ERP_HOME/units"
  cp -R "$repo/deploy" "$ERP_HOME/app/deploy"; echo "$2" > "$ERP_HOME/app/REVISION"; : > "$ERP_HOME/config/.env"
  export STUB_STATE=$ERP_HOME/stub STUB_LOG=$ERP_HOME/docker.log STUB_HEAD=0089_y ERP_LAN_UNIT_DIR=$ERP_HOME/units
  export ERP_HEALTH_SECONDS=0 ERP_DB_SECONDS=0
  : > "$STUB_LOG"; echo 0089_y > "$STUB_STATE/db_rev"; echo up > "$STUB_STATE/site"; echo new > "$STUB_STATE/image_latest"; echo new > "$STUB_STATE/image_of_api"
}

# --- recover.sh ------------------------------------------------------------------------------------------------------
waiting() {  # name — a version whose red check waits for the owner
  server "$1" new5678; echo down > "$STUB_STATE/site"
  echo '{"state": "red", "rev": "new5678", "head": "0089_y", "image": "new", "old": "old1234", "was": "0088_x", "old_image": "old", "dump": "/none.dump"}' > "$ERP_HOME/status/update-switch"
}
recover() { PATH="$pybin:$stubs:$PATH" bash "$ERP_HOME/app/deploy/recover.sh" "$@"; }

case_name="the owner's command while the timer is busy"
waiting busy; holder
recover --accept > "$ERP_HOME/owner.out" 2>&1 & owner=$!
check "it says for whom it waits" until_true busy "$ERP_HOME/owner.out"
check "and does nothing meanwhile" [ ! -s "$STUB_LOG" ]
let_go; wait "$owner"; rc=$?
check "then does its work: exit 0" [ "$rc" = 0 ]
check "the new version is up" [ "$(cat "$STUB_STATE/site")" = up ]
check "nothing waits any more" settled

case_name="the timer while the owner's command is busy"
waiting aside; holder
recover > "$ERP_HOME/timer.out" 2>&1; rc=$?
check "it does not wait: over while the other one still holds the lock" [ ! -e "$ERP_HOME/let-go" ]
check "exit 0" [ "$rc" = 0 ]
check "docker is not asked for anything" [ ! -s "$STUB_LOG" ]
let_go

case_name="the terminal of the owner's command is gone, and he starts it again"
waiting terminal; export STUB_MIGRATION_WAITS=$ERP_HOME/migrated
recover --accept > "$ERP_HOME/owner.out" 2>&1 & terminal=$!
migrating() { grep -qs 'name erp-migrate' "$STUB_LOG"; }
until_true migrating
kill -9 "$terminal"; wait "$terminal" 2>/dev/null
check "it was in the middle" [ "$(state)" = red ]
recover --accept > "$ERP_HOME/again.out" 2>&1 & again=$!
second_waits() { grep -qs 'сервер занят: recover.sh --accept, PID ' "$ERP_HOME/again.out"; }
check "the second one waits for the first" until_true second_waits
: > "$STUB_MIGRATION_WAITS"; wait "$again"; rc=$?
unset STUB_MIGRATION_WAITS
check "the first one went on to the end" settled
check "the site is up" [ "$(cat "$STUB_STATE/site")" = up ]
check "the second one tells how the first has ended" grep -q 'пока ждали, закончилась команда: --accept в .* — сайт работает' "$ERP_HOME/again.out"
check "and has nothing to do itself" grep -q 'НЕ СДЕЛАНО: принимать нечего' "$ERP_HOME/again.out"
check "exit 1" [ "$rc" = 1 ]
check "each has a log of its own" [ "$(find "$ERP_HOME/status" -name 'owner-*.log' -size +0 | wc -l)" -eq 2 ]

# --- auto-update.sh --------------------------------------------------------------------------------------------------
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.autocrlf GIT_CONFIG_VALUE_0=false
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t
printf '#!/usr/bin/env bash\nexit 0\n' > "$pybin/systemctl"; chmod +x "$pybin/systemctl"
installed() {  # name — main has a new version whose update.sh notes what it was given and ends when $ERP_HOME/go is there
  server "$1" 0000000; export ERP_GIT_REPO=$work/$1.git; mkdir -p "$ERP_GIT_REPO/deploy"
  echo key > "$ERP_HOME/config/github-deploy-key"
  cat > "$ERP_GIT_REPO/deploy/update.sh" <<'S'
echo "[$ERP_APPROVED_MIGRATION]" >> "$ERP_HOME/given"
for _ in $(seq 1 1200); do [ ! -e "$ERP_HOME/go" ] || break; sleep 0.1; done
S
  git -C "$ERP_GIT_REPO" init -q -b main; git -C "$ERP_GIT_REPO" add deploy/update.sh; git -C "$ERP_GIT_REPO" commit -qm c1
}
auto() { PATH="$pybin:$stubs:$PATH" bash "$ERP_HOME/app/deploy/auto-update.sh" "$@"; }
given() { { tr '\n' ' ' < "$ERP_HOME/given"; } 2>/dev/null; }
ask() { touch "$ERP_HOME/update-now"; [ -z "${1:-}" ] || echo "$1" > "$ERP_HOME/status/migration-approved"; }
asked_waits() { grep -qs 'сервер занят: автообновление, PID ' "$ERP_HOME/asked.out"; }

case_name="the button with an approval while a scheduled run is on"
installed joined
auto > "$ERP_HOME/scheduled.out" 2>&1 & scheduled=$!
until_true [ -s "$ERP_HOME/given" ]
ask 0300_x
auto --asked > "$ERP_HOME/asked.out" 2>&1 & asked=$!
check "it waits for that run" until_true asked_waits
: > "$ERP_HOME/go"; wait "$scheduled"; wait "$asked"; rc=$?
check "the scheduled run went without it, its own run right after got it" [ "$(given)" = "[] [0300_x] " ]
check "exit 0" [ "$rc" = 0 ]
check "the request is answered" [ ! -e "$ERP_HOME/update-now" ]
check "the approval is spent" [ ! -e "$ERP_HOME/status/migration-approved" ]
auto > "$ERP_HOME/night.out" 2>&1
check "the night run has nothing to use" [ "$(given)" = "[] [0300_x] [] " ]

case_name="a second request while the first one runs"
installed second; ask
auto --asked > "$ERP_HOME/asked.out" 2>&1 & first=$!
until_true [ -s "$ERP_HOME/given" ]
sleep 1   # not a wait for anybody: the second request must have another second in its time
ask 0301_y; : > "$ERP_HOME/go"; wait "$first"
check "it is carried out right after, by the same unit" [ "$(given)" = "[] [0301_y] " ]
check "nothing is left" [ ! -e "$ERP_HOME/update-now" ]

while_waiting() {  # name command — the scheduled run waits; the one before it ends with that command
  installed "$1"; : > "$ERP_HOME/go"; holder "$2"
  auto > "$ERP_HOME/scheduled.out" 2>&1 & scheduled=$!
  check "it waits instead of giving up" until_true busy "$ERP_HOME/scheduled.out"
  check "and does nothing meanwhile" [ ! -s "$STUB_LOG" ]
  let_go; wait "$scheduled"; rc=$?
}
case_name="a scheduled run while the timer repairs the site"
while_waiting repair :
check "then it does its work" [ "$(given)" = "[] " ]

case_name="the owner goes back from a version while its update waits for the lock"
while_waiting back "echo '{\"reason\": \"владелец вернул копию базы\", \"since\": \"2026-12-23T02:10:00Z\"}' > '$work/back/status/update-hold'"
check "nothing is installed" [ -z "$(given)" ]
check "exit 0" [ "$rc" = 0 ]
check "the banner says why" grep -q 'Автообновления остановлены до нажатия кнопки: владелец вернул копию базы' "$ERP_HOME/status/update-status.json"

case_name="the same version is installed another way while its update waits"
while_waiting pushed "git -C '$work/pushed.git' rev-parse --short=7 HEAD > '$work/pushed/app/REVISION'"
check "it is not installed twice" [ -z "$(given)" ]

case_name="the server stays busy"
installed stuck; ask; holder
ERP_AUTO_LOCK_WAIT=1 auto --asked > "$ERP_HOME/asked.out" 2>&1; rc=$?
check "exit 1, without going round and round" [ "$rc" = 1 ]
check "the request waits for the next try" [ -e "$ERP_HOME/update-now" ]
let_go

echo "locks.test.sh: $passed passed, $failed failed"
[ "$failed" = 0 ]
