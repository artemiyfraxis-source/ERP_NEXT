#!/usr/bin/env bash
# Server auto-update (owner 01.10.2026: «обновления давай утром и вечером или вручную»). A systemd timer runs this at
# 2:00 and 6:00 MSK (owner 01.10: «давай обновы в 6 и в 2 ночи»; nightly backup is 3:00); `erp-update now` runs it at once. Install it once with
# deploy/install-auto-update.sh. Each run:
#   1. fetches main from GitHub with the read-only deploy key ($ERP_HOME/config/github-deploy-key), up to four attempts;
#   2. nothing new → clears a stale failure banner and exits;
#   3. unpacks the commit into app.new and runs update.sh (backup first, build, migrations, restart, health check);
#   4. failure → the previous code is started again and the ERP shows the red banner «Обновление не установилось» with
#      the reason in one line ($ERP_HOME/status/update-status.json, served by Caddy to anyone: our own words only, the
#      log stays on the server — `erp-update status`). A failed commit is retried at the
#      next two runs, then left until the next commit (`erp-update now` always tries). The database is NOT rolled back automatically: the
#      backup taken in step 4 is in backups/daily (restore.sh) if a migration of the failed version broke data.
# Full log of the last run: $ERP_HOME/status/update-last.log; history: journalctl -u erp-auto-update.
set -uo pipefail
ERP_UPDATE_STARTED=$(date +%s); export ERP_UPDATE_STARTED   # update.sh keeps within systemd's limit by it
export ERP_HOME=${ERP_HOME:-/opt/erp}
REPO=${ERP_GIT_REPO:-git@github.com:artemiyfraxis-source/ERP_NEXT.git}
key=$ERP_HOME/config/github-deploy-key
src=$ERP_HOME/src
status_dir=$ERP_HOME/status
status=$status_dir/update-status.json
attempts_file=$status_dir/auto-update.state
log=$status_dir/update-last.log
mkdir -p "$status_dir"; chmod 755 "$status_dir"
[ -f "$key" ] || { echo "нет ключа $key — автообновление не настроено (install-auto-update.sh)"; exit 0; }
export GIT_SSH_COMMAND="ssh -i $key -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=20 -o ServerAliveInterval=15 -o ServerAliveCountMax=4"
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=deploy/lock.sh
. "$here/lock.sh"
server_lock 0 || exit 0
state() { python3 "$here/serverstate.py" "$@"; }
# A press of the button (`erp-update now`, update-request.sh) is for the run that takes it, within the hour: found later, after a decision
# or by the night timer, it is no press any more. A press made while this run is at work starts no second run (systemd merges it
# into this one), so it is looked for again after the fetch and before the silent «nothing newer» exit.
asked=""
take_press() {  # → 0 if a press was there to take
  local age
  [ -f "$ERP_HOME/update-now" ] || return 1
  age=$(($(date +%s) - $(stat -c %Y "$ERP_HOME/update-now")))
  rm -f "$ERP_HOME/update-now"
  [ "$age" -ge 0 ] && [ "$age" -le 3600 ] || return 1
  asked=1
}
take_press

