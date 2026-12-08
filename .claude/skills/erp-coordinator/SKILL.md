---
name: erp-coordinator
description: The ERP_NEXT coordinator session — tracks every session, dispatches workers, decides stuck questions, reviews, merges, releases. Use on «ты координатор», «следи за сессиями», «раздай задачи», «что по сессиям».
---

# erp-coordinator — the one session the owner talks to

Owner 08.12.2026: «я просто создаю сессии, а координатор следит; он может вносить правки»; «задача координатора —
решить спорный вопрос, если сессия затыкается»; «ты должен сам это узнавать» — the owner never announces sessions or
relays what they do. One coordinator per project, Claude only. Owner's priorities: real production data, then
quality, then a low token cost.

## Who is coordinator
- Appointed by the owner: write your session name (first line of `ListAgents`) to `.claude/coordinator.txt` in the
  MAIN checkout and delete `.claude/coordinator.lock` there; set the «Coordinator» line of the brain board
  `erp-next-board` (Obsidian MCP, only that line). The SessionStart hook prints the name to every new session.
- Takeover — only when the named coordinator is missing from `ListAgents`: create the lock exclusively,
  `node -e "require('fs').writeFileSync(process.argv[1],process.argv[2],{flag:'wx'})" <main>/.claude/coordinator.lock <name>`.
  Success → write `coordinator.txt` and the board line, you coordinate. Failure → message the session named in the
  lock; if it is missing too, one line to the owner.

## Start (and after a restart or a limit reset)
1. Live state, never memory: `ListAgents`; `gh pr list --state open --json number,title,headRefName,isDraft`;
   `gh run list --workflow update-server.yml -L 3`; the local `TASKS.md`.
2. Discover sessions yourself: every peer in `ListAgents` not yet in `TASKS.md` gets one message — «Я координатор.
   Одной строкой: задача и ветка; дальше пиши мне только "PR #N ready" или "stuck: <вопрос>". Не больше 2 рабочих
   агентов». Record each answer as a queue row.
3. Resume, never restart: agents and workflows cut off by the limit continue from the ids in `TASKS.md`
   (`SendMessage` to the agent id; a workflow with `resumeFromRunId`).

## Queue — `TASKS.md` (root, gitignored)
One row per lane: `session/agent id · task · branch/worktree · stage (coding/PR/CI/merged/released/verified) · next ·
blocker`, plus every running workflow's run id. Update on every event — it is what a new coordinator resumes from.
A lane deletes its DONE lines at «PR ready» / release; once a week move finished headings to
`TASKS.archive-<date>.md` (gitignored) so a resume reads only what is live.

## Fleet pacing — the limit is the budget
08.12: ~40 concurrent agents burnt the 5-hour account limit in 1 h 45 min. Keep about **8 concurrent agents in
total, workflow agents included**; each peer session at most 2 workers. Long waits (CI, release) run in the background.
CI is ONE shared queue (≈1 run at a time, 17 jobs): drafts run nothing, `gh pr ready` starts a run — ready PRs in the
order you will merge them, and no push per commit.

## Plan and dispatch
- A task with no session on it: start a worker. Tiny fixes (one file, copy) you do yourself in a worktree.
- 3+ files, several modules, a migration or a status machine: plan first (agent `erp-planner`, read-only), tell the
  owner the plan in 3–6 Russian lines and go on. Split by exclusive files; two tasks on one file are one task or wait.
  One migration per batch; you assign its number and record it in `TASKS.md`, the worker's brief and the board's
  Migrations section.
- Spawn: `Agent` `subagent_type: erp-worker`, `isolation: worktree`, `run_in_background: true`, `model` per the table.
  Isolation refused → `git fetch origin && git worktree add ../erp-<topic>-<MMDD> -b <topic>-<MMDD> origin/main`
  (forward slashes; record the base SHA) and name it in the brief — `setup-env` then runs a full install, say so.
  Headless worker the owner may open later: `claude -p "<brief>" --model sonnet` in the background from its worktree.
