#!/usr/bin/env bash
# CI-ACCOUNT part of the own CI runners (label erp-ci; docs/development.md «Проверка PR»). Run it as the CI account
# after the root part (install-ci-root.sh) — idempotent, no root, no real names inside:
#   tar -C scripts/ci -c . | ssh <ci account> 'mkdir -p ~/ci-src && tar -C ~/ci-src -x && bash ~/ci-src/prepare-runner.sh --restart'
#   ERP_CI_ONLY="7 8" … --restart   restarts only these runners.
# Expects runners in ~/runner-<n> (user units gh-runner@<n>), rootless Docker, and the root-owned tree CI_ROOT (/ci).
# Per runner it sets:
#   .runner     workFolder = CI_ROOT/w/<n> (the size-limited work filesystem; no home paths in job logs)
#   .env        PATH (CI_ROOT/bin first), LANG/TZ as on GitHub-hosted runners, HOME and caches inside CI_ROOT/w/<n>,
#               TMPDIR = CI_ROOT/tmp/<n> (size-limited tmpfs), pip into its own user site (the tool-cache Python is
#               root-owned), its own pip/npm caches (setup-python/setup-node restore a cache by unpacking over the
#               directory — a shared one was read half-written by a parallel job; lockfile hashes still check every
#               package), ERP_TEST_WORKERS (pytest and vitest processes per job), the proxy.
#   The job-start hook and the tool cache come from the ROOT-owned drop-in, not from .env (a job can edit .env).
# Account-wide: the proxy service (unit from /etc/systemd/user), the weekly prune timer, the Docker Hub mirror.
set -euo pipefail

CI_ROOT=${CI_ROOT:-/ci}
# Ten runners on the CI slice: 2 processes per job (4 per job on fewer threads made heavy vitest screens time out).
WORKERS=${ERP_CI_WORKERS:-2}
restart=0
[ "${1:-}" = --restart ] && restart=1
log() { printf '== %s\n' "$*"; }

for need in hooks/job-started.sh hooks/check-event.py etc/proxy-port tools bin/psql proxy/connect-proxy.py; do
  [ -e "$CI_ROOT/$need" ] || { echo "no $CI_ROOT/$need — run install-ci-root.sh as root first" >&2; exit 1; }
done
for trusted in hooks etc tools bin proxy; do
  [ -w "$CI_ROOT/$trusted" ] && { echo "$CI_ROOT/$trusted is writable by this account — it must be root-owned" >&2; exit 1; }
done
proxy="http://127.0.0.1:$(cat "$CI_ROOT/etc/proxy-port")"