write_status() {  # kind reason retry
  python3 - "$status" "$1" "$2" "$3" <<'PY'
import json, sys, datetime
path, kind, reason, retry = sys.argv[1:5]
body = {"ok": False, "kind": kind, "reason": " ".join(reason.split())[:1000], "retry": retry or None,
        # The banner's time, and the button workflow (update-server.yml) fails fast on a status newer than its request:
        # UTC ISO 8601.
        "finished_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
open(path + ".tmp", "w", encoding="utf-8").write(json.dumps(body, ensure_ascii=False))
PY
  mv "$status.tmp" "$status"; chmod 644 "$status"
}
hold=$status_dir/update-hold   # a red data check waits for the owner, or he has gone back to the dump (serverstate.py)
clear_status() { [ "$(python3 -c "import json;print(json.load(open('$status')).get('kind',''))" 2>/dev/null)" = "${1:-}" ] && rm -f "$status"; }

# 0. HOLD: nothing is even fetched. What cannot be read or asked is HOLD too.
if [ -e "$hold" ]; then
  state answered >/dev/null 2>&1 || true
fi
if [ -e "$hold" ]; then
  if ! words=$(state refusal${asked:+-asked}); then
    write_status update "${words:-Автообновления остановлены: стоит отметка status/update-hold}" ""
    echo "${words:-стоит отметка $hold}"; exit 1
  fi
fi

# 1. Fetch.
fetch_log=$status_dir/fetch.log
: >"$fetch_log"
# Bounded in time (19.11.2026: an unbounded fetch hung 33 min). Fails here, before backup/migration, so nothing is half-applied.
# 29.12.2026: about one connection in ten from the server to GitHub is lost, and one of them stopped the whole update.
# Four attempts; the bound covers all of them together, pauses included.
timeout_retry() {  # seconds git clone|fetch … → 0, or the code of the last attempt
  local deadline=$((SECONDS + $1)) attempt=0 pause rc=1 left what=fetch
  shift
  [ "$2" != clone ] || what=clone
  for pause in 10 30 60 ""; do
    left=$((deadline - SECONDS)); [ "$left" -gt 0 ] || break   # `timeout 0` is no limit at all
    attempt=$((attempt + 1))
    echo "== $(date -Is) $what, попытка $attempt из 4" >>"$fetch_log"
    timeout -k 10 "$left" "$@" >>"$fetch_log" 2>&1; rc=$?
    [ "$rc" -ne 0 ] || return 0
    [ "$2" != clone ] || rm -rf "$src"
    echo "код $rc" >>"$fetch_log"
    echo "загрузка с GitHub: попытка $attempt из 4 не удалась (код $rc)"
    [ -z "$pause" ] || [ $((deadline - SECONDS)) -le "$pause" ] && break
    sleep "$pause"
  done
  return "$rc"
}
fetch_main() {  # → full; a press taken on the way is answered about main as it is after that press: fetched once more
  local frc
  while :; do
    frc=0
    if [ ! -d "$src/.git" ]; then
      rm -rf "$src"
      timeout_retry 900 git clone -q --branch main "$REPO" "$src" || frc=1   # a failed clone reads «не достучался», as before
    fi
    if [ "$frc" -eq 0 ]; then timeout_retry 600 git -C "$src" fetch -q origin main; frc=$?; fi
    # A failure too takes the press: the status written below is newer than it, and the button reads that at once.
    take_press && [ "$frc" -eq 0 ] || break
  done
  if [ "$frc" -ne 0 ]; then
    if [ "$frc" -eq 124 ] || [ "$frc" -eq 137 ]; then
      echo "загрузка с GitHub не уложилась в 10 минут, обновление прервано до изменений, следующий запуск повторит"
      write_status fetch "загрузка с GitHub не уложилась в 10 минут" ""
    else
      write_status fetch "сервер не достучался до GitHub" ""
    fi
    exit 1
  fi
  [ -f "$status" ] && clear_status fetch
  full=$(git -C "$src" rev-parse origin/main)
}
fetch_main
current=$(cat "$ERP_HOME/app/REVISION" 2>/dev/null || echo none)
# 2. Up to date (REVISION may be a short sha written by push.ps1).
if [ -n "$current" ] && [ "${full#"$current"}" != "$full" ]; then
  if [ -e "$hold" ] && ! state is-not-red; then   # the data is taken, this version does not answer, and main has nothing newer
    words=$(state refusal) || true
    write_status update "На main нет ничего новее $current. ${words:-Стоит отметка status/update-hold}" ""; exit 1
  fi
  # A button/`erp-update now` request must get an answer, or the workflow waits for its whole timeout (20.11.2026,
  # runs 44665483896 and 44723206031: main had already been installed). A scheduled run (no request) stays silent.
  if [ -z "$asked" ]; then
    if ! why=$(state healthy 2>&1); then
      write_status start "Версия $current установлена, но не работает: $why. Поставить её заново — кнопка «Обновить сервер»" ""; exit 1
    fi
    if ! take_press; then   # pressed while the health check ran: answered below
      [ -f "$status" ] && { clear_status update; clear_status start; }
      state protect || true
      echo "уже последняя версия: $current"; exit 0
    fi
    fetch_main
  fi
  if [ "${full#"$current"}" != "$full" ]; then   # still nothing newer
    if state installed "уже установлена $current; новых миграций нет" "$current" ""; then
      echo "уже последняя версия: $current"; exit 0
    fi
    echo "версия $current на месте, но не работает — ставлю её заново"
  fi
fi

# Retry budget for a failing commit: 3 scheduled runs; `erp-update now` ($ERP_HOME/update-now) always tries.
read -r failed_rev attempts _ 2>/dev/null < "$attempts_file" || { failed_rev=""; attempts=0; }
[ "$failed_rev" = "$full" ] || attempts=0
if [ "$attempts" -ge 3 ] && [ -z "$asked" ]; then exit 0; fi

# 3. Update.
short=$(git -C "$src" rev-parse --short=7 "$full")
echo "== $(date -Is) обновление $current → $short" | tee "$log"
[ ! -e "$hold" ] || state keep-code || { write_status update "Не сохранён код версии, к которой возвращаться, — ничего не изменено" ""; exit 1; }
rm -rf "$ERP_HOME/app.new"; mkdir -p "$ERP_HOME/app.new"
git -C "$src" archive "$full" | tar -x -C "$ERP_HOME/app.new"
echo "$short" > "$ERP_HOME/app.new/REVISION"
if bash "$ERP_HOME/app.new/deploy/update.sh" >>"$log" 2>&1; then
  rm -f "$attempts_file"; [ -f "$status" ] && clear_status update
  echo "OK: $short"; exit 0
fi

# 4. Failure: back to the previous code — but not from a database a migration has changed and nobody has checked.
attempts=$((attempts + 1)); echo "$full $attempts $(date +%s)" > "$attempts_file"
reason=$(grep '^ОБНОВЛЕНИЕ ОСТАНОВЛЕНО' "$log" | tail -1)   # update.sh's own words; any other line may quote data
if [ -e "$hold" ] && ! state is-not-red "$short"; then
  words=$(state refusal) || true   # names the owner's two commands, whatever has stopped the update
  write_status update "${words:-$reason}" ""
  exit 1
fi
if [ -d "$ERP_HOME/app.prev" ] && [ "$(cat "$ERP_HOME/app/REVISION" 2>/dev/null)" = "$short" ]; then
  echo "== откат на $(cat "$ERP_HOME/app.prev/REVISION")" >>"$log"
  state exchange app app.prev >>"$log" 2>&1 && rm -rf "$ERP_HOME/app.failed" && mv "$ERP_HOME/app.prev" "$ERP_HOME/app.failed"
  (cd "$ERP_HOME/app/deploy" && ./erp.sh build api && ./erp.sh up -d) >>"$log" 2>&1
fi
retry=""; [ "$attempts" -lt 3 ] && [ ! -e "$hold" ] && retry="повтор при следующем обновлении ($attempts из 3), сразу: erp-update now"
reason=${reason:-версия $short не поднялась, журнал на сервере: erp-update status}
if [ -e "$hold" ]; then words=$(state refusal) || true; reason="$reason. $words"; fi   # what still stands
write_status update "$reason" "$retry"
exit 1
