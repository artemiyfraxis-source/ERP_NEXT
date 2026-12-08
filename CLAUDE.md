# Fraxis ERP Next — working rules

The shop's production ERP, on its own server since 05.10.2026. Modular monolith: FastAPI + SQLAlchemy/Alembic
backend, React/TypeScript (Vite) frontend, PostgreSQL in production, SQLite for tests and preview.

## Where things are
- Module ownership: `module-map.json`. Design: `ARCHITECTURE.md` is the index; read only
  `docs/architecture/<your module>.md` (commands, env vars: `<module>-notes.md`, `docs/development.md`).
  Out of scope: the legacy Projects registry and «Расчёт и КП» (another programmer).
- Project memory: `.claude/knowledge/memory/` (in git; `MEMORY.md` is the index — read only the relevant note; save
  only what the repo doesn't say). `autoMemoryDirectory` in the gitignored `.claude/settings.local.json` points there.
- SUPPLYMAP is legacy (owner 05.10.2026): never consult `../SUPPLYMAP` or brief anyone to; the ERP's code, data and
  the owner's words decide. Demo/test reference data: `backend/data/reference-mirror/`. `SOURCE.json` files are frozen
  provenance: no pins, no `sync:*`.
- Cloud sessions: `.claude/knowledge/memory/cloud-threads-setup.md`.

## One coordinator (owner 08.12.2026)
Coordinator: skill `erp-coordinator` (it alone merges, releases, assigns Alembic numbers); SessionStart prints its
name. Announce rule: global CLAUDE.md. Workers: `erp-worker` agents, each in its own worktree from a verified base.

## How to work — decide yourself, don't ask
- Plan first (agent `erp-planner`, or plan mode) for a new module, a status machine, money/stock quantities, or a
  change across 3+ files. Small fixes: act directly. One coherent slice per PR.
- Think hard on domain invariants, migrations and anything that moves stock or money; go quick on wiring, copy and
  tests that mirror existing ones.
- Screens (`frontend/src/*.tsx`, `styles.css`, or an owner screenshot with a UI complaint): load `erp-screens` first.
- Gate: CI `check` on the exact PR head SHA, every job SUCCESS — skipped is not green (drafts skip CI). Locally: affected tests (commands: `erp-worker`
  card); full `npm run check` only to reproduce a CI failure, one at a time. Instruction-only changes: skill/schema/
  link checks plus review.
- Release authority remains the user's task scope, not a grant from a skill.

## Two developers — owner + Витя (05.10.2026)
@.claude/team/RULES.md

That file is the only shared contract; the rest of this file is the owner's way of working and doesn't bind Витя.
Owner sessions keep Витя's `vitya/*` branches and `.claude/team/vitya/` out of orchestration and cleanups.

## Hard don'ts
- No GAS tooling here (no clasp, no `deploy.ps1`). Never write to the live warehouse (SUPPLYMAP Склад: ЦАР / ЖУК /
  СПИСАНИЕ); importers that touch live Google data are dry-run first.
- Never edit an Alembic migration already on `main` — add a new one after the head (`guard-migrations.mjs` enforces).
- `guard-danger.mjs` (PreToolUse, Bash|PowerShell) holds in bypass mode and never asks in owner sessions (owner
  08.12.2026): denies making the repo public, force-push to `main`, `import_stock` without `--dry-run` and `alembic
  downgrade` outside an `erp-reh*` rehearsal; force-push to other branches, `reset --hard`, `clean -f`, `checkout -- .`
  run — so check for unpushed work before them.
