#!/usr/bin/env bash
# shellcheck disable=SC2016 # the stubs' own variables
# deploy/auto-update.sh and deploy/update-request.sh against a local git repository: when a version is installed, what the public
# update-status.json says after a run, and whose approval of a destructive migration counts. serverstate.py is the real one;
# GitHub's API, systemctl, flock and docker are stubs, update.sh is a fake one inside the repository.
#   bash test/deploy/auto-update.test.sh
set -uo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
passed=0 failed=0
stubs=$(cd "$(dirname "$0")/stubs" && pwd)
# shellcheck source=test/deploy/python.sh
. "$repo/test/deploy/python.sh" || exit
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.autocrlf GIT_CONFIG_VALUE_0=false
export ERP_FETCH_PAUSE=0
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t
native() { if command -v cygpath >/dev/null 2>&1; then cygpath -m "$1"; else printf '%s' "$1"; fi; }

bin=$work/bin; mkdir -p "$bin"
printf '#!/usr/bin/env bash\nexit 0\n' > "$bin/flock"
printf '#!/usr/bin/env bash\necho "$*" >> "$ERP_HOME/systemctl.log"\n' > "$bin/systemctl"
printf '#!/usr/bin/env bash\necho "${!#}" >> "$ERP_HOME/curl.log"\n[ "$API_CODE" != 000 ] || exit 28\ncat "$ERP_HOME/run.json"; printf "\\n%%s" "$API_CODE"\n' > "$bin/curl"
chmod +x "$bin"/*; bin=$bin:$pybin:$stubs

check() {  # description condition...
  local what=$1; shift
  if "$@"; then passed=$((passed + 1)); else
    failed=$((failed + 1)); echo "FAIL [$case_name] $what (rc=$rc)"; echo "$out"; cat "$ERP_HOME"/status/* 2>/dev/null; echo ---
  fi
}
status_is() {  # python expression over s — update-status.json as a dictionary
  PYTHONUTF8=1 "$py" -c 'import json, sys; s = json.load(open(sys.argv[1], encoding="utf-8")); sys.exit(not eval(sys.argv[2]))' \
    "$(native "$ERP_HOME/status/update-status.json")" "$1"
}
new_home() {  # an installed version that answers
  ERP_HOME=$(native "$work")/$1; export ERP_HOME
  mkdir -p "$ERP_HOME/config" "$ERP_HOME/app" "$ERP_HOME/status" "$ERP_HOME/stub"
  cp -R "$repo/deploy" "$ERP_HOME/app/deploy"; : > "$ERP_HOME/config/.env"
  echo key > "$ERP_HOME/config/github-deploy-key"; echo 0000000 > "$ERP_HOME/app/REVISION"
  export STUB_STATE=$ERP_HOME/stub STUB_LOG=$ERP_HOME/docker.log ERP_HEALTH_SECONDS=0 ERP_DB_SECONDS=0
  echo 0088_x > "$STUB_STATE/db_rev"; echo up > "$STUB_STATE/site"; echo old > "$STUB_STATE/image_latest"; echo old > "$STUB_STATE/image_of_api"
  : > "$STUB_LOG"; unset STUB_UP_FAILS
}
site_down() { echo down > "$STUB_STATE/site"; export STUB_UP_FAILS=1; }
hold() { printf '{"reason": "владелец вернул копию базы, версия aaa отменена", "since": "2026-12-23T02:10:00Z"}\n' > "$ERP_HOME/status/update-hold"; }

# --- auto-update.sh --------------------------------------------------------------------------------------------------
new_version() {  # case-name body-of-update.sh
  new_home "$1"
  origin=$work/$1.git
  mkdir -p "$origin/deploy"; printf '%s\n' "$2" > "$origin/deploy/update.sh"
  git -C "$origin" init -q -b main && git -C "$origin" add deploy/update.sh && git -C "$origin" commit -qm c1
}
run_update() {  # a scheduled run
  out=$(PATH="$bin:$PATH" ERP_GIT_REPO="$origin" bash "$ERP_HOME/app/deploy/auto-update.sh" 2>&1); rc=$?
}
press() { touch "$ERP_HOME/update-now"; answer; }
answer() {  # the unit of the button
  out=$(PATH="$bin:$PATH" ERP_GIT_REPO="$origin" bash "$ERP_HOME/app/deploy/auto-update.sh" --asked 2>&1); rc=$?
}
installed() { git -C "$origin" rev-parse --short=7 HEAD > "$ERP_HOME/app/REVISION"; }
no_update() { [ ! -e "$ERP_HOME/app.new" ]; }
unpacked() { [ -d "$ERP_HOME/app.new" ]; }

case_name="update.sh stopped with its own words"
new_version stopped 'echo "DETAIL:  Failing row contains (17, Пример Ф. И., 100)."; echo "ОБНОВЛЕНИЕ ОСТАНОВЛЕНО (rehearsal): репетиция не прошла; прод не тронут" >&2; exit 1'
run_update
check "exit 1" [ "$rc" = 1 ]
check "the reason is update.sh's line" status_is 's["reason"] == "ОБНОВЛЕНИЕ ОСТАНОВЛЕНО (rehearsal): репетиция не прошла; прод не тронут"'
check "only these keys: no log, no host clock" status_is 'sorted(s) == ["finished_at", "kind", "ok", "reason", "retry"]'
check "ok is false, the kind is update, a retry follows" status_is 's["ok"] is False and s["kind"] == "update" and "1 из 3" in s["retry"]'
check "finished_at is a UTC moment" status_is '__import__("datetime").datetime.strptime(s["finished_at"], "%Y-%m-%dT%H:%M:%SZ")'
check "the log stays on the server" grep -q 'Failing row' "$ERP_HOME/status/update-last.log"

case_name="update.sh was cut off"
new_version cut 'echo "DETAIL:  Failing row contains (17, Пример Ф. И., 100)."; exit 137'
run_update
check "exit 1" [ "$rc" = 1 ]
check "a line of the log is not the reason" status_is '"Failing" not in str(s) and "не установилась" in s["reason"]'

case_name="the next update succeeds"
printf 'exit 0\n' > "$origin/deploy/update.sh"; git -C "$origin" commit -qam c2
run_update
check "exit 0" [ "$rc" = 0 ]
check "the banner is taken off" [ ! -e "$ERP_HOME/status/update-status.json" ]

case_name="GitHub is out of reach"
new_home nofetch; origin=$work/missing.git
run_update
check "exit 1" [ "$rc" = 1 ]
check "says so, without git's output, and that nothing has changed" status_is 's["kind"] == "fetch" and s["reason"] == "сервер не достучался до GitHub — ничего не изменено" and "log" not in s'
check "asked three times" [ "$(grep -c 'GitHub не ответил (попытка' <<< "$out")" = 2 ]
check "nothing is unpacked, the version in place is the same" bash -c "[ ! -e '$ERP_HOME/app.new' ] && [ \"\$(cat '$ERP_HOME/app/REVISION')\" = 0000000 ]"

# --- the site before GitHub ------------------------------------------------------------------------------------------
case_name="the newest version is installed, the site is down for good"
new_version installed-down 'exit 0'; installed; site_down; press
check "exit 1, not «уже последняя версия»" [ "$rc" = 1 ]
check "the request is answered with the reason" status_is 's["kind"] == "start" and s["reason"].startswith("САЙТ НЕ ПОДНЯТ: версия ")'
check "no result says it went well" [ ! -e "$ERP_HOME/status/update-result.json" ]
unset STUB_UP_FAILS; press
check "the site is back: exit 0" [ "$rc" = 0 ]
check "the banner is taken off" [ ! -e "$ERP_HOME/status/update-status.json" ]

case_name="data waits for the owner"
new_version waits 'exit 0'; site_down
echo '{"state": "red", "rev": "0000000", "old": "aaa", "was": "0087_w", "dump": "x"}' > "$ERP_HOME/status/update-switch"; press
check "exit 1" [ "$rc" = 1 ]
check "a new version is not installed over it, by the button either" no_update
check "the banner names both commands" status_is '"решает владелец" in s["reason"] and "--accept" in s["retry"] and "--restore" in s["retry"]'

case_name="the site is down and the fix is on main"
new_version down-new 'cp "$ERP_HOME/status/update-status.json" "$ERP_HOME/seen" 2>/dev/null; echo up > "$STUB_STATE/site"; exit 0'
site_down; press
check "the update goes on: exit 0" [ "$rc" = 0 ]
check "it was unpacked" unpacked
check "while it runs nothing fresh tells the button it has failed" [ ! -e "$ERP_HOME/seen" ]
check "no banner is left" [ ! -e "$ERP_HOME/status/update-status.json" ]

case_name="asked for, GitHub is out of reach"
new_home askedfetch; good=$origin; origin=$work/missing.git; allow() { echo 0300_x > "$ERP_HOME/status/migration-approved"; }
allow; hold; press
check "exit 1" [ "$rc" = 1 ]
check "the banner asks to press again" status_is 's["kind"] == "fetch" and "ничего не изменено" in s["reason"] and "снова" in s["retry"]'
check "it was no update: no attempt is counted" [ ! -e "$ERP_HOME/status/auto-update.state" ]
check "no mark of a switch" [ ! -e "$ERP_HOME/status/update-switch" ]
check "the approval does not stay for the night" [ ! -e "$ERP_HOME/status/migration-approved" ]
check "HOLD stands" [ -s "$ERP_HOME/status/update-hold" ]
origin=$good

case_name="GitHub comes back between two tries"
new_version flicker 'exit 0'
printf '#!/usr/bin/env bash\nif [[ "$*" == *" fetch "* ]] && [ ! -e "$ERP_HOME/lost" ]; then : > "$ERP_HOME/lost"; exit 128; fi\nexec "%s" "$@"\n' "$(command -v git)" > "$pybin/git"; chmod +x "$pybin/git"
run_update; rm -f "$pybin/git"
check "the update goes on: exit 0" [ "$rc" = 0 ]
check "it was unpacked" unpacked

case_name="the site is down and the new version does not help"
new_version down-bad 'echo "ОБНОВЛЕНИЕ ОСТАНОВЛЕНО (build): не собралась"; exit 1'; site_down; run_update
check "exit 1" [ "$rc" = 1 ]
check "the banner has both" status_is 's["kind"] == "start" and "не собралась" in s["reason"] and "САЙТ НЕ ПОДНЯТ: " in s["reason"]'

case_name="an update cut off earlier is put in order, GitHub does not answer"
new_version repaired 'exit 0'; origin=$work/missing.git
echo '{"state": "switching", "rev": "aaa", "from": "0000000", "from_db": "0088_x", "from_image": "old", "image": "new"}' > "$ERP_HOME/status/update-switch"; press
check "exit 1" [ "$rc" = 1 ]
check "the banner has both" status_is 's["kind"] == "fetch" and "Обновление до aaa не закончено" in s["reason"] and "GitHub" in s["reason"]'
check "HOLD was set for it" [ -s "$ERP_HOME/status/update-hold" ]

case_name="a run killed during the update is an attempt"
new_version killed 'kill -9 "$(sed "s/.*PID \([0-9]*\),.*/\1/" "$ERP_HOME/status/update.who")"'
for _ in 1 2 3; do run_update; done
check "three attempts are counted" grep -q '"attempts": 3' "$ERP_HOME/status/auto-update.state"
rm -rf "$ERP_HOME/app.new"; run_update
check "the fourth scheduled run does not start it" no_update
check "and the banner says what to do" status_is '"не установилась за три попытки" in s["reason"] and "следующей версии" in s["retry"] and "кнопка" in s["retry"]'
git -C "$origin" commit -q --allow-empty -m fix; run_update
check "a new commit is tried" unpacked

