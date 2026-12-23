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
  unset STUB_KILL_AT STUB_PROD_MIGRATE_RC STUB_PROD_MIGRATE_COMMITS STUB_UP_FAILS STUB_BUILD_ID STUB_REHEARSAL_MIGRATE_RC
  export ERP_HOME=$home STUB_STATE=$home/stub STUB_LOG=$home/docker.log STUB_PLAN=$2 STUB_HEAD
  STUB_HEAD=$(printf '%s\n' "$2" | awk '$1 == "head" { print $2 }')
  export ERP_MIN_FREE_PCT=0 ERP_HEALTH_TRIES=1 ERP_RECOVER_SECONDS=0 ERP_HEALTH_SECONDS=0 ERP_DB_SECONDS=0 ERP_LAN_UNIT_DIR=$home/units ERP_RECOVER_DETACHED=1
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
  # The docker call update.sh died at still holds its lock for a moment, as a real one would.
  if command -v flock >/dev/null 2>&1; then flock -w 30 "$home/status/update.lock" true; fi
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
fake_restore() {  # exit-code [database revision after it] — the restore.sh of the version that worked
  local folder=$home/app.prev
  [ ! -d "$home/app.kept" ] || folder=$home/app.kept
  cat > "$folder/deploy/restore.sh" <<R
#!/usr/bin/env bash
echo "\$1" > "\$ERP_HOME/restored"; echo RESTORE >> "\$STUB_LOG"
cat "\$ERP_HOME/status/banned-revision" > "\$ERP_HOME/banned-before" 2>/dev/null
cat "\$ERP_HOME/stub/image_latest" > "\$ERP_HOME/image-then"
if [ "$1" = 0 ]; then echo up > "\$ERP_HOME/stub/site"; echo 0088_x > "\$ERP_HOME/stub/db_rev"; fi
[ -z "${2:-}" ] || echo "${2:-}" > "\$ERP_HOME/stub/db_rev"
exit $1
R
}
dump_of() { cut -d' ' -f9 "$home/status/update-switch"; }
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
red_check working; fake_restore 0; echo up > "$home/stub/site"; touch -d '9 hours ago' "$(dump_of)"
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
red_check mayhave; fake_restore 0; touch -d '3 hours ago' "$(dump_of)"
sed -i -e 's/^hold /started /' -e 's/ 0 0$/ 1 0/' "$home/status/update-switch"; recover --restore
check "refused" [ "$rc" = 1 ]
check "nothing restored" [ ! -e "$home/restored" ]
touch "$(dump_of)"; recover --restore
check "refused as well when it worked for a few minutes only" [ "$rc" = 1 ]
sed -i 's/ 1 0$/ 0 0/' "$home/status/update-switch"; recover --restore
check "a version that never answered: nothing to lose, no question" [ "$rc" = 0 ]

case_name="a red check, then «вернуть копию»"
red_check restore; fake_restore 0
recover --restore
check "exit 0" [ "$rc" = 0 ]
check "from the dump taken right before the migration" bash -c "grep -q -E 'backups/pre-update/erp_.*-final.dump$' '$home/restored'"
check "the previous code is back" rev_is app old1234
check "with its image" image_is old
check "nothing to decide any more" [ -z "$(marker)" ]
check "the previous containers are made before the database comes back" before "up --no-start --no-deps --force-recreate api worker" RESTORE
check "the banner tells about it" banner "\"reason\": \"Обновление до new5678 отменено владельцем: база возвращена из копии, работает прежняя версия old1234"
check "it is banned before the database is touched" [ "$(cat "$home/banned-before")" = new5678 ]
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
for code in 2 137; do
  red_check "restore-$code"; fake_restore "$code"; recover --restore
  check "restore.sh ends with $code, the database is as it was: everything is" rev_is app new5678
  check "($code) its image too" image_is new
  check "($code) still waits" [ "$(marker)" = hold ]
done
red_check restore-killed; fake_restore 137 0088_x; recover --restore
check "killed after the databases were exchanged: the previous version stays" rev_is app old1234
check "and is started" [ "$rc" = 0 ]
check "the ban stays" [ "$(cat "$home/status/banned-revision")" = new5678 ]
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

