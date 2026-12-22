#!/usr/bin/env bash
# Docker and cache hygiene of the own CI runners (installed root-owned into <CI_ROOT>/hooks).
#   stale   leftovers of a cancelled or crashed job: containers older than any job's timeout (30 min), unused networks,
#           anonymous volumes. Never touches what a running job uses. Run by job-started.sh before every job.
#   weekly  stale + images, build cache, each runner's pip/npm cache over its bound, old runner logs and actions.
#           Run by the CI account's erp-ci-prune.timer at a quiet hour; skipped while the server's update script is
#           visibly running. With hidepid the CI account cannot see it: then the prune just runs, at idle CPU/IO priority.
set -uo pipefail
ci_root=$(cd "$(dirname "$0")/.." && pwd)
mode=${1:-stale}
if [ "$mode" = weekly ]; then
  renice -n 19 -p $$ >/dev/null 2>&1; ionice -c 3 -p $$ >/dev/null 2>&1
  pgrep -u 0 >/dev/null || echo "other users' processes are hidden — cannot see a server update, pruning anyway"
  if pgrep -f 'deploy/update\.sh|erp-update' >/dev/null; then echo "server update running — weekly prune skipped"; exit 0; fi
fi
now=$(date +%s)
docker ps -aq | while read -r id; do
  created=$(docker inspect -f '{{.Created}}' "$id" 2>/dev/null) || continue
  [ $(( now - $(date -d "$created" +%s) )) -gt 2700 ] && docker rm -f -v "$id" >/dev/null
done
docker network prune -f --filter until=45m >/dev/null
docker volume prune -f >/dev/null
[ "$mode" = weekly ] || exit 0
docker image prune -af --filter until=168h >/dev/null
docker builder prune -af >/dev/null 2>&1
bound() {  # dir max_mb — drop a cache that outgrew its bound (refilled on demand)
  [ -d "$1" ] || return 0
  [ "$(du -sm "$1" | cut -f1)" -gt "$2" ] && rm -rf "$1"
}
for cache in "$ci_root"/w/*/_cache/pip "$ci_root"/w/*/_cache/npm; do bound "$cache" 1024; done
find "$HOME"/runner-*/_diag -type f -mtime +14 -delete 2>/dev/null
find "$ci_root"/w/*/_actions -mindepth 2 -maxdepth 2 -type d -mtime +30 -exec rm -rf {} + 2>/dev/null
exit 0
