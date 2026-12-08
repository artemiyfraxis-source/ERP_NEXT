// SessionStart hook: tells every new session who the coordinator is, so it reports its task without the owner
// relaying it (owner 08.12.2026: «ты должен сам это узнавать»). The coordinator writes its session name to
// .claude/coordinator.txt in the MAIN checkout (gitignored; see the erp-coordinator skill). Silent when the file is
// absent (Витя, cloud, no coordinator). One line of output, ~60 tokens. Never fails the session.
import { readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { mainCheckout } from "../../scripts/sibling-paths.mjs";

try {
  const file = join(mainCheckout, ".claude", "coordinator.txt");
  const name = readFileSync(file, "utf8").trim().split(/\r?\n/)[0].trim();
  const hours = Math.round((Date.now() - statSync(file).mtimeMs) / 36e5);
  if (name) {
    console.log(
      `Coordinator: ${name} (${hours} h ago). Unless you are it, SendMessage it one line before your first edit. ` +
        "If it is missing from ListAgents, take over only by an exclusive create of `.claude/coordinator.lock` " +
        "(erp-coordinator); otherwise message the name in the file.",
    );
  }
} catch {}
