#!/usr/bin/env bash
# The server image and the production compose files for real, in a project of their own: the Dockerfile builds (digests and
# hashes resolve), the site starts on an empty database with read-only containers and the production's memory ceilings,
# answers /api/health?db=1, keeps its writes to /tmp and import/, takes a dump, and that dump passes deploy/rehearse.sh.
# Prints how long the site is away when every container is recreated. Needs Docker and ports 80 and 8443; run by
# .github/workflows/image.yml, never on the shop's server.
#   bash test/deploy/image-start.sh
set -euo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
[ ! -d /opt/erp ] || { echo "здесь стоит рабочая ERP — не запускаю" >&2; exit 2; }
home=$(mktemp -d); export ERP_HOME=$home
project=erp-image-test
compose() { docker compose -p "$project" --env-file "$home/config/.env" -f "$repo/deploy/docker-compose.yml" "$@"; }
finish() {
  local code=$?
  [ "$code" = 0 ] || { compose ps -a; compose logs --no-color --tail 60; } || true
  compose down -v --remove-orphans --timeout 5 >/dev/null 2>&1 || true
  sudo rm -rf "$home"
  exit "$code"
}
trap finish EXIT
step() { echo; echo "== $*"; }
api() { compose exec -T api "$@"; }

step "сборка образа"
docker build --platform linux/amd64 -t erp-next:candidate --build-arg APP_REVISION=image-test -f "$repo/Dockerfile" "$repo"
docker tag erp-next:candidate erp-next:latest

step "первый запуск на пустой базе"
mkdir -p "$home"/{config/secrets,config/logins,supplymap,import,backups,status}
chmod 755 "$home"; sudo chown 10001 "$home/import" "$home/config/logins"
sed -e "s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=image-test/" "$repo/deploy/.env.example" > "$home/config/.env"
# The machine of a CI run is smaller than the server: only PostgreSQL's buffers are reduced, no ceiling is.
printf 'PG_SHARED_BUFFERS=256MB\nERP_EQUIPMENT_SETUP_ENABLED=1\n' >> "$home/config/.env"
ERP_AUTO_MIGRATE=1 compose up -d --no-build --wait --wait-timeout 600 db api worker caddy
head=$(docker run --rm --network none erp-next:latest alembic heads | awk 'NR == 1 { print $1 }')
bash "$repo/deploy/rehearse.sh" health-script | api python - "$head"
curl -fsS --max-time 10 http://127.0.0.1/api/health; echo
[ "$(curl -fsS --max-time 10 http://127.0.0.1/version.json | jq -r .version)" = image-test ]

step "только чтение, пользователь и пределы"
for name in api worker; do
  id=$(compose ps -q "$name")
  [ "$(docker inspect "$id" --format '{{.HostConfig.ReadonlyRootfs}} {{.Config.User}}')" = "true erp" ]
  docker inspect "$id" --format "$name: память {{.HostConfig.Memory}}, с подкачкой {{.HostConfig.MemorySwap}}, oom {{.HostConfig.OomScoreAdj}}"
  [ "$(docker inspect "$id" --format '{{.HostConfig.Memory}}')" -gt 0 ]
done
[ "$(docker inspect "$(compose ps -q db)" --format '{{.HostConfig.Memory}} {{.HostConfig.OomScoreAdj}}')" = "0 -500" ]
api sh -c 'touch /tmp/x && touch /app/data/import/x && rm /tmp/x /app/data/import/x'
for path in /app/backend/x /app/tools/print-agent/x /app/frontend/dist/x; do
  if api sh -c "touch $path" 2>/dev/null; then echo "запись в $path прошла" >&2; exit 1; fi
done
api sh -c 'node --version && tesseract --list-langs | grep -x rus && pdftoppm -v 2>&1 | head -1'

step "сортировка: образ, как его спрашивает update.sh, и сама база"
image=$(sed -n 's/^ *image: *\(postgres:[^ ]*\).*/\1/p' "$repo/deploy/docker-compose.yml" | head -1)
libc=$(docker run --rm --network none --entrypoint getconf "$image" GNU_LIBC_VERSION | awk '{ print $2 }')
versions=$(compose exec -T db psql -U erp -d erp -tAF ' ' -c "SELECT DISTINCT datcollversion, pg_database_collation_actual_version(oid)
  FROM pg_database WHERE datallowconn AND datlocprovider = 'c' AND datcollversion IS NOT NULL")
echo "$image: glibc $libc; записано и действует: $versions"
[ "$versions" = "$libc $libc" ]

step "разовая команда обновления: списки входов"
compose run --rm -v "$home/config/logins:/logins" api python -m app.modules.identity.issue_logins --out /logins/logins.csv
sudo test -s "$home/config/logins/logins.csv"

step "копия базы и репетиция на ней"
compose up -d --no-build backup
compose exec -T backup bash /backup-loop.sh --manual
dump=$(sudo find "$home/backups/manual" -name 'erp_*.dump' | head -1)
[ -n "$dump" ]
sudo env ERP_CANDIDATE_IMAGE=erp-next:candidate bash "$repo/deploy/rehearse.sh" "$dump" "$head"

step "перерыв, когда пересоздаются все контейнеры"
( while :; do printf '%s %s\n' "$(date +%s%3N)" "$(curl -s -o /dev/null --max-time 1 -w '%{http_code}' http://127.0.0.1/api/health || true)"; sleep 0.2; done ) > "$home/probe" & probe=$!
sleep 2
compose up -d --no-build --force-recreate --wait --wait-timeout 300 db api worker caddy
sleep 2; kill "$probe"; wait "$probe" 2>/dev/null || true
awk '$2 != 200 { if (!from) from = $1; to = $1 } END { printf "сайт не отвечал %.1f с на этой машине; на сервере база больше\n", (to - from) / 1000 }' "$home/probe" |
  tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
echo; echo "image-start.sh: всё прошло"
