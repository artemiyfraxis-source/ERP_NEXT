---
name: power-loss-recovery
description: "The work PC is a laptop — unattended runs die on battery; checking power and repairing the repo after a hard power-off"
metadata:
  type: project
---

On 08–09.12.2026 the owner's laptop ran overnight on battery: it slept at 23:36 (Kernel-Power 42, «Battery»), woke at
05:27 with the VPN not up (every agent died with API 403), then lost power hard (Kernel-Power 41). About twelve hours lost.

**Why:** nothing in a session notices the battery, and a hard power-off zero-fills files being written.
**How to apply:**
- Before a long unattended run: `Get-CimInstance Win32_Battery` — `BatteryStatus` 2 = on AC. On battery, tell the owner
  once (plug in the charger) before relying on the night.
- «Why did everything stop» → System log first: `Get-WinEvent` ids 41, 42, 107, 6008, 1074.
- After a hard power-off check, in order: `.git/config` (was 9 KB of NUL — rebuild `[core]`, `[remote "origin"]`,
  `[branch "main"]`, `user.name`/`user.email`; the owner's identity lives only in the local config; branch upstreams are
  gone, so push with `git push origin HEAD:<branch>`); `.git/worktrees/*/index` (first bytes `DIRC`; a zeroed one → move
  away, `git reset`); refs and worktree admin dirs created at the moment of the crash.
- `git status` does NOT list a zero-filled file when the index stat still matches: scan files with mtime in the crash window
  for NUL-only content and restore tracked ones from `HEAD`.
- Push local-only branches to `backup-<date>/<branch>` before anything else is touched.
- Subagents resume by id with SendMessage; one that was waiting on its own background work may be unresumable.
Related: [[worktree-symlink-removal]].
