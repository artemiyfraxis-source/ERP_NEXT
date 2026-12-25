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
#  5. with migrations: the mark status/update-hold, which stays until the new version has answered — whatever happens in between, the owner
#     decides (recover.sh), nothing is installed over it → stop api+worker → second dump (…-final, the exact pre-migration state);
#     candidate becomes erp-next:latest, the code is switched; with migrations: snapshot → alembic upgrade head → snapshot → compare
#     on production (rehearse.sh migrate-script);
#  6. `up -d`, /api/health?db=1 must name the head revision;
#     then the LAN HTTPS listener if it is installed (lan.sh up; its failure is only a note in the result);
# Time: systemd stops the whole run after 45 minutes (install-auto-update.sh). Past 25 it refuses to begin anything that
# touches the production (step «time»): the update is red, the production untouched, the next run is faster.
#  7. status/update-result.json {ok, step, message, revision, …} for the banner; exit 1 on any stop. «ok: true» is written by
#     serverstate.py `installed` alone, and only while the version answers.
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
keep_commands() {  # recover/: whole files only, whatever is cut off — the ones there may be needed now, or be read by a recover.sh that waits
  local one
  mkdir -p "$ERP_HOME/recover" || return 1
  for one in serverstate.py lock.sh recover.sh; do cp "$new/deploy/$one" "$ERP_HOME/recover/$one.new" || return 1; done
  sync || return 1
  for one in serverstate.py lock.sh recover.sh; do mv -f "$ERP_HOME/recover/$one.new" "$ERP_HOME/recover/$one" || return 1; done
  sync
}
# shellcheck source=deploy/lock.sh
. "$new/deploy/lock.sh"
# Not even a result: the one who has the lock is about to write his.
server_lock "${ERP_LOCK_WAIT:-60}" || { finished=1; echo "ОБНОВЛЕНИЕ ОСТАНОВЛЕНО ($step): сервер занят другим обновлением или командой — ничего не изменено, повторить позже" >&2; exit 1; }
python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null || fail "нужен python3 3.12 или новее: apt-get install -y python3 — обновление не начато"

# A red data check waits for the owner: nothing is built or installed over it, whoever has started this (serverstate.py).
hold=$status_dir/update-hold machine=$new/deploy/serverstate.py
state() { python3 "$machine" "$@"; }
if [ -e "$hold" ]; then
  step=hold
  refused=$(state update-refusal) || fail "${refused:-стоит отметка $hold, прочитать её не удалось}"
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
if ! docker build -t "$candidate" --label "erp.revision=$code_rev" --build-arg "APP_REVISION=$code_rev" -f "$new/Dockerfile" "$new"; then
  echo "== $(date -Is) сборка образа не удалась — повторяю один раз (сбой сети/памяти бывает разовым)"
  sleep 15
  docker build -t "$candidate" --label "erp.revision=$code_rev" --build-arg "APP_REVISION=$code_rev" -f "$new/Dockerfile" "$new" || fail "новая версия не собралась — сервер работает на прежней"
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
  keep_commands || fail "не записан $ERP_HOME/recover — прод не тронут"
fi

# 5. From here production changes.
in_time "переключение"
step=hold
[ ! -e "$hold" ] || state keep-code || fail "не сохранён код версии, к которой возвращаться, — прод не тронут"
old_rev=$(cat "$prod/REVISION" 2>/dev/null || echo "?")
if [ "$migrate" = 1 ]; then
  # On disk before api and worker stop: cut off anywhere from here to the first answer of the new version, the server reads as red.
  new_image=$(docker image inspect --format '{{.Id}}' "$candidate") || new_image=""
  old_image=$(docker image inspect --format '{{.Id}}' "$latest") || old_image=""
  taken=$dump
  as_it_was() {  # why — nothing but the containers has changed
    "$prod_erp" start api worker || true
    why=$(state not-changed "$taken" 2>&1) || fail "$1. Прежняя версия не ответила: $why. $(state refusal-asked)"
    fail "$1, работает прежняя версия"
  }
  state red "$code_rev" "$head" "$new_image" "$old_rev" "$db_rev" "$old_image" "$dump" || as_it_was "отметка перед миграцией не записана — миграции не начаты"
  step=stop
  "$prod_erp" stop api worker || as_it_was "не остановились api и worker — миграции не начаты"
  step=final-backup
  pre_update_dump "$prod_erp" "${stamp}-final" || as_it_was "вторая копия базы (перед миграцией) не снята — миграции не начаты"
  final_dump=$pre_dir/erp_${stamp}-final.dump
  state dumped "$final_dump" || as_it_was "отметка перед миграцией не записана — миграции не начаты"
  taken=$final_dump
