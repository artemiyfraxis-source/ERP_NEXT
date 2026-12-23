#!/usr/bin/env bash
# Roll out a new code snapshot on the live server under the owner's rule
#   бэкап → прогон на копии → сверка количеств строк → только потом прод.
# auto-update.sh / push-apply.sh unpack the new tree into $ERP_HOME/app.new and run this script from there.
#  1. free disk ≥ ERP_MIN_FREE_PCT (20%) for backups and Docker, else refuse;
#  2. build the new image as erp-next:candidate (production keeps running erp-next:latest); fetch the images the new
#     compose files name by digest and the server does not have yet — before anything is stopped;
#  3. ALWAYS a pre-update dump: backups/pre-update/erp_<stamp>.dump + .sha256 (own rotation, 10), stack brought up if down;
#     then the sort order of text (step «collation»): the version every database recorded = the one of the running PostgreSQL
#     = the C library of the PostgreSQL image the new version names; else refuse — indexes on text would be read wrongly;
#  4. migrations the new version brings = its alembic head vs alembic_version of production;
#     none → no rehearsal; DESTRUCTIVE = True in one of them and the owner has not allowed it for this run → stop
#     («нужна отмашка владельца»); otherwise rehearse.sh on a copy of the dump (red → stop, production untouched);
#  5. serverstate.py install: HOLD and the mark on disk, the code folders trade places; with migrations: api and worker
#     stopped → second dump (…-final, the exact pre-migration state) → snapshot → alembic upgrade head → snapshot → compare;
#     candidate becomes erp-next:latest, `up -d`, /api/health?db=1 must name the head revision; then after-update.sh.
#     Whatever goes wrong from here on, serverstate.py puts it in order or leaves it to the owner (README.md «Состояния
#     обновления»); HOLD stops the automatic updates until the button is pressed.
# Time: systemd stops the whole run after 60 minutes (install-auto-update.sh). Past 30 of them — waiting, GitHub and the build
# included — nothing that touches the production is begun (step «time»): the update is red, the production untouched.
#  7. status/update-result.json {ok, step, message, revision, …} for the banner; exit 1 on any stop.
# The API never migrates on start (backend/docker-entrypoint.sh): it refuses a database that is not at its head.
set -euo pipefail
export ERP_HOME=${ERP_HOME:-/opt/erp}
unset ERP_AUTO_MIGRATE   # compose default 0: production never auto-migrates on start
new=$(cd "$(dirname "$0")/.." && pwd)
# shellcheck source=deploy/common.sh
. "$new/deploy/common.sh"
pre_dir=$ERP_HOME/backups/pre-update
candidate=erp-next:candidate
min_free=${ERP_MIN_FREE_PCT:-20}
stamp=$(date +%Y-%m-%d_%H%M%S)
code_rev=$(cat "$new/REVISION" 2>/dev/null || echo "?")
# Scripts read now: the directories move in step 5.
backup_sh=$(cat "$new/deploy/backup-loop.sh")
rehearse="$new/deploy/rehearse.sh"

started=${ERP_RUN_STARTED:-$(date +%s)}   # auto-update.sh: its own start, before it waited for anything
step=start head="" db_rev="" approve="" finished=0
mkdir -p "$status_dir"
find_python || { echo "ОБНОВЛЕНИЕ ОСТАНОВЛЕНО (start): на сервере нет python3 3.12 или новее — apt-get install -y python3" >&2; exit 1; }
# Held to the end: recover.sh never touches a running update. auto-update.sh and push-apply.sh take it before they unpack the new
# code and hand it over open (ERP_UPDATE_LOCK_HELD=1).
if [ -z "${ERP_UPDATE_LOCK_HELD:-}" ]; then
  take_update_lock 60 "обновление до $code_rev" || { echo "ОБНОВЛЕНИЕ ОСТАНОВЛЕНО (start): уже идёт другое обновление" >&2; exit 1; }
fi

result_is() { write_result "$1" "$step" "$2" "$code_rev" "$head" "$db_rev" "$approve"; }   # ok(true|false) message
fail() {  # message — this line of the log is the banner's reason (serverstate.py `update`)
  finished=1
  result_is false "$1"
  echo "ОБНОВЛЕНИЕ ОСТАНОВЛЕНО ($step): $1" >&2
  exit 1
}
on_exit() {
  local code=$?
  if [ "$finished" = 0 ] && [ "$code" != 0 ]; then
    result_is false "сбой на шаге $step (код $code), журнал: $status_dir/update-last.log"
    echo "ОБНОВЛЕНИЕ ОСТАНОВЛЕНО ($step): сбой (код $code)" >&2
  fi
}
trap on_exit EXIT

in_time() {  # what is about to begin
  local spent=$(( ($(date +%s) - started) / 60 ))
  [ "$spent" -lt "${ERP_UPDATE_BUDGET_MIN:-30}" ] && return 0
  step="time"
  fail "прошло $spent мин, на $1 времени уже не хватит — прод не тронут. Долго качаются образы — скачать их заранее (deploy/README.md «Образы и пакеты»)"
}

