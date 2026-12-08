// SessionStart hook, cloud only (Claude Code on the web sets CLAUDE_CODE_REMOTE=true). Locally it exits at once.
// A cloud container clones ERP_NEXT alone; this brings in the owner's cross-project notes (../claude-brain; locally
// ~/.claude/brain, the Obsidian vault) and says where they are — read on demand, never printed here.
// Never fails the session: reports and exits 0.
import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import { join } from "node:path";
import { mainCheckout } from "../../scripts/sibling-paths.mjs";

if (process.env.CLAUDE_CODE_REMOTE !== "true") process.exit(0);

const brainRoot = process.env.CLAUDE_BRAIN_ROOT || join(mainCheckout, "..", "claude-brain");
const git = (args, cwd) => spawnSync("git", args, { cwd, encoding: "utf8", timeout: 300_000 });

let ok = true;
if (existsSync(join(brainRoot, ".git"))) {
  git(["pull", "-q", "--ff-only"], brainRoot); // best effort: a stale copy still beats none
} else {
  const url = "https://github.com/artemiyfraxis-source/claude-brain";
  ok = git(["clone", "-q", "--depth", "1", url, brainRoot]).status === 0;
}

console.log(
  ok
    ? `Owner's brain notes (read-only here): ${brainRoot}. Read its _global/CLAUDE.md once at start (the owner's global ` +
        "rules; locally ~/.claude/CLAUDE.md) and its INDEX.md only when a task needs cross-project " +
        "facts, then only the relevant notes; its sync hooks, apply-global and Obsidian MCP do not exist in the cloud. " +
        "Project facts go to .claude/knowledge/memory (index MEMORY.md)."
    : "⚙ Cloud: could not clone claude-brain (repo not attached to this session). Attach it with add_repo " +
        "(owner artemiyfraxis-source), then run `node .claude/hooks/cloud-siblings.mjs` again.",
);
