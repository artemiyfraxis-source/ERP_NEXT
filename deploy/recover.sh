#!/usr/bin/env bash
# Is the site up — and was the last update cut off half-way (systemd's time limit, a power cut) or stopped after the switch?
# update.sh keeps status/update-switch from the switch to its last step (common.sh `mark`). auto-update.sh runs this before
# it looks at GitHub and after a failed update, update-request.sh (every 2 minutes) when it finds the mark.
#   switching  not finished. The database is as before → the previous code and image back, the site up. It has changed →
#              the rest of the migration (`alembic upgrade head`: whatever is missing, and the deferrable foreign keys) and
#              the data check; green → the new version up, anything else → hold;
#   started    the new version answered, the steps after it were cut off → they run again (each may be repeated);
#   hold       the data has changed and its check is not green: the NEW code and image stay, api and worker stay stopped, no
#              update goes over it until the owner has looked:
#                 recover.sh --accept    «проверил — поднять новую»: finishes the migration, starts the new version;
#                 recover.sh --restore   «вернуть копию»: the previous code, and the database from the dump taken right
#                                        before the migration (restore.sh); also when the new version does not come up.
#                                        That version is not installed again: it waits for a new commit. When people may have
#                                        worked since the dump it refuses, says how long ago that was, and goes on only with
#                                        --lose-data-since-dump.
#              `./erp.sh up -d` starts the new version too; the site answers → the hold is taken off within 2 minutes;
#   no file    the site does not answer → `up -d`.
# Exit: 0 — the site is up; 1 — it is not (the last line says why); 2 — hold. Never runs beside update.sh or restore.sh.
# What happened goes to the banner (update-status.json), unless the caller goes on and speaks itself (ERP_RECOVER_QUIET=1).
set -uo pipefail
export ERP_HOME=${ERP_HOME:-/opt/erp}
unset ERP_AUTO_MIGRATE
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=deploy/common.sh
. "$here/common.sh"
look=${ERP_RECOVER_SECONDS:-60}     # how long a site that may be starting is given before anything is done
start=${ERP_HEALTH_SECONDS:-300}   # and after its containers were started
erp=$prod/deploy/erp.sh
[ -f "$erp" ] || exit 0   # nothing installed yet
health_py=$(bash "$here/rehearse.sh" health-script)
check_sh=$(bash "$here/rehearse.sh" check-script)
command=${1:-} sure=${2:-}
case "$command $sure" in
  ' ' | '--accept ' | '--restore ' | '--restore --lose-data-since-dump') ;;
  *) echo "usage: recover.sh [--accept | --restore [--lose-data-since-dump]]" >&2; exit 64 ;;
esac
advice="журнал на сервере: journalctl -u erp-update-request -u erp-auto-update"

