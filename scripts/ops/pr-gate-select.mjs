// Command line of pr-gate-run.mjs for pr-gate.sh:  node pr-gate-select.mjs <sha> <branch> <owner/repo>
// stdin: two JSON lines — the workflow_runs array and the PR's issue events array.
// stdout: «id status conclusion event current|retargeted», or nothing when the PR has no own run.
import { readFileSync } from "node:fs";
import { retargetedAfter, selectPrRun } from "./pr-gate-run.mjs";

const [sha, branch, repository] = process.argv.slice(2);
const [runs, events] = readFileSync(0, "utf8").trim().split("\n").map((line) => JSON.parse(line));
const run = selectPrRun(runs, { sha, branch, repository });
if (run) {
  console.log(`${run.id} ${run.status} ${run.conclusion || "-"} ${run.event} ${retargetedAfter(events, run) ? "retargeted" : "current"}`);
}
