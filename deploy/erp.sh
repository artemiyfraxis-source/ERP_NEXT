#!/usr/bin/env bash
# Wrapper for every production command:  deploy/erp.sh <compose args>   e.g.
#   deploy/erp.sh ps | logs -f api | cli python -m app.modules.warehouse.import_stock --dry-run
# `cli ...` runs a one-off command in a fresh api container (migrations, imports, identity_admin). Its own files are
# read-only: a report goes to /app/data/import (kept, $ERP_HOME/import) or /tmp (gone with the container).
#   deploy/erp.sh cli python -m app.workflows.purge_project_tails 719К.2 [--yes]   # tails of deleted projects
#   (dry run without --yes)
set -euo pipefail
export ERP_HOME=${ERP_HOME:-/opt/erp}
cd "$(dirname "$0")"
compose=(docker compose --env-file "$ERP_HOME/config/.env" -f docker-compose.yml)
# A data check that is red after a migration waits for the owner: `up -d` of anything pulls the API up with it (Caddy depends
# on it), and the check would be accepted by accident. The database alone may be started.
case "${1:-}" in up | start | restart | unpause)
  if [ -z "${ERP_HOLD_OK:-}" ] && grep -qsE '"state": "(red|restoring)"' "$ERP_HOME/status/update-switch"; then
    alone=0
    for word in "${@:2}"; do case "$word" in -*) ;; db | backup) alone=1 ;; *) alone=0; break ;; esac; done
    if [ "$alone" = 0 ]; then
      echo "НЕ ЗАПУСКАЮ: сверка данных после миграции красная, решает владелец (status/update-last.log):" >&2
      echo "  поднять новую версию — bash $PWD/recover.sh --accept" >&2
      echo "  вернуть копию базы и прежнюю версию — bash $PWD/recover.sh --restore" >&2
      exit 3
    fi
  fi ;;
esac
case "${1:-}" in
  # Beside the working API: its own, smaller ceiling (README.md «Ядра и память»).
  cli) shift; export ERP_API_MEMORY=${ERP_CLI_MEMORY:-8g}; exec "${compose[@]}" run --rm api "$@" ;;
  backup-now) exec "${compose[@]}" exec backup bash /backup-loop.sh --manual ;;
  *) exec "${compose[@]}" "$@" ;;
esac
