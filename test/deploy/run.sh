#!/usr/bin/env bash
# All deploy-script tests: shellcheck (or `bash -n` when shellcheck is missing) + test/deploy/*.test.sh.
#   bash test/deploy/run.sh            SHELLCHECK=/path/to/shellcheck bash test/deploy/run.sh
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
scripts=(deploy/update.sh deploy/lan.sh deploy/rehearse.sh deploy/backup-loop.sh deploy/restore.sh deploy/bootstrap.sh
         deploy/auto-update.sh deploy/recover.sh deploy/update-request.sh deploy/backup-read.sh deploy/erp.sh deploy/load-real-data.sh
         test/deploy/auto-update.test.sh test/deploy/images.test.sh test/deploy/pull-backup.test.sh
         test/deploy/recover.test.sh test/deploy/locks.test.sh test/deploy/image-start.sh test/deploy/update-real.sh deploy/common.sh
         deploy/after-update.sh deploy/push-apply.sh test/deploy/push-apply.test.sh test/deploy/python.sh test/deploy/serverstate.test.sh
         test/deploy/first-release-real.sh
         backend/docker-entrypoint.sh test/deploy/run.sh test/deploy/update.test.sh test/deploy/entrypoint.test.sh
         test/deploy/rehearse.test.sh test/deploy/stubs/docker test/deploy/stubs/pg_dump test/deploy/stubs/pg_restore
         test/deploy/backup.test.sh test/deploy/restore.test.sh test/deploy/restore-drill.test.sh
         test/deploy/stubs-restore/docker test/deploy/stubs-pg/docker
         test/deploy/lan.test.sh test/deploy/caddy.test.sh)
status=0
cd "$repo" || exit 1
shellcheck=${SHELLCHECK:-$(command -v shellcheck || true)}
if [ -n "$shellcheck" ]; then
  "$shellcheck" -x "${scripts[@]}" && echo "shellcheck: ${#scripts[@]} scripts clean" || status=1
else
  echo "shellcheck not found — syntax only (bash -n / sh -n)"
  for f in "${scripts[@]}"; do
    case "$f" in backend/docker-entrypoint.sh) sh -n "$f" ;; *) bash -n "$f" ;; esac || status=1
  done
fi
export ERP_WALK_LIMIT=${ERP_WALK_LIMIT:-3}   # serverstate_test.py: all of it is in image.yml
for t in "$here"/*.test.sh; do
  code=0; timeout -k 10 2400 bash "$t" || code=$?
  [ "$code" != 124 ] && [ "$code" != 137 ] || echo "FAIL ${t##*/}: hangs, stopped after 40 minutes"
  [ "$code" = 0 ] || status=1
done
exit "$status"
