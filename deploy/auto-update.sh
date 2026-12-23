#!/usr/bin/env bash
# Server auto-update (owner 01.10.2026: «обновления давай утром и вечером или вручную»). A systemd timer runs this at
# 2:00 and 6:00 MSK (owner 01.10: «давай обновы в 6 и в 2 ночи»; nightly backup is 3:00). `erp-update now` and the button run it
# at once in a unit of their own (erp-update-now.service, `--asked`): only such a run answers the request file
# $ERP_HOME/update-now and may use the approval of a destructive migration; a run that finds the server busy waits. Install it once with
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

# --asked: one run for every request. One that comes while a run is on gets a run of its own right after it.
if [ "${1:-}" = --asked ]; then
  rc=0
  while [ -f "$ERP_HOME/update-now" ]; do
    asked_at=$(stat -c '%i %Y' "$ERP_HOME/update-now")
    if [ $(($(date +%s) - ${asked_at#* })) -gt "${ERP_REQUEST_MAX_AGE:-3600}" ]; then
      rm -f "$ERP_HOME/update-now" "$approved_file"
      write_status update "запрос устарел — нажмите «Обновить сервер» снова" ""
      echo "запрос устарел (старше часа) — не выполняется"; exit 0
    fi
    rc=0; timeout -k 60 "${ERP_RUN_LIMIT:-3600}" bash "$prod/deploy/auto-update.sh" --one-asked || rc=$?
    # Not taken (the server stayed busy, no key): update-request.sh starts this unit again.
    [ "$(stat -c '%i %Y' "$ERP_HOME/update-now" 2>/dev/null)" != "$asked_at" ] || break
  done
  exit "$rc"
fi
asked=0; [ "${1:-}" != --one-asked ] || asked=1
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
if [ "$asked" = 1 ]; then rm -f "$ERP_HOME/update-now"; ERP_APPROVED_MIGRATION=$(take_approval); fi
export ERP_APPROVED_MIGRATION

# The site: recover.sh → $up (0 — answers, 1 — does not, 2 — the data waits for the owner) and $site, its last word for the
# banner. The banner is written only where this run ends: the button workflow takes a fresh one for the end of its request.
look_at_site() {  # directory of recover.sh, seconds for a site that may be starting, seconds after its containers were started
  ERP_RECOVER_QUIET=1 ERP_RECOVER_WAIT=${ERP_AUTO_LOCK_WAIT:-900} ERP_RECOVER_SECONDS=${ERP_RECOVER_SECONDS:-$2} ERP_HEALTH_SECONDS=${ERP_HEALTH_SECONDS:-$3} bash "$1/recover.sh" >"$status_dir/recover.log" 2>&1; up=$?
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
[ "$up" != 2 ] || end_with start "$site" ""
if [ "$up" = 1 ] && grep -qs '^switching' "$marker"; then end_with start "$site" "повтор каждые 2 минуты"; fi

# 1. Fetch.
fetch_log=$status_dir/fetch.log
# Bounded in time (19.11.2026: an unbounded fetch hung 33 min). Fails here, before backup/migration, so nothing is half-applied.
if [ ! -d "$src/.git" ]; then
  rm -rf "$src"
  timeout -k 10 900 git clone -q --branch main "$REPO" "$src" >"$fetch_log" 2>&1 || rm -rf "$src"
fi
# github.com goes away for minutes at a time (three times in the night of 23.12.2026): asked three times. A download that ran
# out of its time is not started over.
for try in 1 2 3; do
  timeout -k 10 600 git -C "$src" fetch -q origin main >"$fetch_log" 2>&1; frc=$?
  case "$frc" in 0 | 124 | 137) break ;; esac
  [ "$try" = 3 ] || { echo "GitHub не ответил (попытка $try из 3), повтор через ${ERP_FETCH_PAUSE:-60} с"; sleep "${ERP_FETCH_PAUSE:-60}"; }
done
if [ "$frc" -ne 0 ]; then
  if [ "$frc" -eq 124 ] || [ "$frc" -eq 137 ]; then why="загрузка с GitHub не уложилась в 10 минут"
  else why="сервер не достучался до GitHub"; fi
  why="$why — ничего не изменено, работает прежняя версия"
  if [ "$asked" = 1 ]; then next="нажмите «Обновить сервер» снова"; else next="повтор при следующем обновлении"; fi
  echo "$why"
  [ "$up" = 0 ] || end_with start "$site; ${why%, работает*}" "$next"
  end_with fetch "${site:+$site; }$why" "$next"
fi
full=$(git -C "$src" rev-parse origin/main)
short=$(git -C "$src" rev-parse --short=7 "$full")
leave_if_done() {  # nothing to install: this version is here already, or the owner went back from it
  current=$(cat "$prod/REVISION" 2>/dev/null || echo none)
  # 2. Up to date (REVISION may be a short sha written by push.ps1).
  if [ -n "$current" ] && [ "${full#"$current"}" != "$full" ]; then
    if [ "$up" != 0 ]; then
      echo "$current установлена, но сайт не отвечает"
      end_with start "$site" "$(what_next)"
    fi
    rm -f "$public_status" "$attempts_file"
    # A request must get an answer, or the workflow waits for its whole timeout (20.11.2026, runs 44665483896 and
    # 44723206031: main had already been installed). A scheduled run stays silent.
    [ "$asked" = 0 ] || write_uptodate "$current"
    echo "уже последняя версия: $current"; exit 0
  fi
  if is_banned "$full"; then
    # Neither the schedule nor the button installs it again.
    text="Версия $short отменена владельцем (recover.sh --restore)"
    [ "$up" = 0 ] || text="$site; $text"
    write_status update "$text" "не ставится, ждёт следующей версии; снять запрет — удалить status/banned-revision"
    echo "$text"; exit 0
  fi
}
leave_if_done

# Retry budget for a failing commit: 3 scheduled runs; a run that was asked for always tries.
read -r failed_rev attempts _ 2>/dev/null < "$attempts_file" || { failed_rev=""; attempts=0; }
[ "$failed_rev" = "$full" ] || attempts=0
if [ "$attempts" -ge 3 ] && [ "$asked" = 0 ]; then
  # Its reason stays on the banner; a run that was cut off may have left none.
  if [ "$up" != 0 ]; then write_status start "$site" "$(what_next)"
  elif [ -n "$site" ] || [ ! -f "$public_status" ]; then write_status update "${site:-Версия $short не установилась}" "$(what_next)"; fi
  exit 0
fi

# 3. Update. Counted before it starts: a run cut off by systemd is an attempt too.
# The lock before the folder is touched: push.ps1 unpacks into the same one, and the owner's --restore may be running.
take_update_lock "${ERP_AUTO_LOCK_WAIT:-900}" "автообновление до $short" || end_with update "Сервер занят: $(cat "$status_dir/update.who" 2>/dev/null)" "повтор при следующем обновлении"
export ERP_UPDATE_LOCK_HELD=1
leave_if_done   # it may have changed while this run waited
attempts=$((attempts + 1)); save "$attempts_file" "$full $attempts $(date +%s)"
echo "== $(date -Is) обновление $current → $short" | tee "$log"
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
