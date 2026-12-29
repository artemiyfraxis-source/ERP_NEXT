#!/usr/bin/env bash
# deploy/auto-update.sh and deploy/update-request.sh against a local git repository: what the public update-status.json
# says after a failed update, and whose approval of a destructive migration counts. GitHub's API, systemctl and flock are
# stubs, update.sh is a fake one inside the repository.
#   bash test/deploy/auto-update.test.sh
set -uo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
passed=0 failed=0
py=""
for candidate in "$repo/backend/.venv/bin/python" "$repo/backend/.venv/Scripts/python.exe" python3 python; do
  if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c "import sys" >/dev/null 2>&1; then py=$candidate; break; fi
done
[ -n "$py" ] || { echo "auto-update.test.sh: SKIP — no Python"; exit 0; }
py=$(command -v "$py")   # by path: the stub below is called python3 itself and would start itself for ever
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.autocrlf GIT_CONFIG_VALUE_0=false
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t
native() { if command -v cygpath >/dev/null 2>&1; then cygpath -m "$1"; else printf '%s' "$1"; fi; }

bin=$work/bin; mkdir -p "$bin"
printf '#!/usr/bin/env bash\nexit 0\n' > "$bin/flock"
# shellcheck disable=SC2016  # the variables belong to the stubs
printf '#!/usr/bin/env bash\necho "$*" >> "$ERP_HOME/systemctl.log"\n' > "$bin/systemctl"
# shellcheck disable=SC2016
printf '#!/usr/bin/env bash\necho "$*" >> "$ERP_HOME/python.log"\nexec "%s" "$@"\n' "$py" > "$bin/python3"
# shellcheck disable=SC2016
printf '#!/usr/bin/env bash\necho "$1" >> "$ERP_HOME/sleep.log"\n' > "$bin/sleep"   # the pauses between attempts
# shellcheck disable=SC2016
printf '#!/usr/bin/env bash\necho "${!#}" >> "$ERP_HOME/curl.log"\n[ "$API_CODE" != 000 ] || exit 28\ncat "$ERP_HOME/run.json"; printf "\\n%%s" "$API_CODE"\n' > "$bin/curl"
chmod +x "$bin"/*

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
new_home() {
  ERP_HOME=$(native "$work")/$1; export ERP_HOME
  mkdir -p "$ERP_HOME/config" "$ERP_HOME/app" "$ERP_HOME/status"
  echo key > "$ERP_HOME/config/github-deploy-key"; echo 0000000 > "$ERP_HOME/app/REVISION"
}

# --- auto-update.sh --------------------------------------------------------------------------------------------------
new_version() {  # case-name body-of-update.sh
  new_home "$1"
  origin=$work/$1.git
  mkdir -p "$origin/deploy"; printf '%s\n' "$2" > "$origin/deploy/update.sh"
  git -C "$origin" init -q -b main && git -C "$origin" add deploy/update.sh && git -C "$origin" commit -qm c1
}
run_update() { out=$(PATH="$bin:$PATH" ERP_GIT_REPO="$origin" bash "$repo/deploy/auto-update.sh" 2>&1); rc=$?; }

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
check "a line of the log is not the reason" status_is '"Failing" not in str(s) and "не поднялась" in s["reason"]'

case_name="the next update succeeds"
printf 'exit 0\n' > "$origin/deploy/update.sh"; git -C "$origin" commit -qam c2
run_update
check "exit 0" [ "$rc" = 0 ]
check "the banner is taken off" [ ! -e "$ERP_HOME/status/update-status.json" ]

case_name="GitHub is out of reach"
new_home nofetch; origin=$work/missing.git
run_update
check "exit 1" [ "$rc" = 1 ]
check "says so, without git's output" status_is 's["kind"] == "fetch" and s["reason"] == "сервер не достучался до GitHub" and "log" not in s'

# A git that loses the connection: the first $FAILS calls of subcommand $FLAKY end as ssh does.
flaky=$work/flaky; mkdir -p "$flaky"
cat > "$flaky/git" <<SH
#!/usr/bin/env bash
for arg; do
  [ "\$arg" = "\$FLAKY" ] || continue
  echo x >> "\$ERP_HOME/calls"
  dest=\${!#}
  [ "\$arg" != clone ] || [ ! -e "\$dest" ] || echo "\$dest" >> "\$ERP_HOME/leftover"
  [ "\$(wc -l < "\$ERP_HOME/calls")" -gt "\$FAILS" ] && break
  [ "\$arg" != clone ] || { mkdir -p "\$dest/.git"; echo half > "\$dest/.git/partial"; }   # a clone cut off half way
  echo "ssh: connect to host github.com port 22: Connection timed out" >&2; exit "\${CODE:-128}"
done
exec "$(command -v git)" "\$@"
SH
cat > "$flaky/timeout" <<SH
#!/usr/bin/env bash
echo "\$*" >> "\$ERP_HOME/timeout.log"
exec "$(command -v timeout)" "\$@"
SH
chmod +x "$flaky/git" "$flaky/timeout"
# A pause that also moves the script's clock: by the pause itself, or by $PASSES seconds (an attempt that took long).
cat > "$work/clock.sh" <<'SH'
sleep() { echo "$1" >> "$ERP_HOME/sleep.log"; SECONDS=$((SECONDS + ${PASSES:-$1})); }
SH
run_flaky() {  # subcommand failures [exit-code]
  out=$(PATH="$flaky:$bin:$PATH" BASH_ENV="$work/clock.sh" FLAKY=$1 FAILS=$2 CODE=${3:-128} ERP_GIT_REPO="$origin" bash "$repo/deploy/auto-update.sh" 2>&1); rc=$?
}
counted() { [ "$(grep -c -- "$2" "$ERP_HOME/status/$3" 2>/dev/null)" = "$1" ]; }  # count pattern file-in-status
pauses() { [ "$(tr '\n' ' ' < "$ERP_HOME/sleep.log")" = "$1 " ]; }
# The seconds given to the attempts, in order, each within 10 of the expected (the real clock runs too); never 0 or less.
given() {  # seconds…
  local got want
  mapfile -t got < <(awk '$1 == "-k" && $2 == 10 && / git / {print $3}' "$ERP_HOME/timeout.log")
  [ "${#got[@]}" = "$#" ] || return 1
  for want; do
    [ "${got[0]}" -gt 0 ] && [ "${got[0]}" -le "$want" ] && [ "${got[0]}" -ge $((want - 10)) ] || return 1
    got=("${got[@]:1}")
  done
}
status_writes() { [ "$(grep -c 'update-status.json fetch ' "$ERP_HOME/python.log")" = "$1" ]; }
# shellcheck disable=SC2016  # $ERP_HOME belongs to update.sh
installs='touch "$ERP_HOME/updated"'

case_name="the connection is lost twice, the third attempt fetches"
new_version twice "$installs"
echo '{"ok": false, "kind": "fetch", "reason": "сервер не достучался до GitHub"}' > "$ERP_HOME/status/update-status.json"
run_flaky fetch 2
check "exit 0" [ "$rc" = 0 ]
check "the update runs" [ -e "$ERP_HOME/updated" ]
check "the banner is taken off" [ ! -e "$ERP_HOME/status/update-status.json" ]
check "no failure is written on the way" status_writes 0
check "three attempts in the log" counted 3 ' fetch, попытка ' fetch.log
check "each with its number and the ssh error" counted 2 'Connection timed out' fetch.log
check "pauses of 10 and 30 seconds" pauses "10 30"

case_name="the connection is lost four times"
new_version four "$installs"
git clone -q "$origin" "$ERP_HOME/src"
run_flaky fetch 4
check "exit 1" [ "$rc" = 1 ]
check "one status write" status_writes 1
check "the status, without the address" status_is 's["reason"] == "сервер не достучался до GitHub" and "@" not in str(s)'
check "four attempts in the log" counted 4 ' fetch, попытка ' fetch.log
check "pauses of 10, 30 and 60 seconds" pauses "10 30 60"
check "each attempt runs under timeout with what is left of 600 s" given 600 590 560 500
check "it is the fetch that is bounded" grep -qE '^-k 10 [0-9]+ git -C .*/src fetch -q origin main$' "$ERP_HOME/timeout.log"
check "nothing after the fetch ran" bash -c "[ ! -e '$ERP_HOME/updated' ] && [ ! -e '$ERP_HOME/app.new' ] && [ ! -e '$ERP_HOME/status/update-last.log' ]"

