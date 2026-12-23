#!/usr/bin/env bash
# deploy/update.sh with the real Docker, PostgreSQL and image, on a throwaway installation: a version with a migration goes
# through the whole protocol — dump, sort order, rehearsal on a copy, switch, migration, data check, start — and the site
# answers on it.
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
    echo "!! шаг не прошёл"; cat "$home/status/update-result.json" 2>/dev/null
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
migration() {  # folder id down_revision — changes nothing
  printf 'revision = "%s"\ndown_revision = "%s"\nbranch_labels = None\ndepends_on = None\n\n\ndef upgrade():\n    pass\n\n\ndef downgrade():\n    pass\n' \
    "$2" "$3" > "$1/backend/migrations/versions/$2.py"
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

step "обновление до bbbbbbb с миграцией"
unpack "$home/app.new" bbbbbbb; migration "$home/app.new" 9998_update_test "$base"
bash "$home/app.new/deploy/update.sh" > "$home/update.log" 2>&1
grep -E '^(== |OK)' "$home/update.log"
expect "сайт отвечает" site 200
expect "работает новая версия" code_is bbbbbbb
expect "база на её ревизии" [ "$(sql 'SELECT version_num FROM alembic_version')" = 9998_update_test ]
expect "строки на месте" [ "$(sql 'SELECT count(*) FROM zz_update_test')" = 5 ]
expect "итог — установлена" grep -q '"ok": true, "step": "finished"' "$home/status/update-result.json"
echo; echo "update-real.sh: всё прошло"
