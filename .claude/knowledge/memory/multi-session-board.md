---
name: multi-session-board
description: "Parallel ERP_NEXT sessions report to one coordinator named by the SessionStart line; it alone merges, releases and assigns migrations"
metadata:
  type: project
---

Since 20.11.2026 (owner: «надо через мозг мультисессионность сделать») parallel sessions have one coordinator. Since
22.12 the coordinator = the SessionStart line (`.claude/coordinator.txt`, written by the coordinator per the
`erp-coordinator` skill); no brain board is read at session start. Only the coordinator merges to main, runs
`update-server.yml` and assigns Alembic numbers; every other session announces itself by SendMessage («<session>:
<task>; <files>») before its first edit, claims its zone with a draft PR (RULES.md) and stops at «PR ready» → message
the coordinator. Decided lines go to the PR body «Решено агентом — проверить».

**Why:** that day 9 sessions merged and released on their own, took migration numbers 0208 and 0209 twice, and the owner
could not see what was in flight.
**How to apply:** follow the SessionStart line and the `erp-coordinator` skill (queue, rhythm, overnight summary); never
put brain-only notes inside this folder (it is mounted into the public repo). Related: [[owner-working-rules]].

**Overnight coordinator (owner 20.11.2026):** «ты ответственный, чтобы все сессии работали; если закончили — грузануть
чем-то быстрым» and «чтобы закончили все свои задачи, а не забыли что-то». The queue is `TASKS.md`, audited against live
state (ListAgents, open PRs, CI, update-server runs, dirty worktrees); idle sessions get a concrete next step; releases
are serialised; the night ends with a morning summary: done / needs the owner physically / blockers.

Brain editing trap (21.11): `vault_patch` with `within: <n>` + `replace` replaces the WHOLE list block, so other
sessions' rows vanish. Read the block right before the patch and change only your line, or `append`.