fi

had_latest=0
docker image inspect "$latest" >/dev/null 2>&1 && had_latest=1
promote() {  # keep the running image as :previous, the candidate becomes :latest
  if [ "$had_latest" = 1 ]; then docker tag "$latest" "$previous"; fi
  docker tag "$candidate" "$latest"
}
back() {  # to the image and the code that were here before
  if [ "$had_latest" = 1 ]; then docker tag "$previous" "$latest"; fi
  if [ "$new" != "$prod" ]; then
    cd /
    state exchange app app.prev
    rm -rf "$ERP_HOME/app.failed"
    mv "$ERP_HOME/app.prev" "$ERP_HOME/app.failed"
  fi
  machine=$ERP_HOME/recover/serverstate.py   # the version in app/ may not have it, or have an older one
  erp=$prod/deploy/erp.sh
}
step=switch
promote   # before the code: with the new code in place, the old image is never taken for it
if [ "$new" != "$prod" ]; then
  rm -rf "$ERP_HOME/app.prev"
  mv "$new" "$ERP_HOME/app.prev"
  machine=$ERP_HOME/app.prev/deploy/serverstate.py
  state exchange app app.prev   # in one step: there is always an app/ — every command there is starts from it
fi
machine=$prod/deploy/serverstate.py
cd "$prod/deploy"
erp=./erp.sh

if [ "$migrate" = 1 ]; then
  step=migrate
  mkdir -p "$status_dir/integrity"
  chown 10001 "$status_dir/integrity" 2>/dev/null || true
  code=0
  docker rm -f erp-migrate >/dev/null 2>&1 || true
  printf '%s\n' "$migrate_sh" | "$erp" run --rm --no-deps -T --name erp-migrate -v "$status_dir/integrity:/integrity" \
    -e INTEGRITY_DIR=/integrity api sh -s || code=$?
  if [ "$code" != 0 ]; then
    case "$code" in 20) step=integrity-missing ;; 21) step=snapshot-before ;; 23) step=snapshot-after ;; 24) step=compare ;; esac
    # Only the client may have died: the container is removed and seen to be gone before the database is asked what it is now.
    if why=$(state unmigrated 2>&1); then
      back
      "$erp" start api worker || true
      why=$(state not-changed "$final_dump" 2>&1) || fail "миграции на сервере не прошли (код $code), база не изменилась ($db_rev). $why. $(state refusal-asked)"
      fail "миграции на сервере не прошли (код $code); база не изменилась ($db_rev), работает прежняя версия"
    fi
    fail "проверка после миграции не прошла (код $code; $why). API и worker остановлены. $(state refusal-asked)"
  fi
  state checked || fail "сверка без расхождений, но отметка $hold не переписана. $(state refusal-asked)"
  echo "== миграции на сервере применены, сверка без расхождений (снимки: $status_dir/integrity)"
fi

# 6. Start the new version. Its first answer is what settles everything: the mark goes and the result is written there and then
# (serverstate.py `installed`), not after the minutes that follow.
step=start
if [ "$migrate" = 1 ]; then message="установлена $code_rev; миграции до $head прошли репетицию и сверку"
else message="установлена $code_rev; новых миграций нет"; fi
if ! "$erp" up -d || ! why=$(state installed "$message" "$code_rev" "$db_rev" 2>&1); then
  if [ "$migrate" = 0 ]; then
    back
    "$erp" up -d || true
    fail "новая версия не ответила /api/health?db=1 — вернул прежний образ, база не менялась. ${why:-}"
  fi
  fail "новая версия не ответила /api/health?db=1 после миграции; база на $head. $(state refusal)"
fi
finished=1

step=post
lan_note=$(bash "$prod/deploy/after-update.sh") || true
[ -z "$lan_note" ] || state installed "$message$lan_note" "$code_rev" "$db_rev" || true
echo "OK: $code_rev"
