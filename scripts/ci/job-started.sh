#!/usr/bin/env bash
# ACTIONS_RUNNER_HOOK_JOB_STARTED of the own CI runners, installed root-owned into <CI_ROOT>/hooks by install-ci-root.sh.
# 1. The job gate (check-event.py): a job not from this repository / not by an allowed actor FAILS here, before any step.
# 2. Nothing else runs on this runner now: clean its TMPDIR and Python user site, then stale docker leftovers.
ci_root=$(cd "$(dirname "$0")/.." && pwd)
/usr/bin/python3 -I "$ci_root/hooks/check-event.py" "$ci_root/etc" || exit 1
for dir in "${TMPDIR:-}" "${PYTHONUSERBASE:-}"; do
  case "$dir" in
    "$ci_root"/tmp/* | "$ci_root"/w/*/_cache/pyuser)
      mkdir -p "$dir"
      find "$dir" -mindepth 1 -maxdepth 1 ! -name 'dotnet-diagnostic-*' ! -name 'clr-debug-pipe-*' -exec rm -rf {} + ;;
  esac
done
"$ci_root/hooks/prune.sh" stale >/dev/null 2>&1 || true
exit 0
