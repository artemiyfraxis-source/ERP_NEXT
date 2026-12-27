#!/usr/bin/env bash
# A data check that is red after a migration, from outside: update.sh, auto-update.sh and recover.sh with the real serverstate.py, git and
# files; docker is test/deploy/stubs/docker, restore.sh a fake one that ends as the case wants. WHICH way is right in which state —
# serverstate_test.py.
#   bash test/deploy/recover.test.sh
set -uo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
stubs=$(cd "$(dirname "$0")/stubs" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
work=$(cygpath -m "$work" 2>/dev/null || echo "$work")
# shellcheck source=test/deploy/python.sh
. "$repo/test/deploy/python.sh" || exit
passed=0 failed=0 rc=0
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.autocrlf GIT_CONFIG_VALUE_0=false
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t
git init -q -b main "$work/main.git"; cp -R "$repo/deploy" "$work/main.git/deploy"; git -C "$work/main.git" add -A; git -C "$work/main.git" commit -qm c1

red() {  # name — old1234 on 0088_x was updated to new5678 with a migration to 0089_y, and its data check is red
  home=$work/$1
  mkdir -p "$home/app" "$home/app.new" "$home/status" "$home/backups" "$home/config" "$home/stub" "$home/units"
  cp -R "$repo/deploy" "$home/app/deploy"; echo old1234 > "$home/app/REVISION"
  cp -R "$repo/deploy" "$home/app.new/deploy"; echo new5678 > "$home/app.new/REVISION"
  : > "$home/config/.env"; : > "$home/docker.log"; echo key > "$home/config/github-deploy-key"
  echo 0088_x > "$home/stub/db_rev"; echo up > "$home/stub/site"; echo old > "$home/stub/image_latest"; echo old > "$home/stub/image_of_api"; echo long-ago > "$home/stub/started"; echo 100 > "$home/stub/oid"
  export ERP_HOME=$home STUB_STATE=$home/stub STUB_LOG=$home/docker.log ERP_LAN_UNIT_DIR=$home/units ERP_MIN_FREE_PCT=0 ERP_HEALTH_TRIES=1
  export STUB_PLAN=$'head 0089_y\npending 0089_y 0' STUB_HEAD=0089_y STUB_BUILD_ID=new
  unset STUB_UP_FAILS STUB_CLIENT_DIES STUB_RM_FAILS
  STUB_PROD_MIGRATE_RC=24 STUB_PROD_MIGRATE_COMMITS=1 update
}
update() {  # -c: Windows refuses to move app.new while bash holds the script open
  PATH="$pybin:$stubs:$PATH" bash -c "$(cat "$home/app.new/deploy/update.sh")" "$home/app.new/deploy/update.sh" > "$home/out.log" 2>&1; rc=$?
}
recover() {
  : > "$home/docker.log"
  PATH="$pybin:$stubs:$PATH" bash "$home/recover/recover.sh" "$@" > "$home/out.log" 2>&1; rc=$?
}
auto() {  # [asked]
  : > "$home/docker.log"; [ -z "${1:-}" ] || touch "$home/update-now"
  PATH="$pybin:$stubs:$PATH" ERP_GIT_REPO="$work/main.git" bash "$home/app/deploy/auto-update.sh" > "$home/out.log" 2>&1; rc=$?
}
restores() {  # exit-code [exchanged] — the restore.sh of the version before
  local revision; revision=$(grep -lx old1234 "$home"/app*/REVISION "$home"/recover/app*/REVISION 2>/dev/null | head -1)
  [ -n "$revision" ] || { echo "FAIL [$case_name] the code of old1234 is gone"; failed=$((failed + 1)); return 1; }   # never a path without $home
  # shellcheck disable=SC2016 # its own variables
  printf '#!/usr/bin/env bash\necho "restore.sh $1" >> "$STUB_LOG"\n%s\nexit %s\n' \
    "${2:+echo 200 > \"\$STUB_STATE/oid\"; echo 0088_x > \"\$STUB_STATE/db_rev\"; echo up > \"\$STUB_STATE/site\"}" "$1" > "${revision%/*}/deploy/restore.sh"
}
check() {
  local what=$1; shift
  if "$@"; then passed=$((passed + 1)); else
    failed=$((failed + 1)); echo "FAIL [$case_name] $what (rc=$rc)"
    echo "--- out.log"; tail -15 "$home/out.log"; echo "--- docker.log"; tail -15 "$home/docker.log"; echo "--- status"; cat "$home"/status/update-* 2>/dev/null; echo "---"
  fi
}
has() { grep -q -F -- "$1" "$home/docker.log"; }
hasnt() { ! has "$1"; }
rev_is() { [ "$(cat "$home/$1/REVISION")" = "$2" ]; }
state() { sed -n 's/.*"state": "\([a-z]*\)".*/\1/p' "$home/status/update-hold" 2>/dev/null; }
says() { grep -q -F -- "$1" "$home/out.log"; }
banner() { grep -q -F -- "$1" "$home/status/update-status.json" 2>/dev/null; }
image_is() { [ "$(cat "$home/stub/image_latest")" = "$1" ]; }

case_name="a red data check"
red stands
check "the update is red" [ "$rc" = 1 ]
check "HOLD" [ "$(state)" = red ]
for asked in "" asked; do
  auto $asked
  check "${asked:-timer}: exit 1" [ "$rc" = 1 ]
  check "${asked:-timer}: GitHub is not even asked" [ ! -e "$home/src" ]
  check "${asked:-timer}: docker is asked only what the database is at" bash -c "! grep -v 'SELECT version_num' '$home/docker.log' | grep -q ."
  check "${asked:-timer}: the banner names both ways" banner "/recover/recover.sh --accept — данные верные"
  check "${asked:-timer}: …" banner "/recover/recover.sh --restore — вернуть базу"
done
check "the button's request is answered" [ ! -e "$home/update-now" ]
PATH="$stubs:$PATH" bash "$home/recover/recover.sh" > "$home/out.log" 2>&1; rc=$?
check "without a word: usage" [ "$rc" = 64 ]

case_name="--accept"
red accept; recover --accept
check "exit 0" [ "$rc" = 0 ]
check "the new version, its image" bash -c "[ \"\$(cat '$home/app/REVISION')\" = new5678 ] && [ \"\$(cat '$home/stub/image_latest')\" = new ]"
check "the site is up" [ "$(cat "$home/stub/site")" = up ]
check "the steps after an update" has "app.modules.identity.issue_logins"
check "no HOLD, no banner" bash -c "[ ! -e '$home/status/update-hold' ] && [ ! -e '$home/status/update-status.json' ]"
check "the result says who has decided" grep -q '"ok": true.*сверку принял владелец' "$home/status/update-result.json"
recover --accept
check "a second time there is nothing to decide" says "НЕ СДЕЛАНО: решать нечего"

case_name="--accept, the version does not answer"
red silent; export STUB_UP_FAILS=1; recover --accept; unset STUB_UP_FAILS
check "exit 1" [ "$rc" = 1 ]
check "the banner says what the button is for" banner "Исправление с main ставит кнопка"
check "HOLD stands, the decision is on it" grep -q '"accepted": "1"' "$home/status/update-hold"
auto
check "the timer installs nothing" [ ! -e "$home/src" ]

git -C "$work/main.git" rev-parse --short=7 HEAD > "$home/real"; mv "$home/status/update-hold" "$home/hold.json"
sed "s/new5678/$(cat "$home/real")/" "$home/hold.json" > "$home/status/update-hold"; cp "$home/real" "$home/app/REVISION"; rm -f "$home/status/update-result.json"; auto asked
check "the button with nothing newer on main: exit 1" [ "$rc" = 1 ]
check "no result says «уже установлена»" [ ! -e "$home/status/update-result.json" ]
check "the banner names what is left" banner "--restore"
check "HOLD stands" [ "$(state)" = red ]
mv "$home/hold.json" "$home/status/update-hold"; echo new5678 > "$home/app/REVISION"

case_name="a fix after --accept that does not help either"
fix() {  # name — accepted, silent; then the next version from the button
  red "$1"; export STUB_UP_FAILS=1; recover --accept
  mkdir -p "$home/app.new"; cp -R "$repo/deploy" "$home/app.new/"; echo fix9999 > "$home/app.new/REVISION"
  sleep 1   # the dumps of two updates are named by the second
  export STUB_PLAN=$'head 0090_z\npending 0090_z 0' STUB_HEAD=0090_z STUB_BUILD_ID=fix; update
}
fix silent-fix; unset STUB_UP_FAILS
check "its check is green, it does not answer: HOLD stands" grep -q '"rev": "fix9999".*"accepted": "1"' "$home/status/update-hold"
restores 0 exchanged; recover --restore --lose-data-since-dump
check "--restore still leads to the version that worked" rev_is app old1234
check "with the database of that time" [ "$(state) $(cat "$home/stub/db_rev")" = "restored 0088_x" ]
check "with its image" image_is old
export STUB_PROD_MIGRATE_RC=22; fix failed-fix; unset STUB_UP_FAILS STUB_PROD_MIGRATE_RC
check "its migration fails, the database is as it was: the earlier decision stands" grep -q '"rev": "new5678".*"accepted": "1"' "$home/status/update-hold"
restores 0 exchanged; recover --restore --lose-data-since-dump
check "and so does its --restore" rev_is app old1234
check "with the database of that time again" [ "$(state) $(cat "$home/stub/db_rev")" = "restored 0088_x" ]

case_name="a migration that has outlived its update.sh"
red alive; export STUB_ONE_OFF=erp-cli-run-1; recover --accept
check "a one-off command at work: refused, with its name" says "НЕ СДЕЛАНО: ещё работает разовая команда: erp-cli-run-1. Дождаться её или docker stop erp-cli-run-1"
check "the migration container is stopped first" has "rm -f erp-migrate"
check "nothing else is touched" hasnt "stop api worker"
unset STUB_ONE_OFF

case_name="only the client of the migration has died"
fresh() {  # name — like red(), but the update itself is the case
  red "$1"; rm -rf "$home/status/update-hold" "$home/app" "$home/app.prev"; cp -R "$repo/deploy" "$home/dep"; mkdir -p "$home/app" "$home/app.new"
  mv "$home/dep" "$home/app/deploy"; echo old1234 > "$home/app/REVISION"; cp -R "$repo/deploy" "$home/app.new/deploy"; echo new5678 > "$home/app.new/REVISION"
  echo 0088_x > "$home/stub/db_rev"; echo up > "$home/stub/site"; echo old > "$home/stub/image_latest"; echo old > "$home/stub/image_of_api"; : > "$home/docker.log"
  sleep 1   # the dumps of two updates are named by the second
}
fresh client; export STUB_CLIENT_DIES=1; update; unset STUB_CLIENT_DIES
check "the container is removed before the database is asked" bash -c "[ \"\$(grep -n 'rm -f erp-migrate' '$home/docker.log' | tail -1 | cut -d: -f1)\" -gt \"\$(grep -n 'name erp-migrate' '$home/docker.log' | head -1 | cut -d: -f1)\" ]"
check "nothing has changed: no mark" [ -z "$(state)" ]
check "the version before works" bash -c "[ \"\$(cat '$home/app/REVISION') \$(cat '$home/stub/site')\" = 'old1234 up' ]"
fresh stuck; export STUB_CLIENT_DIES=1 STUB_RM_FAILS=1; update; unset STUB_CLIENT_DIES
check "docker does not remove it: the mark stays" [ "$(state)" = red ]
check "api and worker stay stopped" [ "$(cat "$home/stub/site")" = down ]
recover --accept
check "nor does --accept go on" says "контейнер миграции erp-migrate не остановлен"
unset STUB_RM_FAILS; recover --accept
check "once it goes, --accept runs the version that fits" [ "$(state) $(cat "$home/app/REVISION")" = "restored old1234" ]

case_name="a press of the button from before the decision"
red press; touch "$home/update-now"; restores 0 exchanged; recover --restore; auto
check "the next timer run is no button" [ ! -e "$home/src" ]
red meanwhile; restores 0 exchanged
# shellcheck disable=SC2016 # a line of restore.sh
sed -i '1a : > "$ERP_HOME/update-now"' "$home"/app*/deploy/restore.sh
recover --restore
check "one that comes while the command is at work goes with it" [ "$(state) $(ls "$home/update-now" 2>/dev/null)" = "restored " ]
red late; touch -d '2 hours ago' "$home/update-now"; restores 0 exchanged; touch -d '2 hours ago' "$home/update-now"; recover --restore
touch -d '2 hours ago' "$home/update-now"; auto
check "nor is one that nobody has taken for hours" [ ! -e "$home/src" ]

case_name="«возвращено», main is what is in app/, and the site is down"
red down; restores 0 exchanged; recover --restore; git -C "$work/main.git" rev-parse --short=7 HEAD > "$home/app/REVISION"; echo down > "$home/stub/site"
rm -f "$home/status/update-result.json"; export STUB_UP_FAILS=1 STUB_PLAN="head 0088_x"; auto asked; unset STUB_UP_FAILS
check "nothing says «уже установлена»" bash -c "! grep -qs '\"ok\": true' '$home/status/update-result.json'"
check "the mark stands" [ "$(state)" = restored ]
check "the banner names the command" banner "recover.sh --accept"

case_name="--restore"
red back; restores 0 exchanged; recover --restore
check "exit 0" [ "$rc" = 0 ]
check "the dump right before the migration" grep -q -E 'restore.sh .*/backups/pre-update/erp_.*-final.dump$' "$home/docker.log"
check "the containers of the version before first" bash -c "grep -n -m1 'up --no-start --no-deps --force-recreate api worker' '$home/docker.log' | cut -d: -f1 | { read -r a; b=\$(grep -n -m1 '^restore.sh' '$home/docker.log' | cut -d: -f1); [ \"\$a\" -lt \"\$b\" ]; }"
check "its code and image" bash -c "[ \"\$(cat '$home/app/REVISION')\" = old1234 ] && [ \"\$(cat '$home/stub/image_latest')\" = old ]"
check "HOLD: «restored»" [ "$(state)" = restored ]
auto
check "the timer does not install the same version again" [ ! -e "$home/src" ]
check "the banner says what does" banner "пока не нажата кнопка «Обновить сервер»"
if ! command -v cygpath >/dev/null 2>&1; then   # Windows does not rename a folder a running script is open in; update-real.sh has it too
  export STUB_PLAN="head 0088_x" STUB_HEAD=0088_x STUB_BUILD_ID=main; auto asked
  check "the button does" rev_is app "$(git -C "$work/main.git" rev-parse --short=7 HEAD)"
  check "and takes HOLD off" [ ! -e "$home/status/update-hold" ]
fi

case_name="the copy does not go in"
for how in "1" "0"; do   # restore.sh gives up; it says «done», but the database is the same one
  red "fails$how"; echo 0088_x > "$home/stub/db_rev"; restores "$how"; recover --restore
  check "restore.sh ends with $how: exit 1" [ "$rc" = 1 ]
  check "restore.sh ends with $how: nothing says «restored»" [ "$(state)" = red ]
  check "restore.sh ends with $how: the banner says so" banner "не восстановлена (код $how), база прежняя"
  check "restore.sh ends with $how: api and worker are stopped" [ "$(cat "$home/stub/site")" = down ]
done
restores 0 exchanged; recover --restore
check "repeated, it goes in" [ "$(state)" = restored ]

case_name="somebody has started the site meanwhile"
red worked; restores 0 exchanged; echo tomorrow > "$home/stub/started"; recover --restore
check "refused, with the hours" says "после этой копии сайт запускали: всё, что записали за 0 ч 0 мин после копии, пропадёт"
check "nothing is touched" hasnt "stop api worker"
recover --restore --lose-data-since-dump
check "said in so many words: done" [ "$(state)" = restored ]

case_name="what the way back needs is gone"
red dump; echo x >> "$(find "$home/backups/pre-update" -name '*-final.dump')"; recover --restore
check "a damaged dump is not restored" bash -c "! grep -q 'pg_restore' '$home/docker.log'"
check "it says so, and that the version is ready for another dump" says "пропала или повреждена. Версия old1234 подготовлена"
check "the mark stands" [ "$(state)" = red ]
red image; echo old > "$home/stub/gone"; recover --restore
check "no image: the exact command" grep -q "docker build -t erp-next:old1234 --label erp.revision=old1234 --build-arg APP_REVISION=old1234 -f .*/app.prev/Dockerfile .*/app.prev" "$home/out.log"
echo again > "$home/stub/image_old1234"; restores 0 exchanged; recover --restore
check "a rebuilt one will do" image_is again

case_name="the auto-update of an older version has put the old code back"
red older; mv "$home/app" "$home/app.failed"; mv "$home/app.prev" "$home/app"; rm "$home/app/deploy/serverstate.py"; echo old > "$home/stub/image_latest"
check "HOLD is read the same" bash -c "! PATH='$pybin:$PATH' python3 '$home/recover/serverstate.py' update-refusal > /dev/null"
recover --accept
check "--accept puts the new version in its place" rev_is app new5678
check "with its image" image_is new

case_name="a mark nobody can read"
for text in "" '{"state": "red", "rev' '{"state": "paused"}' '{"state": "red"}'; do
  red "unreadable-${#text}"; printf '%s' "$text" > "$home/status/update-hold"
  auto asked
  check "«$text»: the button installs nothing" [ ! -e "$home/src" ]
  check "«$text»: the banner names the way out" banner "Отметка не читается"
  recover --restore
  check "«$text»: nothing is guessed" [ "$rc" = 1 ]
  check "«$text»: docker is not asked for anything" [ ! -s "$home/docker.log" ]
done

echo "recover.test.sh: $passed passed, $failed failed"
[ "$failed" = 0 ]