# --- a version that never answered, and its fixes ----------------------------------------------------------------------
silent_version() {  # name — new5678 has changed the database (0089_y), its check is green, it does not answer
  setup "$1" "$migration"; export STUB_UP_FAILS=1; stopped_update; snapshot; recover
}
next_version() {  # revision plan image
  rm -rf "$home/app.new"; mkdir -p "$home/app.new"; cp -R "$repo/deploy" "$home/app.new/deploy"; echo "$1" > "$home/app.new/REVISION"
  export STUB_PLAN=$2 STUB_BUILD_ID=$3; STUB_HEAD=$(printf '%s\n' "$2" | awk '$1 == "head" { print $2 }')
  stopped_update
}
back_to_old() {  # the way back leads to the version that worked, whatever was tried since
  unset STUB_UP_FAILS; fake_restore 0; recover --restore
  check "--restore: exit 0" [ "$rc" = 0 ]
  check "the code that worked" rev_is app old1234
  check "its image" [ "$(cat "$home/image-then")" = old ]
  check "its database: the dump of the first migration" grep -qF "$1" "$home/restored"
  check "nothing is left of it" [ ! -e "$home/status/update-switch" ]
  check "the kept code neither" [ ! -d "$home/app.kept" ]
}
fix=$'head 0090_w\npending 0090_w 0'

case_name="its fix stops before the switch"
silent_version fixstops
check "it does not wait for a decision" [ "$(marker)" = started ]
first=$(dump_of)
export STUB_REHEARSAL_MIGRATE_RC=24; next_version fix9999 "$fix" newer; unset STUB_REHEARSAL_MIGRATE_RC
check "the fix was built" [ "$(cat "$home/stub/image_candidate")" = newer ]
check "the mark is still about the version in place" [ "$(cut -d' ' -f1,2 "$home/status/update-switch")" = "started new5678" ]
back_to_old "$first"

case_name="its fix stops before the switch, the dump cannot be restored"
silent_version fixstops2; export STUB_REHEARSAL_MIGRATE_RC=24; next_version fix9999 "$fix" newer; unset STUB_REHEARSAL_MIGRATE_RC
fake_restore 1; recover --restore
check "exit 1" [ "$rc" = 1 ]
check "the code in place is as before" rev_is app new5678
check "with ITS image, not the one of the fix" image_is new

case_name="its fix brings no migration and does not answer either"
silent_version fixsilent; first=$(dump_of)
next_version fix9999 "head 0089_y" newer; recover
check "exit 1" [ "$rc" = 1 ]
check "the version before it is back in place" rev_is app new5678
check "with its image" image_is new
check "and its mark with the way back" [ "$(cut -d' ' -f1,2,7,8 "$home/status/update-switch")" = "started new5678 old1234 0088_x" ]
check "the banner names it" banner "recover.sh --restore"
check "the code that worked is kept" rev_is app.kept old1234
next_version fix8888 "head 0089_y" newest; recover
check "one more fix that does not answer: the same" rev_is app new5678
back_to_old "$first"

case_name="its fix brings a migration and does not answer either"
silent_version fixmigrates; first=$(dump_of)
next_version fix9999 "$fix" newer; snapshot; recover
check "exit 1" [ "$rc" = 1 ]
check "the fix stays: the database has changed" rev_is app fix9999
check "the way back is still the version that worked" [ "$(cut -d' ' -f1,2,7,8 "$home/status/update-switch")" = "started fix9999 old1234 0088_x" ]
back_to_old "$first"

case_name="its fix answers"
silent_version fixworks; unset STUB_UP_FAILS; next_version fix9999 "head 0089_y" newer
check "the fix is in place" rev_is app fix9999
check "nothing to go back from" [ ! -e "$home/status/update-switch" ]
check "nor kept" [ ! -d "$home/app.kept" ]

# --- nobody starts the API past the owner ------------------------------------------------------------------------------
case_name="erp.sh while a red check waits"
red_check guard; : > "$home/docker.log"
guarded() { (unset ERP_HOLD_OK; PATH="$stubs:$PATH" bash "$home/app/deploy/erp.sh" "$@") > "$home/recover.log" 2>&1; rc=$?; }
for command in "up -d" "up -d caddy" "start api worker" "restart" "up -d --force-recreate db api"; do
  # shellcheck disable=SC2086 # words of a command
  guarded $command
  check "«$command» is refused" [ "$rc" = 3 ]
  check "«$command»: docker is not asked" [ ! -s "$home/docker.log" ]
done
check "it says how to decide" grep -q 'recover.sh --accept' "$home/recover.log"
guarded up -d db
check "the database alone may be started" [ "$rc" = 0 ]
guarded ps
check "looking is free" [ "$rc" = 0 ]
: > "$home/status/update-switch"; guarded up -d caddy
check "without a hold nothing is refused" [ "$rc" = 0 ]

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
  setup beside "$migration"; echo "switching new5678 0089_y old1234 0088_x old old1234 0088_x - old 0 0" > "$home/status/update-switch"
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
