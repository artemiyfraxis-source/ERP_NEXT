---
name: multi-session-board
description: Parallel ERP_NEXT sessions report to one coordinator named by the SessionStart line; it alone merges, releases and assigns migrations; overnight coordinator keeps sessions loaded and audits items
metadata:
  type: project
---

Since 20.11.2026 (owner: «надо через мозг мультисессионность сделать») parallel sessions have one coordinator. Since
22.12 the coordinator = the SessionStart line (`.claude/coordinator.txt`, written by the coordinator per the
`erp-coordinator` skill); no brain board is read at session start. Only the coordinator merges to main, runs
`update-server.yml` and assigns Alembic numbers; every other session announces itself by SendMessage («<session>:
<task>; <files>») before its first edit, claims its zone with a draft PR (RULES.md) and stops at «PR ready» → message
the coordinator. Decided lines go to the PR body «Решено агентом — проверить».

**Why:** that day 9 sessions merged/released on their own, took migration numbers 0208 and 0209 twice, and the owner
could not see what was in flight.
Brain editing trap (21.11): `vault_patch` with `within: <n>` + `replace` replaces the WHOLE list block — other sessions'
rows in that list vanish (happened to the board's «Zones»). Change your own row by reading the block right before the
patch and writing it back with only your line changed (or `append` a new line); never write a block from a stale read.
**How to apply:** follow the SessionStart line and the `erp-coordinator` skill; never put brain-only notes inside this
folder (it is mounted into the public repo). Related: [[owner-working-rules]], [[parallel-sessions-worktrees]].

**Overnight coordinator (owner 20.11.2026):** «ты ответственный, чтобы все сессии работали; если закончили — грузануть чем-то
быстрым» and «чтобы закончили все свои задачи, а не забыли что-то». On 19.11 sessions lost items between handoffs; the owner
wants to wake up to everything closed and a clear summary. The session the owner names coordinator keeps a per-session list in
TASKS.md, audits it against live state (ListAgents, open PRs, CI, update-server runs, dirty worktrees) on a schedule (CronCreate
audits + one-shot wake-ups after the usage-limit reset), sends idle sessions a concrete next step or a quick useful item,
serialises releases (one update-server at a time) and ends with a morning summary: done / needs the owner physically / blockers.
Related: [[owner-tasks-into-queue]], [[resume-at-limit-reset]].
