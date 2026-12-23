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
ERP_UPDATE_STARTED=$(date +%s); export ERP_UPDATE_STARTED   # update.sh keeps within systemd's limit by it
export ERP_HOME=${ERP_HOME:-/opt/erp}
REPO=${ERP_GIT_REPO:-git@github.com:artemiyfraxis-source/ERP_NEXT.git}
key=$ERP_HOME/config/github-deploy-key
src=$ERP_HOME/src
status_dir=$ERP_HOME/status
status=$status_dir/update-status.json
state=$status_dir/auto-update.state
log=$status_dir/update-last.log
mkdir -p "$status_dir"; chmod 755 "$status_dir"
[ -f "$key" ] || { echo "нет ключа $key — автообновление не настроено (install-auto-update.sh)"; exit 0; }
export GIT_SSH_COMMAND="ssh -i $key -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=20 -o ServerAliveInterval=15 -o ServerAliveCountMax=4"
exec 9>"$status_dir/auto-update.lock"; flock -n 9 || exit 0

write_status() {  # kind reason retry
  python3 - "$status" "$1" "$2" "$3" <<'PY'
import json, sys, datetime
path, kind, reason, retry = sys.argv[1:5]
body = {"ok": False, "kind": kind, "reason": " ".join(reason.split())[:400], "retry": retry or None,
        # The banner's time, and the button workflow (update-server.yml) fails fast on a status newer than its request:
        # UTC ISO 8601.
        "finished_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
open(path + ".tmp", "w", encoding="utf-8").write(json.dumps(body, ensure_ascii=False))
PY
  mv "$status.tmp" "$status"; chmod 644 "$status"
}
clear_status() { [ "$(python3 -c "import json;print(json.load(open('$status')).get('kind',''))" 2>/dev/null)" = "${1:-}" ] && rm -f "$status"; }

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

# 0. The site first: a run must not say «уже последняя версия» over a site that is down.
bash "$(cd "$(dirname "$0")" && pwd)/recover.sh" >"$status_dir/recover.log" 2>&1; up=$?
cat "$status_dir/recover.log"
if [ "$up" = 0 ]; then
  [ -f "$status" ] && clear_status start
else
  # An earlier update's own reason stays, unless somebody waits for an answer to a request.
  if [ ! -f "$status" ] || [ -f "$ERP_HOME/update-now" ] || [ "$up" = 2 ]; then
    down=$(grep '^САЙТ НЕ ПОДНЯТ' "$status_dir/recover.log" | tail -1)
    write_status start "${down:-САЙТ НЕ ПОДНЯТ, журнал на сервере}" ""
  fi
  # The data waits for the owner: an update over it would put the site up unchecked.
  if [ "$up" = 2 ]; then rm -f "$ERP_HOME/update-now"; exit 1; fi
fi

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
    write_status fetch "загрузка с GitHub не уложилась в 10 минут" ""
  else
    write_status fetch "сервер не достучался до GitHub" ""
  fi
  exit 1
fi
[ -f "$status" ] && clear_status fetch
full=$(git -C "$src" rev-parse origin/main)
current=$(cat "$ERP_HOME/app/REVISION" 2>/dev/null || echo none)
# 2. Up to date (REVISION may be a short sha written by push.ps1).
if [ -n "$current" ] && [ "${full#"$current"}" != "$full" ]; then
  if [ "$up" != 0 ]; then rm -f "$ERP_HOME/update-now"; echo "$current установлена, но сайт не отвечает"; exit 1; fi
  [ -f "$status" ] && clear_status update
  # A button/`erp-update now` request must get an answer, or the workflow waits for its whole timeout (20.11.2026,
  # runs 44665483896 and 44723206031: main had already been installed). A scheduled run (no request) stays silent.
  [ -f "$ERP_HOME/update-now" ] && write_uptodate "$current"
  rm -f "$ERP_HOME/update-now"
  echo "уже последняя версия: $current"; exit 0
fi

# Retry budget for a failing commit: 3 scheduled runs; `erp-update now` ($ERP_HOME/update-now) always tries.
read -r failed_rev attempts _ 2>/dev/null < "$state" || { failed_rev=""; attempts=0; }
[ "$failed_rev" = "$full" ] || attempts=0
if [ "$attempts" -ge 3 ] && [ ! -f "$ERP_HOME/update-now" ]; then exit 0; fi
rm -f "$ERP_HOME/update-now"

# 3. Update. Counted before it starts: a run cut off by systemd is an attempt too.
attempts=$((attempts + 1)); echo "$full $attempts $(date +%s)" > "$state"
short=$(git -C "$src" rev-parse --short=7 "$full")
echo "== $(date -Is) обновление $current → $short" | tee "$log"
rm -rf "$ERP_HOME/app.new"; mkdir -p "$ERP_HOME/app.new"
git -C "$src" archive "$full" | tar -x -C "$ERP_HOME/app.new"
echo "$short" > "$ERP_HOME/app.new/REVISION"
if bash "$ERP_HOME/app.new/deploy/update.sh" >>"$log" 2>&1; then
  rm -f "$state"; [ -f "$status" ] && clear_status update
  echo "OK: $short"; exit 0
fi

# 4. Failure: back to the previous code.
reason=$(grep '^ОБНОВЛЕНИЕ ОСТАНОВЛЕНО' "$log" | tail -1)   # update.sh's own words; any other line may quote data
if [ -d "$ERP_HOME/app.prev" ] && [ "$(cat "$ERP_HOME/app/REVISION" 2>/dev/null)" = "$short" ]; then
  echo "== откат на $(cat "$ERP_HOME/app.prev/REVISION")" >>"$log"
  rm -rf "$ERP_HOME/app.failed"; mv "$ERP_HOME/app" "$ERP_HOME/app.failed"; mv "$ERP_HOME/app.prev" "$ERP_HOME/app"
  (cd "$ERP_HOME/app/deploy" && ./erp.sh build api && ./erp.sh up -d) >>"$log" 2>&1 &&
    { grep -qs '^hold' "$status_dir/update-switch" || rm -f "$status_dir/update-switch"; }
fi
retry=""; [ "$attempts" -lt 3 ] && retry="повтор при следующем обновлении ($attempts из 3), сразу: erp-update now"
write_status update "${reason:-версия $short не поднялась, журнал на сервере: erp-update status}" "$retry"
exit 1
