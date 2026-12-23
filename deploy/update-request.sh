#!/usr/bin/env bash
# Out-of-schedule update requested from anywhere, not only from the owner's PC (owner 01.10.2026: «сделай так, чтобы не
# только от этого ПК»). A systemd timer runs this every 2 minutes; it only reads GitHub. A request is a new commit on the
# branch `update-request`, pushed by the GitHub Actions button «Обновить сервер» (.github/workflows/update-server.yml —
# GitHub web or phone app) or by any Claude thread: `gh workflow run update-server.yml`. A new request = `erp-update now`.
set -uo pipefail
export ERP_HOME=${ERP_HOME:-/opt/erp}
REPO=${ERP_GIT_REPO:-git@github.com:artemiyfraxis-source/ERP_NEXT.git}
# shellcheck source=deploy/common.sh
. "$(cd "$(dirname "$0")" && pwd)/common.sh"
key=$ERP_HOME/config/github-deploy-key
seen=$ERP_HOME/status/update-request.seen
slug=${ERP_GITHUB_REPO:-$(printf '%s' "$REPO" | sed 's#^.*github\.com[:/]##; s#\.git$##')}
github_api=${ERP_GITHUB_API:-https://api.github.com}
# An update cut off half-way is put in order within 2 minutes, not at the next scheduled run, and the banner says what
# happened; one that waits for the owner («hold») is only asked whether the site has been started by hand. Never beside a
# running update, and short: a scheduled run or the button waits for this lock.
if [ -s "$ERP_HOME/status/update-switch" ]; then
  ( flock -n 9 || exit 0
    ERP_RECOVER_SECONDS=${ERP_RECOVER_SECONDS:-10} ERP_HEALTH_SECONDS=${ERP_HEALTH_SECONDS:-120} \
      bash "$(cd "$(dirname "$0")" && pwd)/recover.sh" ) 9>>"$ERP_HOME/status/auto-update.lock"
fi
# A request nobody has answered yet: its unit found the server busy, or was stopped by a power cut.
if [ -f "$ERP_HOME/update-now" ]; then systemctl start --no-block erp-update-now.service; fi
[ -f "$key" ] || exit 0
export GIT_SSH_COMMAND="ssh -i $key -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=20 -o ServerAliveInterval=15 -o ServerAliveCountMax=4"
# Every GitHub step is time-bounded (19.11.2026: a stalled fetch hung 33 min and blocked the release). On a timeout we
# exit non-zero before touching anything; the next timer run (2 min) retries.
lsout=$(timeout -k 10 60 git ls-remote "$REPO" refs/heads/update-request 2>/dev/null); rc=$?
if [ "$rc" -ne 0 ]; then
  if [ "$rc" -eq 124 ] || [ "$rc" -eq 137 ]; then echo "GitHub не ответил за 60 с (запрос обновления), повтор через 2 минуты"
  else echo "не удалось запросить GitHub (код $rc), повтор через 2 минуты"; fi
  exit 1
fi
req=$(printf '%s' "$lsout" | cut -f1)
[ -n "$req" ] || exit 0
# First run only remembers the current request, so installing this never triggers an update by itself.
if [ ! -f "$seen" ]; then echo "$req" > "$seen"; exit 0; fi
[ "$(cat "$seen")" = "$req" ] && exit 0
echo "запрос обновления $req"
# Approval of a destructive migration rides in the request commit message («approve=<rev> run=<id>»). Read it only from
# the update-request branch commit itself; a request without it clears any earlier approval. The message is only a
# pointer: the approval counts when GitHub says that run is the button of `main`, pressed by the repository owner for this
# very revision. Otherwise the update goes on without it, and update.sh stops at a destructive migration.
confirmed() {  # revision run → 0 yes, 1 no, 2 GitHub gave no answer
  local answer code
  [ -n "$2" ] || return 1
  answer=$(curl -sS --max-time 30 -H 'Accept: application/vnd.github+json' -w '\n%{http_code}' \
    "$github_api/repos/$slug/actions/runs/$2" 2>/dev/null) || return 2
  code=${answer##*$'\n'}
  case "$code" in 200) ;; 404) return 1 ;; *) return 2 ;; esac
  printf '%s' "${answer%$'\n'*}" | PYTHONIOENCODING=utf-8 python3 -c '
