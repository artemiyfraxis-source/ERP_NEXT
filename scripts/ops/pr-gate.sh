#!/usr/bin/env bash
# Merge gate for one PR (coordinator, 08.12.2026). Reads the NEWEST of the PR's OWN runs of check.yml (event
# pull_request) on its current head SHA and exits 0 only when that run is completed and every job in it — the aggregate
# `check` included — is SUCCESS. Manual and push runs on the same SHA never count (pr-gate-run.mjs).
# Skipped is not green: a draft's run has every job SKIPPED, and `gh pr checks` reports that as «successful».
# The last lines always hold one «GATE: PASS/FAIL — …», also when the script itself breaks: a watcher greps it.
# Usage (from the repo or a worktree):  scripts/ops/pr-gate.sh <PR>
# Then merge with the full SHA it printed, never one typed from memory:
#   gh pr merge <PR> --merge --delete-branch --match-head-commit <SHA>
set -euo pipefail
verdict=""
# EXIT, not ERR: it also covers an unset variable and a missing argument.
trap 'if [ -z "$verdict" ]; then echo "GATE: FAIL — script error"; exit 1; fi' EXIT
fail() { verdict=fail; echo "GATE: FAIL — $*"; exit 1; }
pr="${1:?usage: scripts/ops/pr-gate.sh <PR number>}"

no_cr() { tr -d '\r'; }

here=$(cd "$(dirname "$0")" && pwd)
info=$(gh pr view "$pr" --json headRefOid,isDraft,state,headRefName,baseRefName \
  --jq '"\(.headRefOid) \(.isDraft) \(.state) \(.headRefName) \(.baseRefName)"' | no_cr)
read -r sha draft state branch base <<<"$info"
echo "PR #$pr head $sha (draft=$draft, $state)"
[ "$state" = "OPEN" ] || fail "the PR is $state"
[ "$draft" = "false" ] || fail "draft: CI does not run; gh pr ready $pr, wait for the run, rerun"
[ "$base" = "main" ] || fail "the base is $base, not main; retarget the PR, then push an updated head after retargeting"

repo=$(gh repo view --json nameWithOwner --jq .nameWithOwner | no_cr)
runs=$(gh api "repos/$repo/actions/workflows/check.yml/runs?event=pull_request&head_sha=$sha&per_page=100" \
  --jq '[.workflow_runs[] | {id, event, status, conclusion, head_sha, head_branch, created_at, head_repository: {full_name: .head_repository.full_name}}]')
events=$(gh api --paginate "repos/$repo/issues/$pr/events?per_page=100" \
  --jq '.[] | select(.event == "base_ref_changed") | {event, created_at}' | paste -sd, -)
run=$(printf '%s\n[%s]\n' "$runs" "$events" | node "$here/pr-gate-select.mjs" "$sha" "$branch" "$repo" | no_cr)
[ -n "$run" ] || fail "no pull_request run of check.yml on $sha yet (manual runs do not count)"
read -r id rstatus rconcl revent rbase <<<"$run"
echo "run $id ($revent): $rstatus, conclusion $rconcl"
[ "$rbase" = "current" ] || fail "run $id is older than the change of the PR's base; push an updated head after retargeting"

jobs=$(gh run view "$id" --json jobs \
  --jq '.jobs[] | "\(if (.conclusion // "") == "" then .status else .conclusion end)\t\(.name)"' | no_cr)
[ -n "$jobs" ] || fail "run $id has no jobs yet"
printf '%s\n' "$jobs" | sed 's/^/  /'

bad=$(printf '%s\n' "$jobs" | awk -F'\t' '$1 != "success"' | wc -l)
check_ok=$(printf '%s\n' "$jobs" | awk -F'\t' '$2 == "check" && $1 == "success"' | wc -l)
total=$(printf '%s\n' "$jobs" | wc -l)

if [ "$rstatus" != "completed" ] || [ "$bad" -ne 0 ] || [ "$check_ok" -ne 1 ]; then
  fail "run $id: $rstatus, $bad of $total jobs not success, aggregate check success: $check_ok"
fi
verdict=pass
echo "GATE: PASS — $total jobs success on $sha"
echo "merge: gh pr merge $pr --merge --delete-branch --match-head-commit $sha"
