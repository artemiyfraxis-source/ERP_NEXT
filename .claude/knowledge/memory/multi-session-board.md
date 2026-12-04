---
name: multi-session-board
description: Parallel ERP_NEXT sessions coordinate through the private brain board erp-next-board; one coordinator merges, releases and assigns migrations; overnight coordinator keeps sessions loaded and audits items
metadata:
  type: project
---

Since 20.11.2026 (owner: «надо через мозг мультисессионность сделать») parallel sessions follow the brain note
`multi-session-coordination` and the live board `erp-next-board` (brain root, private — read/edit via Obsidian MCP).
Only the coordinator named there merges to main, runs `update-server.yml` and assigns Alembic numbers; workers claim a
zone on the board before editing and stop at «PR ready» → message the coordinator.

**Why:** that day 9 sessions merged/released on their own, took migration numbers 0208 and 0209 twice, and the owner
could not see what was in flight.
Editing trap (21.11): `vault_patch` with `within: <n>` + `replace` replaces the WHOLE list block — other sessions' rows in
that list vanish (happened to «Zones»). Change your own row by reading the block right before the patch and writing it
back with only your line changed (or `append` a new line); never write a block from a stale read.
**How to apply:** read the board at session start; never put the board inside this folder (it is mounted into the public
repo). Related: [[owner-working-rules]], [[parallel-sessions-worktrees]].

**Overnight coordinator (owner 20.11.2026):** «ты ответственный, чтобы все сессии работали; если закончили — грузануть чем-то
быстрым» and «чтобы закончили все свои задачи, а не забыли что-то». On 19.11 sessions lost items between handoffs; the owner
wants to wake up to everything closed and a clear summary. The session the owner names coordinator keeps a per-session list in
TASKS.md, audits it against live state (ListAgents, open PRs, CI, update-server runs, dirty worktrees) on a schedule (CronCreate
audits + one-shot wake-ups after the usage-limit reset), sends idle sessions a concrete next step or a quick useful item,
serialises releases (one update-server at a time) and ends with a morning summary: done / needs the owner physically / blockers.
Related: [[owner-tasks-into-queue]], [[resume-at-limit-reset]].
