#!/usr/bin/env bash
# Server auto-update (owner 01.10.2026: «обновления давай утром и вечером или вручную»). A systemd timer runs this at
# 2:00 and 6:00 MSK (owner 01.10: «давай обновы в 6 и в 2 ночи»; nightly backup is 3:00); `erp-update now` runs it at once. Install it once with
# deploy/install-auto-update.sh. Each run:
#   1. fetches main from GitHub with the read-only deploy key ($ERP_HOME/config/github-deploy-key);
#   2. nothing new → clears a stale failure banner and exits;
#   3. unpacks the commit into app.new and runs update.sh (backup first, build, migrations, restart, health check);
#   4. failure → the previous code is started again and the ERP shows the red banner «Обновление не установилось» with
#      the reason in one line ($ERP_HOME/status/update-status.json, served by Caddy to anyone: our own words only, the
#      log stays on the server — `erp-update status`). A failed commit is retried at the
#      next two runs, then left until the next commit (`erp-update now` always tries). The database is NOT rolled back automatically: the
#      backup taken in step 4 is in backups/daily (restore.sh) if a migration of the failed version broke data.
# Full log of the last run: $ERP_HOME/status/update-last.log; history: journalctl -u erp-auto-update.
# Before anything else recover.sh looks whether the site answers and whether an earlier update was cut off half-way.
set -uo pipefail
export ERP_HOME=${ERP_HOME:-/opt/erp}
REPO=${ERP_GIT_REPO:-git@github.com:artemiyfraxis-source/ERP_NEXT.git}
key=$ERP_HOME/config/github-deploy-key
src=$ERP_HOME/src
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=deploy/common.sh
. "$here/common.sh"
log=$status_dir/update-last.log
mkdir -p "$status_dir"; chmod 755 "$status_dir"
[ -f "$key" ] || { echo "нет ключа $key — автообновление не настроено (install-auto-update.sh)"; exit 0; }
export GIT_SSH_COMMAND="ssh -i $key -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=20 -o ServerAliveInterval=15 -o ServerAliveCountMax=4"
# The 2-minute timer may be repairing the site right now: a run (and the `erp-update now` its banner advises) waits for it.
exec 9>>"$status_dir/auto-update.lock"
flock -w "${ERP_AUTO_LOCK_WAIT:-900}" 9 || { echo "сервер занят другим обновлением или восстановлением — запуск пропущен"; exit 1; }

write_uptodate() {  # revision: update-result.json in update.sh's «finished» format, so the workflow sees a fresh result
  python3 - "$status_dir/update-result.json" "$1" <<'PY'
import json, sys, datetime
path, rev = sys.argv[1:3]
try:
    last = json.load(open(path, encoding="utf-8"))
except (OSError, ValueError):
    last = {}
body = {"ok": True, "step": "finished", "message": "уже установлена %s; новых миграций нет" % rev, "revision": rev,
        "migration": last.get("migration", ""), "db_revision": last.get("db_revision", ""), "approve": "",
        "finished_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
open(path + ".tmp", "w", encoding="utf-8").write(json.dumps(body, ensure_ascii=False) + "\n")
PY
  chmod 644 "$status_dir/update-result.json.tmp" && mv "$status_dir/update-result.json.tmp" "$status_dir/update-result.json"
}

# The approval of a destructive migration belongs to the run it was asked with (the button, `erp-update now`), whatever comes
# of it. A scheduled run never has one: nobody is watching it.
ERP_APPROVED_MIGRATION=""
[ ! -f "$ERP_HOME/update-now" ] || ERP_APPROVED_MIGRATION=$(take_approval)
export ERP_APPROVED_MIGRATION

# The site: recover.sh → $up (0 — answers, 1 — does not, 2 — the data waits for the owner) and $site, its last word for the
# banner. The banner is written only where this run ends: the button workflow takes a fresh one for the end of its request.
look_at_site() {  # directory of recover.sh, seconds for a site that may be starting, seconds after its containers were started
  ERP_RECOVER_QUIET=1 ERP_RECOVER_SECONDS=${ERP_RECOVER_SECONDS:-$2} ERP_HEALTH_SECONDS=${ERP_HEALTH_SECONDS:-$3} bash "$1/recover.sh" >"$status_dir/recover.log" 2>&1; up=$?
  cat "$status_dir/recover.log"
  site=$(sed -n -e '/^САЙТ НЕ ПОДНЯТ/p' -e 's/^ПРЕРВАНО: //p' "$status_dir/recover.log" | tail -1)
  case "$up" in 0 | 1 | 2) ;; *) up=1 ;; esac
  [ "$up" = 0 ] || [ -n "$site" ] || site="САЙТ НЕ ПОДНЯТ: журнал на сервере — journalctl -u erp-auto-update"
}
end_with() { write_status "$@"; exit 1; }   # kind reason what-next

# 0. The site first: a run must not say «уже последняя версия» over a site that is down, and nothing goes over data that
# waits for the owner or a code switch that could not be put in order. A site that is merely down does not stop the update:
# the fix may be in it.
look_at_site "$here" 20 150   # short: the fix may be the update itself
if [ "$up" = 2 ]; then rm -f "$ERP_HOME/update-now"; end_with start "$site" ""; fi
if [ "$up" = 1 ] && grep -qs '^switching' "$marker"; then rm -f "$ERP_HOME/update-now"; end_with start "$site" "повтор каждые 2 минуты"; fi

# 1. Fetch.
fetch_log=$status_dir/fetch.log
# Bounded in time (19.11.2026: an unbounded fetch hung 33 min). Fails here, before backup/migration, so nothing is half-applied.
if [ ! -d "$src/.git" ]; then
  rm -rf "$src"
  timeout -k 10 900 git clone -q --branch main "$REPO" "$src" >"$fetch_log" 2>&1 || rm -rf "$src"
