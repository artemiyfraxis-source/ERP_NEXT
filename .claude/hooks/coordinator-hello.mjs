// SessionStart hook (every source: startup, resume, clear, compact, fork): tells every session who the coordinator is,
// so it reports its task without the owner relaying it (owner 08.12.2026: «ты должен сам это узнавать»). The appointed
// session writes .claude/coordinator.txt in the MAIN checkout (gitignored): line 1 its session name, line 2 the ISO
// time, line 3 its session_id (erp-coordinator skill «Who is coordinator»). The coordinator itself is told to load its
// skill: after a compaction a skill is re-attached only if it was invoked through the Skill tool (22.12.2026: rules
// remembered from summaries drifted — screen lanes went to Sonnet without design-critique). The age of the file is
// printed instead of trusting or hiding a stale name. Silent when the file is absent (Витя, cloud, no coordinator).
// Silent inside a subagent: after its own compaction a subagent gets SessionStart with the PARENT session_id plus
// `agent_id` (22.12.2026: two audit agents were told «You are the coordinator»). One line, never fails.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { mainCheckout } from "../../scripts/sibling-paths.mjs";

let source = "";
let sessionId = "";
let agentId = "";
try {
  if (!process.stdin.isTTY) {
    const input = JSON.parse(readFileSync(0, "utf8") || "{}");
    source = String(input?.source ?? "");
    sessionId = String(input?.session_id ?? "");
    agentId = String(input?.agent_id ?? "");
  }
} catch {}
if (agentId) process.exit(0);

function age(since) {
  const t = Date.parse(since);
  if (!since || Number.isNaN(t)) return "written at an unknown time";
  const days = Math.max(0, Math.floor((Date.now() - t) / 86_400_000));
  return days === 0 ? "written today" : `written ${days} day${days === 1 ? "" : "s"} ago`;
}

try {
  const [name = "", since = "", coordId = ""] = readFileSync(join(mainCheckout, ".claude", "coordinator.txt"), "utf8")
    .split(/\r?\n/)
    .map((line) => line.trim());
  if (name && coordId && sessionId === coordId) {
    console.log(
      "You are the ERP_NEXT coordinator. Invoke the Skill tool with erp-coordinator now (/erp-coordinator) — never " +
        "Read or `git show` it — then read the TASKS.md NOW block.",
    );
  } else if (name) {
    const reload =
      source !== "startup"
        ? " If you ARE the coordinator: invoke the erp-coordinator skill with the Skill tool before any dispatch."
        : "";
    const when = since ? `since ${since}, ${age(since)}` : age(since);
    console.log(
      `Coordinator: ${name} (${when} — confirm in ListAgents). ` +
        "Unless you are it, SendMessage it one line «<session>: <task>; <files>» at start, before your first edit at " +
        "the latest; if it is missing from ListAgents, keep to your own task and tell the owner once that your PR " +
        "waits for a merge." +
        reload,
    );
  }
} catch {}
