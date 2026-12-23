#!/usr/bin/env bash
# deploy/update.sh and deploy/recover.sh with the real Docker, PostgreSQL and image, on a throwaway installation:
#   1. an update with a migration is killed (kill -9 of the whole run) right after it marks the switch; recover.sh brings the
#      previous version back, the site answers and the banner's file says what happened;
#   2. the same update ends with a red data check: api and worker stay stopped, recover.sh waits, `--accept` starts the new
#      version;
#   3. one more version, red again: `--restore` brings back the previous code and the database from the dump;
#   4. a version whose migration and check are green but whose API does not start; then its first fix, stopped before the
#      switch, and its second one, which does not start either: `--restore` still brings back the version that worked — code,
#      image, containers and database.
# Needs root, Docker, ports 80 and 8443 and the image built by image-start.sh; the compose project is `erp`, as in
# production — run by .github/workflows/image.yml, never on the shop's server.
#   sudo bash test/deploy/update-real.sh
set -euo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
[ ! -d /opt/erp ] || { echo "здесь стоит рабочая ERP — не запускаю" >&2; exit 2; }
home=$(mktemp -d); chmod 755 "$home"
export ERP_HOME=$home ERP_MIN_FREE_PCT=0
erp() { "$home/app/deploy/erp.sh" "$@"; }
finish() {
  local code=$?
  if [ "$code" != 0 ]; then
    echo "!! шаг не прошёл"; cat "$home/status/update-switch" "$home/status/update-status.json" 2>/dev/null
    tail -60 "$home/update.log" 2>/dev/null; erp ps -a; erp logs --no-color --tail 40 api db
  fi
  erp down -v --remove-orphans --timeout 5 >/dev/null 2>&1
  rm -rf "$home"
  exit "$code"
}
trap finish EXIT
step() { echo; echo "== $*"; }
sql() { erp exec -T db psql -U erp -d erp -v ON_ERROR_STOP=1 -tAc "$1" < /dev/null; }
site() { [ "$(curl -s -o /dev/null --max-time 10 -w '%{http_code}' http://127.0.0.1/api/health)" = "$1" ]; }
code_is() { [ "$(cat "$home/app/REVISION")" = "$1" ]; }
mark() { cut -d' ' -f1 "$home/status/update-switch" 2>/dev/null || true; }
unpack() {  # folder revision — this commit
  rm -rf "$1"; mkdir -p "$1"
  git -c safe.directory='*' -C "$repo" archive HEAD | tar -x -C "$1"
  echo "$2" > "$1/REVISION"
}
migration() {  # folder id down_revision — harmless on the rehearsal's copy; in production it loses rows while TEST_RED_CHECK is set
  cat > "$1/backend/migrations/versions/$2.py" <<PY
import os
from alembic import op
revision = "$2"
down_revision = "$3"
branch_labels = None
depends_on = None
def upgrade():
    if os.environ.get("TEST_RED_CHECK"):
        op.execute("DELETE FROM zz_update_test")
def downgrade():
    pass
PY
}
expect() { echo "   $1"; shift; "$@" || { echo "!! не так: $*" >&2; exit 1; }; }   # what condition...

step "установка aaaaaaa на пустой базе"
unpack "$home/app" aaaaaaa
mkdir -p "$home"/{config/secrets,supplymap,import,backups,status}; chown 10001 "$home/import"
sed -e "s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=update-test/" "$repo/deploy/.env.example" > "$home/config/.env"
printf 'PG_SHARED_BUFFERS=256MB\nERP_EQUIPMENT_SETUP_ENABLED=1\n' >> "$home/config/.env"
ERP_AUTO_MIGRATE=1 erp up -d --no-build --wait --wait-timeout 600 db api worker caddy
erp up -d --no-build backup
base=$(sql 'SELECT version_num FROM alembic_version')
sql 'CREATE TABLE zz_update_test (id integer PRIMARY KEY)'; sql 'INSERT INTO zz_update_test SELECT generate_series(1, 5)'
expect "сайт отвечает" site 200

