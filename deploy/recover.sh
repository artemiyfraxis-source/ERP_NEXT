#!/usr/bin/env bash
# shellcheck disable=SC2154 # m_*: common.sh read_mark
# Is the site up — and was the last update cut off half-way (systemd's time limit, a power cut) or stopped after the switch?
# update.sh keeps status/update-switch from the switch to its last step (common.sh `mark`). auto-update.sh runs this before
# it looks at GitHub and after a failed update, update-request.sh (every 2 minutes) when it finds the mark.
#   switching  not finished. The database is as before → the previous code and image back, the site up. It has changed →
#              the rest of the migration (`alembic upgrade head`: whatever is missing, and the deferrable foreign keys) and
#              the data check; green → the new version up, anything else → hold;
#   started    the data is checked. The new version answered → the steps after the start were cut off, they run again; it has
#              not answered yet → it is started again and again, a fix from main may be installed over it, and the way back
#              stays the last version that worked (common.sh: old, was, dump);
#   hold       the data has changed and its check is not green: the NEW code and image stay, api and worker stay stopped, no
#              update goes over it and erp.sh does not start it, until the owner has looked:
#                 recover.sh --accept    «проверил — поднять новую»: finishes the migration, starts the new version;
#                 recover.sh --restore   «вернуть копию»: the previous code, image and the database from the dump taken right
#                                        before the migration (restore.sh); also for a version that does not come up.
#                                        That version is not installed again: it waits for a new commit. When people may have
#                                        worked since the dump it refuses, says how long ago that was, and goes on only with
#                                        --lose-data-since-dump.
#              Both wait for whoever is busy with the server, and go on when the terminal is gone;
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

# The owner's command lives on without its terminal: a lost ssh in the middle would leave the database and the code apart.
if [ -n "$command" ] && [ -z "${ERP_RECOVER_DETACHED:-}" ] && command -v setsid >/dev/null 2>&1; then
  mkdir -p "$status_dir"; out=$status_dir/recover-owner.log; : > "$out"
  ERP_RECOVER_DETACHED=1 setsid bash "$0" "$@" > "$out" 2>&1 < /dev/null & child=$!
  tail -n +1 -f --pid="$child" "$out" & wait "$child"; code=$?
  wait
  exit "$code"
fi
export ERP_HOLD_OK=1   # erp.sh starts nothing under a hold for anybody else
advice="журнал на сервере: journalctl -u erp-update-request -u erp-auto-update"
way_back="$back_hint; исправление с main ставится как обычно"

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
  write_mark hold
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
raise() {  # what-went-before
  "$erp" up -d < /dev/null || lost "$1; контейнеры не запустились"
  answers "$start" || lost "$1; /api/health?db=1 не отвечает"
}
revision_of() { cat "$1/REVISION" 2>/dev/null || echo "?"; }
in_place() { [ "$(revision_of "$prod")" = "$m_rev" ]; }   # the code of the version the mark is about
folder_of() {  # revision → where its code lies; 1 — nowhere
  local folder
  # Cut off right after the swap the version before is still called app.new.
  for folder in "$ERP_HOME/app.kept" "$ERP_HOME/app.new" "$ERP_HOME/app.prev" "$ERP_HOME/app.failed"; do
    if [ -d "$folder" ] && [ "$(revision_of "$folder")" = "$1" ]; then echo "$folder"; return 0; fi
  done
  return 1
}
swapped=""   # the folder that holds the new version while the other one is in its place
go_to() {  # revision image — its code and image instead of the new version's; 1 — nothing has changed
  if [ "$1" != - ] && in_place; then
    swapped=$(folder_of "$1") || { swapped=""; return 1; }
    exchange "$prod" "$swapped" || { swapped=""; return 1; }
  fi
  use_image "$2"
}
go_forward() {  # the new version's code and image again, also after a go_to of an earlier run that was cut off
  local folder
  if ! in_place && folder=$(folder_of "$m_rev"); then exchange "$prod" "$folder"; fi
  swapped=""
  use_image "$new_image"
}
recreate() {  # the containers of the code and image that are in place now, not started: `start` alone would run the old ones
  "$erp" up --no-start --no-deps --force-recreate api worker < /dev/null
}
finish_migration() {  # script → its exit code, inside a container of the new image
  docker rm -f erp-migrate >/dev/null 2>&1 || true
  "$erp" run --rm --no-deps -T --name erp-migrate -v "$status_dir/integrity:/integrity" -e INTEGRITY_DIR=/integrity api sh -s
}
new_is_up() {  # [note] — the new version answers: the steps after it, then everything is as after a whole update
  m_answered=1
  write_mark started
  post_steps "$erp"
  clear_mark; rm -f "$attempts_file" "$banned_file" "$public_status"
  write_result true finished "установлена $m_rev${1:+; $1}$notes" "$m_rev" "$m_head" "$m_was" ""
  echo "== работает новая версия $m_rev, завершающие шаги выполнены"
}