fi
timeout -k 10 600 git -C "$src" fetch -q origin main >"$fetch_log" 2>&1; frc=$?
if [ "$frc" -ne 0 ]; then
  if [ "$frc" -eq 124 ] || [ "$frc" -eq 137 ]; then
    echo "загрузка с GitHub не уложилась в 10 минут, обновление прервано до изменений, следующий запуск повторит"
    why="загрузка с GitHub не уложилась в 10 минут"
  else
    why="сервер не достучался до GitHub"
  fi
  [ "$up" = 0 ] || end_with start "$site; $why" "повтор при следующем обновлении"
  end_with fetch "${site:+$site; }$why" ""
fi
full=$(git -C "$src" rev-parse origin/main)
current=$(cat "$ERP_HOME/app/REVISION" 2>/dev/null || echo none)
# 2. Up to date (REVISION may be a short sha written by push.ps1).
if [ -n "$current" ] && [ "${full#"$current"}" != "$full" ]; then
  if [ "$up" != 0 ]; then
    echo "$current установлена, но сайт не отвечает"
    rm -f "$ERP_HOME/update-now"; end_with start "$site" "журнал на сервере: ./erp.sh logs api"
  fi
  rm -f "$public_status" "$attempts_file"
  # A button/`erp-update now` request must get an answer, or the workflow waits for its whole timeout (20.11.2026,
  # runs 44665483896 and 44723206031: main had already been installed). A scheduled run (no request) stays silent.
  [ -f "$ERP_HOME/update-now" ] && write_uptodate "$current"
  rm -f "$ERP_HOME/update-now"
  echo "уже последняя версия: $current"; exit 0
fi

# Retry budget for a failing commit: 3 scheduled runs; `erp-update now` ($ERP_HOME/update-now) always tries.
read -r failed_rev attempts _ 2>/dev/null < "$attempts_file" || { failed_rev=""; attempts=0; }
[ "$failed_rev" = "$full" ] || attempts=0
short=$(git -C "$src" rev-parse --short=7 "$full")
banned=$(cat "$banned_file" 2>/dev/null)
if [[ "$banned" =~ ^[0-9a-f]{7,}$ ]] && [ "${full#"$banned"}" != "$full" ]; then
  # The owner went back from this very version: neither the schedule nor the button installs it again.
  rm -f "$ERP_HOME/update-now"
  text="Версия $short отменена владельцем (recover.sh --restore)"
  [ "$up" = 0 ] || text="$site; $text"
  write_status update "$text" "не ставится, ждёт следующей версии"
  echo "$text"; exit 0
fi
if [ "$attempts" -ge 3 ] && [ ! -f "$ERP_HOME/update-now" ]; then
  # Its reason stays on the banner; a run that was cut off may have left none.
  if [ "$up" != 0 ]; then write_status start "$site" "$(what_next)"
  elif [ -n "$site" ] || [ ! -f "$public_status" ]; then write_status update "${site:-Версия $short не установилась}" "$(what_next)"; fi
  exit 0
fi
rm -f "$ERP_HOME/update-now"

# 3. Update. Counted before it starts: a run cut off by systemd is an attempt too.
attempts=$((attempts + 1)); echo "$full $attempts $(date +%s)" > "$attempts_file"
echo "== $(date -Is) обновление $current → $short" | tee "$log"
exec 8>>"$status_dir/update.lock"   # before the folder is touched: push.ps1 unpacks into the same one
flock -w 60 8 || end_with update "Идёт другое обновление" "повтор при следующем обновлении"
export ERP_UPDATE_LOCK_HELD=1
rm -rf "$ERP_HOME/app.new"; mkdir -p "$ERP_HOME/app.new"
git -C "$src" archive "$full" | tar -x -C "$ERP_HOME/app.new"
echo "$short" > "$ERP_HOME/app.new/REVISION"
ERP_UPDATE_STARTED=$(date +%s); export ERP_UPDATE_STARTED   # update.sh keeps within systemd's limit by it
if bash "$ERP_HOME/app.new/deploy/update.sh" >>"$log" 2>&1; then
  rm -f "$attempts_file" "$banned_file" "$public_status"
  echo "OK: $short"; exit 0
fi

# 4. Failure. update.sh stopped before the switch — nothing to do; after it — recover.sh puts things in order: the previous
# version back while the database is unchanged, the interrupted check finished when it has changed. Old code never goes
# over a changed database: it would not start.
reason=$(grep '^ОБНОВЛЕНИЕ ОСТАНОВЛЕНО' "$log" | tail -1)   # update.sh's own words; any other line may quote data
[ -n "$reason" ] || reason="версия $short не поднялась, журнал на сервере: erp-update status"
recovery=$here   # app/ of now: the new code after the switch, the running one before it
[ ! -f "$recovery/recover.sh" ] && [ -f "$ERP_HOME/app.new/deploy/recover.sh" ] && recovery=$ERP_HOME/app.new/deploy
exec 8>&-
look_at_site "$recovery" 20 300
if [ "$up" = 0 ] && [ "$(cat "$prod/REVISION" 2>/dev/null)" = "$short" ]; then
  rm -f "$attempts_file" "$banned_file" "$public_status"; write_uptodate "$short"
  echo "OK: $short — проверка после миграции закончена со второй попытки"; exit 0
fi
case "$up" in
  0) end_with update "$reason" "$(what_next)" ;;
  1) end_with start "$reason; $site" "$(what_next)" ;;
  *) end_with start "$site" "" ;;
esac