case_name="HOLD"
new_version held 'exit 0'; hold; run_update
check "a scheduled run: exit 0" [ "$rc" = 0 ]
check "installs nothing" no_update
check "GitHub is not even asked" [ ! -e "$ERP_HOME/src" ]
check "the banner says why and since when" status_is 's["reason"] == "Автообновления остановлены до нажатия кнопки: владелец вернул копию базы, версия aaa отменена (2026-12-23T02:10:00Z)"'
git -C "$origin" commit -q --allow-empty -m next; git -C "$origin" commit -q --allow-empty -m "one more"; run_update
check "whatever is on main by now" no_update
site_down; run_update
check "the site is looked after all the same" grep -q -E '(^| )up -d$' "$STUB_LOG"
check "exit 1, and the banner says it is down" status_is 's["kind"] == "start" and "Автообновления остановлены" in s["reason"] and "САЙТ НЕ ПОДНЯТ" in s["reason"]'
unset STUB_UP_FAILS; echo up > "$STUB_STATE/site"
for text in "" '{"reason": "обор' '[]'; do
  printf '%s' "$text" > "$ERP_HOME/status/update-hold"; run_update
  check "a file nobody can read («$text») is HOLD too" no_update
  check "and says so" status_is '"причина не записана" in s["reason"]'
