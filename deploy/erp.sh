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
# While something waits for the owner's decision nothing is started: serverstate.py `may_start` knows. ERP_HOLD_OK=1 — do not ask
# (the scripts that have decided already; by hand — when python3 itself is broken).
case "${1:-}" in up | start | restart | unpause)
  if [ -z "${ERP_HOLD_OK:-}" ]; then
    # shellcheck source=deploy/common.sh
    . ./common.sh
    find_python || exit 3
    "$python" ./serverstate.py may-start "$@" >&2 || exit 3
  fi ;;
esac
case "${1:-}" in
  # Beside the working API: its own, smaller ceiling (README.md «Ядра и память»).
  cli) shift; export ERP_API_MEMORY=${ERP_CLI_MEMORY:-8g}; exec "${compose[@]}" run --rm api "$@" ;;
  backup-now) exec "${compose[@]}" exec backup bash /backup-loop.sh --manual ;;
  *) exec "${compose[@]}" "$@" ;;
esac
