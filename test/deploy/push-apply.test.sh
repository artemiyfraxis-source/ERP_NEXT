#!/usr/bin/env bash
# shellcheck disable=SC2016 # the stubs' own variables
# deploy/push-apply.sh — the server's half of push.ps1: which version may be put in by hand, what becomes of app.new, HOLD and the night
# timer afterwards. serverstate.py is the real one; update.sh of the version is a fake one, docker, systemctl and flock are stubs.
#   bash test/deploy/push-apply.test.sh
set -uo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
stubs=$(cd "$(dirname "$0")/stubs" && pwd)
work=$(mktemp -d); work=$(cygpath -m "$work" 2>/dev/null || echo "$work")
trap 'rm -rf "$work"' EXIT
# shellcheck source=test/deploy/python.sh
. "$repo/test/deploy/python.sh" || exit
passed=0 failed=0
printf '#!/usr/bin/env bash\necho "systemctl $*" >> "$ERP_HOME/calls"\n' > "$pybin/systemctl"; chmod +x "$pybin/systemctl"

setup() {  # name knows(1|0) — the server runs old1234; new5678 comes from the PC, with or without serverstate.py
  export ERP_HOME=$work/$1 ERP_PUSH_FROM=$work/$1/from STUB_LOG=$work/$1/docker.log STUB_STATE=$work/$1/stub
  mkdir -p "$ERP_HOME/app/deploy" "$ERP_HOME/status" "$ERP_HOME/config" "$ERP_HOME/stub" "$ERP_PUSH_FROM" "$ERP_HOME/tree/deploy"
  cp -R "$repo/deploy/." "$ERP_HOME/app/deploy/"; echo old1234 > "$ERP_HOME/app/REVISION"; : > "$ERP_HOME/config/.env"; : > "$STUB_LOG"
  mkdir -p "$ERP_HOME/app.new"; echo only-copy > "$ERP_HOME/app.new/REVISION"; : > "$ERP_HOME/calls"
  printf 'echo "update.sh lock=$ERP_UPDATE_LOCK_HELD pinned=$ERP_PINNED $(cat "$ERP_HOME/app.new/REVISION")" >> "$ERP_HOME/calls"; exit "${STUB_UPDATE_RC:-0}"\n' > "$ERP_HOME/tree/deploy/update.sh"
  [ "$2" = 0 ] || cp "$repo/deploy/serverstate.py" "$ERP_HOME/tree/deploy/"
  tar -cz -C "$ERP_HOME/tree" . > "$ERP_PUSH_FROM/app.tar.gz"
}
push() {  # of-main
  PATH="$pybin:$stubs:$PATH" bash "$repo/deploy/push-apply.sh" new5678 "$1" 0 lan > "$ERP_HOME/out.log" 2>&1; rc=$?
}
check() {
  local what=$1; shift
  if "$@"; then passed=$((passed + 1)); else
    failed=$((failed + 1)); echo "FAIL [$case_name] $what (rc=$rc)"; cat "$ERP_HOME/out.log" "$ERP_HOME/calls"; echo ---
  fi
}
calls_are() { [ "$(cat "$ERP_HOME/calls")" = "$1" ]; }
kept() { [ "$(cat "$ERP_HOME/app.new/REVISION")" = only-copy ] && [ ! -e "$ERP_HOME/app.push" ]; }

case_name="main's own version"
setup main 1; push 1
check "exit 0" [ "$rc" = 0 ]
check "update.sh of the version, under the lock, not pinned" calls_are "update.sh lock=1 pinned=0 new5678"

case_name="another version, chosen by a person"
setup chosen 1; push 0
check "exit 0" [ "$rc" = 0 ]
check "update.sh is told to leave HOLD" calls_are "update.sh lock=1 pinned=1 new5678"
check "it says what lets updates go on" grep -q 'кнопка «Обновить сервер»' "$ERP_HOME/out.log"

case_name="a version that does not know HOLD"
setup ancient 0; push 0
check "exit 0" [ "$rc" = 0 ]
check "the night timer goes off before it, and again after its last step has switched it on" calls_are "systemctl disable --now erp-auto-update.timer
update.sh lock=1 pinned=1 new5678
systemctl disable --now erp-auto-update.timer"
for left in update-hold update-switch; do
  case_name="a version that does not know HOLD, while $left is there"
  setup "ancient-$left" 0; echo '{"state": "started", "rev": "old1234", "reason": "x", "since": "y"}' > "$ERP_HOME/status/$left"; push 0
  check "refused" [ "$rc" = 1 ]
  check "nothing is done" calls_are ""
  check "it says why" grep -q 'не знает о HOLD' "$ERP_HOME/out.log"
  check "app.new is not touched" kept
done

case_name="an unfinished update"
setup unfinished 1; echo '{"state": "switching", "rev": "old1234", "from": "only-copy"}' > "$ERP_HOME/status/update-switch"; push 1
check "refused" [ "$rc" = 1 ]
check "nothing is done" calls_are ""
check "app.new, the only copy of the previous code, is not touched" kept

case_name="its update fails"
setup fails 1; STUB_UPDATE_RC=1 push 1
check "exit 1" [ "$rc" = 1 ]

echo "push-apply.test.sh: $passed passed, $failed failed"
[ "$failed" = 0 ]