done
press
check "the button installs" unpacked
rm -rf "$ERP_HOME/app.new"; hold; installed; press
check "the button when main is what is here already: HOLD is off" [ ! -e "$ERP_HOME/status/update-hold" ]
check "no banner" [ ! -e "$ERP_HOME/status/update-status.json" ]

case_name="an approval is for one run that was asked for"
new_version approval 'echo "[$ERP_APPROVED_MIGRATION]" > "$ERP_HOME/given"; exit 1'
allow() { echo 0300_x > "$ERP_HOME/status/migration-approved"; }
given() { [ "$(cat "$ERP_HOME/given")" = "[$1]" ]; }
allow; press
check "the button's run gets it" given 0300_x
check "the run was red: the approval is spent all the same" [ ! -e "$ERP_HOME/status/migration-approved" ]
press
check "the next one has none" given ""
allow; touch "$ERP_HOME/update-now"; run_update
check "a scheduled run never has one, even with a request waiting" given ""
check "and leaves both to the run that was asked for" [ -e "$ERP_HOME/update-now" ]
check "the approval too" [ "$(cat "$ERP_HOME/status/migration-approved")" = 0300_x ]
touch -d '61 minutes ago' "$ERP_HOME/update-now"; rm -f "$ERP_HOME/given"; answer
check "a request nobody took for an hour is not carried out" [ ! -e "$ERP_HOME/given" ]
check "the banner says to press again" status_is '"запрос устарел" in s["reason"]'
allow; touch -d '61 minutes ago' "$ERP_HOME/status/migration-approved"; press
check "an hour later it is worth nothing" given ""
check "and is gone" [ ! -e "$ERP_HOME/status/migration-approved" ]

