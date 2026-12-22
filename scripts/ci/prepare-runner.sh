#!/usr/bin/env bash
# Prepares the own CI runners (label erp-ci, docs/development.md «Проверка PR») of the fenced CI account: no root, no
# sudo, only files in that account's home. Idempotent — run it again after a runner is rebuilt or added. It needs its
# directory (connect-proxy.py, erp-ci-proxy.service), so copy scripts/ci over and run it there:
#   tar -C scripts/ci -c . | ssh <ci account> 'mkdir -p ~/ci/src && tar -C ~/ci/src -x && bash ~/ci/src/prepare-runner.sh'
#   … `prepare-runner.sh --restart` also restarts the idle runners so they read the new .env.
# Expects the runners in ~/runner-<N> (systemd user units gh-runner@<N>) and rootless Docker (DOCKER_HOST in the units).
# What it puts in place, all under ~/ci:
#   toolcache/  Python 3.12 (python-build-standalone) and Node 22 in the layout actions/setup-python and setup-node look
#               up first — no Ubuntu build of Python exists for this host's release; every ~/runner-<N>/_work/_tool links
#               here, so nothing is downloaded by six runners at once.
#   bin/        shellcheck (test/deploy/run.sh: as on the hosted image) and the PostgreSQL 16 client for restore-drill
#               (psql, pg_dump, pg_restore … taken out of the postgres:16 image with their libraries).
#   hooks/      job-started hook: wipes this runner's TMPDIR and Python user site, removes stale containers.
#   per runner  .env / .path: PATH with bin/ first, LANG and TZ as on hosted runners, own TMPDIR, pip into an own user site (the tool-cache
#               Python is read-only — jobs never install into each other's interpreter), own pip and npm caches
#               (setup-python/setup-node restore their cache by unpacking over the directory: a shared one was
#               read half-written by a parallel job), ERP_TEST_WORKERS for pytest.
#   systemd     erp-ci-prune.timer: weekly docker/cache/log prune (hooks/prune.sh weekly);
#               erp-ci-proxy.service: connect-proxy.py on 127.0.0.1:18431 — the provider loses whole TCP connections to
#               the Azure ranges of GitHub Actions, a runner request then hangs 100 s and a job may be cancelled before a
#               runner acquires it; the proxy retries a connect after 2 s instead. Runners and their job steps use it
#               through https_proxy/http_proxy in .env (no_proxy: loopback).
set -euo pipefail

CI=${ERP_CI_HOME:-$HOME/ci}
SRC=$(cd "$(dirname "$0")" && pwd)
PROXY_PORT=18431
# Job temp files (pytest tmp_path SQLite databases, vitest, pip builds) on tmpfs: the disk is the shared bottleneck.
TMP_ROOT=${ERP_CI_TMP:-/tmp/erp-ci-$(id -un)}
# pytest and vitest processes per job. Ten runners on a 20-thread slice: 2 each (with 6 runners on 16 threads, 4 each
# made heavy vitest screens time out — «подбор формы остановлен по времени»).
PYTEST_WORKERS=${ERP_CI_PYTEST_WORKERS:-2}
PY_VERSION=3.12.16
PY_BUILD=20261215
PY_SHA256=bcf13b51a5db1de95ae4e72498c0d46f14dd79a7fee55b58cb7f4166687b9093
NODE_VERSION=22.24.0
NODE_SHA256=d97f6cf3dcda8aac8401ffc168b0e6b6debb387a10816752e40e4bc88de33fa2
SHELLCHECK_VERSION=0.9.0
SHELLCHECK_SHA256=700324c6dd0ebea0117591c6cc9d7350d9c7c5c287acbad7630fa17b1d4d9e2f
PG_IMAGE=postgres:16
[ -f "$SRC/connect-proxy.py" ] || { echo "run it from a copy of scripts/ci (see the header)" >&2; exit 1; }
restart=0
[ "${1:-}" = --restart ] && restart=1

log() { printf '== %s\n' "$*"; }
fetch() {  # url sha256 file
  [ -f "$3" ] && echo "$2  $3" | sha256sum -c --quiet - 2>/dev/null && return 0
  curl -fsSL --retry 3 -o "$3.part" "$1"
  echo "$2  $3.part" | sha256sum -c --quiet -
  mv "$3.part" "$3"
}

