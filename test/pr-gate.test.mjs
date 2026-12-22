// scripts/ops/pr-gate.sh: only the PR's own (pull_request) run on its current head is the merge gate, and every job of
// that run must be SUCCESS.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { chmodSync, existsSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { delimiter, join } from "node:path";
import { test } from "node:test";
import { retargetedAfter, selectPrRun } from "../scripts/ops/pr-gate-run.mjs";

const SHA = "a".repeat(40);
const REPO = "example-org/app";
const PR = { sha: SHA, branch: "lane", repository: REPO };
const at = (minute) => `2026-12-22T10:${String(minute).padStart(2, "0")}:00Z`;
const run = (id, event, conclusion, minute, extra = {}) => ({
  id, event, conclusion, status: conclusion ? "completed" : "in_progress", head_sha: SHA, head_branch: "lane",
  head_repository: { full_name: REPO }, created_at: at(minute), ...extra,
});
const green = run(1, "pull_request", "success", 1);
const red = run(2, "pull_request", "failure", 2);
const skipped = run(3, "pull_request", "skipped", 3);
const running = run(4, "pull_request", null, 4);
const manual = run(5, "workflow_dispatch", "success", 9);
const pushed = run(6, "push", "success", 10);

test("the newest pull_request run is chosen, never a manual or push run", () => {
  assert.equal(selectPrRun([manual, green, pushed], PR), green);
  assert.equal(selectPrRun([green, red, manual], PR), red);
  assert.equal(selectPrRun([running, green], PR), running);
  assert.equal(selectPrRun([manual, pushed], PR), null);
  assert.equal(selectPrRun([], PR), null);
});

test("a run of another head, another branch or another repository does not count", () => {
  assert.equal(selectPrRun([{ ...green, head_sha: "b".repeat(40) }], PR), null);
  assert.equal(selectPrRun([{ ...green, head_branch: "other" }], PR), null);
  assert.equal(selectPrRun([{ ...green, head_repository: { full_name: "stranger/app" } }], PR), null);
  assert.equal(selectPrRun([{ ...green, head_repository: null }], PR), null);
});

test("a run older than the last change of the PR's base is outdated", () => {
  const change = (minute) => ({ event: "base_ref_changed", created_at: at(minute) });
  assert.equal(retargetedAfter([change(5)], green), true);
  assert.equal(retargetedAfter([change(0)], green), false);
  assert.equal(retargetedAfter([{ event: "labeled", created_at: at(5) }], green), false);
});

// The whole script with a stub `gh` (it answers as gh does after --jq). On Windows only with Git Bash: a bare `bash` may
// be WSL there.
const gitBash = join(process.env.ProgramFiles ?? "", "Git", "bin", "bash.exe");
const bash = process.platform !== "win32" ? "bash" : existsSync(gitBash) ? gitBash : null;
const OK = [["success", "backend (1)"], ["success", "check"]];
const gate = ({ runs = [green], jobs = OK, draft = false, base = "main", events = [], broken = "" }) => {
  const dir = mkdtempSync(join(tmpdir(), "pr-gate-"));
  try {
    writeFileSync(join(dir, "runs.json"), `${JSON.stringify(runs)}\n`);
    writeFileSync(join(dir, "events.json"), events.map((event) => `${JSON.stringify(event)}\n`).join(""));
    writeFileSync(join(dir, "jobs.tsv"), jobs.map((job) => `${job.join("\t")}\n`).join(""));
    writeFileSync(join(dir, "gh"), `#!/usr/bin/env bash
dir=$(cd "$(dirname "$0")" && pwd)
case "$*" in
  *"${broken || "nothing breaks"}"*) echo "stub: gh failed" >&2; exit 1 ;;
  "pr view"*) echo "${SHA} ${draft} OPEN lane ${base}" ;;
  "repo view"*) echo "${REPO}" ;;
  "api repos/${REPO}/actions/workflows/check.yml/runs"*) cat "$dir/runs.json" ;;
  "api --paginate repos/${REPO}/issues/7/events"*) cat "$dir/events.json" ;;
  "run view"*) cat "$dir/jobs.tsv" ;;
  *) echo "stub: unexpected gh $*" >&2; exit 1 ;;
esac
`);
    chmodSync(join(dir, "gh"), 0o755);
    const done = spawnSync(bash, [join(import.meta.dirname, "..", "scripts", "ops", "pr-gate.sh"), "7"], {
      encoding: "utf8", env: { ...process.env, PATH: dir + delimiter + process.env.PATH },
    });
    return { code: done.status, out: done.stdout + done.stderr };
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
};

const CASES = [
  ["green own run", {}, 0, /^GATE: PASS — 2 jobs success on a{40}$/m],
  ["green own run, newer manual run", { runs: [green, manual] }, 0, /^run 1 \(pull_request\)/m],
  ["red own run, newer green manual run", { runs: [red, manual], jobs: [["failure", "backend (1)"], ["failure", "check"]] },
    1, /^GATE: FAIL — run 2: completed, 2 of 2/m],
  ["skipped own run, newer green manual run", { runs: [skipped, manual], jobs: [["skipped", "backend"], ["skipped", "check"]] },
    1, /^GATE: FAIL — run 3: completed, 2 of 2/m],
  ["only manual and push runs", { runs: [manual, pushed] }, 1, /^GATE: FAIL — no pull_request run/m],
  ["draft with its skipped run", { runs: [skipped], draft: true }, 1, /^GATE: FAIL — draft/m],
  // Every job counts, not only `check`:
  ["one skipped job beside a green check", { jobs: [["success", "backend (1)"], ["skipped", "restore-drill"], ["success", "check"]] },
    1, /^GATE: FAIL — run 1: completed, 1 of 3 jobs not success, aggregate check success: 1$/m],
  ["all listed jobs green, the run still going", { runs: [green, running] }, 1, /^GATE: FAIL — run 4: in_progress, 0 of 2/m],
  ["all jobs green, no check job", { jobs: [["success", "backend (1)"], ["success", "backend (2)"]] },
    1, /^GATE: FAIL — run 1: completed, 0 of 2 jobs not success, aggregate check success: 0$/m],
  // Stacked PRs:
  ["the base is not main", { base: "other-lane" }, 1, /^GATE: FAIL — the base is other-lane.*push an updated head after retargeting$/m],
  ["retargeted to main after the green run", { events: [{ event: "base_ref_changed", created_at: at(5) }] },
    1, /^GATE: FAIL — run 1 is older.*push an updated head after retargeting$/m],
  ["retargeted before the green run", { events: [{ event: "base_ref_changed", created_at: at(0) }] }, 0, /^GATE: PASS/m],
  // The script itself breaks: still one GATE line for the watcher.
  ["gh pr view fails", { broken: "pr view" }, 1, /^GATE: FAIL — script error$/m],
  ["gh api fails", { broken: "check.yml/runs" }, 1, /^GATE: FAIL — script error$/m],
  ["gh run view fails", { broken: "run view" }, 1, /^GATE: FAIL — script error$/m],
];
for (const [name, options, code, line] of CASES) {
  test(`pr-gate.sh: ${name}`, { skip: bash === null }, () => {
    const result = gate(options);
    assert.equal(result.code, code, result.out);
    assert.match(result.out, line);
    assert.equal(result.out.match(/^GATE: /gm).length, 1, result.out);
  });
}
