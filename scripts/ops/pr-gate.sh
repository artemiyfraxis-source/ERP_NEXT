#!/usr/bin/env bash
# Merge gate for one PR (coordinator, 08.12.2026). Reads the NEWEST of the PR's OWN runs of check.yml (event
# pull_request) on its current head SHA and exits 0 only when that run is completed and every job in it — the aggregate
# `check` included — is SUCCESS. Manual and push runs on the same SHA never count (pr-gate-run.mjs).
# Skipped is not green: a draft's run has every job SKIPPED, and `gh pr checks` reports that as «successful».
# Usage (from the repo or a worktree):  scripts/ops/pr-gate.sh <PR>
# Then merge with the full SHA it printed, never one typed from memory:
#   gh pr merge <PR> --merge --delete-branch --match-head-commit <SHA>
set -euo pipefail
pr="${1:?usage: scripts/ops/pr-gate.sh <PR number>}"

no_cr() { tr -d '\r'; }

here=$(cd "$(dirname "$0")" && pwd)
read -r sha draft state branch < <(gh pr view "$pr" --json headRefOid,isDraft,state,headRefName \
  --jq '"\(.headRefOid) \(.isDraft) \(.state) \(.headRefName)"' | no_cr)
echo "PR #$pr head $sha (draft=$draft, $state)"
if [ "$state" != "OPEN" ]; then echo "GATE: FAIL — the PR is $state"; exit 1; fi
if [ "$draft" = "true" ]; then echo "GATE: FAIL — draft: CI does not run; gh pr ready $pr, wait for the run, rerun"; exit 1; fi

runs=$(gh run list --workflow check.yml --commit "$sha" --event pull_request -L 30 \
  --json databaseId,createdAt,status,conclusion,event,headSha,headBranch)
run=$(node "$here/pr-gate-run.mjs" "$sha" "$branch" <<<"$runs" | no_cr)
if [ -z "$run" ]; then echo "GATE: FAIL — no pull_request run of check.yml on $sha yet (manual runs do not count)"; exit 1; fi
read -r id rstatus rconcl revent <<<"$run"
echo "run $id ($revent): $rstatus, conclusion $rconcl"

jobs=$(gh run view "$id" --json jobs \
  --jq '.jobs[] | "\(if (.conclusion // "") == "" then .status else .conclusion end)\t\(.name)"' | no_cr)
if [ -z "$jobs" ]; then echo "GATE: FAIL — run $id has no jobs yet"; exit 1; fi
printf '%s\n' "$jobs" | sed 's/^/  /'

bad=$(printf '%s\n' "$jobs" | awk -F'\t' '$1 != "success"' | wc -l)
check_ok=$(printf '%s\n' "$jobs" | awk -F'\t' '$2 == "check" && $1 == "success"' | wc -l)
total=$(printf '%s\n' "$jobs" | wc -l)

if [ "$rstatus" != "completed" ] || [ "$bad" -ne 0 ] || [ "$check_ok" -ne 1 ]; then
  echo "GATE: FAIL — run $id: $rstatus, $bad of $total jobs not success, aggregate check success: $check_ok"
  exit 1
fi
echo "GATE: PASS — $total jobs success on $sha"
echo "merge: gh pr merge $pr --merge --delete-branch --match-head-commit $sha"
