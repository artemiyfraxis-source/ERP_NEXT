---
name: worktree-symlink-removal
description: "Worker worktrees link the main node_modules and backend/.venv — unlink them before removing a worktree, or the main copies get wiped"
metadata:
  type: feedback
---

`.claude/settings.json` → `worktree.symlinkDirectories` links `frontend/node_modules` and `backend/.venv` of every worker
worktree to the MAIN checkout. A recursive delete (`git worktree remove --force`, `Remove-Item -Recurse`) walks through
the links and empties the main copies (10.10.2026: main `node_modules` wiped, restored with `npm ci`).

**How to apply** — links first, then the worktree:
- From git bash: `rm -f <link>` removes only the link (`ls -la` shows `->`). `cmd //c rmdir` from git bash silently fails
  on the Cyrillic home path.
- From PowerShell (orphan dirs): `[System.IO.Directory]::Delete(<link>)` for every ReparsePoint, then
  `cmd /c rmdir /s /q "<dir>"`.
- Then `git worktree remove --force <wt>` and `git branch -D <branch>`. A branch is safe to delete when
  `git cherry origin/main <branch>` prints no `+`. Keep worktrees locked by a live pid (`tasklist /FI "PID eq <pid>"`).
- Never add your own links to a throwaway worktree — run `npm ci` there. `git add -A` in a worker worktree once committed
  the links into `main` (PR #285): stage explicit paths.
Cross-project version: brain note `worktree-junction-wipe`.