# --- update-request.sh -----------------------------------------------------------------------------------------------
requests=$work/requests.git
git init -q -b update-request "$requests"
request() {  # commit message
  git -C "$requests" commit -q --allow-empty -m "$1"
}
the_run() {  # actor triggering_actor branch title [path] [event]
  cat > "$ERP_HOME/run.json" <<J
{"event": "${6:-workflow_dispatch}", "head_branch": "$3", "path": "${5:-.github/workflows/update-server.yml}",
 "display_title": "$4", "actor": {"login": "$1"}, "triggering_actor": {"login": "$2"}, "repository": {"full_name": "Owner/ERP"}}
J
}
ask() {  # api-code
  rm -f "$ERP_HOME/update-now" "$ERP_HOME/curl.log"
  out=$(PATH="$bin:$PATH" API_CODE="$1" ERP_GITHUB_REPO=owner/ERP ERP_GITHUB_API=https://api.example.test \
    ERP_GIT_REPO="$requests" bash "$repo/deploy/update-request.sh" 2>&1); rc=$?
}
approved() { { tr -d '\n' < "$ERP_HOME/status/migration-approved"; } 2>/dev/null; }
started() { [ -e "$ERP_HOME/update-now" ]; }

case_name="the 2-minute timer and an update that is not finished"
new_home timer
printf '#!/usr/bin/env bash\necho called >> "$ERP_HOME/recover.calls"\n' > "$ERP_HOME/app/deploy/recover.sh"
timer() { out=$(PATH="$bin:$PATH" ERP_GIT_REPO="$requests" bash "$ERP_HOME/app/deploy/update-request.sh" 2>&1); rc=$?; }
calls() { [ "$(cat "$ERP_HOME/recover.calls" 2>/dev/null | wc -l)" -eq "$1" ]; }
timer; check "no mark: the site is left alone" calls 0
echo '{"state": "switching"}' > "$ERP_HOME/status/update-switch"; timer
check "a mark: recover.sh looks" calls 1
: > "$ERP_HOME/status/update-switch"; timer
check "a mark nobody can read too" calls 2

case_name="first run only remembers"
new_home request; request "запрос"
ask 200
check "nothing started" bash -c "[ ! -e '$ERP_HOME/update-now' ]"