import json, sys
slug, revision = sys.argv[1:3]
run = json.loads(sys.stdin.buffer.read().decode("utf-8"))
owner = slug.split("/")[0].casefold()
people = [str((run.get(key) or {}).get("login")).casefold() for key in ("actor", "triggering_actor")]
sys.exit(0 if (
    run.get("event") == "workflow_dispatch" and run.get("head_branch") == "main"
    and str(run.get("path")).split("@")[0] == ".github/workflows/update-server.yml"
    and str((run.get("repository") or {}).get("full_name")).casefold() == slug.casefold()
    and people == [owner, owner] and str(run.get("display_title")).split()[-1:] == ["approve=" + revision]
) else 1)' "$slug" "$1" 2>/dev/null || return 1
}
approved="" run="" asked="" wanted=""
tmp=$(mktemp -d)
# Only the commit object is needed: a partial fetch without trees (08.12.2026: at ~20-50 KB/s the full depth-1 tree,
# ~8 MB, never fit in 120 s and the button hung 45 min; the commit alone is ~70 KB).
if git init -q --bare "$tmp" 2>/dev/null && git -C "$tmp" remote add origin "$REPO"   && git -C "$tmp" config remote.origin.promisor true && git -C "$tmp" config extensions.partialClone origin; then
  timeout -k 10 120 git -C "$tmp" fetch -q --depth=1 --filter=tree:0 --no-tags origin refs/heads/update-request 2>/dev/null; rc=$?
  if [ "$rc" -ne 0 ]; then
    rm -rf "$tmp"
    if [ "$rc" -eq 124 ] || [ "$rc" -eq 137 ]; then echo "загрузка запроса с GitHub не уложилась в 120 с, повтор через 2 минуты"
    else echo "не удалось загрузить запрос с GitHub (код $rc), повтор через 2 минуты"; fi
    exit 1  # $seen not updated yet, so the next run retries this same request
  fi
  message=$(git -C "$tmp" log -1 --format=%B FETCH_HEAD 2>/dev/null)
  asked=$(git -C "$tmp" log -1 --format=%ct FETCH_HEAD 2>/dev/null)
  wanted=$(git -C "$tmp" cat-file -p FETCH_HEAD 2>/dev/null | sed -n 's/^parent //p' | head -1)   # main at that moment
  approved=$(grep -Eo 'approve=[0-9a-z_]+' <<< "$message" | head -n1 | cut -d= -f2)
  run=$(grep -Eo 'run=[0-9]+' <<< "$message" | head -n1 | cut -d= -f2)
fi
rm -rf "$tmp"
# The server or GitHub was out of reach for long: an update asked for at night must not start in the middle of the shift.
if [ -n "$asked" ] && [ $(($(date +%s) - asked)) -gt "${ERP_REQUEST_MAX_AGE:-3600}" ]; then
  echo "запрос устарел (старше часа) — не выполняется"
  save "$seen" "$req"; rm -f "$approved_file"
  installed=$(cat "$prod/REVISION" 2>/dev/null)
  if [ -n "$installed" ] && [ -n "$wanted" ] && { [ "${wanted#"$installed"}" != "$wanted" ] ||
    git -C "$ERP_HOME/src" merge-base --is-ancestor "$wanted" "$installed" 2>/dev/null; }; then
    echo "то, о чём просили, уже установлено: $installed"; exit 0
  fi
  write_status update "запрос устарел — нажмите «Обновить сервер» снова" ""
  exit 0
fi
if [ -n "$approved" ]; then
  confirmed "$approved" "$run"; rc=$?
  if [ "$rc" = 2 ]; then
    echo "GitHub не ответил, кто дал отмашку на миграцию $approved, повтор через 2 минуты"
    exit 1  # $seen not updated yet, so the next run retries this same request
  elif [ "$rc" != 0 ]; then
    echo "отмашка на миграцию $approved не учтена: её даёт только владелец кнопкой «Обновить сервер»"
    approved=""
  fi
fi
save "$seen" "$req"
rm -f "$approved_file"
if [ -n "$approved" ]; then   # its hour runs from the request, not from now
  echo "$approved" > "$approved_file"; touch -d "@${asked:-$(date +%s)}" "$approved_file"
fi
[ -n "$approved" ] && echo "разрешена миграция $approved"
touch "$ERP_HOME/update-now"
systemctl start --no-block erp-update-now.service
