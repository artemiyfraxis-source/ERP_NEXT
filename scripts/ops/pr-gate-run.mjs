// Which check.yml run is the gate of a PR — used by scripts/ops/pr-gate.sh, tested in test/pr-gate.test.mjs.
// Only the PR's OWN run counts: event `pull_request`, the PR's current head SHA and branch (it tests the merge with main).
// A manual run (workflow_dispatch) or a push run on the same SHA tests the branch alone and is never the gate, however
// new and green it is. Of the PR's own runs the newest decides, also when it is red or skipped.
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

export function selectPrRun(runs, sha, branch) {
  const own = runs.filter((run) => run.event === "pull_request" && run.headSha === sha && run.headBranch === branch);
  own.sort((a, b) => Date.parse(a.createdAt) - Date.parse(b.createdAt) || a.databaseId - b.databaseId);
  return own.at(-1) ?? null;
}

// CLI: `gh run list --json …` on stdin, arguments <sha> <branch> → «id status conclusion event», or nothing.
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const run = selectPrRun(JSON.parse(readFileSync(0, "utf8")), process.argv[2], process.argv[3]);
  if (run) console.log(`${run.databaseId} ${run.status} ${run.conclusion || "-"} ${run.event}`);
}