case_name="every attempt runs out of time"
new_version slow "$installs"
git clone -q "$origin" "$ERP_HOME/src"
run_flaky fetch 4 124
check "exit 1" [ "$rc" = 1 ]
check "says it did not fit" status_is 's["reason"] == "загрузка с GitHub не уложилась в 10 минут"'

case_name="the first clone, lost twice"
new_version reclone "$installs"
run_flaky clone 2
check "exit 0" [ "$rc" = 0 ]
check "the update runs" [ -e "$ERP_HOME/updated" ]
check "three clone attempts" counted 3 ' clone, попытка ' fetch.log

case_name="the first clone, lost four times"
new_version noclone "$installs"
run_flaky clone 4
check "exit 1" [ "$rc" = 1 ]
check "one status write" status_writes 1
check "no fetch after a failed clone" counted 0 ' fetch, попытка ' fetch.log
check "nothing is left of the clone" [ ! -e "$ERP_HOME/src" ]
check "each half-made clone is gone before the next attempt" [ ! -e "$ERP_HOME/leftover" ]
check "each clone attempt has what is left of 900 s" given 900 890 860 800

case_name="little time is left for the second attempt"
new_version tight "$installs"
git clone -q "$origin" "$ERP_HOME/src"
PASSES=580 run_flaky fetch 4
check "exit 1" [ "$rc" = 1 ]
check "the second attempt gets the remainder, and there is no third" given 600 20
check "no pause longer than what is left" pauses "10"
check "one status write" status_writes 1

case_name="the time is gone after the pause"
new_version spent "$installs"
git clone -q "$origin" "$ERP_HOME/src"
PASSES=700 run_flaky fetch 4
check "exit 1" [ "$rc" = 1 ]
check "no attempt with timeout 0 or less" given 600
check "one status write" status_writes 1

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
approved() { tr -d '\n' < "$ERP_HOME/status/migration-approved"; }
started() { [ -e "$ERP_HOME/update-now" ]; }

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

case_name="an ordinary request"
request "запрос обновления сервера: other"
ask 000
check "exit 0, GitHub's API is not needed" [ "$rc" = 0 ]
check "an earlier approval is taken off" [ -z "$(approved)" ]
check "the update starts" started

echo "auto-update.test.sh: $passed passed, $failed failed"
[ "$failed" = 0 ]
