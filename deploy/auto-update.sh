#!/usr/bin/env bash
# Server auto-update (owner 01.10.2026: «обновления давай утром и вечером или вручную»). A systemd timer runs this at
# 2:00 and 6:00 MSK (owner 01.10: «давай обновы в 6 и в 2 ночи»; nightly backup is 3:00). `erp-update now` and the button run it
# at once in a unit of their own (erp-update-now.service, `--asked`): a person is there. Install once with install-auto-update.sh.
# A run (serverstate.py `run`):
#   1. brings the site up, or finishes what an earlier update has left;
#   2. HOLD (status/update-hold) → a scheduled run stops here: nothing is installed until somebody presses the button;
#   3. fetches main from GitHub with the read-only deploy key ($ERP_HOME/config/github-deploy-key); nothing new → done;
#   4. unpacks the commit into app.new and runs update.sh (backup first, build, rehearsal, switch, health check);
#   5. failure → the ERP shows the red banner «Обновление не установилось» with the reason in one line
#      ($ERP_HOME/status/update-status.json, served by Caddy to anyone: our own words only; the log stays on the server —
#      `erp-update status`). A commit that fails before the switch is tried three times, then waits for the next one.
# Only a run that was asked for answers the request file $ERP_HOME/update-now and may use the approval of a destructive migration.
# Full log of the last run: $ERP_HOME/status/update-last.log; history: journalctl -u erp-auto-update -u erp-update-now.
set -uo pipefail
ERP_RUN_STARTED=$(date +%s); export ERP_RUN_STARTED   # the time everything below has to keep within, waiting included
export ERP_HOME=${ERP_HOME:-/opt/erp}
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=deploy/common.sh
. "$here/common.sh"
key=$ERP_HOME/config/github-deploy-key
mkdir -p "$status_dir"; chmod 755 "$status_dir"
[ -f "$key" ] || { echo "нет ключа $key — автообновление не настроено (install-auto-update.sh)"; exit 0; }
if ! find_python; then
  write_status update "на сервере нет Python 3.12 или новее — ничего не изменено" "на сервере: apt-get install -y python3"
  exit 1
fi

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
    # Not taken (the server stayed busy): update-request.sh starts this unit again.
    [ "$(stat -c '%i %Y' "$ERP_HOME/update-now" 2>/dev/null)" != "$asked_at" ] || break
  done
  exit "$rc"
fi
run=run; [ "${1:-}" != --one-asked ] || run="run-asked"

export GIT_SSH_COMMAND="ssh -i $key -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=20 -o ServerAliveInterval=15 -o ServerAliveCountMax=4"
# For the whole run: what it decides at the start is still true at the end. The 2-minute timer, the owner's command and
# push.ps1 take the same lock.
if ! take_update_lock "${ERP_AUTO_LOCK_WAIT:-900}" "автообновление"; then
  echo "сервер занят: $(cat "$status_dir/update.who" 2>/dev/null) — запуск пропущен, ничего не изменено"; exit 1
fi
export ERP_UPDATE_LOCK_HELD=1
exec "$python" "$here/serverstate.py" "$run"
