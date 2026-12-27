#!/usr/bin/env bash
# deploy/update.sh with the real Docker, PostgreSQL and image, on a throwaway installation: a version with a migration goes
# through the whole protocol — dump, sort order, rehearsal on a copy, switch, migration, data check, start — and the site
# answers on it. Then two versions whose data check is red: nothing is installed over them, by the timer or by the button, and each
# of the owner's two commands leads out.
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
    echo "!! шаг не прошёл"; cat "$home/status/"update-{result.json,status.json,hold} 2>/dev/null; tail -30 "$home/auto.log" 2>/dev/null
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
state() { sed -n 's/.*"state": "\([a-z]*\)".*/\1/p' "$home/status/update-hold" 2>/dev/null || true; }
revision() { sql 'SELECT version_num FROM alembic_version'; }
rows() { sql 'SELECT count(*) FROM zz_update_test'; }
recover() { bash "$home/recover/recover.sh" "$@"; }
main=$home/main.git   # what GitHub has
on_main() {  # folder — its commit there
  rm -rf "$main"; mkdir "$main"; cp -a "$1/." "$main/"; rm -f "$main/REVISION"
  git -C "$main" init -q -b main; git -C "$main" add -A -f; git -C "$main" -c user.name=t -c user.email=t@t commit -qm next
}
auto() { ERP_GIT_REPO="$main" bash "$home/app/deploy/auto-update.sh" > "$home/auto.log" 2>&1; }
nothing_installed() {  # who
  local was; was="$(cat "$home/app/REVISION") $(revision) $(rows)"
  if auto; then echo "$1: запуск закончился как удачный" >&2; exit 1; fi
  expect "$1 ничего не ставит" [ "$(cat "$home/app/REVISION") $(revision) $(rows)" = "$was" ]
}
red_update() {  # revision — api and worker stay stopped, nothing is installed over it
  echo TEST_RED_CHECK=1 >> "$home/config/.env"
  if bash "$home/app.new/deploy/update.sh" > "$home/update.log" 2>&1; then echo "красная сверка прошла" >&2; exit 1; fi
  sed -i '/^TEST_RED_CHECK/d' "$home/config/.env"
  grep '^ОБНОВЛЕНИЕ ОСТАНОВЛЕНО' "$home/update.log"
  expect "сервер ждёт решения" [ "$(state)" = red ]
  expect "новый код на месте" code_is "$1"
  expect "строки потеряны" [ "$(rows)" = 0 ]
  expect "API остановлен" [ -z "$(erp ps --status running -q api)" ]
  on_main "$home/app"
  nothing_installed "запуск по расписанию"
  touch "$home/update-now"; nothing_installed "кнопка"
  expect "плашка называет обе команды" grep -q 'recover.sh --accept.*recover.sh --restore' "$home/status/update-status.json"
}
expect() { echo "   $1"; shift; "$@" || { echo "!! не так: $*" >&2; exit 1; }; }   # what condition...

step "установка aaaaaaa на пустой базе"
unpack "$home/app" aaaaaaa
mkdir -p "$home"/{config/secrets,supplymap,import,backups,status}; chown 10001 "$home/import"
sed -e "s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=update-test/" "$repo/deploy/.env.example" > "$home/config/.env"
echo unused > "$home/config/github-deploy-key"
printf 'PG_SHARED_BUFFERS=256MB\nERP_EQUIPMENT_SETUP_ENABLED=1\n' >> "$home/config/.env"
ERP_AUTO_MIGRATE=1 erp up -d --no-build --wait --wait-timeout 600 db api worker caddy
erp up -d --no-build backup
base=$(sql 'SELECT version_num FROM alembic_version')
sql 'CREATE TABLE zz_update_test (id integer PRIMARY KEY)'; sql 'INSERT INTO zz_update_test SELECT generate_series(1, 5)'
expect "сайт отвечает" site 200

step "обновление до bbbbbbb с миграцией"
unpack "$home/app.new" bbbbbbb; migration "$home/app.new" 9998_update_test "$base"
bash "$home/app.new/deploy/update.sh" > "$home/update.log" 2>&1
grep -E '^(== |OK)' "$home/update.log"
expect "сайт отвечает" site 200
expect "работает новая версия" code_is bbbbbbb
expect "база на её ревизии" [ "$(sql 'SELECT version_num FROM alembic_version')" = 9998_update_test ]
expect "строки на месте" [ "$(sql 'SELECT count(*) FROM zz_update_test')" = 5 ]
expect "итог — установлена" grep -q '"ok": true, "step": "finished"' "$home/status/update-result.json"
expect "отметки нет" [ ! -e "$home/status/update-hold" ]
worked=$(docker image inspect erp-next:latest --format '{{.Id}}')

