#!/usr/bin/env bash
# shellcheck disable=SC2016 # patterns, not variables
# The three rules of the server, held by construction (deploy/lock.sh, deploy/serverstate.py), checked over EVERY place at once:
#   A  nothing changes without the lock, and whatever is started holds it on: every entry point while somebody else has the lock; a child
#      whose parent has died;
#   B  the mark goes in one place;
#   C  «установлена» is said in one place.
#   bash test/deploy/locks.test.sh      without flock (Git Bash) only B and C; in CI flock is mandatory
set -uo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
stubs=$(cd "$(dirname "$0")/stubs" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
work=$(cygpath -m "$work" 2>/dev/null || echo "$work")
flock=$(command -v flock || true)
# shellcheck source=test/deploy/python.sh
. "$repo/test/deploy/python.sh" || exit
passed=0 failed=0
check() {  # description condition...
  local what=$1; shift
  if "$@"; then passed=$((passed + 1)); else failed=$((failed + 1)); echo "FAIL [$case_name] $what"; tail -12 "$home/out.log" 2>/dev/null; echo ---; fi
}
sources() { (cd "$repo/deploy" && cat ./*.sh ./*.py ./*.ps1); }
one() { [ "$(grep -cE -- "$1" <<< "$2")" = 1 ]; }
none() { ! grep -E -- "$1" <<< "$2"; }

case_name="one place"; home=$work
machine=$(cat "$repo/deploy/serverstate.py"); shell=$(cd "$repo/deploy" && cat ./*.sh ./*.ps1 | grep -v '^ *#')
check "B: serverstate.py takes the mark off in one place" one 'self\.s\.remove_hold\(\)' "$machine"
check "B: and that is clear()" bash -c "sed -n '/def clear(/,/def installed(/p' '$repo/deploy/serverstate.py' | grep -q 'self.s.remove_hold()'"
check "B: no script removes the file" none '(rm|mv|unlink|>) .*(update-hold|"\$hold")' "$shell"
check "C: «ok: true» is written in one place" one '"ok": True' "$machine"
check "C: which is called in one place, inside clear()" one 'self\.s\.result\(' "$machine"
updating=$(cd "$repo/deploy" && grep -lF update-result.json ./*.sh ./*.ps1 | xargs cat | grep -v '^ *#')
check "C: no script that writes the result of an update writes it" none '"ok": *(true|True)|write_result true' "$updating"
check "A: serverstate.py starts everything in one place" one 'subprocess\.(run|Popen|call|check_output)\(' "$machine"
check "A: and there the lock is handed over" bash -c "sed -n '/def _spawn/,/def _write/p' '$repo/deploy/serverstate.py' | grep -q 'close_fds=False'"
check "app/ is never moved away: it only trades places, in one step" none 'mv [^;&]*("\$prod"|/app"|/app)( |$)' "$shell"
takers=$(cd "$repo/deploy" && grep -lE '^server_lock ' ./*.sh | tr -d './' | tr '\n' ' ')
check "A: every entry point takes it" [ "${takers//sh /.sh }" = "after-update.sh auto-update.sh recover.sh restore.sh update.sh " ]
check "A: none closes or reuses fd 9" none '(^|[^0-9])9(>|<|>>|>&|<&)' "$(grep -v 'exec 9>>"\$lock"' <<< "$shell" | grep -v 'exec 9>>/opt/erp/status/auto-update.lock' | grep -v '9>> "\$root/.lock"')"

if [ -z "$flock" ]; then
  echo "locks.test.sh: the lock itself is SKIPPED — no flock here (the server and CI have it)"; [ "${CI:-}" != true ] || failed=$((failed + 1))
  echo "locks.test.sh: $passed passed, $failed failed"; [ "$failed" = 0 ]; exit
fi

server() {  # name — a red data check waits; main has a new commit; a dump lies there; a version has come from the PC
  home=$work/$1
  mkdir -p "$home"/{app,app.new,app.prev,status,backups/daily,config,stub,units,recover,supplymap,tmp}
  for folder in app app.new app.prev; do cp -R "$repo/deploy" "$home/$folder/deploy"; done
  echo new5678 > "$home/app/REVISION"; echo next999 > "$home/app.new/REVISION"; echo old1234 > "$home/app.prev/REVISION"
  cp "$repo"/deploy/{recover.sh,lock.sh,serverstate.py} "$home/recover/"; : > "$home/config/.env"; echo key > "$home/config/github-deploy-key"
  echo dump > "$home/backups/daily/one.dump"; sha256sum < "$home/backups/daily/one.dump" | sed 's/-/one.dump/' > "$home/backups/daily/one.dump.sha256"
  cat > "$home/status/update-hold" <<J
{"state": "red", "rev": "new5678", "head": "0089_y", "image": "new", "old": "old1234", "was": "0088_x", "old_image": "old",
 "dump": "$home/backups/daily/one.dump", "taken": "$home/backups/daily/one.dump", "runs": "c0ffee@"}
J
  echo 0089_y > "$home/stub/db_rev"; echo down > "$home/stub/site"; echo new > "$home/stub/image_latest"; echo 100 > "$home/stub/oid"; : > "$home/docker.log"
  touch "$home/update-now"; tar -cz -C "$home/app.new" . > "$home/tmp/erp-app-push777-1.tar.gz"
  export ERP_HOME=$home STUB_STATE=$home/stub STUB_LOG=$home/docker.log ERP_LAN_UNIT_DIR=$home/units ERP_LOCK_WAIT=0 ERP_RESTORE_LOCK_WAIT=0
  export ERP_HEALTH_TRIES=1 ERP_MIN_FREE_PCT=0 STUB_PLAN="head 0089_y" STUB_HEAD=0089_y
  # What push.ps1 runs on the server, word for word but for the places — and never the two scripts that prepare a new machine: this may
  # be somebody's machine. /tmp/ first: $home itself may lie there.
  sed -n '/^\$remote = @"/,/^"@/p' "$repo/deploy/push.ps1" | sed -e '1d;$d' -e 's/\r$//' -e "s#/tmp/#$home/tmp/#g; s#/opt/erp#$home#g; s/\\\$rev/push777/g; s/\\\$name/push777-1/g; s/\\\$prep/0/g; s/\\\$Domain/lan/g" \
    -e 's/flock -w 60/flock -w 0/; s/bash [^ ]*\(prepare-host\|bootstrap\)\.sh[^;]*/exit 99/' > "$home/push.sh"
}
everything() { (cd "$home" && find . -type f ! -name out.log ! -name auto-update.lock -exec sha256sum {} + | sort -k2); }
start() { PATH="$pybin:$stubs:$PATH" "$@" > "$home/out.log" 2>&1; }
hold() { rm -f "$home/held" "$home/let-go"; ( exec 9>>"$home/status/auto-update.lock"; "$flock" 9; : > "$home/held"; until [ -e "$home/let-go" ]; do sleep 0.1; done ) & holds=$!
  until [ -e "$home/held" ]; do sleep 0.1; done; }
let_go() { : > "$home/let-go"; wait "$holds"; }

case_name="every entry point while the lock is taken"
server entries
entry() {  # what command... — changes nothing, says so
  local what=$1 before; shift; hold; before=$(everything); start "$@"; rc=$?
  check "$what: nothing on disk has changed" [ "$(everything)" = "$before" ]
  check "$what: docker is not asked for anything" [ ! -s "$home/docker.log" ]
  [ "$what" = auto-update.sh ] || check "$what: not 0" [ "$rc" != 0 ]
  let_go; : > "$home/docker.log"
}
check "the remote part of push.ps1 is what is tried" grep -qF "bash $home/app.push/deploy/update.sh" "$home/push.sh"
check "and it does not prepare this machine" none 'prepare-host|bootstrap|/opt/erp' "$(cat "$home/push.sh")"
entry auto-update.sh bash "$home/app/deploy/auto-update.sh"
entry "recover.sh --accept" bash "$home/recover/recover.sh" --accept
entry "recover.sh --restore" bash "$home/recover/recover.sh" --restore
entry restore.sh bash "$home/app/deploy/restore.sh" "$home/backups/daily/one.dump"
entry after-update.sh bash "$home/app/deploy/after-update.sh"
entry "push.ps1" bash "$home/push.sh"
entry update.sh bash "$home/app.new/deploy/update.sh"

case_name="the parent dies, the child goes on"
orphan() {  # command script — $script of the version waits; python alone is killed; nobody comes in until the script has ended
  server "orphan-$1"; [ "$1" != accept ] || cp -R "$repo/deploy" "$home/dep"
  for folder in app app.prev; do
    printf '#!/usr/bin/env bash\n: > "%s/child"\nuntil [ -e "%s/finish" ]; do sleep 0.1; done\n: > "%s/finished"\nexit 1\n' "$home" "$home" "$home" > "$home/$folder/deploy/$2"
  done
  PATH="$pybin:$stubs:$PATH" bash "$home/recover/recover.sh" "--$1" > "$home/out.log" 2>&1 & parent=$!
  for _ in $(seq 1 600); do [ ! -e "$home/child" ] || break; sleep 0.1; done
  check "$1: $2 is at work" [ -e "$home/child" ]
  kill -9 "$parent"; wait "$parent" 2>/dev/null; : > "$home/docker.log"
  start bash "$home/recover/recover.sh" --accept; rc=$?
  check "$1: nobody comes in while $2 works" bash -c "[ $rc = 1 ] && grep -q 'ничего не изменено, повторить позже' '$home/out.log'"
  check "$1: docker is not asked for anything" [ ! -s "$home/docker.log" ]
  : > "$home/finish"; for _ in $(seq 1 100); do [ ! -e "$home/finished" ] || break; sleep 0.1; done
  for _ in $(seq 1 100); do ( "$flock" -n 9 ) 9>>"$home/status/auto-update.lock" && break; sleep 0.1; done
  start bash "$home/recover/recover.sh" --accept   # after --accept there is nothing left to decide, and it says so
  check "$1: afterwards the command goes in" bash -c "! grep -q 'ничего не изменено, повторить позже' '$home/out.log'"
}
case_name="two folders trade places, and one is not there"
for missing in app app.prev; do
  server "without-$missing"; rm -rf "${home:?}/$missing"; before=$(everything); start python3 "$repo/deploy/serverstate.py" exchange app app.prev; rc=$?
  check "$missing: refused, by name" bash -c "[ $rc = 1 ] && grep -q 'нет папки .*/$missing — папки не переставлены' '$home/out.log'"
  check "$missing: the other one stays where it is" [ "$(everything)" = "$before" ]
done

if command -v cygpath >/dev/null 2>&1; then
  echo "locks.test.sh: the child of a dead parent is SKIPPED — a Windows Python does not hand fd 9 on (the server and CI are Linux)"
else
  case_name="two folders trade places"; server exchange
  start python3 -c "import pathlib, sys; sys.path.insert(0, '$repo/deploy'); import serverstate
pathlib.Path.rename = None   # not even one ordinary rename
serverstate.Server('$home').exchange('app', 'app.prev')"
  check "in one step, there is an app/ at any moment" [ "$(cat "$home/app/REVISION") $(cat "$home/app.prev/REVISION")" = "old1234 new5678" ]
  orphan restore restore.sh
  orphan accept after-update.sh
fi

echo "locks.test.sh: $passed passed, $failed failed"
[ "$failed" = 0 ]
