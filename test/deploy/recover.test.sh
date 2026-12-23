#!/usr/bin/env bash
# The entry points around serverstate.py — update.sh, recover.sh, auto-update.sh, erp.sh — with the real Python, git and files, only
# docker stubbed: what an operator types, which docker commands follow, what the banner says. WHICH decision is right in which
# state is tried out by serverstate_test.py (every sequence of events); here each kind of decision is seen once from outside.
#   bash test/deploy/recover.test.sh
set -uo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
stubs=$(cd "$(dirname "$0")/stubs" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
native() { if command -v cygpath >/dev/null 2>&1; then cygpath -m "$1"; else printf '%s' "$1"; fi; }
work=$(native "$work")
# shellcheck source=test/deploy/python.sh
. "$repo/test/deploy/python.sh" || exit
passed=0 failed=0 rc=0
migration=$'head 0089_y\npending 0089_y 0'
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.autocrlf GIT_CONFIG_VALUE_0=false ERP_FETCH_PAUSE=0
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t
printf '#!/usr/bin/env bash\nexit 0\n' > "$pybin/systemctl"; chmod +x "$pybin/systemctl"

setup() {  # name — the production runs old1234 on 0088_x
  home=$work/$1
  mkdir -p "$home/app" "$home/status" "$home/backups" "$home/config" "$home/stub" "$home/units" "$home/import"
  cp -R "$repo/deploy" "$home/app/deploy"; echo old1234 > "$home/app/REVISION"
  : > "$home/config/.env"; : > "$home/docker.log"; echo key > "$home/config/github-deploy-key"
  echo 0088_x > "$home/stub/db_rev"; echo up > "$home/stub/site"; echo old > "$home/stub/image_latest"; echo old > "$home/stub/image_of_api"
  unset STUB_PROD_MIGRATE_RC STUB_PROD_MIGRATE_COMMITS STUB_UP_FAILS STUB_BUILD_ID STUB_REHEARSAL_MIGRATE_RC
  export ERP_HOME=$home STUB_STATE=$home/stub STUB_LOG=$home/docker.log ERP_LAN_UNIT_DIR=$home/units
  export ERP_MIN_FREE_PCT=0 ERP_HEALTH_SECONDS=0 ERP_DB_SECONDS=0 ERP_RECOVER_DETACHED=1
}
version() {  # revision plan image — the next version, unpacked, and its update to the end
  rm -rf "$home/app.new"; mkdir -p "$home/app.new"; cp -R "$repo/deploy" "$home/app.new/deploy"; echo "$1" > "$home/app.new/REVISION"
  export STUB_PLAN=$2 STUB_BUILD_ID=$3 STUB_HEAD; STUB_HEAD=$(awk '$1 == "head" { print $2 }' <<< "$2")
  : > "$home/docker.log"
  # shellcheck disable=SC2016 # its own variable
  [ -z "${spy:-}" ] || printf 'cp "$ERP_HOME/status/update-switch" "$ERP_HOME/seen"\n' > "$home/app.new/deploy/after-update.sh"
  # -c: Windows refuses to move app.new while bash holds the script open.
  PATH="$pybin:$stubs:$PATH" bash -c "$(cat "$home/app.new/deploy/update.sh")" "$home/app.new/deploy/update.sh" > "$home/out.log" 2>&1; rc=$?
}
recover() {  # [--accept | --restore [--lose-data-since-dump]]
  : > "$home/docker.log"
  PATH="$pybin:$stubs:$PATH" bash -c "$(cat "$home/app/deploy/recover.sh")" "$home/app/deploy/recover.sh" "$@" > "$home/out.log" 2>&1; rc=$?
}
auto() {  # [--asked]
  PATH="$pybin:$stubs:$PATH" ERP_GIT_REPO="$work/main.git" bash -c "$(cat "$home/app/deploy/auto-update.sh")" "$home/app/deploy/auto-update.sh" "$@" > "$home/out.log" 2>&1; rc=$?
}
check() {  # description condition...
  local what=$1; shift
  if "$@"; then passed=$((passed + 1)); else
    failed=$((failed + 1)); echo "FAIL [$case_name] $what (rc=$rc)"
    echo "--- out.log"; tail -25 "$home/out.log"; echo "--- docker.log"; tail -25 "$home/docker.log"; echo "--- status"; cat "$home"/status/update-* 2>/dev/null; echo "---"
  fi
}
has() { grep -q -F -- "$1" "$home/docker.log"; }
hasnt() { ! has "$1"; }
raised() { grep -q -E '(^| )up -d$' "$home/docker.log"; }
rev_is() { [ "$(cat "$home/$1/REVISION")" = "$2" ]; }
state() { sed -n 's/.*"state": "\([a-z]*\)".*/\1/p' "$home/status/update-switch" 2>/dev/null; }
held() { [ -e "$home/status/update-hold" ]; }
banner() { grep -q -F -- "$1" "$home/status/update-status.json" 2>/dev/null; }
result() { grep -q -F -- "$1" "$home/status/update-result.json" 2>/dev/null; }
image_is() { [ "$(cat "$home/stub/image_latest")" = "$1" ]; }
before() { local a b; a=$(grep -n -F -- "$1" "$home/docker.log" | head -1 | cut -d: -f1); b=$(grep -n -F -- "$2" "$home/docker.log" | head -1 | cut -d: -f1)
  [ -n "$a" ] && [ -n "$b" ] && [ "$a" -lt "$b" ]; }
restores() {  # exit-code — the restore.sh of the code that worked; 0 brings its database back
  local folder; folder=$(dirname "$(grep -lx old1234 "$home"/app*/REVISION | head -1)")
  cat > "$folder/deploy/restore.sh" <<R
#!/usr/bin/env bash
echo "restore.sh \$1" >> "\$STUB_LOG"
[ $1 != 0 ] || { echo up > "\$STUB_STATE/site"; echo 0088_x > "\$STUB_STATE/db_rev"; }
exit $1
R
}
red() { export STUB_PROD_MIGRATE_RC=24 STUB_PROD_MIGRATE_COMMITS=1; version new5678 "$migration" new; unset STUB_PROD_MIGRATE_RC STUB_PROD_MIGRATE_COMMITS; }

case_name="the site alone"
setup alone; recover
check "it answers: exit 0" [ "$rc" = 0 ]
check "nothing is started" hasnt "up -d"
echo down > "$home/stub/site"; recover
check "it does not: the containers are started" raised
check "exit 0" [ "$rc" = 0 ]
export STUB_UP_FAILS=1; echo down > "$home/stub/site"; recover
check "for good: exit 1" [ "$rc" = 1 ]
check "the banner says what to press" banner "кнопка «Обновить сервер»"

case_name="a version that answers"
setup good; version new5678 "$migration" new
check "exit 0" [ "$rc" = 0 ]
check "the new code" rev_is app new5678
check "its image" image_is new
check "the dump right before the migration" has "--pre-update"
check "the steps after it" has "app.modules.identity.issue_logins"
check "no mark, no HOLD" [ -z "$(state)$(cat "$home/status/update-hold" 2>/dev/null)" ]
check "the result" result '"ok": true, "step": "finished"'

case_name="a version that has answered, before the steps after it"
setup answered; spy=1; version new5678 "$migration" new; unset spy
check "it is on disk that it worked" grep -q '"answered": 1' "$home/seen"
cp "$home/seen" "$home/status/update-switch"; echo down > "$home/stub/site"; export STUB_UP_FAILS=1; restores 0; recover --restore
check "cut off there and silent later: --restore says that work may be lost" grep -q 'версия new5678 уже работала: всё, что записали за ' "$home/out.log"
check "and does nothing" hasnt "restore.sh"

case_name="a red data check"
setup red; red
check "the update is red" [ "$rc" = 1 ]
check "the log's last words name both commands" grep -q '^ОБНОВЛЕНИЕ ОСТАНОВЛЕНО (compare): .*recover.sh --restore или recover.sh --accept' "$home/out.log"
check "it waits for the owner" [ "$(state)" = red ]
check "and nothing is installed by the timer" held
recover
check "recover.sh waits: exit 2" [ "$rc" = 2 ]
check "the API is not started" hasnt "up -d"
check "the banner names both" banner "recover.sh --restore или recover.sh --accept"
for command in "up -d" "up -d caddy" "start api worker" "restart" "up -d --force-recreate db api"; do
  : > "$home/docker.log"
  # shellcheck disable=SC2086 # words of a command
  PATH="$pybin:$stubs:$PATH" bash "$home/app/deploy/erp.sh" $command > "$home/out.log" 2>&1; rc=$?
  check "erp.sh $command is refused" [ "$rc" = 3 ]
  check "erp.sh $command: docker is not asked" [ ! -s "$home/docker.log" ]
done
PATH="$pybin:$stubs:$PATH" bash "$home/app/deploy/erp.sh" up -d db > "$home/out.log" 2>&1; rc=$?
check "the database alone may be started" [ "$rc" = 0 ]
version fix9999 "head 0089_y" newer
check "another update is refused before its build" [ "$rc" = 1 ]
check "nothing is built" hasnt "build -t"
check "it says what to do first" grep -q '^ОБНОВЛЕНИЕ ОСТАНОВЛЕНО (start): прошлое обновление не закончено' "$home/out.log"
recover --accept
check "--accept: exit 0" [ "$rc" = 0 ]
check "the migration is finished first" before "INTEGRITY_DIR=/integrity api sh -s" "issue_logins"
check "the new version stays" rev_is app new5678
check "nothing waits any more, HOLD is off" [ -z "$(state)$(cat "$home/status/update-hold" 2>/dev/null)" ]
check "the result says who decided" result "красную сверку принял владелец"
recover --accept
check "a second --accept has nothing to do: exit 1" [ "$rc" = 1 ]

case_name="a site started around a red data check"
setup around; red; echo up > "$home/stub/site"; recover
check "it is on disk that people may have worked" grep -q '"answered": 1' "$home/status/update-switch"
echo down > "$home/stub/site"; restores 0; recover --restore
check "--restore says so, though the site is down by now" grep -q 'уже работала: всё, что записали за ' "$home/out.log"

case_name="docker does not name an image"
setup noinspect; export STUB_INSPECT_RC=1; version new5678 "$migration" new; unset STUB_INSPECT_RC
check "refused" grep -q '^ОБНОВЛЕНИЕ ОСТАНОВЛЕНО (switch): docker не называет образ работающей версии — ничего не начато' "$home/out.log"
check "the code is the same" rev_is app old1234
check "nothing was stopped" hasnt "stop api worker"
check "no mark, no HOLD" [ ! -e "$home/status/update-hold" ]

case_name="docker does not tag the new image"
setup notag; export STUB_TAG_RC=1; version new5678 "head 0088_x" new; unset STUB_TAG_RC
check "the update is red" [ "$rc" = 1 ]
check "nothing says «установлена»" bash -c "! grep -q '\"ok\": true' '$home/status/update-result.json'"
check "HOLD" held
recover
check "the version before it is back" rev_is app old1234
check "with its image" image_is old
check "no mark" [ -z "$(state)" ]

case_name="the containers of the previous version go on"
setup keeps; export STUB_UP_KEEPS=1; version new5678 "head 0088_x" new; unset STUB_UP_KEEPS
check "the site answers, but nothing says «установлена»" bash -c "[ $rc = 1 ] && ! grep -q '\"ok\": true' '$home/status/update-result.json'"
check "HOLD" held

case_name="a mark nobody can read"
for text in "" '{"state": "red", "rev' '{"state": "paused", "rev": "old1234"}'; do
  setup "unreadable-${#text}"; echo down > "$home/stub/site"; printf '%s' "$text" > "$home/status/update-switch"; recover
  check "«$text»: exit 2" [ "$rc" = 2 ]
  check "«$text»: nothing is started" hasnt "up -d"
  check "«$text»: HOLD" held
  check "«$text»: the mark stays" [ "$(cat "$home/status/update-switch")" = "$text" ]
  check "«$text»: the banner names the way out" banner "README.md «Отметка не читается», затем удалить status/update-switch"
done
setup norevision; red; rm "$home/app/REVISION"; recover
check "app/REVISION is gone: the red check is not forgotten" [ "$(state)" = red ]
check "nothing is started" hasnt "up -d"

case_name="«вернуть копию»"
setup back; red; restores 0; recover --restore
check "exit 0" [ "$rc" = 0 ]
check "the containers of the previous version first" before "up --no-start --no-deps --force-recreate api worker" "restore.sh"
check "the dump right before the migration" grep -q -E 'restore.sh .*/backups/pre-update/erp_.*-final.dump$' "$home/docker.log"
check "then everything by the old compose file" before "restore.sh" "docker-compose.yml up -d"
check "the previous code" rev_is app old1234
check "its image" image_is old
check "no mark" [ -z "$(state)" ]
check "HOLD stays" held
check "the banner tells, and what lets updates go on" banner "Обновление до new5678 отменено владельцем: база возвращена из копии, версия old1234 работает"
check "…" banner "кнопка «Обновить сервер»"

case_name="«вернуть копию» does not go"
setup back-fails; red; restores 1; recover --restore
check "exit 2: it waits again" [ "$rc" = 2 ]
check "the new code is back in its place" rev_is app new5678
check "its image" image_is new
check "still red" [ "$(state)" = red ]
echo up > "$home/stub/site"; touch -d '9 hours ago' "$home"/backups/pre-update/*-final.dump; restores 0; recover --restore
check "the site works: refused, with the hours that would be lost" grep -q 'сайт работает: всё, что записали за 9 ч 0 мин после копии, пропадёт' "$home/out.log"
check "exit 1, nothing done" [ "$rc" = 1 ]
recover --restore --lose-data-since-dump
check "said in so many words: done" rev_is app old1234

case_name="the image of the version that worked was cleaned up"
setup pruned; red; restores 0; echo old > "$home/stub/pruned"; rm -f "$home/stub/image_keep-old"; recover --restore
check "refused" [ "$rc" = 1 ]
check "with the exact command" grep -q "docker build -t erp-next:keep-old --build-arg APP_REVISION=old1234 -f .*/app.prev/Dockerfile .*/app.prev" "$home/out.log"
check "before anything is changed" [ "$(state)" = red ]
check "the database is not touched" hasnt "restore.sh"
echo rebuilt > "$home/stub/image_keep-old"; recover --restore
check "a rebuilt one will do" [ "$rc" = 0 ]
check "it is the one that runs" image_is rebuilt

case_name="a version that does not answer, and its fixes"
setup silent; export STUB_UP_FAILS=1; version new5678 "$migration" new
check "the update is red" [ "$rc" = 1 ]
check "its data is checked, it has not answered" [ "$(state)" = started ]
export STUB_REHEARSAL_MIGRATE_RC=24; version fix7777 $'head 0090_w\npending 0090_w 0' newer; unset STUB_REHEARSAL_MIGRATE_RC
check "a fix stopped before the switch leaves everything" rev_is app new5678
version fix9999 "head 0089_y" newest
check "a fix that does not answer: the version before it is back in place" rev_is app new5678
check "with its own image" image_is new
unset STUB_UP_FAILS; restores 0; recover --restore
check "the way back leads to the one that worked" rev_is app old1234
check "with its image" image_is old
git init -q -b main "$work/main.git"; cp -R "$repo/deploy" "$work/main.git/deploy"; git -C "$work/main.git" add -A; git -C "$work/main.git" commit -qm c1
: > "$home/docker.log"; auto
check "the night run installs nothing: exit 0" [ "$rc" = 0 ]
check "the version that worked stays" rev_is app old1234
check "nothing is built" hasnt "build -t"
check "the banner says why and since when" banner "Автообновления остановлены до нажатия кнопки: владелец вернул копию базы, версия new5678 отменена (20"
if command -v cygpath >/dev/null 2>&1; then
  echo "recover.test.sh: the button's own switch is SKIPPED — Windows does not rename a folder a running script is open in (update-real.sh has it too)"
else
export STUB_PLAN="head 0088_x" STUB_HEAD=0088_x STUB_BUILD_ID=main; touch "$home/update-now"; auto --asked
check "the button installs what is on main: exit 0" [ "$rc" = 0 ]
check "it is in place" rev_is app "$(git -C "$work/main.git" rev-parse --short=7 HEAD)"
check "HOLD is off" [ ! -e "$home/status/update-hold" ]
check "no banner" [ ! -e "$home/status/update-status.json" ]
check "the request is answered" [ ! -e "$home/update-now" ]
fi

case_name="status/ cannot be written"
setup full; version new5678 "$migration" new; : > "$home/docker.log"
rm -rf "$home/status/update-hold.tmp"; mkdir -p "$home/status/update-hold.tmp/x"; version fix9999 "head 0089_y" newer
check "the update is refused" grep -q '^ОБНОВЛЕНИЕ ОСТАНОВЛЕНО (switch): не записывается папка status' "$home/out.log"
check "the code is the same" rev_is app new5678
check "the site was not touched" hasnt "up -d$"
check "no mark" [ -z "$(state)" ]

case_name="no suitable Python"
setup nopython; mkdir -p "$work/old-python"; printf '#!/usr/bin/env bash\nexit 1\n' > "$work/old-python/python3"; chmod +x "$work/old-python/python3"
for script in update auto-update recover; do
  : > "$home/docker.log"; mkdir -p "$home/app.new"; cp -R "$repo/deploy" "$home/app.new/"; echo new5678 > "$home/app.new/REVISION"
  folder=app; [ "$script" != update ] || folder=app.new
  PATH="$(cygpath -u "$work" 2>/dev/null || echo "$work")/old-python:$stubs:$PATH" bash "$home/$folder/deploy/$script.sh" > "$home/out.log" 2>&1; rc=$?
  check "$script.sh refuses" [ "$rc" = 1 ]
  check "$script.sh says what to install" grep -q 'apt-get install -y python3' "$home/out.log"
  check "$script.sh has changed nothing" [ ! -s "$home/docker.log" ]
done

echo "recover.test.sh: $passed passed, $failed failed"
[ "$failed" = 0 ]
