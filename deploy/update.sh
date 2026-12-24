#!/usr/bin/env bash
# Roll out a new code snapshot on the live server under the owner's rule
#   бэкап → прогон на копии → сверка количеств строк → только потом прод.
# auto-update.sh / push.ps1 unpack the new tree into $ERP_HOME/app.new and run this script from there.
#  1. free disk ≥ ERP_MIN_FREE_PCT (20%) for backups and Docker, else refuse;
#  2. build the new image as erp-next:candidate (production keeps running erp-next:latest); fetch the images the new
#     compose files name by digest and the server does not have yet — before anything is stopped;
#  3. ALWAYS a pre-update dump: backups/pre-update/erp_<stamp>.dump + .sha256 (own rotation, 10), stack brought up if down;
#     then the sort order of text (step «collation»): the version every database recorded = the one of the running PostgreSQL
#     = the C library of the PostgreSQL image the new version names; else refuse — indexes on text would be read wrongly;
#  4. migrations the new version brings = its alembic head vs alembic_version of production;
#     none → no rehearsal; DESTRUCTIVE = True in one of them and its id not in status/migration-approved → stop
#     («нужна отмашка владельца»); otherwise rehearse.sh on a copy of the dump (red → stop, production untouched);
#  5. switch the code; with migrations: stop api+worker → second dump (…-final, the exact pre-migration state) →
#     snapshot → alembic upgrade head → snapshot → compare on production (rehearse.sh migrate-script). From before the upgrade to
#     the green check status/update-hold is on disk: not green → the owner decides (recover.sh), nothing is installed over it;
#  6. candidate becomes erp-next:latest, `up -d`, /api/health?db=1 must name the head revision;
#     then the LAN HTTPS listener if it is installed (lan.sh up; its failure is only a note in the result);
# Time: systemd stops the whole run after 45 minutes (install-auto-update.sh). Past 25 it refuses to begin anything that
# touches the production (step «time»): the update is red, the production untouched, the next run is faster.
#  7. status/update-result.json {ok, step, message, revision, …} for the banner; exit 1 on any stop.
# The API never migrates on start (backend/docker-entrypoint.sh): it refuses a database that is not at its head.
set -euo pipefail
export ERP_HOME=${ERP_HOME:-/opt/erp}
unset ERP_AUTO_MIGRATE   # compose default 0: production never auto-migrates on start
new=$(cd "$(dirname "$0")/.." && pwd)
prod=$ERP_HOME/app
status_dir=$ERP_HOME/status
result=$status_dir/update-result.json
approved_file=$status_dir/migration-approved
pre_dir=$ERP_HOME/backups/pre-update
candidate=erp-next:candidate latest=erp-next:latest previous=erp-next:previous
min_free=${ERP_MIN_FREE_PCT:-20}
stamp=$(date +%Y-%m-%d_%H%M%S)
code_rev=$(cat "$new/REVISION" 2>/dev/null || echo "?")
# Scripts read now: the directories move in step 5.
backup_sh=$(cat "$new/deploy/backup-loop.sh")
migrate_sh=$(bash "$new/deploy/rehearse.sh" migrate-script)
health_py=$(bash "$new/deploy/rehearse.sh" health-script)
rehearse="$new/deploy/rehearse.sh"

started=${ERP_UPDATE_STARTED:-$(date +%s)}   # auto-update.sh: its own start, the fetch counts too
step=start head="" db_rev="" approve="" finished=0
mkdir -p "$status_dir"

