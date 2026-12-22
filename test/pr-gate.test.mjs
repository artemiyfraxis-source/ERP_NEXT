// scripts/ops/pr-gate.sh: only the PR's own (pull_request) run on its current head is the merge gate.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { chmodSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { delimiter, join } from "node:path";
import { test } from "node:test";
import { selectPrRun } from "../scripts/ops/pr-gate-run.mjs";

const SHA = "a".repeat(40);
const run = (databaseId, event, conclusion, minute, extra = {}) => ({
  databaseId, event, conclusion, status: conclusion ? "completed" : "in_progress", headSha: SHA, headBranch: "lane",
  createdAt: `2026-12-22T10:${String(minute).padStart(2, "0")}:00Z`, ...extra,
});
const green = run(1, "pull_request", "success", 1);
const red = run(2, "pull_request", "failure", 2);
const skipped = run(3, "pull_request", "skipped", 3);
const running = run(4, "pull_request", "", 4);
const manual = run(5, "workflow_dispatch", "success", 9);
const pushed = run(6, "push", "success", 10);

test("the newest pull_request run is chosen, never a manual or push run", () => {
  assert.equal(selectPrRun([manual, green, pushed], SHA, "lane"), green);
  assert.equal(selectPrRun([green, red, manual], SHA, "lane"), red);
  assert.equal(selectPrRun([running, green], SHA, "lane"), running);
  assert.equal(selectPrRun([manual, pushed], SHA, "lane"), null);
  assert.equal(selectPrRun([], SHA, "lane"), null);
});

test("a run of another head or of another PR's branch does not count", () => {
  assert.equal(selectPrRun([{ ...green, headSha: "b".repeat(40) }], SHA, "lane"), null);
  assert.equal(selectPrRun([{ ...green, headBranch: "other" }], SHA, "lane"), null);
});

// The whole script with a stub `gh` (it answers as gh does after --jq). Windows: `bash` may be WSL — CI covers it.
const gate = (runs, { draft = false } = {}) => {
  const dir = mkdtempSync(join(tmpdir(), "pr-gate-"));
  try {
    writeFileSync(join(dir, "runs.json"), JSON.stringify(runs));
    writeFileSync(join(dir, "gh"), `#!/usr/bin/env bash
case "$1 $2" in
  "pr view") echo "${SHA} ${draft} OPEN lane" ;;
  "run list") cat "$STUB_DIR/runs.json" ;;
  "run view") case "$3" in
    1 | 5 | 6) printf 'success\\tbackend (1)\\nsuccess\\tcheck\\n' ;;
    2) printf 'failure\\tbackend (1)\\nfailure\\tcheck\\n' ;;
    3) printf 'skipped\\tbackend\\nskipped\\tcheck\\n' ;;
    4) printf 'in_progress\\tbackend (1)\\n' ;;
  esac ;;
esac
`);
    chmodSync(join(dir, "gh"), 0o755);
    const done = spawnSync("bash", [join(import.meta.dirname, "..", "scripts", "ops", "pr-gate.sh"), "7"], {
      encoding: "utf8", env: { ...process.env, STUB_DIR: dir, PATH: dir + delimiter + process.env.PATH },
    });
    return { code: done.status, out: done.stdout + done.stderr };
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
};

test("pr-gate.sh end to end", { skip: process.platform === "win32" }, () => {
  const expectations = [
    ["green own run", [green], {}, 0, /^GATE: PASS — 2 jobs success on a{40}$/m],
    ["green own run, newer manual run", [green, manual], {}, 0, /^run 1 \(pull_request\)/m],
    ["red own run, newer green manual run", [red, manual], {}, 1, /^GATE: FAIL — run 2/m],
    ["skipped own run, newer green manual run", [skipped, manual], {}, 1, /^GATE: FAIL — run 3/m],
    ["older green, newest own run still going", [green, running], {}, 1, /^GATE: FAIL — run 4: in_progress/m],
    ["only manual and push runs", [manual, pushed], {}, 1, /^GATE: FAIL — no pull_request run/m],
    ["draft with its skipped run", [skipped], { draft: true }, 1, /^GATE: FAIL — draft/m],
  ];
  for (const [name, runs, options, code, line] of expectations) {
    const result = gate(runs, options);
    assert.equal(result.code, code, `${name}: ${result.out}`);
    assert.match(result.out, line, name);
  }
});
