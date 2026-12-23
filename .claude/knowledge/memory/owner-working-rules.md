---
name: owner-working-rules
description: "Standing owner authority, batch releases, housekeeping and access requests"
metadata:
  node_type: memory
  type: feedback
  originSessionId: 7f31ab91-14dd-44eb-ab82-16ba1cf98e9d
  modified: 2026-12-23T05:51:38.774Z
---

- Global style and attribution: global `CLAUDE.md` and `.claude/team/RULES.md`.
- Find answers in git, the DB mirror, code and project knowledge. Decide disputed points yourself and list them in the PR
  body «Решено агентом — проверить» (RUNLOG.md is frozen history).
- Standing authority: the coordinator named by the SessionStart line merges a PR once CI `check` is green on the exact head
  SHA (every job read), runs the server update, then checks the changed screen on prod; worker sessions stop at «PR ready»
  and message it → [[multi-session-board]]. A lone owner session with no coordinator line merges or releases only if the
  user's task says so. Only the coordinator assigns migration numbers.
- Merge each green PR as parallel work finishes; run one server update after the last PR of the batch. An urgent
  production fix may ship earlier. No release during another active `update-server.yml` run.
- Owner 25.10, reconfirmed 12.11: no announce rule for the owner's releases. Release contract: `.claude/team/RULES.md`.
- Owner 23.12.2026, asked whether to wait for the end of the shift: «реши сам, но обновы в смену не большая проблема» —
  a button release during the shift (about a minute of downtime) needs no waiting and no question. My reading, not his
  words: this covers ordinary releases; a release that replaces the deploy scripts themselves stays watched and planned.
- Full authority to deploy and to run things on the owner's PC without re-asking. Platform-only actions (device cards,
  GitHub secrets) stay his; collect access requests into one list → [[erp-server]].
- Priorities: preserve real production data, quality, low token cost. Decide process, rules and deploy questions and report
  the result briefly; do not send diffs for approval.
- Housekeeping is mine (owner 20.11, irritated by «оставить или удалить?»): stale TASKS lines, merged or superseded
  branches and worktrees, server rehearsal leftovers. Check it is safe (remote copy, content on main, no live session), do
  it, report. Ask only about domain or product choices.
- Overnight drafts «for the owner» are not a hold (owner 20.11: «почему я должен что-то отвечать, почему тормозимся»):
  with CI green, merge and release them under the standing authority.
- Parallelism: the PC sets no cap (owner 23.11, 01.12, 04.12: «у меня нет предела на ПК»); only test load is capped
  (affected tests, `-n 4`; one full gate at a time, CI by default). The account limit is the cap: skill «Budget».
- Fewest agents needed; small tasks need no fan-out. Long waits run in the background. New routines only on request.