json_str() {  # a JSON string literal of $1
  local s=$1
  s=${s//\\/\\\\}; s=${s//\"/\\\"}; s=${s//$'\n'/\\n}; s=${s//$'\r'/}; s=${s//$'\t'/ }
  printf '"%s"' "$s"
}
write_result() {  # ok(true|false) message
  local tmp=$result.tmp
  {
    printf '{"ok": %s, "step": %s, "message": %s, "revision": %s' "$1" "$(json_str "$step")" "$(json_str "$2")" \
      "$(json_str "$code_rev")"
    printf ', "migration": %s, "db_revision": %s, "approve": %s' "$(json_str "$head")" \
      "$(json_str "$db_rev")" "$(json_str "$approve")"
    # The button workflow (update-server.yml) waits for a finished_at later than its own start: UTC ISO 8601.
    printf ', "finished_at": %s}\n' "$(json_str "$(date -u '+%Y-%m-%dT%H:%M:%SZ')")"
  } > "$tmp"
  chmod 644 "$tmp"; mv "$tmp" "$result"
}
fail() {  # message — the last line of the log is the banner's reason (auto-update.sh)
  finished=1
  write_result false "$1"
  echo "ОБНОВЛЕНИЕ ОСТАНОВЛЕНО ($step): $1" >&2
  exit 1
}
on_exit() {
  local code=$?
  if [ "$finished" = 0 ] && [ "$code" != 0 ]; then
    write_result false "сбой на шаге $step (код $code), журнал: $status_dir/update-last.log"
    echo "ОБНОВЛЕНИЕ ОСТАНОВЛЕНО ($step): сбой (код $code)" >&2
  fi
}
trap on_exit EXIT

in_time() {  # what is about to begin
  local spent=$(( ($(date +%s) - started) / 60 ))
  [ "$spent" -lt "${ERP_UPDATE_BUDGET_MIN:-25}" ] && return 0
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
healthy() {  # erp.sh head → 0 when /api/health?db=1 names the head (3 minutes)
  local _
  for _ in $(seq 1 "${ERP_HEALTH_TRIES:-60}"); do
    printf '%s\n' "$health_py" | "$1" exec -T api python - "$2" 2>/dev/null && return 0
    sleep 3
  done
  printf '%s\n' "$health_py" | "$1" exec -T api python - "$2" >&2 || true
  return 1
}

# Not beside auto-update.sh (which hands its lock over open, fd 9) nor recover.sh: push.ps1 and a hand start this script by itself.
lock=$status_dir/auto-update.lock
if ! [ "/proc/$$/fd/9" -ef "$lock" ]; then
  exec 9>>"$lock"
  flock -w "${ERP_UPDATE_LOCK_WAIT:-60}" 9 || fail "идёт другое обновление или recover.sh — ничего не изменено, повторить позже"
fi

# A red data check waits for the owner: nothing is built or installed over it, whoever has started this (serverstate.py).
hold=$status_dir/update-hold machine=$new/deploy/serverstate.py
state() { python3 "$machine" "$@"; }
if [ -e "$hold" ]; then
  step=hold
  refused=$(state update-refusal) || fail "${refused:-стоит отметка $hold, а прочитать её нечем: нужен python3 3.12 или новее}"
  step=start
fi

echo "== $(date -Is) обновление до $code_rev (протокол: копия → репетиция → сверка → прод)"
[ -f "$prod/deploy/erp.sh" ] || fail "нет $prod — первая установка идёт через bootstrap.sh"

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
state protect || echo "список копий, которые удалять нельзя, не записан — действует прежний, а без него ротации нет" >&2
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
    if [ ! -f "$approved_file" ] || ! tr -s ' \t\r,;' '\n' < "$approved_file" | grep -qxF -- "$rev"; then
      missing="${missing:+$missing }$rev"
    fi
  done
  if [ -n "$missing" ]; then
    approve=$missing
    fail "нужна отмашка владельца: миграция $missing помечена DESTRUCTIVE (удаляет или переписывает данные) — не применена, сервер работает на прежней версии"
  fi
  step=rehearsal
  step_file=$(mktemp)
  if ! REHEARSAL_STEP_FILE=$step_file ERP_CANDIDATE_IMAGE=$candidate bash "$rehearse" "$dump" "$head"; then
    why=$(tr '\t' ' ' < "$step_file" 2>/dev/null || true); rm -f "$step_file"
    fail "репетиция на копии базы не прошла${why:+ — $why}; прод не тронут"
  fi
  rm -f "$step_file"
  # The way out of a red data check, in a place no switch of versions moves.
  step=hold
  python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null || fail "для миграций нужен python3 3.12 или новее — прод не тронут"
  { mkdir -p "$ERP_HOME/recover" && cp "$new/deploy/recover.sh" "$new/deploy/serverstate.py" "$ERP_HOME/recover/" && sync; } || fail "не записан $ERP_HOME/recover — прод не тронут"
fi

# 5. Code switch (from here production changes).
in_time "переключение"
step=switch
old_rev=$(cat "$prod/REVISION" 2>/dev/null || echo "?")
[ ! -e "$hold" ] || state keep-code || fail "не сохранён код версии, к которой возвращаться, — прод не тронут"
if [ "$new" != "$prod" ]; then
  rm -rf "$ERP_HOME/app.prev"
  mv "$prod" "$ERP_HOME/app.prev"
  mv "$new" "$prod"
fi
machine=$prod/deploy/serverstate.py
cd "$prod/deploy"
erp=./erp.sh
had_latest=0
docker image inspect "$latest" >/dev/null 2>&1 && had_latest=1
promote() {  # keep the running image as :previous, the candidate becomes :latest
  if [ "$had_latest" = 1 ]; then docker tag "$latest" "$previous"; fi
  docker tag "$candidate" "$latest"
}
demote() {  # back to the image that ran before
  if [ "$had_latest" = 1 ]; then docker tag "$previous" "$latest"; fi
}

if [ "$migrate" = 1 ]; then
  step=stop
  "$erp" stop api worker || { "$erp" start api worker || true; fail "не остановились api и worker — миграции не начаты"; }
  step=final-backup
  if ! pre_update_dump "$erp" "${stamp}-final"; then
    "$erp" start api worker || true
    fail "вторая копия базы (перед миграцией) не снята — миграции не начаты, работает прежняя версия"
  fi
  final_dump=$pre_dir/erp_${stamp}-final.dump
  # On disk before the database is touched: cut off anywhere from here to the green check, the server reads as red.
  step=hold
  new_image=$(docker image inspect --format '{{.Id}}' "$candidate") || new_image=""
  old_image=$(docker image inspect --format '{{.Id}}' "$latest") || old_image=""
  if ! state red "$code_rev" "$head" "$new_image" "$old_rev" "$db_rev" "$old_image" "$final_dump"; then
    "$erp" start api worker || true
    state not-changed "$final_dump" || true
    fail "отметка перед миграцией не записана — миграции не начаты, работает прежняя версия"
  fi
  step=migrate
  promote
  mkdir -p "$status_dir/integrity"
  chown 10001 "$status_dir/integrity" 2>/dev/null || true
  code=0
  docker rm -f erp-migrate >/dev/null 2>&1 || true
  printf '%s\n' "$migrate_sh" | "$erp" run --rm --no-deps -T --name erp-migrate -v "$status_dir/integrity:/integrity" \
    -e INTEGRITY_DIR=/integrity api sh -s || code=$?
  if [ "$code" != 0 ]; then
    case "$code" in 20) step=integrity-missing ;; 21) step=snapshot-before ;; 23) step=snapshot-after ;; 24) step=compare ;; esac
    now_rev=$(db_revision "$erp" || echo "?")
    if [ "$now_rev" = "$db_rev" ]; then
      demote
      "$erp" start api worker || true
      state not-changed "$final_dump" || true
      fail "миграции на сервере не прошли (код $code); база не изменилась ($db_rev), работает прежняя версия"
    fi
    fail "база уже изменена ($now_rev), но проверка после миграции не прошла (код $code). API и worker остановлены. $(state refusal-asked)"
  fi
  state checked || fail "сверка без расхождений, но отметка $hold не снята: снять — sudo rm $hold, затем ./erp.sh up -d"
  echo "== миграции на сервере применены, сверка без расхождений (снимки: $status_dir/integrity)"
else
  promote
fi

# 6. Start the new version.
step=start
if ! "$erp" up -d || ! healthy "$erp" "$head"; then
  if [ "$migrate" = 0 ]; then
    demote
    "$erp" up -d || true
    fail "новая версия не ответила /api/health?db=1 — вернул прежний образ, база не менялась"
  fi
  fail "новая версия не ответила /api/health?db=1 после миграции; база на $head. Журнал: ./erp.sh logs api. Восстановить базу: ./restore.sh $final_dump"
fi

step=post
lan_note=$(bash "$prod/deploy/after-update.sh") || true
[ ! -e "$hold" ] || state clear || echo "отметка $hold не снята — снять руками" >&2   # what the owner has decided is over: another version works
step=finished
finished=1
if [ "$migrate" = 1 ]; then
  write_result true "установлена $code_rev; миграции до $head прошли репетицию и сверку$lan_note"
else
  write_result true "установлена $code_rev; новых миграций нет$lan_note"
fi
echo "OK: $code_rev"
