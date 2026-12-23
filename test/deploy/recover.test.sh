#!/usr/bin/env bash
# deploy/recover.sh against the stubbed docker: a site that is down is started, an update killed half-way (kill -9 at a
# chosen docker call, as systemd does at its time limit) is taken back or finished, data whose check is not green waits for
# the owner, and nothing is touched beside a running update.
#   bash test/deploy/recover.test.sh
set -uo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
stubs=$(cd "$(dirname "$0")/stubs" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
passed=0 failed=0 rc=0
migration=$'head 0089_y\npending 0089_y 0'

setup() {  # name plan — the production runs old1234, new5678 is unpacked
  home=$work/$1
  mkdir -p "$home/app" "$home/app.new" "$home/status" "$home/backups" "$home/config" "$home/stub" "$home/units"
  cp -R "$repo/deploy" "$home/app/deploy"; echo old1234 > "$home/app/REVISION"
  cp -R "$repo/deploy" "$home/app.new/deploy"; echo new5678 > "$home/app.new/REVISION"
  : > "$home/config/.env"; : > "$home/docker.log"
  echo 0088_x > "$home/stub/db_rev"; echo up > "$home/stub/site"; echo old > "$home/stub/image_latest"
  unset STUB_KILL_AT STUB_PROD_MIGRATE_RC STUB_PROD_MIGRATE_COMMITS STUB_UP_FAILS
  export ERP_HOME=$home STUB_STATE=$home/stub STUB_LOG=$home/docker.log STUB_PLAN=$2 STUB_HEAD
  STUB_HEAD=$(printf '%s\n' "$2" | awk '$1 == "head" { print $2 }')
  export ERP_MIN_FREE_PCT=0 ERP_HEALTH_TRIES=1 ERP_HEALTH_PAUSE=0 ERP_RECOVER_TRIES=1 ERP_LAN_UNIT_DIR=$home/units
}
killed_update() {  # docker call (a pattern) at which update.sh dies
  local script=$home/app.new/deploy/update.sh
  export STUB_KILL_AT=$1
  # -c: Windows refuses to move app.new while bash holds the script open (update.test.sh).
  { PATH="$stubs:$PATH" bash -c "echo \$\$ > '$home/stub/pid'; $(cat "$script")" "$script" > "$home/out.log" 2>&1; } 2> /dev/null
  unset STUB_KILL_AT
  : > "$home/docker.log"
}
recover() {
  : > "$home/docker.log"
  local script=$home/app/deploy/recover.sh   # -c: it moves its own folder, see above
  PATH="$stubs:$PATH" bash -c "$(cat "$script")" "$script" > "$home/recover.log" 2>&1; rc=$?
}
check() {  # description condition...
  local what=$1; shift
  if "$@"; then passed=$((passed + 1)); else
    failed=$((failed + 1)); echo "FAIL [$case_name] $what (rc=$rc)"
    echo "--- recover.log"; cat "$home/recover.log"; echo "--- docker.log"; tail -25 "$home/docker.log"; echo "---"
  fi
}
has() { grep -q -F -- "$1" "$home/docker.log"; }
hasnt() { ! has "$1"; }
said() { grep -q -F -- "$1" "$home/recover.log"; }
raised() { grep -q -E '(^| )up -d$' "$home/docker.log"; }
not_raised() { ! raised; }
rev_is() { [ "$(cat "$home/$1/REVISION")" = "$2" ]; }
marker() { cut -d' ' -f1 "$home/status/update-switch" 2>/dev/null; }
image_is() { [ "$(cat "$home/stub/image_latest")" = "$1" ]; }

# --- the site alone --------------------------------------------------------------------------------------------------
case_name="the site answers"
setup up "head 0088_x"; recover
check "exit 0" [ "$rc" = 0 ]
check "nothing started" not_raised

case_name="the site does not answer"
setup down "head 0088_x"; echo down > "$home/stub/site"; recover
check "exit 0" [ "$rc" = 0 ]
check "the containers are started" raised
recover
check "the next run finds it up" not_raised

case_name="the site stays down"
setup stays "head 0088_x"; echo down > "$home/stub/site"; export STUB_UP_FAILS=1; recover
check "exit 1" [ "$rc" = 1 ]
check "the last line says so" bash -c "tail -1 '$home/recover.log' | grep -q '^САЙТ НЕ ПОДНЯТ: '"

# --- an update killed half-way ---------------------------------------------------------------------------------------
case_name="killed with api and worker stopped, before the migration"
setup stop "$migration"; killed_update "stop api worker"
check "the new code is in place, the update is marked" [ "$(marker) $(cat "$home/app/REVISION")" = "switching new5678" ]
echo down > "$home/stub/site"; recover
check "exit 0" [ "$rc" = 0 ]
check "the previous code is back" rev_is app old1234
check "its image was never replaced" image_is old
check "a migration left running is stopped first" has "rm -f erp-migrate"
check "the site is started" raised
check "the mark is gone" [ -z "$(marker)" ]

case_name="killed inside the migration, nothing committed"
setup migrating "$migration"; export STUB_PROD_MIGRATE_RC=137; killed_update "* api sh -s"
check "the new image was already in place" image_is new
echo down > "$home/stub/site"; unset STUB_PROD_MIGRATE_RC; recover
check "exit 0" [ "$rc" = 0 ]
check "the previous code and image are back" rev_is app old1234
check "the image too" image_is old
check "the site is started" raised

case_name="killed after the migration, its check green"
setup migrated "$migration"; killed_update "* api sh -s"
echo down > "$home/stub/site"; mkdir -p "$home/status/integrity"; echo '{}' > "$home/status/integrity/before.json"; recover
check "exit 0" [ "$rc" = 0 ]
check "the check that was cut off runs" has "INTEGRITY_DIR=/integrity api sh -s"
check "the new version stays" rev_is app new5678
check "with its image" image_is new
check "the site is started" raised
check "the mark is gone" [ -z "$(marker)" ]

case_name="killed after the migration, its check red"
setup red "$migration"; killed_update "* api sh -s"
echo down > "$home/stub/site"; mkdir -p "$home/status/integrity"; echo '{}' > "$home/status/integrity/before.json"
export STUB_PROD_MIGRATE_RC=24; recover; unset STUB_PROD_MIGRATE_RC
check "exit 2" [ "$rc" = 2 ]
check "the site is not started" not_raised
check "it waits for the owner" [ "$(marker)" = hold ]
check "and says so" said "ждёт решения владельца"
recover
check "the next run waits too" [ "$rc" = 2 ]
check "and starts nothing" not_raised
echo up > "$home/stub/site"; recover
check "the owner started it: exit 0" [ "$rc" = 0 ]
check "the wait is over" [ -z "$(marker)" ]

case_name="killed after the migration, no snapshot to compare with"
setup nosnapshot "$migration"; killed_update "* api sh -s"
echo down > "$home/stub/site"; rm -rf "$home/status/integrity"; recover
check "exit 2" [ "$rc" = 2 ]
check "the site is not started" not_raised

case_name="killed on another revision"
setup between "$migration"; killed_update "stop api worker"; echo 0088_z > "$home/stub/db_rev"; recover
check "exit 2" [ "$rc" = 2 ]
check "the site is not started" not_raised

case_name="killed while the new version was starting, no migration"
setup starting "head 0088_x"; killed_update "up -d"
check "the update is marked" [ "$(marker)" = switching ]
recover
check "exit 0" [ "$rc" = 0 ]
check "the previous code is back" rev_is app old1234
check "with its image" image_is old

case_name="killed after the new version answered"
setup post "head 0088_x"; killed_update "*techcards.seed_library*"
check "the update is marked as started" [ "$(marker)" = started ]
recover
check "exit 0" [ "$rc" = 0 ]
check "the new version stays" rev_is app new5678
check "nothing started again" not_raised
check "the mark is gone" [ -z "$(marker)" ]

case_name="a whole update leaves no mark"
setup whole "$migration"; killed_update "never"
check "no mark" [ -z "$(marker)" ]
check "the new version" rev_is app new5678

if command -v flock >/dev/null 2>&1; then
  case_name="beside a running update"
  setup beside "$migration"; echo "switching new5678 0088_x 0089_y 1" > "$home/status/update-switch"
  (flock 8; sleep 20) 8>> "$home/status/update.lock" & holder=$!
  sleep 1; recover
  check "exit 0" [ "$rc" = 0 ]
  check "nothing touched" [ ! -s "$home/docker.log" ]
  check "the mark stays" [ "$(marker)" = switching ]
  pkill -P "$holder" 2>/dev/null; kill "$holder" 2>/dev/null; wait "$holder" 2>/dev/null
else
  echo "recover.test.sh: lock case skipped — no flock here (the server and CI have it)"
fi

echo "recover.test.sh: $passed passed, $failed failed"
[ "$failed" = 0 ]
