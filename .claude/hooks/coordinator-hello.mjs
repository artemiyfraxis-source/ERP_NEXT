// SessionStart hook: tells every new session who the coordinator is, so it reports its task without the owner
// relaying it (owner 08.12.2026: «ты должен сам это узнавать»). The session the owner appoints writes
// .claude/coordinator.txt in the MAIN checkout (gitignored): line 1 its session name, line 2 the ISO time (see the
// erp-coordinator skill). Silent when the file is absent (Витя, cloud, no coordinator). One line, never fails.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { mainCheckout } from "../../scripts/sibling-paths.mjs";

try {
  const [name = "", since = ""] = readFileSync(join(mainCheckout, ".claude", "coordinator.txt"), "utf8")
    .split(/\r?\n/)
    .map((line) => line.trim());
  if (name) {
    console.log(
      `Coordinator: ${name}${since ? ` (since ${since})` : ""}. Unless you are it, SendMessage it one line ` +
        "«<session>: <task>; <files>» before your first edit; if it is missing from ListAgents, keep to your own task " +
        "and tell the owner once that your PR waits for a merge.",
    );
  }
} catch {}