free_pct() { df -P "$1" | awk 'NR == 2 { if ($2 > 0) print int($4 * 100 / $2); else print 0 }'; }
wait_db() {  # erp.sh
  local _
  for _ in $(seq 1 30); do
    "$1" exec -T db pg_isready -q -U erp -d erp >/dev/null 2>&1 && return 0
    sleep 2
  done
  return 1
}
db_revision() {  # erp.sh → the single alembic_version row, or exit 1
  local rows
  rows=$("$1" exec -T db psql -U erp -d erp -tAc 'SELECT version_num FROM alembic_version') || return 1
  rows=$(printf '%s\n' "$rows" | sed '/^[[:space:]]*$/d')
  [ -n "$rows" ] && [ "$(printf '%s\n' "$rows" | wc -l)" -eq 1 ] || return 1
  printf '%s' "$rows" | tr -d '[:space:]'
}
pre_update_dump() {  # erp.sh name → verified backups/pre-update/erp_<name>.dump
  printf '%s\n' "$backup_sh" | "$1" exec -T backup bash -s -- --pre-update "$2" || return 1
  [ -s "$pre_dir/erp_$2.dump" ] || return 1
  (cd "$pre_dir" && sha256sum -c --status "erp_$2.dump.sha256")
}

echo "== $(date -Is) обновление до $code_rev (протокол: копия → репетиция → сверка → прод)"
[ -f "$prod/deploy/erp.sh" ] || fail "нет $prod — первая установка идёт через bootstrap.sh"

# auto-update.sh hands the approval over (empty for a run nobody asked for); started by hand, this script takes it itself.
if [ -n "${ERP_APPROVED_MIGRATION+x}" ]; then approved=$ERP_APPROVED_MIGRATION; else approved=$(take_approval); fi

# Before the build: is an earlier update unfinished, or does its data wait for the owner?
refused=$("$python" "$new/deploy/serverstate.py" ready) || fail "${refused#НЕ СДЕЛАНО: }"

# 1. Disk.
step=disk
mkdir -p "$pre_dir"
docker_root=$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || true)
for path in "$ERP_HOME/backups" ${docker_root:+"$docker_root"}; do
  [ -d "$path" ] || continue
  free=$(free_pct "$path")
  if [ -z "$free" ] || [ "$free" -lt "$min_free" ]; then
    fail "мало места на диске: свободно ${free:-?}% в $path (нужно не меньше $min_free%) — обновление не начато"
  fi
done

# 2. Candidate image (production keeps running the old one).
step=build
export DOCKER_BUILDKIT=1  # the Dockerfile uses a BuildKit cache mount for the npm cache
# APP_REVISION → dist/version.json: open tabs reload onto the new build when it changes (frontend/scripts/write-version.mjs).
if ! docker build -t "$candidate" --build-arg "APP_REVISION=$code_rev" -f "$new/Dockerfile" "$new"; then
  echo "== $(date -Is) сборка образа не удалась — повторяю один раз (сбой сети/памяти бывает разовым)"
  sleep 15
  docker build -t "$candidate" --build-arg "APP_REVISION=$code_rev" -f "$new/Dockerfile" "$new" || fail "новая версия не собралась — сервер работает на прежней"
fi

step=images
images=$(sed -n 's/^ *image: *\([^ ]*@sha256:[0-9a-f]\{64\}\).*/\1/p' "$new"/deploy/docker-compose*.yml | sort -u)
for image in $images; do
  docker image inspect "$image" >/dev/null 2>&1 && continue
  in_time "новые образы"
  echo "== $(date -Is) новый образ $image"
  timeout -k 10 300 docker pull -q "$image" || { sleep 15; timeout -k 10 300 docker pull -q "$image"; } ||
    fail "не скачался образ ${image%%@*} — сервер работает на прежней версии"
done

# 3. Pre-update backup, always.
in_time "копию и переключение"
step=backup
prod_erp=$prod/deploy/erp.sh
"$prod_erp" up -d db backup || fail "не поднялись база и копирование — обновление не начато"
wait_db "$prod_erp" || fail "база не отвечает — обновление не начато"
pre_update_dump "$prod_erp" "$stamp" || fail "копия базы перед обновлением не снята или не прошла проверку sha256"
dump=$pre_dir/erp_$stamp.dump
echo "== копия базы: $dump"

