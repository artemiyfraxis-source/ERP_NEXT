// The MAIN checkout, also from a worktree under .claude/worktrees/<name> (where "../" points elsewhere). Resolved
// through git's common dir, which is the same for the main checkout and every worktree. Used by the SessionStart
// hooks (cloud-siblings, coordinator-hello).
import { execFileSync } from "node:child_process";
import { dirname, join } from "node:path";

const repoRoot = join(import.meta.dirname, "..");
let main = repoRoot;
try {
  main = dirname(
    execFileSync("git", ["-C", repoRoot, "rev-parse", "--path-format=absolute", "--git-common-dir"], {
      encoding: "utf8",
    }).trim(),
  );
} catch {}

export const mainCheckout = main;
