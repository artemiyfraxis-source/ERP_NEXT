# Fraxis ERP Next — working rules

The shop's production ERP: FastAPI + SQLAlchemy/Alembic, React/TypeScript (Vite), PostgreSQL in production, SQLite in
tests and preview.

## Where things are
- `module-map.json`; `ARCHITECTURE.md` (index) → read only `docs/architecture/<your module>.md` and its `-notes.md`;
  commands and env vars: `docs/development.md`. Out of scope: the legacy Projects registry and «Расчёт и КП».
- Memory: `.claude/knowledge/memory/` (index `MEMORY.md`; open only the relevant note; save only what the repo, a skill
  or an agent card doesn't say).
- SUPPLYMAP is legacy: never read `../SUPPLYMAP` or brief anyone to; the ERP's code, data and the owner's words
  decide. `SOURCE.json` files are frozen provenance: no
  pins, no `sync:*`. Demo data: `backend/data/reference-mirror/`.

## Sessions (owner 08.12.2026)
- One coordinator (skill `erp-coordinator`, named by the SessionStart line) dispatches `erp-worker` agents, reviews,
  merges, releases and assigns Alembic numbers; the owner's status questions and decisions go to it. It re-invokes its
  skill after every compaction.
- Any other session SendMessages it «<session>: <task>; <files>» at start, before the first edit at the latest; stops
  at «PR ready» and messages it. Not in `ListAgents` → keep to your task, tell the owner once that your PR waits.
  No coordinator line → stop at «PR ready» and tell the owner; merge or release only if the user's task says so.

## How to work — decide yourself, don't ask
- Plan first (`erp-planner` or plan mode) for a new module, a status machine, money/stock quantities, or 3+ files.
  Small fixes: act directly. One coherent slice per PR.
- Think hard on domain invariants, migrations, stock and money; go quick on wiring, copy and tests.
- Screens (`frontend/src/*.tsx`, `styles.css`, a UI-complaint screenshot): load `erp-screens` first.
- Gate: CI `check` on the exact PR head SHA, every job SUCCESS (skipped is not green; drafts skip CI). Locally only
  affected tests (`pytest -n 4`); full `npm run check` locally only to reproduce a CI failure, one at a time (owner
  sessions: this replaces RULES.md «Locally first: `npm run check`»).
  Instruction-only changes: skill/schema/link checks plus review.
- Release authority is the user's task scope, not a grant from a skill.

## Two developers — owner + Витя
@.claude/team/RULES.md

The only shared contract; this file binds owner sessions only. Keep `vitya/*` and `.claude/team/vitya/` out of
orchestration and cleanups.

## Hard don'ts
- No GAS tooling (clasp, `deploy.ps1`). Importers touching live Google data: `--dry-run` first; never write the
  SUPPLYMAP warehouse (ЦАР / ЖУК / СПИСАНИЕ).
- Never edit an Alembic migration on `main` — add a new one (`guard-migrations.mjs` denies the edit).
- `guard-danger.mjs` holds in bypass mode and never asks in owner sessions. Denies: force-push to `main`,
  `import_stock` without `--dry-run`, `alembic downgrade` outside an `erp-reh*` rehearsal; for other git identities
  also direct push to `main`, `push.ps1`, server ssh, and merge / server update by an unknown one. Runs unasked:
  force-push elsewhere, `reset --hard`, `clean -f`, `checkout -- .` — check for unpushed work first.
- Owner sessions too: `main` changes only through a merged PR (RULES.md); the hook only does not block a plain push
  for the owner.