step "1. обновление до bbbbbbb убито сразу после отметки о переключении"
unpack "$home/app.new" bbbbbbb; migration "$home/app.new" 9998_update_test "$base"
setsid bash "$home/app.new/deploy/update.sh" > "$home/update.log" 2>&1 & pid=$!
until [ "$(mark)" = switching ]; do kill -0 "$pid" 2>/dev/null || { echo "update.sh закончился раньше" >&2; exit 1; }; sleep 0.05; done
kill -9 -- "-$pid"; wait "$pid" 2>/dev/null || true
echo "отметка: $(cat "$home/status/update-switch")"
bash "$home/app/deploy/recover.sh"
expect "сайт отвечает" site 200
expect "работает прежний код" code_is aaaaaaa
expect "база не менялась" [ "$(sql 'SELECT version_num FROM alembic_version')" = "$base" ]
expect "отметки больше нет" [ -z "$(mark)" ]
expect "плашка говорит, что случилось" grep -q 'Обновление до bbbbbbb прервано на середине: база не менялась, работает прежняя версия aaaaaaa' "$home/status/update-status.json"

red_update() {  # revision
  echo TEST_RED_CHECK=1 >> "$home/config/.env"
  if bash "$home/app.new/deploy/update.sh" > "$home/update.log" 2>&1; then echo "красная сверка прошла" >&2; exit 1; fi
  sed -i '/^TEST_RED_CHECK/d' "$home/config/.env"
  grep '^ОБНОВЛЕНИЕ ОСТАНОВЛЕНО' "$home/update.log"
  expect "обновление ждёт решения" [ "$(mark)" = hold ]
  code=0; bash "$home/app/deploy/recover.sh" || code=$?
  expect "recover.sh ничего не поднимает (код 2)" [ "$code" = 2 ]
  expect "новый код на месте" code_is "$1"
  expect "API остановлен" [ -z "$(erp ps --status running -q api)" ]
  expect "erp.sh его в обход не запускает" [ "$(erp up -d caddy >/dev/null 2>&1; echo $?)" = 3 ]
  expect "плашка называет оба выхода" grep -q 'recover.sh --accept.*recover.sh --restore' "$home/status/update-status.json"
}
step "2. красная сверка bbbbbbb, владелец принимает данные"
unpack "$home/app.new" bbbbbbb; migration "$home/app.new" 9998_update_test "$base"
red_update bbbbbbb
bash "$home/app/deploy/recover.sh" --accept
expect "сайт отвечает" site 200
expect "работает новая версия" code_is bbbbbbb
expect "база на её ревизии" [ "$(sql 'SELECT version_num FROM alembic_version')" = 9998_update_test ]
expect "отметки нет" [ ! -e "$home/status/update-switch" ]
expect "плашки нет" [ ! -e "$home/status/update-status.json" ]

step "3. красная сверка ccccccc, владелец возвращает копию"
sql 'INSERT INTO zz_update_test SELECT generate_series(1, 7)'
unpack "$home/app.new" ccccccc; migration "$home/app.new" 9998_update_test "$base"; migration "$home/app.new" 9999_update_test 9998_update_test
red_update ccccccc
expect "строки потеряны" [ "$(sql 'SELECT count(*) FROM zz_update_test')" = 0 ]
bash "$home/app/deploy/recover.sh" --restore
expect "сайт отвечает" site 200
expect "работает прежняя версия" code_is bbbbbbb
expect "база на прежней ревизии" [ "$(sql 'SELECT version_num FROM alembic_version')" = 9998_update_test ]
expect "строки вернулись" [ "$(sql 'SELECT count(*) FROM zz_update_test')" = 7 ]
expect "отметки больше нет" [ -z "$(mark)" ]
expect "плашка говорит об отмене" grep -q 'Обновление до ccccccc отменено владельцем' "$home/status/update-status.json"
expect "версия больше не ставится" [ "$(cat "$home/status/banned-revision")" = ccccccc ]