# The lock first, then the mark: an update by push.ps1 may be ending right now, and its mark is worth nothing after it.
# The 2-minute timer steps aside; the owner's command and an update that has just stopped wait their turn.
patience=${ERP_RECOVER_WAIT:-0}; [ -z "$command" ] || patience=900
if ! take_update_lock "$patience" "recover.sh${command:+ $command}"; then
  [ "$patience" -gt 0 ] || { echo "сервер занят — сайт не трогаю"; exit 0; }
  echo "САЙТ НЕ ПОДНЯТ: сервер занят дольше $((patience / 60)) мин — ничего не сделано, повторить позже" >&2; exit 1
fi
read_mark || m_state=""
new_image=$(image_id erp-next:keep-new); [ "$new_image" != - ] || new_image=$(image_id erp-next:latest)

case "$command:$m_state" in
  :* | --accept:hold | --restore:hold | --restore:started | --restore:switching) ;;
  *) echo "решать нечего: обновление не ждёт решения (status/update-switch)" >&2; exit 1 ;;
esac
if [ "$m_state" = hold ] && [ -z "$command" ]; then
  if answers 0; then   # started past erp.sh and recover.sh
    echo "ВНИМАНИЕ: сверка данных после миграции красная и никем не принята, но сайт запущен" >&2
    if in_place; then new_is_up "ВНИМАНИЕ: сверка данных была красной, сайт запущен вручную без решения владельца"; else clear_mark; fi
    exit 0
  fi
  hold "база обновлена до версии $m_rev, сверка данных не зелёная"
fi
if [ "$m_state" = started ] && [ -z "$command" ]; then
  [ "$m_dump" = - ] || advice=$way_back
  answers "$look" || { take_lock; raise "версия $m_rev установлена"; }
  if in_place; then echo "== $(date -Is) завершающие шаги обновления до $m_rev не выполнены — выполняю"; new_is_up; else clear_mark; fi
  exit 0
fi
if [ -z "$m_state" ] && answers "$look"; then exit 0; fi

take_lock

if [ "$command" = --accept ]; then
  echo "== $(date -Is) владелец принял данные: поднимаю $m_rev"
  echo 'alembic upgrade head' | finish_migration || hold "миграции до версии $m_rev не завершаются"
  # Decided: if it does not come up now, a fix from main may be installed over it, and --restore still works.
  write_mark started
  advice=$way_back
  raise "версия $m_rev принята"
  new_is_up "сверку принял владелец: recover.sh --accept"
  exit 0
fi