case_name="the owner's button"
request "запрос обновления сервера: owner approve=0300_x run=77"
the_run Owner owner main "Обновить сервер approve=0300_x"
ask 200
check "exit 0" [ "$rc" = 0 ]
check "GitHub is asked about that very run" grep -qxF 'https://api.example.test/repos/owner/ERP/actions/runs/77' "$ERP_HOME/curl.log"
check "the revision is approved" [ "$(approved)" = 0300_x ]
check "the update starts" started

ignored() {  # description — the update starts, nothing is approved
  request "запрос approve=0300_x run=$((++number))"
  echo 0300_x > "$ERP_HOME/status/migration-approved"
  ask "${2:-200}"
  check "$1: not approved" [ -z "$(approved)" ]
  check "$1: the update still starts" started
}
case_name="approvals that do not count"
number=100
the_run other owner main "Обновить сервер approve=0300_x"; ignored "someone else pressed the button"
the_run owner other main "Обновить сервер approve=0300_x"; ignored "someone else repeated the run"
the_run owner owner topic "Обновить сервер approve=0300_x"; ignored "another branch"
the_run owner owner main "Обновить сервер approve=0299_w"; ignored "another revision"
the_run owner owner main "Обновить сервер"; ignored "a run without an approval"
the_run owner owner main "Обновить сервер approve=0300_x" .github/workflows/other.yml; ignored "another workflow"
the_run owner owner main "Обновить сервер approve=0300_x" "" push; ignored "not a button"
ignored "no such run" 404
echo 'not json' > "$ERP_HOME/run.json"; ignored "an unreadable answer"
request "запрос approve=0300_x"; ask 200
check "no run in the request: not approved" [ -z "$(approved)" ]
check "and GitHub is not asked" [ ! -e "$ERP_HOME/curl.log" ]

case_name="GitHub does not answer"
request "запрос approve=0300_x run=78"
the_run owner owner main "Обновить сервер approve=0300_x"
ask 000
check "exit 1" [ "$rc" = 1 ]
check "nothing started" bash -c "[ ! -e '$ERP_HOME/update-now' ]"
ask 200
check "the next run takes the same request" [ "$(approved)" = 0300_x ]
check "and starts the update" started

case_name="a request the server saw too late"
GIT_COMMITTER_DATE="@$(($(date +%s) - 3700)) +0000" request "запрос approve=0300_x run=77"
echo 0300_x > "$ERP_HOME/status/migration-approved"
ask 200
check "exit 0" [ "$rc" = 0 ]
check "the update does not start" bash -c "[ ! -e '$ERP_HOME/update-now' ]"
check "nothing is approved" [ -z "$(approved)" ]
check "GitHub's API is not asked" [ ! -e "$ERP_HOME/curl.log" ]
check "the banner and the button say to press again" status_is 's["ok"] is False and "запрос устарел" in s["reason"] and s["finished_at"].endswith("Z")'
rm -f "$ERP_HOME/status/update-status.json"; ask 200
check "it is not said twice" [ ! -e "$ERP_HOME/status/update-status.json" ]

case_name="a late request for what is installed by now"
late() { GIT_COMMITTER_DATE="@$(($(date +%s) - 3700)) +0000" request "запрос"; }
late; git -C "$requests" rev-parse --short=7 HEAD^ > "$ERP_HOME/app/REVISION"; ask 200
check "no false banner" [ ! -e "$ERP_HOME/status/update-status.json" ]
check "and no update" bash -c "[ ! -e '$ERP_HOME/update-now' ]"
git clone -q "$requests" "$ERP_HOME/src"; late; late
git -C "$ERP_HOME/src" fetch -q; git -C "$requests" rev-parse --short=7 HEAD > "$ERP_HOME/app/REVISION"; ask 200
check "nor when something newer is installed" [ ! -e "$ERP_HOME/status/update-status.json" ]
echo 0000000 > "$ERP_HOME/app/REVISION"; late; ask 200
check "an older version is installed: the banner is true" status_is '"запрос устарел" in s["reason"]'

case_name="an ordinary request"
request "запрос обновления сервера: other"
ask 000
check "exit 0, GitHub's API is not needed" [ "$rc" = 0 ]
check "an earlier approval is taken off" [ -z "$(approved)" ]
check "the update starts" started

echo "auto-update.test.sh: $passed passed, $failed failed"
[ "$failed" = 0 ]