worked=$(docker image inspect erp-next:latest --format '{{.Id}}')
step "4. миграция и сверка ddddddd зелёные, но API не запускается; владелец возвращает копию"
unpack "$home/app.new" ddddddd; migration "$home/app.new" 9998_update_test "$base"; migration "$home/app.new" 9999_update_test 9998_update_test
# shellcheck disable=SC2016 # the entrypoint's own variable
sed -i '1a [ -z "${TEST_BROKEN_START:-}" ] || { echo "сломана нарочно" >\&2; exit 1; }' "$home/app.new/backend/docker-entrypoint.sh"
echo TEST_BROKEN_START=1 >> "$home/config/.env"
if ERP_HEALTH_TRIES=5 bash "$home/app.new/deploy/update.sh" > "$home/update.log" 2>&1; then echo "сломанная версия поднялась" >&2; exit 1; fi
grep '^ОБНОВЛЕНИЕ ОСТАНОВЛЕНО' "$home/update.log"
code=0; ERP_RECOVER_SECONDS=5 ERP_HEALTH_SECONDS=20 bash "$home/app/deploy/recover.sh" || code=$?
expect "поднять её не удаётся (код 1)" [ "$code" = 1 ]
expect "решения не ждёт: исправление с main можно ставить" [ "$(mark)" = started ]
expect "красную сверку erp.sh здесь не ждёт" [ "$(erp up -d db >/dev/null 2>&1; echo $?)" = 0 ]
broken() {  # revision — one more version that does not start, without a migration of its own
  unpack "$home/app.new" "$1"; migration "$home/app.new" 9998_update_test "$base"; migration "$home/app.new" 9999_update_test 9998_update_test
  # shellcheck disable=SC2016 # the entrypoint's own variable
  sed -i '1a [ -z "${TEST_BROKEN_START:-}" ] || { echo "сломана нарочно" >\&2; exit 1; }' "$home/app.new/backend/docker-entrypoint.sh"
  echo "$1" > "$home/app.new/backend/fix.txt"   # an image of its own
}
broken eeeeeee
if ERP_UPDATE_BUDGET_MIN=0 bash "$home/app.new/deploy/update.sh" > "$home/update.log" 2>&1; then echo "обновление не остановилось" >&2; exit 1; fi
expect "исправление собрано и остановлено до переключения" grep -q '^ОБНОВЛЕНИЕ ОСТАНОВЛЕНО (time)' "$home/update.log"
expect "образ уже другой" [ "$(docker image inspect erp-next:candidate --format '{{.Id}}')" != "$(docker image inspect erp-next:latest --format '{{.Id}}')" ]
broken fffffff
if ERP_HEALTH_TRIES=5 bash "$home/app.new/deploy/update.sh" > "$home/update.log" 2>&1; then echo "сломанное исправление поднялось" >&2; exit 1; fi
code=0; ERP_RECOVER_SECONDS=5 ERP_HEALTH_SECONDS=20 bash "$home/app/deploy/recover.sh" || code=$?
expect "второе исправление тоже не поднялось (код 1)" [ "$code" = 1 ]
expect "на месте снова ddddddd" code_is ddddddd
expect "путь назад — к bbbbbbb" [ "$(cut -d' ' -f2,7 "$home/status/update-switch")" = "ddddddd bbbbbbb" ]
expect "база уже на новой ревизии" [ "$(sql 'SELECT version_num FROM alembic_version')" = 9999_update_test ]
bash "$home/app/deploy/recover.sh" --restore   # TEST_BROKEN_START stays: only the containers of the previous image ignore it
expect "сайт отвечает" site 200
expect "работает прежняя версия" code_is bbbbbbb
expect "база на прежней ревизии" [ "$(sql 'SELECT version_num FROM alembic_version')" = 9998_update_test ]
expect "контейнер API — из прежнего образа" [ "$(docker inspect "$(erp ps -q api)" --format '{{.Image}}')" = "$worked" ]
expect "отметки больше нет" [ -z "$(mark)" ]

step "разовая команда рядом с работающим API"
api=$(erp ps -q api)
expect "у неё свой предел — 8 ГБ" [ "$(erp cli cat /sys/fs/cgroup/memory.max < /dev/null | tr -d '\r')" = 8589934592 ]
expect "API не пересоздан" [ "$(erp ps -q api)" = "$api" ]
expect "и держит свой — 12 ГБ" [ "$(docker inspect "$api" --format '{{.HostConfig.Memory}}')" = 12884901888 ]
echo; echo "update-real.sh: всё прошло"
