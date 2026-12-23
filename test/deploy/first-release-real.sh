#!/usr/bin/env bash
# The way from `main` to this commit with the real Docker: an installation of main (its compose files, its images by tag, its
# own auto-update.sh) updates itself to this commit, as the shop's server will. The volume and the data stay, PostgreSQL and
# Caddy are recreated on the pinned images, everything is healthy, and what main's scripts leave in the public status file
# has the fields the new banner reads.
# Needs root, Docker, ports 80 and 8443, the ref origin/main; the compose project is `erp`, as in production — run by
# .github/workflows/image.yml, never on the shop's server.
#   sudo bash test/deploy/first-release-real.sh
set -euo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
[ ! -d /opt/erp ] || { echo "здесь стоит рабочая ERP — не запускаю" >&2; exit 2; }
home=$(mktemp -d); chmod 755 "$home"
export ERP_HOME=$home/erp ERP_MIN_FREE_PCT=0 ERP_GIT_REPO=$home/missing.git
erp() { "$ERP_HOME/app/deploy/erp.sh" "$@"; }
finish() {
  local code=$?
  if [ "$code" != 0 ]; then
    echo "!! шаг не прошёл"; cat "$ERP_HOME"/status/*.json 2>/dev/null
    tail -60 "$ERP_HOME/status/update-last.log" 2>/dev/null; erp ps -a; erp logs --no-color --tail 40 api db caddy
  fi
  erp down -v --remove-orphans --timeout 5 >/dev/null 2>&1
  rm -rf "$home"
  exit "$code"
}
trap finish EXIT
step() { echo; echo "== $*"; }
expect() { echo "   $1"; shift; "$@" || { echo "!! не так: $*" >&2; exit 1; }; }   # what condition...
sql() { erp exec -T db psql -U erp -d erp -v ON_ERROR_STOP=1 -tAc "$1" < /dev/null; }
site() { [ "$(curl -s -o /dev/null --max-time 10 -w '%{http_code}' http://127.0.0.1/api/health)" = 200 ]; }
tree() { mkdir -p "$2"; git -c safe.directory='*' -C "$repo" archive "$1" | tar -x -C "$2"; }   # ref folder
image_of() { docker inspect "$(erp ps -q "$1")" --format '{{.Config.Image}}'; }
health_of() { docker inspect "$(erp ps -q "$1")" --format '{{.State.Health.Status}}'; }
volume() { docker volume inspect erp_pgdata --format '{{.CreatedAt}}'; }
mounted() { docker inspect "$(erp ps -q db)" --format '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Name}}{{end}}{{end}}'; }
network() { docker inspect "$(erp ps -q "$1")" --format '{{range $name, $_ := .NetworkSettings.Networks}}{{$name}} {{end}}'; }
memory() { docker inspect "$(erp ps -q "$1")" --format '{{.HostConfig.Memory}}'; }
created() { grep -c -x -- "$1" "$home/created" || true; }   # service → how many of its containers were made during the update
pinned() { sed -n "s/^ *image: *\\($1:[^ ]*@sha256:[0-9a-f]*\\).*/\\1/p" "$repo/deploy/docker-compose.yml" | head -1; }

step "установка main на пустой базе: его образы, compose и сценарии"
tree origin/main "$ERP_HOME/app"
echo 0000000 > "$ERP_HOME/app/REVISION"
mkdir -p "$ERP_HOME"/{config/secrets,supplymap,import,backups,status}; chown 10001 "$ERP_HOME/import"; echo stub > "$ERP_HOME/config/github-deploy-key"
sed -e "s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=release-test/" "$ERP_HOME/app/deploy/.env.example" > "$ERP_HOME/config/.env"
printf 'PG_SHARED_BUFFERS=256MB\nERP_EQUIPMENT_SETUP_ENABLED=1\n' >> "$ERP_HOME/config/.env"
docker build -q -t erp-next:latest --build-arg APP_REVISION=main -f "$ERP_HOME/app/Dockerfile" "$ERP_HOME/app"
ERP_AUTO_MIGRATE=1 erp up -d --no-build --wait --wait-timeout 600 db api worker caddy
erp up -d --no-build backup
sql 'CREATE TABLE zz_release_test (id integer PRIMARY KEY)'; sql 'INSERT INTO zz_release_test SELECT generate_series(1, 5)'
created=$(volume)
echo "на main: db $(image_of db), caddy $(image_of caddy), ревизия $(sql 'SELECT version_num FROM alembic_version')"
expect "сайт отвечает" site

step "сбой под сценариями main: что прочитает новая плашка"
code=0; bash "$ERP_HOME/app/deploy/auto-update.sh" || code=$?
expect "прежний auto-update.sh сообщил о сбое" [ "$code" = 1 ]
expect "поля новой плашки на месте" jq -e '.ok == false and (.kind | IN("fetch", "update", "start")) and (.reason | type == "string" and . != "")
  and (.finished_at | test("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:]{8}Z$"))' "$ERP_HOME/status/update-status.json"

step "прежний auto-update.sh ставит этот коммит"
ERP_GIT_REPO=$home/origin.git
tree HEAD "$ERP_GIT_REPO"
git -C "$ERP_GIT_REPO" init -q -b main
git -C "$ERP_GIT_REPO" add -A -f
git -C "$ERP_GIT_REPO" -c user.name=t -c user.email=t@t commit -qm head
# Followed live: the daemon remembers only the last 256 events, and health checks alone make more.
docker events --filter type=container --filter event=create --filter label=com.docker.compose.project=erp \
  --filter label=com.docker.compose.oneoff=False --format '{{index .Actor.Attributes "com.docker.compose.service"}}' > "$home/created" & events=$!
sleep 1
bash "$ERP_HOME/app/deploy/auto-update.sh"
sleep 1; kill "$events"; wait "$events" 2>/dev/null || true
grep -E '^(== |OK)' "$ERP_HOME/status/update-last.log"
expect "сайт отвечает" site
expect "работает этот коммит" [ "$(cat "$ERP_HOME/app/REVISION")" = "$(git -C "$ERP_GIT_REPO" rev-parse --short=7 HEAD)" ]
expect "том базы тот же" [ "$(volume) $(mounted)" = "$created erp_pgdata" ]
expect "строки, записанные до обновления, на месте" [ "$(sql 'SELECT count(*) FROM zz_release_test')" = 5 ]
expect "PostgreSQL — закреплённый образ" [ "$(image_of db)" = "$(pinned postgres)" ]
expect "копирование — тот же образ" [ "$(image_of backup)" = "$(pinned postgres)" ]
expect "Caddy — закреплённый образ" [ "$(image_of caddy)" = "$(pinned caddy)" ]
for name in db caddy api worker backup; do
  expect "$name — в сети erp_default" [ "$(network "$name")" = "erp_default " ]
  expect "$name — пересоздан ровно один раз" [ "$(created "$name")" = 1 ]
done
for name in api worker backup caddy; do expect "$name — предел памяти стоит" [ "$(memory "$name")" -gt 0 ]; done
expect "у базы предела нет" [ "$(memory db)" = 0 ]
expect "база здорова" [ "$(health_of db)" = healthy ]
expect "API здоров" [ "$(health_of api)" = healthy ]
expect "код в API — только чтение" [ "$(docker inspect "$(erp ps -q api)" --format '{{.HostConfig.ReadonlyRootfs}}')" = true ]
expect "итог — установлена" jq -e '.ok and .step == "finished"' "$ERP_HOME/status/update-result.json"
echo; echo "first-release-real.sh: всё прошло"
