---
name: power-loss-recovery
description: The work PC is a laptop — unattended runs die on battery; how to check power and repair the repo after a hard power-off
metadata:
  node_type: memory
  type: project
  originSessionId: 7f31ab91-14dd-44eb-ab82-16ba1cf98e9d
  modified: 2026-12-09T11:00:33.691Z
---

The owner's work PC is a laptop. On 08–09.12.2026 it ran overnight on battery: Windows put it to sleep at 23:36
(System log, Kernel-Power 42 «Причина: Battery»), it woke for three minutes at 05:27 with the VPN not yet up (every
agent died with API 403 «network not allowed»), then lost power hard (Kernel-Power 41). About twelve hours of an
unattended run were lost.

**Why:** nothing in a session notices that the machine is on battery, and a hard power-off zero-fills files that
were being written.

**How to apply:**
- Before a long unattended run, check power: `Get-CimInstance Win32_Battery` — `BatteryStatus` 2 = on AC. On battery,
  tell the owner once (plug in the charger) before relying on the night.
- «Why did everything stop» → read the System log first: `Get-WinEvent` ids 41, 42, 107, 6008, 1074.
- After a hard power-off check, in this order: `.git/config` (was 9 KB of NUL — rebuild `[core]`, `[remote "origin"]`,
  `[branch "main"]`, `user.name`/`user.email`; the owner's identity lives ONLY in the local config, the global one is a
  placeholder; branch upstreams are gone, so push with `git push origin HEAD:<branch>`); `.git/worktrees/*/index` (first
  bytes must be `DIRC`; a zeroed one → move it away, `git reset`); refs and worktree admin dirs created at the moment
  of the crash.
- `git status` does NOT list a zero-filled file when the index stat still matches. Scan by content: files with mtime in
  the crash window that contain only NUL bytes; restore tracked ones from `HEAD`. A rebase or checkout cut by the
  power loss leaves dozens of such files.
- Push local-only branches to `backup-<date>/<branch>` on GitHub before anything else is touched.
- Subagents resume by id with SendMessage after the restart; one that was «waiting on its own background work» may be
  unresumable — hand its worktree to a fresh worker.

Related: [[parallel-sessions-worktrees]], [[resume-at-limit-reset]], [[worktree-symlink-removal]].
