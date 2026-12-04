---
name: owner-request-queue
description: Owner piles several requests mid-turn — keep a numbered visible queue and dispatch each through the orchestrator at once
metadata:
  node_type: memory
  type: feedback
  originSessionId: 6b98e0d2-15aa-4b5d-9f38-40d68dd980c1
  modified: 2026-10-05T12:15:53.110Z
---

The owner often sends 3–5 requests (screenshots + one line each) while a turn is running (2026-10-05: «я так часто буду накидывать, а ты теряешься»; «ты не пользуешься оркестратором»).

**Why:** the owner lost track of what was taken, what runs and what is done; the main session was doing one item by hand instead of orchestrating.
**How to apply:**
- On each new mid-turn request, reply at once with a numbered queue (№ · screen · what · state: план / в работе / проверка / PR), and keep showing the updated queue in every status message.
- Each ready item is dispatched per `orchestrate`: Claude does the real work now (subagents; Codex only luna lookups and mechanical edits, [[claude-directs-codex]]), integrates, verifies and reports. No worker cap (owner 04.12.2026); serialize overlapping files ([[owner-working-rules]]).
- One branch/PR per screen-topic; items touching the same module share one plan so workers don't collide.
- Worktree cleanup: [[worktree-symlink-removal]].

**Merge only on green (2026-10-05 incident):** `gh pr checks N | head -1 && gh pr merge N` merged #211 with a RED check — `head` exits 0 regardless. Always gate the merge on the check state of EVERY job on the head SHA (`gh pr checks N`, read each row), not the first one; only the coordinator merges. Frontend tests must not depend on the runner's time zone (CI is UTC) — vite.config.ts sets `process.env.TZ = "Europe/Moscow"` (PR #212).