tell() {  # kind reason what-next — the timer finds the same thing every 2 minutes: its first moment stays, or the button
          # would take each repeat for the end of its own request
  [ -z "${ERP_RECOVER_QUIET:-}" ] || return 0
  grep -qsF "\"reason\": $(json_str "$2")" "$public_status" || write_status "$@"
}
lost() {
  tell start "САЙТ НЕ ПОДНЯТ: $1" "$advice"
  echo "САЙТ НЕ ПОДНЯТ: $1" >&2
  exit 1
}
hold() {
  mark hold "$rev" "$was" "$head" "$old" "$dump"
  local text="САЙТ НЕ ПОДНЯТ: $1. Решает владелец, на сервере: поднять новую — recover.sh --accept, вернуть копию базы и прежнюю версию — recover.sh --restore"
  tell start "$text" ""
  echo "$text" >&2
  exit 2
}
db_revision() {
  local rows
  rows=$("$erp" exec -T db psql -U erp -d erp -tAc 'SELECT version_num FROM alembic_version' < /dev/null 2>/dev/null) || return 1
  rows=$(printf '%s\n' "$rows" | tr -d '[:blank:]\r' | sed '/^$/d')
  [ -n "$rows" ] && [ "$(printf '%s\n' "$rows" | wc -l)" -eq 1 ] && printf '%s' "$rows"
}
answers() {  # seconds → 0 when the site answers on the revision the database is at; asked at least once
  local until=$((SECONDS + $1)) now
  while :; do
    if now=$(db_revision) && printf '%s\n' "$health_py" | "$erp" exec -T api python - "$now" >/dev/null 2>&1; then return 0; fi
    [ "$SECONDS" -lt "$until" ] || return 1
    sleep 5
  done
}
take_lock() {  # before the production changes: a dump or a restore in progress goes first (restore.sh stops the API itself)
  if command -v flock >/dev/null 2>&1 && [ -d "$ERP_HOME/backups" ]; then
    exec 7>>"$ERP_HOME/backups/.lock"
    flock -w "${ERP_RECOVER_LOCK_WAIT:-900}" 7 || lost "идёт восстановление базы или копия"
  fi
}
image() { docker image inspect --format '{{.Id}}' "$1" 2>/dev/null; }
raise() {  # what-went-before
  "$erp" up -d < /dev/null || lost "$1; контейнеры не запустились"
  answers "$start" || lost "$1; /api/health?db=1 не отвечает"
}
revision_of() { cat "$1/REVISION" 2>/dev/null || echo "?"; }
in_place() { [ "$(revision_of "$prod")" = "$rev" ]; }   # the code of the version the mark is about
code_back() {  # the previous code and image; 1 — it is not here
  local from
  if [ "$old" != - ] && in_place; then
    # Cut off right after the swap the previous code is still called app.new.
    for from in "$ERP_HOME/app.new" "$ERP_HOME/app.prev"; do
      if [ "$(revision_of "$from")" = "$old" ]; then break; fi
      from=""
    done
    [ -n "$from" ] || return 1
    exchange "$prod" "$from" || return 1
    rm -rf "$ERP_HOME/app.failed"; mv "$from" "$ERP_HOME/app.failed"
  fi
  # Already promoted? Then the image that ran before is :previous.
  if [ -n "$(image erp-next:previous)" ] && [ "$(image erp-next:latest)" = "$(image erp-next:candidate)" ]; then
    docker tag erp-next:previous erp-next:latest
  fi
}
recreate() {  # the containers of the code and image that are in place now, not started: `start` alone would run the old ones
  "$erp" up --no-start --no-deps --force-recreate api worker < /dev/null
}
finish_migration() {  # script → its exit code, inside a container of the new image
  docker rm -f erp-migrate >/dev/null 2>&1 || true
  "$erp" run --rm --no-deps -T --name erp-migrate -v "$status_dir/integrity:/integrity" -e INTEGRITY_DIR=/integrity api sh -s
}
new_is_up() {  # [note] — the new version answers: the steps after it, then everything is as after a whole update
  mark started "$rev" "$was" "$head" "$old" "$dump"
  post_steps "$erp"
  rm -f "$marker" "$attempts_file" "$banned_file" "$public_status"
  write_result true finished "установлена $rev${1:+; $1}$lan_note" "$rev" "$head" "$was" ""
  echo "== работает новая версия $rev, завершающие шаги выполнены"
}

# The lock first, then the mark: an update by push.ps1 may be ending right now, and its mark is worth nothing after it.
if command -v flock >/dev/null 2>&1; then
  exec 8>>"$status_dir/update.lock"
  flock -n 8 || { echo "обновление идёт — сайт не трогаю"; [ -z "$command" ] || exit 1; exit 0; }
fi
state="" rev="" was="" head="" old=- dump=-
if [ -f "$marker" ]; then read -r state rev was head old dump < "$marker" || true; fi

case "$command:$state" in
  :* | --accept:hold | --restore:hold | --restore:started | --restore:switching) ;;
  *) echo "решать нечего: обновление не ждёт решения (status/update-switch)" >&2; exit 1 ;;
esac
if [ "$state" = hold ] && [ -z "$command" ]; then
  if answers 0; then
    if in_place; then new_is_up "сверка принята: сайт запущен вручную"; else rm -f "$marker"; fi
    exit 0
  fi
  hold "база обновлена до версии $rev, сверка данных не зелёная"
fi
[ "$state" != started ] || advice="вернуть копию базы и прежнюю версию, на сервере: recover.sh --restore; исправление с main ставится как обычно"
if [ "$state" = started ] && [ -z "$command" ]; then
  answers "$look" || { take_lock; raise "завершающие шаги обновления до $rev прерваны"; }
  echo "== $(date -Is) завершающие шаги обновления до $rev были прерваны — повторяю"
  if in_place; then new_is_up; else rm -f "$marker"; fi
  exit 0
fi
if [ -z "$state" ] && answers "$look"; then exit 0; fi

take_lock

if [ "$command" = --accept ]; then
  echo "== $(date -Is) владелец принял данные: поднимаю $rev"
  echo 'alembic upgrade head' | finish_migration || hold "миграции до версии $rev не завершаются"
  # Decided: if it does not come up now, a fix from main may be installed over it, and --restore still works.
  mark started "$rev" "$was" "$head" "$old" "$dump"
  advice="вернуть копию базы и прежнюю версию, на сервере: recover.sh --restore; исправление с main ставится как обычно"
  raise "версия $rev принята"
  new_is_up "сверку принял владелец: recover.sh --accept"
  exit 0
fi

