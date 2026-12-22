#!/usr/bin/env bash
# ACTIONS_RUNNER_HOOK_JOB_STARTED of the own CI runners, installed root-owned into <CI_ROOT>/hooks by install-ci-root.sh.
# 1. The job gate (check-event.py): a job not from this repository / not by an allowed actor FAILS here, before any step.
# 2. Nothing else runs on this runner now: clean its TMPDIR and Python user site, then stale docker leftovers.
ci_root=$(cd "$(dirname "$0")/.." && pwd)
/usr/bin/python3 -I "$ci_root/hooks/check-event.py" "$ci_root/etc" || exit 1
# Never fall back to the root filesystem: work and temp must be the mounted, size-limited CI filesystems.
for mount in "$ci_root/w" "$ci_root/tmp"; do
  mountpoint -q "$mount" || { echo "erp-ci: $mount is not mounted - job refused"; exit 1; }
done
case "${TMPDIR:-}" in "$ci_root"/tmp/?*) ;; *) echo "erp-ci: TMPDIR is not under $ci_root/tmp - job refused"; exit 1 ;; esac
case "${RUNNER_WORKSPACE:-${GITHUB_WORKSPACE:-$PWD}}" in
  "$ci_root"/w/?*) ;;
  *) echo "erp-ci: work folder is not under $ci_root/w - job refused"; exit 1 ;;
esac
[ -d "$TMPDIR" ] && [ -w "$TMPDIR" ] || { echo "erp-ci: TMPDIR is not a writable directory - job refused"; exit 1; }
for dir in "${TMPDIR:-}" "${PYTHONUSERBASE:-}"; do
  case "$dir" in
    "$ci_root"/tmp/* | "$ci_root"/w/*/_cache/pyuser)
      mkdir -p "$dir"
      find "$dir" -mindepth 1 -maxdepth 1 ! -name 'dotnet-diagnostic-*' ! -name 'clr-debug-pipe-*' -exec rm -rf {} + ;;
  esac
done
"$ci_root/hooks/prune.sh" stale >/dev/null 2>&1 || true
exit 0
