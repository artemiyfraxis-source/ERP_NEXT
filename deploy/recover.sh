#!/usr/bin/env bash
# The owner's decision after a migration whose data check is not green (deploy/README.md «Красная сверка после миграции»):
#   recover.sh --accept     the data is right: keep the database as it is and run the version that fits it;
#   recover.sh --restore    the database from the dump taken right before the migration, and the version before it. When the site has
#                           worked since, it says for how long records would be lost and wants --lose-data-since-dump.
# update.sh puts a copy into $ERP_HOME/recover before every migration: no switch of versions moves it. A lost connection: run it again.
set -uo pipefail
export ERP_HOME=${ERP_HOME:-/opt/erp}
case "${1:-} ${2:-}" in
  '--accept ' | '--restore ' | '--restore --lose-data-since-dump') ;;
  *) echo "usage: recover.sh --accept | --restore [--lose-data-since-dump]" >&2; exit 64 ;;
esac
python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null ||
  { echo "нужен python3 3.12 или новее: apt-get install -y python3 — ничего не изменено" >&2; exit 1; }
# The lock of auto-update.sh: neither runs beside the other.
exec 9>>"$ERP_HOME/status/auto-update.lock"
flock -w "${ERP_RECOVER_LOCK_WAIT:-900}" 9 || { echo "идёт обновление или другая такая команда — ничего не изменено, повторить позже" >&2; exit 1; }
exec python3 "$(cd "$(dirname "$0")" && pwd)/serverstate.py" "${1#--}" ${2:+"$2"}
