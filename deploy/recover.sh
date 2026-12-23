#!/usr/bin/env bash
# Is the site up — and was the last update cut off half-way (systemd's time limit, a power cut)? update.sh keeps
# status/update-switch while it changes the production: «<state> <new code> <database before> <head> <1 — app/ was moved>».
# auto-update.sh runs this before it looks at GitHub, the 2-minute update-request.sh when it finds an update cut off.
#   switching  the update never finished. The database is as before → the previous code and image back, the site up (the
#              next run tries the update again); it is at the new head → the data check that was cut off, green → the new
#              version up; red or impossible → hold;
#   started    the new version answered, only the steps after it were cut off → nothing to repair;
#   hold       the data changed and its check is not green: api and worker stay stopped until the owner decides (README.md
#              «Ручное восстановление»). Goes away by itself once the site answers;
#   no file    the site does not answer → `up -d`.
# Exit: 0 — the site is up; 1 — it is not (the last line says why); 2 — hold. Never runs beside update.sh or restore.sh.
set -uo pipefail
export ERP_HOME=${ERP_HOME:-/opt/erp}
unset ERP_AUTO_MIGRATE
here=$(cd "$(dirname "$0")" && pwd)
prod=$ERP_HOME/app
status_dir=$ERP_HOME/status
marker=$status_dir/update-switch
tries=${ERP_HEALTH_TRIES:-60}
erp=$prod/deploy/erp.sh
[ -f "$erp" ] || exit 0   # nothing installed yet
health_py=$(bash "$here/rehearse.sh" health-script)
check_sh=$(bash "$here/rehearse.sh" check-script)

lost() { echo "САЙТ НЕ ПОДНЯТ: $1" >&2; exit 1; }
hold() {
  echo "hold $rev $was $head $moved" > "$marker"
  echo "САЙТ НЕ ПОДНЯТ: $1 — api и worker остановлены, ждёт решения владельца" >&2
  exit 2
}
db_revision() {
  local rows
  rows=$("$erp" exec -T db psql -U erp -d erp -tAc 'SELECT version_num FROM alembic_version' < /dev/null 2>/dev/null) || return 1
  rows=$(printf '%s\n' "$rows" | tr -d '[:blank:]\r' | sed '/^$/d')
  [ -n "$rows" ] && [ "$(printf '%s\n' "$rows" | wc -l)" -eq 1 ] && printf '%s' "$rows"
}
answers() {  # tries → 0 when the site answers on the revision the database is at
  local _ now
  for _ in $(seq 1 "$1"); do
    if now=$(db_revision) && printf '%s\n' "$health_py" | "$erp" exec -T api python - "$now" >/dev/null 2>&1; then return 0; fi
    sleep "${ERP_HEALTH_PAUSE:-5}"
  done
  return 1
}
image() { docker image inspect --format '{{.Id}}' "$1" 2>/dev/null; }
raise() {  # what-went-before
  "$erp" up -d < /dev/null || lost "$1; контейнеры не запустились"
  answers "$tries" || lost "$1; /api/health?db=1 не отвечает, журнал: ./erp.sh logs api"
}

state="" rev="" was="" head="" moved=0
if [ -f "$marker" ]; then read -r state rev was head moved < "$marker" || true; fi

if command -v flock >/dev/null 2>&1; then
  exec 8>>"$status_dir/update.lock"
  flock -n 8 || { echo "обновление идёт — сайт не трогаю"; exit 0; }
fi
if [ "$state" = started ]; then rm -f "$marker"; state=""; fi
if [ "$state" = hold ]; then
  if answers 1; then rm -f "$marker"; exit 0; fi
  hold "сверка данных после миграции не прошла"
fi
if [ -z "$state" ] && answers "${ERP_RECOVER_TRIES:-12}"; then exit 0; fi

# From here the production changes: a dump or a restore in progress goes first.
if command -v flock >/dev/null 2>&1 && [ -d "$ERP_HOME/backups" ]; then
  exec 7>>"$ERP_HOME/backups/.lock"
  flock -w "${ERP_RECOVER_LOCK_WAIT:-900}" 7 || lost "идёт восстановление базы или копия"
fi
if [ -z "$state" ]; then
  echo "== $(date -Is) сайт не отвечает — запускаю контейнеры"
  raise "сайт не отвечал"
  echo "== сайт поднят"
  exit 0
fi

echo "== $(date -Is) обновление до $rev было прервано"
docker rm -f erp-migrate >/dev/null 2>&1 || true   # its transaction rolls back
"$erp" up -d db < /dev/null || lost "не запустилась база"
for _ in $(seq 1 30); do
  now=$(db_revision) && break
  sleep "${ERP_HEALTH_PAUSE:-5}"
done
[ -n "${now:-}" ] || lost "база не отвечает"

if [ "$now" = "$was" ]; then
  if [ "$moved" = 1 ] && [ "$(cat "$prod/REVISION" 2>/dev/null)" = "$rev" ] && [ -d "$ERP_HOME/app.prev" ]; then
    rm -rf "$ERP_HOME/app.failed"
    mv "$prod" "$ERP_HOME/app.failed" || lost "не убирается код $rev"
    mv "$ERP_HOME/app.prev" "$prod" || { mv "$ERP_HOME/app.failed" "$prod"; lost "не возвращается прежний код"; }
  fi
  # Already promoted? Then the image that ran before is :previous.
  new_image=$(image erp-next:candidate); old_image=$(image erp-next:previous)
  if [ -n "$old_image" ] && [ "$(image erp-next:latest)" = "$new_image" ]; then docker tag erp-next:previous erp-next:latest; fi
  raise "обновление до $rev прервано, база не менялась, прежняя версия возвращена"
  rm -f "$marker"
  echo "== база не менялась, работает прежняя версия $(cat "$prod/REVISION" 2>/dev/null)"
elif [ "$now" = "$head" ]; then
  [ -s "$status_dir/integrity/before.json" ] || hold "база обновлена до $head, снимка до миграции нет — сверить не с чем"
  printf '%s\n' "$check_sh" | "$erp" run --rm --no-deps -T --name erp-migrate -v "$status_dir/integrity:/integrity" \
    -e INTEGRITY_DIR=/integrity api sh -s || hold "база обновлена до $head, сверка данных не прошла"
  raise "обновление до $rev прервано после миграции, сверка без расхождений"
  rm -f "$marker"
  echo "== миграции прошли, сверка без расхождений, работает новая версия $rev"
else
  hold "база на ревизии $now, не на прежней ($was) и не на новой ($head)"
fi