if [ "$command" = --restore ]; then
  [ -s "$dump" ] || { echo "копии перед миграцией нет ($dump) — выбрать другую и восстановить: ./restore.sh <копия>" >&2; exit 1; }
  since=$(( ($(date +%s) - $(stat -c %Y "$dump")) / 60 ))
  echo "копия базы снята $((since / 60)) ч $((since % 60)) мин назад"
  worked=""
  if answers 0; then worked="сайт работает"
  elif [ "$state" = started ] && [ "$since" -gt 60 ]; then worked="новая версия могла работать с тех пор"; fi
  if [ -n "$worked" ] && [ "$sure" != --lose-data-since-dump ]; then
    echo "$worked: всё, что записали за $((since / 60)) ч $((since % 60)) мин после копии, пропадёт. Точно вернуть — recover.sh --restore --lose-data-since-dump" >&2
    exit 1
  fi
  echo "== $(date -Is) возвращаю версию $old и копию базы $dump"
  code_back || { echo "прежнего кода $old на сервере нет — README.md «Ручное восстановление»" >&2; exit 1; }
  put_forward() {
    exchange "$prod" "$ERP_HOME/app.failed" && rm -rf "$ERP_HOME/app.prev" && mv "$ERP_HOME/app.failed" "$ERP_HOME/app.prev"
    docker tag erp-next:candidate erp-next:latest
    recreate || true
  }
  mark hold "$rev" "$was" "$head" "$old" "$dump"   # cut off in here, it is for the owner to run it again: nobody else starts anything
  recreate || { put_forward; mark "$state" "$rev" "$was" "$head" "$old" "$dump"; echo "контейнеры прежней версии не создаются — всё как было" >&2; exit 1; }
  exec 7>&-   # restore.sh takes this lock itself
  code=0
  bash "$prod/deploy/restore.sh" "$dump" || code=$?
  if [ "$code" = 1 ]; then   # the database is as it was: so is everything else
    put_forward
    [ "$state" != hold ] || hold "копия базы не восстановилась, база обновлена до версии $rev"
    mark "$state" "$rev" "$was" "$head" "$old" "$dump"
    lost "копия базы не восстановилась, код версии $rev на месте"
  fi
  rm -f "$marker"
  echo "$rev" > "$banned_file"
  [ "$code" = 0 ] || lost "база заменена копией, но сайт не запущен (restore.sh, код $code)"
  write_result false restored "обновление до $rev отменено владельцем: база возвращена из копии, работает $old" "$old" "$was" "$was" ""
  write_status update "Обновление до $rev отменено владельцем: база возвращена из копии, работает прежняя версия $old" "$rev больше не ставится, ждёт следующей версии"
  exit 0
fi

if [ -z "$state" ]; then
  echo "== $(date -Is) сайт не отвечает — запускаю контейнеры"
  raise "сайт не отвечал"
  echo "== сайт поднят"
  exit 0
fi

# --- switching -------------------------------------------------------------------------------------------------------
echo "== $(date -Is) обновление до $rev не закончено"
docker rm -f erp-migrate >/dev/null 2>&1 || true   # left running it would go on beside us; its transaction rolls back
"$erp" up -d db < /dev/null || lost "обновление до $rev прервано; не запустилась база"
now=""
until=$((SECONDS + ${ERP_DB_SECONDS:-120}))
while ! now=$(db_revision) && [ "$SECONDS" -lt "$until" ]; do sleep 5; done
[ -n "$now" ] || lost "обновление до $rev прервано; база не отвечает"

if [ "$now" = "$was" ]; then
  code_back || lost "обновление до $rev прервано, база не менялась; прежнего кода на сервере нет — README.md «Ручное восстановление»"
  rm -f "$marker"   # code, image and database fit each other again: a fix on main may be installed even if the site is down
  raise "обновление до $rev прервано, база не менялась, прежняя версия возвращена"
  text="Обновление до $rev прервано на середине: база не менялась, работает прежняя версия $(revision_of "$prod")"
  tell update "$text" "$(what_next)"
  echo "ПРЕРВАНО: $text"
  exit 0
fi
[ -s "$status_dir/integrity/before.json" ] || hold "база обновлена до версии $rev, снимка до миграции нет — сверить не с чем"
printf '%s\n' "$check_sh" | finish_migration || hold "база обновлена до версии $rev, сверка данных не прошла"
mark started "$rev" "$was" "$head" "$old" "$dump"   # checked: from here it is an ordinary start of the new version
advice="вернуть копию базы и прежнюю версию, на сервере: recover.sh --restore; исправление с main ставится как обычно"
raise "обновление до $rev прервано после миграции, сверка без расхождений"
new_is_up