step "красная сверка ccccccc, владелец возвращает копию"
unpack "$home/app.new" ccccccc; migration "$home/app.new" 9998_update_test "$base"; migration "$home/app.new" 9999_update_test 9998_update_test
red_update ccccccc
before=$(erp exec -T db psql -U erp -d postgres -tAc "SELECT oid FROM pg_database WHERE datname = 'erp'" < /dev/null)
recover --restore
expect "сайт отвечает" site 200
expect "работает прежняя версия" code_is bbbbbbb
expect "контейнер API — из прежнего образа" [ "$(docker inspect "$(erp ps -q api)" --format '{{.Image}}')" = "$worked" ]
expect "база на прежней ревизии" [ "$(revision)" = 9998_update_test ]
expect "строки вернулись" [ "$(rows)" = 5 ]
expect "база заменена" [ "$(erp exec -T db psql -U erp -d postgres -tAc "SELECT oid FROM pg_database WHERE datname = 'erp'" < /dev/null)" != "$before" ]
nothing_installed "запуск по расписанию"
expect "плашка говорит, до чего" grep -q 'пока не нажата кнопка' "$home/status/update-status.json"
touch "$home/update-now"; auto || { tail -40 "$home/status/update-last.log" >&2; exit 1; }
expect "кнопка ставит то, что на main" [ "$(revision)" = 9999_update_test ]
expect "сайт отвечает" site 200
expect "отметки нет" [ ! -e "$home/status/update-hold" ]

step "красная сверка ddddddd, владелец принимает данные"
unpack "$home/app.new" ddddddd; migration "$home/app.new" 9998_update_test "$base"; migration "$home/app.new" 9999_update_test 9998_update_test
migration "$home/app.new" 99990_update_test 9999_update_test
red_update ddddddd
recover --accept
expect "сайт отвечает" site 200
expect "работает новая версия" code_is ddddddd
expect "база на её ревизии" [ "$(revision)" = 99990_update_test ]
expect "отметки нет" [ ! -e "$home/status/update-hold" ]
expect "плашки нет" [ ! -e "$home/status/update-status.json" ]
step "update.sh убит, а его миграция работает дальше"
unpack "$home/app.new" eeeeeee; migration "$home/app.new" 9998_update_test "$base"; migration "$home/app.new" 9999_update_test 9998_update_test
migration "$home/app.new" 99990_update_test 9999_update_test
cat > "$home/app.new/backend/migrations/versions/99991_update_test.py" <<PY
from alembic import context, op
revision = "99991_update_test"
down_revision = "99990_update_test"
branch_labels = None
depends_on = None
def upgrade():
    if op.get_bind().exec_driver_sql("SELECT count(*) FROM pg_database WHERE position('erp_prev' in datname) = 1").scalar():  # not the rehearsal
        op.execute("SELECT pg_sleep(40)")
    op.execute("DELETE FROM zz_update_test")
def downgrade():
    pass
PY
sleeping() { [ "$(sql "SELECT count(*) FROM pg_stat_activity WHERE state = 'active' AND query LIKE 'SELECT pg_sleep%'")" != 0 ]; }
setsid bash "$home/app.new/deploy/update.sh" > "$home/update.log" 2>&1 & pid=$!
until sleeping; do kill -0 "$pid" 2>/dev/null || { cat "$home/update.log" >&2; exit 1; }; sleep 1; done
kill -9 -- "-$pid"; wait "$pid" 2>/dev/null || true
expect "контейнер миграции жив" [ "$(docker ps -q --filter name=erp-migrate | wc -l)" = 1 ]
expect "сервер читает это как красную сверку" [ "$(state)" = red ]
sql 'INSERT INTO zz_update_test SELECT generate_series(100, 102)'; kept=$(rows)
recover --accept
expect "миграция остановлена" [ -z "$(docker ps -aq --filter name=erp-migrate)" ]
expect "сайт отвечает" site 200
expect "работает версия до неё" code_is ddddddd
sleep 45
expect "и позже она в базу не попала" [ "$(revision) $(rows)" = "99990_update_test $kept" ]
expect "расписание ждёт" [ "$(state)" = restored ]
echo; echo "update-real.sh: всё прошло"
