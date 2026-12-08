# Fraxis ERP Next — working rules for Claude and Codex

The production ERP of the shop, running on its own server since the 05.10.2026 launch. Modular monolith: FastAPI +
SQLAlchemy/Alembic backend, React/TypeScript (Vite) frontend, PostgreSQL in production, SQLite for tests and preview.

## Read first
- `ARCHITECTURE.md` — module boundaries, end-to-end flow. `module-map.json` — module ownership (the legacy Projects
  registry and «Расчёт и КП» are out of scope — another block, another programmer). `README.md` — commands, env vars.

## Screens — mandatory skill
- Any change to a screen (`frontend/src/*.tsx`, `styles.css`) or an owner screenshot with a UI complaint → load the
  `erp-screens` skill first and follow it: Russian labels only (no type codes like `cutWireStrip`), a visible date/period
  on anything that plans, dense Google-like tables and forms, fixed ETK block order, before/after shots via
  `scripts/demo/run-demo.sh` + `scripts/demo/shoot.mjs`, then `design-critique` on the after-shots.

## SUPPLYMAP is legacy (owner, 05.10.2026)
- Don't consult `../SUPPLYMAP` to decide how a fix or feature works: the ERP's own data, code and the owner's words
  decide. Don't brief workers with «check SUPPLYMAP». Demo/test reference data: `backend/data/reference-mirror/`.
- `SOURCE.json` files are frozen provenance records: no pins, no `sync:*`.

## Commands
- THE gate is CI `check` on the exact PR head SHA (owner 03.12.2026: «делай как считаешь нужным» — the local full
  run duplicated CI at twice the wall time and blocked the PC). CI runs the same suite as `npm run check`
  (architecture + backend pytest in 10 shards + frontend vitest in 3 shards + build + PG migrations + restore drill);
  every job must be SUCCESS for that SHA — read each job, never truncate. Locally: workers run affected tests, main
  runs targeted tests; run the full local `npm run check` only to reproduce a CI failure or when CI can't run.
  Instruction-only changes may use skill/schema/link checks and behavioral review. Parts: `npm test`,
  `npm run test:backend`, `npm run test:frontend`.
- Local preview and venv — see RULES.md «Testing»; schema only via Alembic.

## How to work — decide yourself, don't ask
- **Plan first** (`orchestrate`: read-only Codex plan; `erp-planner` only as fallback) for a new module, a status machine, money/stock quantities, or
  a change across 3+ files. Small fixes: act directly.
- **Orchestrator (local VS Code / Desktop):** `.claude/skills/orchestrate/SKILL.md` is the shared workflow and model
  policy; Codex enters through `.agents/skills/erp-orchestrate/SKILL.md`. Main keeps decisions and the task queue,
  assigns exclusive files and an exact base in each worker worktree, and integrates branch by branch. Workers run
  affected tests before committing; an independent code reviewer and the CI gate (read by `erp-verifier` or main, per
  job, on the exact head SHA) gate integrated content before claiming done or shipping. Main owns domain decisions, the migration chain and one coherent slice per PR.
- **Delegate proportionally:** tiny fixes go directly; parallel agents only for independent work worth the context
  cost and within available concurrency. Role cards reference the shared policy; no recursive worker delegation.
- **Depth:** think hard on domain invariants, migrations and anything that moves stock or money; go quick on wiring,
  copy and tests that mirror existing ones.
- **One coherent slice per PR.** A worker commit does not end an authorized batch; main continues through integration
  and verification. Release authority remains the user's task scope, not a grant from a skill.

## Coordinator (owner, 08.12.2026)
- With several sessions, one is the coordinator (`erp-coordinator` skill): it reviews, fixes, merges, releases and
  decides disputed questions. Other owner sessions stop at «PR ready» or «stuck: <question>» and message it — not the
  owner; the coordinator escalates only what needs the owner himself.

## Claude ⇄ Codex (tag team)
- Roles (owner, 11.11.2026): Claude ($20 plan) directs — decisions, briefs, reading diffs, commits, releases;
  Codex CLI ($200 plan) does the volume — searches, implementation, tests, first-pass review. Routing and exact
  `codex exec` commands: `orchestrate` skill «Budget routing».
- One rule source: this `CLAUDE.md`; Codex enters via `AGENTS.md`, which points here (a reference, not a symlink:
  `core.symlinks=false`, and Витя's and cloud clones must get the same files).
- One skill base: `.claude/skills/`; `.agents/skills/<name>/SKILL.md` holds only a thin Codex wrapper pointing to it.
- Hand-off: call the other agent non-interactively — `codex exec` from Claude (PowerShell tool, never Git Bash;
  isolation flags in `orchestrate`), `claude -p "<task>"` from Codex — or leave the item in a local, gitignored
  `TASKS.md` for the other session.
- Cross-review: after a feature or a hard refactor the author runs the `cross-review` skill, so the other agent
  reviews `git diff` for bugs, invariants, security and architecture. It adds to, never replaces, the CI gate.

## Project memory
`.claude/knowledge/memory/` (in git; `MEMORY.md` is the index — read only the relevant note). `autoMemoryDirectory`
in the gitignored `.claude/settings.local.json` points there; set it on a new machine. Save only what the repo doesn't say.

## Cloud sessions and project threads
- Setup and limitations: `.claude/knowledge/memory/cloud-threads-setup.md`.

## Two developers — owner + Витя (05.10.2026)
@.claude/team/RULES.md

That file is the only shared contract; the rest of this `CLAUDE.md` is the owner's way of working and doesn't bind
Витя. Owner sessions keep Витя's `vitya/*` branches and `.claude/team/vitya/` out of orchestration and cleanups.
Owner sessions merge their own PRs once CI `check` is green, run `gh workflow run update-server.yml` once per parallel batch (first check `gh run list --workflow update-server.yml` for an active release), then verify the changed screen on prod.

## Hard don'ts
- No GAS tooling here (no clasp, no `deploy.ps1`). Never write to the live warehouse (SUPPLYMAP Склад: ЦАР / ЖУК /
  СПИСАНИЕ); importers that touch live Google data are dry-run first.
- Never edit an Alembic migration already on `main` — add a new one after the head (`guard-migrations.mjs` enforces).
- `guard-danger.mjs` (PreToolUse, Bash|PowerShell) holds in bypass mode and never asks in owner sessions (owner
  08.12.2026): denies making the repo public, force-push to `main`, `import_stock` without `--dry-run` and `alembic
  downgrade` outside an `erp-reh*` rehearsal; force-push to other branches, `reset --hard`, `clean -f`, `checkout -- .`
  run — so check for unpushed work before them.
