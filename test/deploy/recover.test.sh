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
  export ERP_MIN_FREE_PCT=0 ERP_HEALTH_TRIES=1 ERP_RECOVER_SECONDS=0 ERP_HEALTH_SECONDS=0 ERP_DB_SECONDS=0 ERP_LAN_UNIT_DIR=$home/units
}
stopped_update() {  # update.sh runs to its own end
  local script=$home/app.new/deploy/update.sh
  PATH="$stubs:$PATH" bash -c "$(cat "$script")" "$script" > "$home/out.log" 2>&1
  : > "$home/docker.log"
}
killed_update() {  # docker call (a pattern) at which update.sh dies
  local script=$home/app.new/deploy/update.sh
  export STUB_KILL_AT=$1
  # -c: Windows refuses to move app.new while bash holds the script open (update.test.sh).
  { PATH="$stubs:$PATH" bash -c "echo \$\$ > '$home/stub/pid'; $(cat "$script")" "$script" > "$home/out.log" 2>&1; } 2> /dev/null
  unset STUB_KILL_AT
  : > "$home/docker.log"
}
recover() {  # [--accept | --restore [--lose-data-since-dump]]
  : > "$home/docker.log"; [ -n "${keep_banner:-}" ] || rm -f "$home/status/update-status.json"
  local script=$home/app/deploy/recover.sh   # -c: it moves its own folder, see above
  PATH="$stubs:$PATH" bash -c "$(cat "$script")" "$script" "$@" > "$home/recover.log" 2>&1; rc=$?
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
raised() { grep -q -E '(^| )up -d$' "$home/docker.log"; }
not_raised() { ! raised; }
rev_is() { [ "$(cat "$home/$1/REVISION")" = "$2" ]; }
marker() { cut -d' ' -f1 "$home/status/update-switch" 2>/dev/null; }
banner() { grep -q -F -- "$1" "$home/status/update-status.json" 2>/dev/null; }
before() { local a b; a=$(grep -n -F -- "$1" "$home/docker.log" | head -1 | cut -d: -f1); b=$(grep -n -F -- "$2" "$home/docker.log" | head -1 | cut -d: -f1)
  [ -n "$a" ] && [ -n "$b" ] && [ "$a" -lt "$b" ]; }
result() { grep -q -F -- "$1" "$home/status/update-result.json" 2>/dev/null; }
no_banner() { [ ! -e "$home/status/update-status.json" ]; }
snapshot() { mkdir -p "$home/status/integrity"; echo '{}' > "$home/status/integrity/before.json"; }
fake_restore() {  # exit-code — the restore.sh of the previous code
  # shellcheck disable=SC2016 # its own variables
  printf '#!/usr/bin/env bash\necho "$1" > "$ERP_HOME/restored"; echo RESTORE >> "$STUB_LOG"\n[ %s != 0 ] || echo up > "$ERP_HOME/stub/site"\nexit %s\n' "$1" "$1" > "$home/app.prev/deploy/restore.sh"
}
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
check "the banner says so" banner "САЙТ НЕ ПОДНЯТ: сайт не отвечал"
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
check "the banner tells what happened" banner "Обновление до new5678 прервано на середине: база не менялась, работает прежняя версия old1234"
check "and what comes next" banner "erp-update now"

case_name="killed between the swap of the folders and the next step"
setup swap "$migration"; killed_update "stop api worker"; mv "$home/app.prev" "$home/app.new"; recover
check "exit 0" [ "$rc" = 0 ]
check "the previous code is found and back" rev_is app old1234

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
echo down > "$home/stub/site"; snapshot; recover
check "exit 0" [ "$rc" = 0 ]
check "the check that was cut off runs" has "INTEGRITY_DIR=/integrity api sh -s"
check "so do the steps after an update" has "app.modules.identity.issue_logins"
check "no banner over a working site" no_banner
check "the new version stays" rev_is app new5678
check "with its image" image_is new
check "the site is started" raised
check "the mark is gone" [ -z "$(marker)" ]

case_name="killed after the migration, its check red"
setup red "$migration"; killed_update "* api sh -s"
echo down > "$home/stub/site"; snapshot
export STUB_PROD_MIGRATE_RC=24; recover; unset STUB_PROD_MIGRATE_RC
check "exit 2" [ "$rc" = 2 ]
check "the site is not started" not_raised
check "it waits for the owner" [ "$(marker)" = hold ]
check "the banner names both ways out" banner "поднять новую — recover.sh --accept, вернуть копию базы и прежнюю версию — recover.sh --restore"
check "the new code stays" rev_is app new5678
check "and the new image" image_is new
recover
check "the next run waits too" [ "$rc" = 2 ]
check "and starts nothing" not_raised
echo up > "$home/stub/site"; recover
check "the owner started it: exit 0" [ "$rc" = 0 ]
check "the wait is over" [ -z "$(marker)" ]
check "the steps after an update run" has "app.modules.identity.issue_logins"

red_check() {  # name — an update whose data check is red, stopped by itself
  setup "$1" "$migration"; export STUB_PROD_MIGRATE_RC=24 STUB_PROD_MIGRATE_COMMITS=1
  stopped_update; unset STUB_PROD_MIGRATE_RC STUB_PROD_MIGRATE_COMMITS
  snapshot; echo down > "$home/stub/site"
}
case_name="a red check, then «поднять новую»"
red_check accept; recover
check "it waits: exit 2" [ "$rc" = 2 ]
check "nothing started" not_raised
recover --accept
check "exit 0" [ "$rc" = 0 ]
check "the migration is finished first" has "INTEGRITY_DIR=/integrity api sh -s"
check "the new version is started" raised
check "it is the new one" rev_is app new5678
check "nothing to decide any more" [ -z "$(marker)" ]
check "the result of the update says how it ended" result '"ok": true, "step": "finished", "message": "установлена new5678; сверку принял владелец: recover.sh --accept"'
recover --accept
check "a second time there is nothing to accept" [ "$rc" = 1 ]

case_name="accepted, but the new version does not come up"
red_check acceptdown; export STUB_UP_FAILS=1; recover --accept; unset STUB_UP_FAILS
check "exit 1" [ "$rc" = 1 ]
check "it no longer waits: a fix from main may be installed" [ "$(marker)" = started ]
check "the banner names the way back" banner "recover.sh --restore; исправление с main ставится как обычно"
fake_restore 0; recover --restore
check "«вернуть копию» still works" [ "$rc" = 0 ]
check "the previous code is back" rev_is app old1234

case_name="«вернуть копию» while the site works"
red_check working; fake_restore 0; echo up > "$home/stub/site"; touch -d '9 hours ago' "$(cut -d' ' -f6 "$home/status/update-switch")"
recover --restore
check "refused" [ "$rc" = 1 ]
check "it says how much would be lost" grep -q 'сайт работает: всё, что записали за 9 ч 0 мин после копии, пропадёт' "$home/recover.log"
check "nothing changed: the code" rev_is app new5678
check "nor the containers" hasnt "force-recreate"
check "the database is not restored" [ ! -e "$home/restored" ]
recover --restore --lose-data-since-dump
check "said in so many words: done" [ "$rc" = 0 ]
check "the previous code is back" rev_is app old1234

case_name="«вернуть копию» after a version that may have worked"
red_check mayhave; fake_restore 0; touch -d '3 hours ago' "$(cut -d' ' -f6 "$home/status/update-switch")"
sed -i 's/^hold /started /' "$home/status/update-switch"; recover --restore
check "refused" [ "$rc" = 1 ]
check "nothing restored" [ ! -e "$home/restored" ]

case_name="a red check, then «вернуть копию»"
red_check restore; fake_restore 0
recover --restore
check "exit 0" [ "$rc" = 0 ]
check "from the dump taken right before the migration" bash -c "grep -q -E 'backups/pre-update/erp_.*-final.dump$' '$home/restored'"
check "the previous code is back" rev_is app old1234
check "with its image" image_is old
check "nothing to decide any more" [ -z "$(marker)" ]
check "the previous containers are made before the database comes back" before "up --no-start --no-deps --force-recreate api worker" RESTORE
check "the banner tells about it" banner "отменено владельцем: база возвращена из копии, работает прежняя версия old1234"
check "the same version is not installed again" [ "$(cat "$home/status/banned-revision")" = new5678 ]
check "the result says so too" result '"ok": false, "step": "restored"'

case_name="a red check, the dump cannot be restored"
red_check norestore; fake_restore 1; recover --restore
check "exit 2" [ "$rc" = 2 ]
check "everything is as it was: the new code" rev_is app new5678
check "the new image" image_is new
check "the previous code still kept" rev_is app.prev old1234
check "still waits for the owner" [ "$(marker)" = hold ]
check "with the containers of the new version" [ "$(grep -c -F -- '--force-recreate api worker' "$home/docker.log")" = 2 ]
check "the version is not banned" [ ! -e "$home/status/banned-revision" ]
red_check norestore2; sed -i 's/^hold /started /' "$home/status/update-switch"; fake_restore 1; recover --restore
check "after a version that did not come up: exit 1" [ "$rc" = 1 ]
check "a fix from main may still be installed" [ "$(marker)" = started ]

case_name="the check gave no answer once"
setup again "$migration"; export STUB_PROD_MIGRATE_RC=23 STUB_PROD_MIGRATE_COMMITS=1
stopped_update; unset STUB_PROD_MIGRATE_RC STUB_PROD_MIGRATE_COMMITS; snapshot; echo down > "$home/stub/site"; recover
check "asked again and green: exit 0" [ "$rc" = 0 ]
check "the new version stays" rev_is app new5678
check "and is started" raised

case_name="the database does not answer"
setup nodb "$migration"; killed_update "stop api worker"; : > "$home/stub/db_rev"; recover
check "exit 1" [ "$rc" = 1 ]
check "the mark stays for the next run" [ "$(marker)" = switching ]
sed -i 's/"finished_at": "[^"]*"/"finished_at": "2026-01-01T00:00:00Z"/' "$home/status/update-status.json"
keep_banner=1 recover
check "the timer finds the same again: the banner keeps its first moment" banner '"finished_at": "2026-01-01T00:00:00Z"'
check "the code is not touched" rev_is app new5678

case_name="killed after the migration, no snapshot to compare with"
setup nosnapshot "$migration"; killed_update "* api sh -s"
echo down > "$home/stub/site"; rm -rf "$home/status/integrity"; recover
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
check "the steps that were cut off run again" has "app.modules.identity.issue_logins"
check "nothing started again" not_raised
check "the mark is gone" [ -z "$(marker)" ]

case_name="a whole update leaves no mark"
setup whole "$migration"; killed_update "never"
check "no mark" [ -z "$(marker)" ]
check "the new version" rev_is app new5678

case_name="folders trade names without renameat2"
mkdir -p "$work/exchanged/a" "$work/exchanged/b" "$work/nopython"; echo a > "$work/exchanged/a/f"; echo b > "$work/exchanged/b/f"
printf '#!/usr/bin/env bash\nexit 1\n' > "$work/nopython/python3"; chmod +x "$work/nopython/python3"
swap() { (cd "$work/exchanged" && PATH="$work/nopython:$PATH" ERP_HOME=$work bash -c ". '$repo/deploy/common.sh'; exchange $1 $2") 2>/dev/null; }
swap a b
check "a and b" [ "$(cat "$work/exchanged/a/f" "$work/exchanged/b/f" | tr -d '\n')" = ba ]
swap a missing; code=$?
check "one is missing: refused" [ "$code" != 0 ]
check "the other keeps its name" [ "$(cat "$work/exchanged/a/f")" = b ]
check "nothing is left between" [ "$(cd "$work/exchanged" && echo *)" = "a b" ]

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
