# shellcheck shell=bash disable=SC2154 # repo and work are the caller's
# Sourced by the tests: $pybin — a folder for the front of PATH with the python3 the server would have (3.12 or newer); returns 1
# with a visible skip when there is none (in CI that is a failure). Needs $repo and $work.
py=""
for candidate in "$repo/backend/.venv/bin/python" "$repo/backend/.venv/Scripts/python.exe" python3 python; do
  if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 12))' >/dev/null 2>&1; then py=$candidate; break; fi
done
if [ -z "$py" ]; then
  echo "$(basename "$0"): SKIPPED — no Python 3.12 here"; [ "${CI:-}" != true ]; return 1
fi
py=$(command -v "$py")   # by path: the stub below is called python3 itself
pybin=$(cygpath -u "$work" 2>/dev/null || echo "$work")/pybin; mkdir -p "$pybin"
printf '#!/usr/bin/env bash\nexec "%s" "$@"\n' "$py" > "$pybin/python3"; chmod +x "$pybin/python3"
if ! command -v flock >/dev/null 2>&1; then   # Git Bash: who waits for whom is locks.test.sh, in CI with the real one
  printf '#!/usr/bin/env bash\nexit 0\n' > "$pybin/flock"; chmod +x "$pybin/flock"
fi
export PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
# A Windows Python starts scripts only through a bash it can find itself.
if command -v cygpath >/dev/null 2>&1; then ERP_BASH=$(cygpath -m "$(command -v bash).exe"); export ERP_BASH; fi