mkdir -p "$CI/toolcache" "$CI/bin" "$CI/dl" "$CI/pyuser" "$CI/hooks"
mkdir -p -m 700 "$TMP_ROOT"

# --- Python 3.12 in the setup-python tool-cache layout: toolcache/Python/<version>/x64 + x64.complete -------------------
py_dir=$CI/toolcache/Python/$PY_VERSION/x64
if [ ! -f "$py_dir.complete" ]; then
  log "Python $PY_VERSION"
  file=$CI/dl/cpython-$PY_VERSION+$PY_BUILD.tar.gz
  fetch "https://github.com/astral-sh/python-build-standalone/releases/download/$PY_BUILD/cpython-$PY_VERSION%2B$PY_BUILD-x86_64-unknown-linux-gnu-install_only.tar.gz" "$PY_SHA256" "$file"
  rm -rf "$py_dir" && mkdir -p "$py_dir"
  tar -xzf "$file" -C "$py_dir" --strip-components=1
  ln -sf python3 "$py_dir/bin/python"
  "$py_dir/bin/python" -c 'import ssl, sqlite3, zoneinfo, ctypes, lzma, bz2'
  chmod -R a-w "$py_dir/lib/python3.12/site-packages"   # jobs install into their own user site (PIP_USER below)
  touch "$py_dir.complete"
fi

# --- Node 22: toolcache/node/<version>/x64 -------------------------------------------------------------------------------
node_dir=$CI/toolcache/node/$NODE_VERSION/x64
if [ ! -f "$node_dir.complete" ]; then
  log "Node $NODE_VERSION"
  file=$CI/dl/node-v$NODE_VERSION-linux-x64.tar.xz
  fetch "https://nodejs.org/dist/v$NODE_VERSION/node-v$NODE_VERSION-linux-x64.tar.xz" "$NODE_SHA256" "$file"
  rm -rf "$node_dir" && mkdir -p "$node_dir"
  tar -xJf "$file" -C "$node_dir" --strip-components=1
  "$node_dir/bin/node" --version >/dev/null
  touch "$node_dir.complete"
fi

# --- shellcheck ----------------------------------------------------------------------------------------------------------
if ! "$CI/bin/shellcheck" --version 2>/dev/null | grep -q "version: $SHELLCHECK_VERSION"; then
  log "shellcheck $SHELLCHECK_VERSION"
  file=$CI/dl/shellcheck-v$SHELLCHECK_VERSION.tar.xz
  fetch "https://github.com/koalaman/shellcheck/releases/download/v$SHELLCHECK_VERSION/shellcheck-v$SHELLCHECK_VERSION.linux.x86_64.tar.xz" "$SHELLCHECK_SHA256" "$file"
  tar -xJf "$file" -C "$CI/bin" --strip-components=1 "shellcheck-v$SHELLCHECK_VERSION/shellcheck"
fi