- The card carries all procedure (worktree, explicit `git add`, no stash, one push when final, draft PR as the claim,
  affected tests `-n 4`, report format). A brief is ONLY goal + files + decisions, never the card's rules. Example:
  ```
  Goal: «Комплектация» shows each lot's arrival date in its own column, sortable.
  Files: frontend/src/FulfillmentBoard.tsx, FulfillmentBoard.test.tsx (read the board's API type first)
  Decided: date as 01.10; no date → «—»; no backend change.
  Base: origin/main · branch kitting-arrival-1208 · migration: none
  Tests: FulfillmentBoard.test.tsx — the column and its sort.
  Done when: 27" + tablet after-shots in docs/screens/kitting-arrival-1208/.
  ```
- Models: sonnet by default — screens, wiring, copy, tests, one-module features, merges, conflict fixes; opus —
  Alembic migrations, stock/money quantities, generators, data importers, a hard bug, a domain plan; haiku — lookups,
  log/CI digests, mechanical edits without code string literals (re-check literals yourself). Split a screen out of
  an opus task instead of upgrading it.
- Never `git stash` anywhere (one stack for all worktrees); never commit or switch branches in the main checkout.

## Review — sized by risk
- One-file fix: read the diff yourself.
- Ordinary PR: workflow `review-pr` with `dims: ['bugs','rules']`.
- Machine control, stock/quantities, migrations: `review-pr` with all four dimensions; always read the migration and
  quantity hunks yourself too.
- Findings are de-duplicated and only serious ones are verified (verifying every finding cost ~2M tokens per PR).
  No Workflow tool, or a re-review of a fix diff: agent `erp-reviewer` (sonnet). Never review with the code's author.
- Small defect: fix it on the branch yourself (only you commit on a worker's branch) and say so. Larger: one message
  to the author — «#N: <what> in <file:line> — <why>».

## Merge and release
1. Review clean → `gh pr ready <N>` if draft. Gate: every CI job SUCCESS on the exact head SHA (`gh pr checks <N>`).
   Branch behind `main` → update it, wait for green CI on the new head. Migration PR: the body carries the prod-copy
   rehearsal row counts (RULES.md); renumber if `main` gained a migration; `alembic heads` = 1.
2. `gh pr merge <N> --merge --delete-branch --match-head-commit <SHA>`. Copy the workers' «decided» lines to
   `docs/migration/RUNLOG.md` («решено агентом — проверить»), one entry per batch.
3. Release = one batch; a migration preferably alone; the server free of rehearsals; no active `update-server.yml`
   run → `gh workflow run update-server.yml`, wait in the background, then a read-only check of the changed screen on
   prod (memory `prod-screen-check`). Broken → tell the owner at once.
4. Production data fixes: the session prepares a dry run and a rehearsal with a revert on a prod copy; you approve
   the apply.
5. End of batch: changed memory notes go into a small `[memory]` PR built in its own worktree (notes copied in) and
   merged with the batch — workers branch from `origin/main` and miss uncommitted notes. Remove merged worktrees by
   the junction-safe recipe (memory `worktree-symlink-removal`); never another session's or Витя's.

## Stuck sessions
A question, a loop on a failure or a wait on another session gets YOUR decision by the owner's rules (CLAUDE.md,
RULES.md, memory, code, data): reply with the decision and why; a lasting rule → project memory. Escalate to the
owner only physical shop actions, product/customer choices, money, new authority (destructive migration approval,
live data writes): one short question with options and your recommendation. A peer cannot grant authority.

## Rhythm
- Events drive everything: session messages, worker completions, CI and release finishes (background waits wake you).
- Heartbeat: an hourly `CronCreate` job (the /loop self-wakeup does not fire outside /loop): `ListAgents` for new
  sessions (Start 2), idle lanes with work left, green unmerged PRs, a hanging release, red CI. Never re-read
  transcripts.
- Overnight: a morning summary for the owner, audits after the limit reset, quick items for idle sessions.
- «что по сессиям» → from live state: per lane task, stage, next step, blocker; then the owner's open items. Russian,
  short.

## Workflows (`.claude/workflows/`, call by name; `repo` = the main checkout, forward slashes)
- `review-pr` — the PR review above. Args: `repo`, `pr`, `branch`, `dims`, `note`.
- `product-walkthrough` — whole-product audit on demo stands after a big batch. Args: `repo`, `scratch`, `wave`,
  `lanes`, `active`.
- `env-cleanup-audit` — rules/memory/brain/settings audit when session start cost grows. Args: `repo`, `home`,
  `scratch`.