for runner in "$HOME"/runner-*; do
  [ -f "$runner/.runner" ] || continue
  n=${runner##*-}
  work=$CI_ROOT/w/$n
  [ -d "$work" ] && [ -w "$work" ] || { echo "no writable $work — rerun install-ci-root.sh with --runners ≥ $n" >&2; exit 1; }
  mkdir -p "$work/_cache/pip" "$work/_cache/npm" "$work/_cache/pyuser" "$work/_home"
  /usr/bin/python3 -I - "$runner/.runner" "$work" <<'EOF'
import json, sys
path, work = sys.argv[1], sys.argv[2]
with open(path, encoding="utf-8-sig") as handle:
    data = json.load(handle)
if data.get("workFolder") != work:
    data["workFolder"] = work
    with open(path + ".new", "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
    import os
    os.replace(path + ".new", path)
EOF
  keys='^(PATH|HOME|LANG|LC_ALL|TZ|TMPDIR|PIP_USER|PYTHONUSERBASE|PIP_CACHE_DIR|npm_config_cache|ERP_TEST_WORKERS|ACTIONS_RUNNER_HOOK_JOB_STARTED|RUNNER_TOOL_CACHE|https?_proxy|HTTPS?_PROXY|no_proxy|NO_PROXY)='
  path=$CI_ROOT/bin:$work/_cache/pyuser/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
  { [ -f "$runner/.env" ] && grep -vE "$keys" "$runner/.env" || true
    echo "PATH=$path"
    echo "HOME=$work/_home"
    echo "LANG=C.UTF-8"
    echo "TZ=Etc/UTC"
    echo "TMPDIR=$CI_ROOT/tmp/$n"
    echo "PIP_USER=1"
    echo "PYTHONUSERBASE=$work/_cache/pyuser"
    echo "PIP_CACHE_DIR=$work/_cache/pip"
    echo "npm_config_cache=$work/_cache/npm"
    echo "ERP_TEST_WORKERS=$WORKERS"
    for var in https_proxy http_proxy HTTPS_PROXY HTTP_PROXY; do echo "$var=$proxy"; done
    echo "no_proxy=localhost,127.0.0.1,::1"
    echo "NO_PROXY=localhost,127.0.0.1,::1"
  } > "$runner/.env.new" && mv "$runner/.env.new" "$runner/.env"
  echo "$path" > "$runner/.path"
  log "runner-$n"
done

# --- account-wide units ------------------------------------------------------------------------------------------------------
units=$HOME/.config/systemd/user
mkdir -p "$units"
rm -f "$units/erp-ci-proxy.service"            # an own copy would shadow the root-owned unit
cat > "$units/erp-ci-prune.service" <<EOS
[Unit]
Description=Own CI runners: weekly prune of docker leftovers, caches and runner logs

[Service]
Type=oneshot
Environment=DOCKER_HOST=unix:///run/user/$(id -u)/docker.sock
ExecStart=$CI_ROOT/hooks/prune.sh weekly
EOS
cat > "$units/erp-ci-prune.timer" <<'EOS'
[Unit]
Description=Own CI runners: weekly prune (outside server updates and shop hours)

[Timer]
OnCalendar=Sun 03:30
Persistent=false

[Install]
WantedBy=timers.target
EOS
systemctl --user daemon-reload
systemctl --user enable --now erp-ci-prune.timer >/dev/null
systemctl --user enable erp-ci-proxy.service >/dev/null
systemctl --user restart erp-ci-proxy.service
code=000
for _ in 1 2 3 4 5; do
  code=$(curl -s -o /dev/null -w '%{http_code}' -x "$proxy" https://github.com) && [ "$code" != 000 ] && break
  sleep 1
done
[ "$code" != 000 ] && log "proxy ok" || log "proxy NOT answering — journalctl --user -u erp-ci-proxy"

daemon=$HOME/.config/docker/daemon.json   # Docker Hub through Google's mirror: no anonymous pull limit
if [ ! -f "$daemon" ]; then
  mkdir -p "$(dirname "$daemon")"
  echo '{ "registry-mirrors": ["https://mirror.gcr.io"] }' > "$daemon"
  log "docker: registry mirror set — applies after 'systemctl --user restart docker' with no job running"
fi

# --- restart idle runners so they read .env, .runner and the drop-in ---------------------------------------------------------
busy=0
if [ "$restart" = 1 ]; then
  for runner in "$HOME"/runner-*; do
    [ -f "$runner/.runner" ] || continue
    n=${runner##*-}
    if [ -n "${ERP_CI_ONLY:-}" ] && ! [[ " $ERP_CI_ONLY " == *" $n "* ]]; then continue; fi
    if pgrep -f "$runner/bin/Runner\.Worker" >/dev/null; then
      log "runner-$n busy (a job is running) — run this again with --restart later"
      busy=1
      continue
    fi
    # The units use KillMode=process: `stop` ends run.sh only, the old Runner.Listener would keep its session and keep
    # taking jobs with the old environment. End the listener as well (TERM lets it drop its session), then start.
    systemctl --user stop "gh-runner@$n"
    pkill -TERM -f "$runner/bin/Runner\.Listener" || true
    for _ in 1 2 3 4 5 6 7 8 9 10; do pgrep -f "$runner/bin/Runner\.Listener" >/dev/null || break; sleep 1; done
    pkill -KILL -f "$runner/(bin/Runner\.Listener|run-helper\.sh)" || true
    systemctl --user start "gh-runner@$n" && log "runner-$n restarted"
    rm -rf "$runner/_work"   # the old work folder, replaced by CI_ROOT/w/<n>
  done
fi
# The first layout (before the root-owned tree) lived in the home and in the host-wide /tmp: drop it once every
# runner runs on the new one.
if [ "$restart" = 1 ] && [ "$busy" = 0 ] && [ -z "${ERP_CI_ONLY:-}" ]; then
  chmod -R u+w "$HOME/ci" 2>/dev/null || true   # the first layout's tool cache was made read-only
  rm -rf "$HOME/ci" "/tmp/erp-ci-$(id -un)" "$HOME/.config/user-tmpfiles.d/erp-ci.conf"
fi
log "done"