# --- PostgreSQL 16 client out of the postgres:16 image (binaries + every library they need but libc) ---------------------
if ! "$CI/bin/pg_dump" --version 2>/dev/null | grep -q ' 16\.'; then
  log "PostgreSQL 16 client from $PG_IMAGE"
  rm -rf "$CI/pg16.new" && mkdir -p "$CI/pg16.new"
  docker run --rm -v "$CI/pg16.new:/out" "$PG_IMAGE" bash -euc '
    mkdir -p /out/bin /out/lib
    cd /usr/lib/postgresql/16/bin
    for b in psql pg_dump pg_dumpall pg_restore pg_isready; do cp -L "$b" /out/bin/; done
    for b in /out/bin/*; do ldd "$b"; done | awk "/=> \\//{print \$3}" | sort -u | while read -r lib; do
      case "$(basename "$lib")" in libc.so.*|libm.so.*|libdl.so.*|libpthread.so.*|librt.so.*|ld-linux*) ;; *) cp -L "$lib" /out/lib/ ;; esac
    done'
  rm -rf "$CI/pg16" && mv "$CI/pg16.new" "$CI/pg16"
  for b in "$CI"/pg16/bin/*; do
    name=$(basename "$b")
    printf '#!/bin/sh\nLD_LIBRARY_PATH="%s/pg16/lib" exec "%s" "$@"\n' "$CI" "$b" > "$CI/bin/$name"
    chmod +x "$CI/bin/$name"
  done
  "$CI/bin/pg_dump" --version && "$CI/bin/psql" --version && "$CI/bin/pg_restore" --version
fi

# --- hooks ---------------------------------------------------------------------------------------------------------------
cat > "$CI/hooks/prune.sh" <<'EOS'
#!/usr/bin/env bash
# stale: leftovers of a cancelled or crashed job — containers older than any job's timeout (30 min), unused networks and
#        anonymous volumes. Never touches what a running job uses.
# weekly: stale + images, build cache, pip/npm caches over their bound, old runner logs and actions.
set -uo pipefail
mode=${1:-stale}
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
bound() {  # dir max_mb — remove the whole cache when it outgrew its bound (it is refilled on demand)
  [ -d "$1" ] || return 0
  [ "$(du -sm "$1" | cut -f1)" -gt "$2" ] && rm -rf "$1"
}
for cache in "$HOME"/ci/cache/runner-*/pip "$HOME"/ci/cache/runner-*/npm; do bound "$cache" 1024; done
find "$HOME"/runner-*/_diag -type f -mtime +14 -delete 2>/dev/null
find "$HOME"/runner-*/_work/_actions -mindepth 2 -maxdepth 2 -type d -mtime +30 -exec rm -rf {} + 2>/dev/null
exit 0
EOS
cat > "$CI/hooks/job-started.sh" <<'EOS'
#!/usr/bin/env bash
# ACTIONS_RUNNER_HOOK_JOB_STARTED: before every job on this runner — nothing else runs on it at this moment. Clean the
# runner's own TMPDIR (but the .NET runner's own pipes) and Python user site, then stale docker leftovers. Never fails.
for dir in "${TMPDIR:-}" "${PYTHONUSERBASE:-}"; do
  case "$dir" in
    /tmp/erp-ci-*/runner-* | "$HOME"/ci/pyuser/runner-*)
      mkdir -p "$dir"
      find "$dir" -mindepth 1 -maxdepth 1 ! -name 'dotnet-diagnostic-*' ! -name 'clr-debug-pipe-*' -exec rm -rf {} + ;;
  esac
done
"$HOME/ci/hooks/prune.sh" stale || true
exit 0
EOS
chmod +x "$CI/hooks/prune.sh" "$CI/hooks/job-started.sh"

# --- every runner: tool cache link, .env, .path ------------------------------------------------------------------------
for runner in "$HOME"/runner-*; do
  [ -f "$runner/.runner" ] || continue
  name=$(basename "$runner")
  log "$name"
  mkdir -p "$runner/_work" "$TMP_ROOT/$name" "$CI/pyuser/$name" "$CI/cache/$name/pip" "$CI/cache/$name/npm"
  if [ ! -L "$runner/_work/_tool" ]; then rm -rf "$runner/_work/_tool"; ln -s "$CI/toolcache" "$runner/_work/_tool"; fi
  keys='^(PATH|LANG|LC_ALL|TZ|TMPDIR|PIP_USER|PYTHONUSERBASE|ERP_TEST_WORKERS|PIP_CACHE_DIR|npm_config_cache|ACTIONS_RUNNER_HOOK_JOB_STARTED|https?_proxy|HTTPS?_PROXY|no_proxy|NO_PROXY)='
  path=$CI/bin:$CI/pyuser/$name/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
  { [ -f "$runner/.env" ] && grep -vE "$keys" "$runner/.env" || true
    echo "PATH=$path"   # jobs take PATH from here (.path is only written at configure time)
    echo "LANG=C.UTF-8"
    echo "TZ=Etc/UTC"
    echo "TMPDIR=$TMP_ROOT/$name"
    echo "PIP_USER=1"
    echo "PYTHONUSERBASE=$CI/pyuser/$name"
    echo "ERP_TEST_WORKERS=$PYTEST_WORKERS"
    echo "PIP_CACHE_DIR=$CI/cache/$name/pip"
    echo "npm_config_cache=$CI/cache/$name/npm"
    echo "ACTIONS_RUNNER_HOOK_JOB_STARTED=$CI/hooks/job-started.sh"
    for var in https_proxy http_proxy HTTPS_PROXY HTTP_PROXY; do echo "$var=http://127.0.0.1:$PROXY_PORT"; done
    echo "no_proxy=localhost,127.0.0.1,::1"
    echo "NO_PROXY=localhost,127.0.0.1,::1"
  } > "$runner/.env.new" && mv "$runner/.env.new" "$runner/.env"
  echo "$path" > "$runner/.path"
done

