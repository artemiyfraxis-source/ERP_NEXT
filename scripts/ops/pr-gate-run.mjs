// Which check.yml run is the gate of a PR — used by scripts/ops/pr-gate.sh (through pr-gate-select.mjs), tested in
// test/pr-gate.test.mjs. Only the PR's OWN run counts: event `pull_request`, the PR's current head SHA and branch, from
// this repository (it tests the merge with main). A manual run (workflow_dispatch) or a push run on the same SHA tests
// the branch alone and is never the gate, however new and green it is. Of the PR's own runs the newest decides, also
// when it is red or skipped. `runs` = workflow_runs of the REST API; `pr` = { sha, branch, repository }.
export function selectPrRun(runs, pr) {
  const own = runs.filter((run) => run.event === "pull_request" && run.head_sha === pr.sha
    && run.head_branch === pr.branch && run.head_repository?.full_name === pr.repository);
  own.sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at) || a.id - b.id);
  return own.at(-1) ?? null;
}

// A PR whose base was changed after its run (a stacked PR retargeted to main) keeps the old green run, which tested the
// merge with the OLD base. `events` = the issue events of the PR.
export function retargetedAfter(events, run) {
  return events.some((event) => event.event === "base_ref_changed" && Date.parse(event.created_at) >= Date.parse(run.created_at));
}