# 3a. The sort order of text comes from the C library of the PostgreSQL image. Asked before the new container exists: when
# it differs, nothing of the production has been changed or restarted and there is nothing to take back.
step=collation
pg_image=$(sed -n 's/^ *image: *\(postgres:[^ ]*\).*/\1/p' "$new/deploy/docker-compose.yml" | head -1)
new_libc=$(docker run --rm --network none --entrypoint getconf "$pg_image" GNU_LIBC_VERSION | awk '{ print $2 }' | tr -d '\r') || new_libc=""
[ -n "$new_libc" ] || fail "не определена версия сортировки в образе ${pg_image%%@*} новой версии"
# libc collations only. No recorded version («-») is not a mismatch: template0 never has one, nor has a database in «C».
collations=$("$prod_erp" exec -T db psql -U erp -d erp -tAF ' ' -c "SELECT datname, coalesce(datcollversion, '-'),
  coalesce(pg_database_collation_actual_version(oid), '-') FROM pg_database WHERE datlocprovider = 'c' ORDER BY 1") || fail "не прочитаны версии сортировки баз"
while read -r name recorded actual; do
  [ -n "$name" ] && [ "$recorded" != - ] || continue
  if [ "$recorded" != "$actual" ] || [ "$recorded" != "$new_libc" ]; then
    fail "сортировка базы $name: записана $recorded, у работающего PostgreSQL $actual, в новом образе $new_libc — нужна переиндексация (deploy/README.md «Образы и пакеты»); прод не тронут"
  fi
done <<< "$(tr -d '\r' <<< "$collations")"

# 4. What the new version brings.
step=plan
db_rev=$(db_revision "$prod_erp") || fail "не прочитана ревизия базы (alembic_version)"
plan=$(docker run --rm -i --network none "$candidate" python - "$db_rev" <<'PY'
import sys
from alembic.config import Config
from alembic.script import ScriptDirectory

script = ScriptDirectory.from_config(Config("alembic.ini"))
heads = script.get_heads()
if len(heads) != 1:
    print("error в новой версии несколько голов миграций: " + ", ".join(heads))
    sys.exit(0)
head, current = heads[0], sys.argv[1]
print("head", head)
if current == head:
    sys.exit(0)
try:
    script.get_revision(current)
    pending = [rev for rev in script.iterate_revisions(head, current) if rev.revision != current]
except Exception:
    print("unknown", current)
    sys.exit(0)
for rev in reversed(pending):
    print("pending", rev.revision, 1 if getattr(rev.module, "DESTRUCTIVE", False) else 0)
PY
) || fail "не прочитаны миграции новой версии"
head=$(printf '%s\n' "$plan" | awk '$1 == "head" { print $2 }')
if printf '%s\n' "$plan" | grep -q '^error '; then fail "$(printf '%s\n' "$plan" | sed -n 's/^error //p')"; fi
if printf '%s\n' "$plan" | grep -q '^unknown '; then
  fail "база на ревизии $db_rev, которой нет в новой версии (база новее кода?) — обновление не начато"
fi
[ -n "$head" ] || fail "не определена голова миграций новой версии"
pending=$(printf '%s\n' "$plan" | awk '$1 == "pending" { print $2 }')
destructive=$(printf '%s\n' "$plan" | awk '$1 == "pending" && $3 == 1 { print $2 }')
[ -n "$pending" ] || [ "$db_rev" = "$head" ] || fail "база на $db_rev, голова новой версии $head, а списка миграций нет — обновление не начато"

if [ -z "$pending" ]; then
  migrate=0
  echo "== новых миграций нет (база на $head) — репетиция не нужна"
else
  migrate=1
  echo "== новые миграции: $(printf '%s\n' "$pending" | tr '\n' ' ')"
  step=approval
  missing=""
  for rev in $destructive; do
    if ! grep -qxF -- "$rev" <<< "$(tr -s ' \t\r,;' '\n' <<< "$approved")"; then
      missing="${missing:+$missing }$rev"
    fi
  done
  if [ -n "$missing" ]; then
    approve=$missing
    fail "нужна отмашка владельца: миграция $missing помечена DESTRUCTIVE (удаляет или переписывает данные) — не применена, сервер работает на прежней версии. Отмашка действует на один запуск в течение часа"
  fi
  step=rehearsal
  step_file=$(mktemp)
  if ! REHEARSAL_STEP_FILE=$step_file ERP_CANDIDATE_IMAGE=$candidate bash "$rehearse" "$dump" "$head"; then
    why=$(tr '\t' ' ' < "$step_file" 2>/dev/null || true); rm -f "$step_file"
    fail "репетиция на копии базы не прошла${why:+ — $why}; прод не тронут"
  fi
  rm -f "$step_file"
fi

# 5. Code switch (from here production changes).
in_time "переключение"
step=switch
export ERP_UPDATE_STAMP=$stamp
moved=1; [ "$new" != "$prod" ] || moved=0
# It writes the result and the last words itself, and from here on this script has nothing to add.
finished=1
"$python" "$new/deploy/serverstate.py" install "$code_rev" "$db_rev" "$head" "$migrate" "$moved" "${ERP_PINNED:-0}" || exit 1
echo "OK: $code_rev"