# --- docker: pull through Google's Docker Hub mirror (no anonymous pull limit) — read on the next daemon start ---------
daemon=$HOME/.config/docker/daemon.json
if [ ! -f "$daemon" ]; then
  mkdir -p "$(dirname "$daemon")"
  echo '{ "registry-mirrors": ["https://mirror.gcr.io"] }' > "$daemon"
  log "docker: registry mirror set — applies after 'systemctl --user restart docker' with no job running"
fi

# --- weekly prune timer --------------------------------------------------------------------------------------------------
# tmpfs is empty after a reboot: the user manager recreates the runners' TMPDIRs before it starts them.
mkdir -p "$HOME/.config/user-tmpfiles.d"
{ echo "d $TMP_ROOT 0700 - - -"
  for runner in "$HOME"/runner-*; do [ -f "$runner/.runner" ] && echo "d $TMP_ROOT/$(basename "$runner") 0700 - - -"; done
} > "$HOME/.config/user-tmpfiles.d/erp-ci.conf"

units=$HOME/.config/systemd/user
mkdir -p "$units"
cat > "$units/erp-ci-prune.service" <<EOS
[Unit]
Description=ERP_NEXT CI: prune docker leftovers, caches and runner logs

[Service]
Type=oneshot
Environment=DOCKER_HOST=unix:///run/user/$(id -u)/docker.sock
ExecStart=$CI/hooks/prune.sh weekly
EOS
cat > "$units/erp-ci-prune.timer" <<'EOS'
[Unit]
Description=ERP_NEXT CI: weekly prune

[Timer]
OnCalendar=Sun 04:30
Persistent=true

[Install]
WantedBy=timers.target
EOS
proxy_changed=0
cmp -s "$SRC/connect-proxy.py" "$CI/connect-proxy.py" && cmp -s "$SRC/erp-ci-proxy.service" "$units/erp-ci-proxy.service" ||
  proxy_changed=1
install -m 644 "$SRC/connect-proxy.py" "$CI/connect-proxy.py"
install -m 644 "$SRC/erp-ci-proxy.service" "$units/erp-ci-proxy.service"
systemctl --user daemon-reload
systemctl --user enable --now erp-ci-prune.timer >/dev/null
systemctl --user enable erp-ci-proxy.service >/dev/null
# Restart only for a changed proxy: it cuts the open tunnels (runners retry; a job step mid-download may fail).
if [ "$proxy_changed" = 1 ] || ! systemctl --user is-active --quiet erp-ci-proxy.service; then
  systemctl --user restart erp-ci-proxy.service
fi
code=000
for _ in 1 2 3 4 5; do
  code=$(curl -s -o /dev/null -w '%{http_code}' -x "http://127.0.0.1:$PROXY_PORT" https://github.com) && [ "$code" != 000 ] && break
  sleep 1
done
[ "$code" != 000 ] && log "proxy 127.0.0.1:$PROXY_PORT ok" || log "proxy 127.0.0.1:$PROXY_PORT NOT answering — journalctl --user -u erp-ci-proxy"

# --- restart idle runners so they read .env/.path --------------------------------------------------------------------------
if [ "$restart" = 1 ]; then
  for runner in "$HOME"/runner-*; do
    [ -f "$runner/.runner" ] || continue
    n=${runner##*-}
    if [ -n "${ERP_CI_ONLY:-}" ] && ! [[ " $ERP_CI_ONLY " == *" $n "* ]]; then continue; fi   # e.g. ERP_CI_ONLY="7 8"
    if pgrep -f "$runner/bin/Runner\.Worker" >/dev/null; then
      log "runner-$n busy (a job is running) — run this again with --restart later"
      continue
    fi
    # The units use KillMode=process: `stop` ends run.sh only, the old Runner.Listener would keep its session and keep
    # taking jobs with the old environment. End the listener as well (TERM lets it drop its session), then start.
    systemctl --user stop "gh-runner@$n"
    pkill -TERM -f "$runner/bin/Runner\.Listener" || true
    for _ in 1 2 3 4 5 6 7 8 9 10; do pgrep -f "$runner/bin/Runner\.Listener" >/dev/null || break; sleep 1; done
    pkill -KILL -f "$runner/(bin/Runner\.Listener|run-helper\.sh)" || true
    systemctl --user start "gh-runner@$n" && log "runner-$n restarted"
  done
fi
log "done"
