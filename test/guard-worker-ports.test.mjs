// The danger guard's rule for worker subagents: the owner's preview ports are out of reach, named or by default.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const hook = fileURLToPath(new URL("../.claude/hooks/guard-danger.mjs", import.meta.url));
const run = (command, who = {}) => {
  const out = spawnSync(process.execPath, [hook], {
    input: JSON.stringify({ hook_event_name: "PreToolUse", tool_name: "Bash", tool_input: { command }, ...who }),
    encoding: "utf8",
  });
  assert.equal(out.status, 0, out.stderr);
  return out.stdout ? JSON.parse(out.stdout).hookSpecificOutput : null;
};
const worker = { agent_id: "a1", agent_type: "erp-worker" };
const denied = (command, who) => run(command, who)?.permissionDecision === "deny";

test("a worker cannot name the owner's preview ports", () => {
  for (const command of [
    "curl -s http://127.0.0.1:8021/api/health",
    "ERP_URL=http://localhost:5176 node scripts/demo/shoot.mjs out",
    "python -m uvicorn app.main:app --port 8021",
    "npx vite --port 5176",
    "ERP_API_PORT=8021 npm run dev -- --port 5461",
    "powershell -File scripts/demo/run-demo.ps1 -ApiPort 8021 -WebPort 5461",
  ]) assert.ok(denied(command, worker), command);
});

test("a worker cannot leave a demo script or the dev server on its defaults", () => {
  for (const command of [
    "node scripts/demo/shoot.mjs out intake",
    "bash scripts/demo/run-demo.sh",
    "cd frontend && npx vite",
    "cd frontend && npm run dev",
    "cd frontend && npx vite --port 5461",
    "cd frontend && ERP_API_PORT=8261 npx vite preview",
  ]) assert.ok(denied(command, worker), command);
});

test("a worker with its own ports passes", () => {
  for (const command of [
    "ERP_URL=http://127.0.0.1:8261 node scripts/demo/shoot.mjs out intake",
    "ERP_API_PORT=8261 bash scripts/demo/run-demo.sh",
    "cd frontend && ERP_API_PORT=8261 npx vite --port 5461",
    "cd frontend && npm run build && npm run build:tcgen",
    "cd frontend && npx vitest run src/noMoscowTime.test.ts",
    "git grep -n 8021 -- scripts",
    "pytest tests/shared/test_clock.py -n 0",
  ]) assert.ok(!denied(command, worker), command);
});

test("the main session and other subagents are not touched by the rule", () => {
  for (const who of [{}, { agent_type: "erp-worker" }, { agent_id: "a2", agent_type: "erp-reviewer" }]) {
    assert.ok(!denied("curl -s http://127.0.0.1:8021/api/health", who), JSON.stringify(who));
    assert.ok(!denied("node scripts/demo/shoot.mjs out", who), JSON.stringify(who));
  }
});