if [ "$command" = --restore ]; then
  if [ "$m_old" = - ] || { in_place && ! folder_of "$m_old" >/dev/null; }; then
    echo "прежнего кода $m_old на сервере нет — README.md «Ручное восстановление»" >&2; exit 1
  fi
  [ -s "$m_dump" ] || { echo "копии перед миграцией нет ($m_dump) — выбрать другую и восстановить: ./restore.sh <копия>" >&2; exit 1; }
  since=$(( ($(date +%s) - $(stat -c %Y "$m_dump")) / 60 ))
  echo "копия базы снята $((since / 60)) ч $((since % 60)) мин назад"
  worked=""
  if answers 0; then worked="сайт работает"
  elif [ "$m_answered" = 1 ]; then worked="версия $m_rev уже работала"; fi
  if [ -n "$worked" ] && [ "$sure" != --lose-data-since-dump ]; then
    echo "$worked: всё, что записали за $((since / 60)) ч $((since % 60)) мин после копии, пропадёт. Точно вернуть — recover.sh --restore --lose-data-since-dump" >&2
    exit 1
  fi
  echo "== $(date -Is) возвращаю версию $m_old и копию базы $m_dump"
  before=$m_state
  write_mark hold          # cut off in here, it is for the owner to run it again: nobody else starts anything
  save "$banned_file" "$m_rev"   # first of all: whatever is cut off below, this version does not come back by itself
  undo() {  # what-happened
    go_forward; rm -f "$banned_file"
    recreate || true
    [ "$before" != hold ] || hold "$1, база обновлена до версии $m_rev"
    write_mark "$before"; advice=$way_back
    lost "$1, код версии $m_rev на месте"
  }
  go_to "$m_old" "$m_old_image" || undo "прежний код не возвращается"
  recreate || undo "контейнеры прежней версии не создаются"
  exec 7>&-   # restore.sh takes this lock itself
  code=0
  bash "$prod/deploy/restore.sh" "$m_dump" || code=$?
  if [ "$code" != 0 ]; then
    # Its code does not tell whether the databases were exchanged (it may have been killed): the database itself does.
    until=$((SECONDS + ${ERP_DB_SECONDS:-120}))
    while ! now=$(db_revision) && [ "$SECONDS" -lt "$until" ]; do sleep 5; done
    [ -n "$now" ] || lost "копия восстанавливалась, но база не отвечает (restore.sh, код $code) — повторить recover.sh --restore"
    [ "$now" = "$m_was" ] || undo "копия базы не восстановилась (restore.sh, код $code)"
  fi
  text="обновление до $m_rev отменено владельцем: база возвращена из копии"
  if [ -n "$swapped" ] && [ "$swapped" != "$ERP_HOME/app.failed" ]; then rm -rf "$ERP_HOME/app.failed"; mv "$swapped" "$ERP_HOME/app.failed"; fi
  clear_mark
  if [ "$code" != 0 ]; then raise "$text, но прежняя версия не запустилась (restore.sh, код $code)"; fi
  write_result false restored "$text, работает $m_old" "$m_old" "$m_was" "$m_was" ""
  write_status update "Версия $m_rev: $text, работает прежняя версия $m_old" "$m_rev больше не ставится, ждёт следующей версии"
  exit 0
fi

if [ -z "$m_state" ]; then
  echo "== $(date -Is) сайт не отвечает — запускаю контейнеры"
  raise "сайт не отвечал"
  echo "== сайт поднят"
  exit 0
fi

# --- switching -------------------------------------------------------------------------------------------------------
echo "== $(date -Is) обновление до $m_rev не закончено"
docker rm -f erp-migrate >/dev/null 2>&1 || true   # left running it would go on beside us; its transaction rolls back
"$erp" up -d db < /dev/null || lost "обновление до $m_rev прервано; не запустилась база"
now=""
until=$((SECONDS + ${ERP_DB_SECONDS:-120}))
while ! now=$(db_revision) && [ "$SECONDS" -lt "$until" ]; do sleep 5; done
[ -n "$now" ] || lost "обновление до $m_rev прервано; база не отвечает"

if [ "$now" = "$m_from_db" ]; then
  failed=$m_rev
  go_to "$m_from" "$m_from_image" || lost "обновление до $m_rev прервано, база не менялась; прежнего кода на сервере нет — README.md «Ручное восстановление»"
  [ -z "$swapped" ] || [ "$swapped" = "$ERP_HOME/app.failed" ] || { rm -rf "$ERP_HOME/app.failed"; mv "$swapped" "$ERP_HOME/app.failed"; }
  if [ "$m_prior" = 1 ]; then
    # The version before never answered either: its own mark again, with the way back it had.
    m_rev=$m_from m_head=$m_from_db m_from=- m_from_db=- m_from_image=- m_prior=0 m_answered=0
    docker tag erp-next:latest erp-next:keep-new
    write_mark started
    advice=$way_back
    raise "обновление до $failed не удалось, версия $m_rev под ним по-прежнему не отвечает"
    new_is_up "обновление до $failed не удалось"
    exit 0
  fi
  clear_mark   # code, image and database fit each other again: a fix on main may be installed even if the site is down
  raise "обновление до $failed прервано, база не менялась, прежняя версия возвращена"
  text="Обновление до $failed прервано на середине: база не менялась, работает прежняя версия $(revision_of "$prod")"
  tell update "$text" "$(what_next)"
  echo "ПРЕРВАНО: $text"
  exit 0
fi
[ -s "$status_dir/integrity/before.json" ] || hold "база обновлена до версии $m_rev, снимка до миграции нет — сверить не с чем"
printf '%s\n' "$check_sh" | finish_migration || hold "база обновлена до версии $m_rev, сверка данных не прошла"
write_mark started   # checked: from here it is an ordinary start of the new version
advice=$way_back
raise "обновление до $m_rev прервано после миграции, сверка без расхождений"
new_is_up
