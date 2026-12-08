# ERP_NEXT architecture review — technical appendix (2026-12-08, main @ a65a0ce0b)

Sources: four reader reports (backend, frontend, delivery, docs). I re-ran the load-bearing claims myself, read-only (git, grep, python, `gh run list/view`). No builds, no servers, no repo edits.

## 1. Spot-checks (re-measured by the reviewer)

| # | Claim | Command / location | Result |
|---|---|---|---|
| 1 | `app/workflows` = 173 files, 55.7K LOC, 24% of backend | `git ls-files backend/app/workflows \| grep .py$ \| xargs cat \| wc -l` → 55,720; all `backend/app` → 235,056 | HOLDS (23.7%) |
| 2 | Architecture test skips workflows | `backend/tests/test_architecture_imports.py:107-111`: `module_of()` returns a module only for `app.modules.*`, otherwise `None` | HOLDS |
| 3 | 67 production GETs still on the write UoW | `backend/tests/production/test_read_uow.py`, the `NOT_YET_SWITCHED` set: 67 `"/api/..."` literals | HOLDS |
| 4 | No `response_model` anywhere | `git grep -c response_model -- backend/app` → 0 files | HOLDS |
| 5 | No ORM-vs-migration schema comparison | `git grep -l -e compare_metadata -e produce_migrations` → 0 | HOLDS |
| 6 | Giant files | `wc -l`: vna_bench_api.py 5262, etk_builder.py 5175, procurement/application.py 3390, production/infrastructure.py 3280, api.ts 6433, styles.css 5706, tcGenLogic.ts 5647 | HOLDS |
| 7 | Main-branch runs get cancelled despite the comment | `.github/workflows/check.yml:14-18`: comment says "runs on main are never cancelled", `cancel-in-progress` is false for push, but the group `check-${{ github.ref }}` keeps only one pending run. `gh run list --workflow check.yml --branch main --event push --limit 30` → 14 success, 14 cancelled, 2 in progress | HOLDS |
| 8 | `seed_demo.py` always exits 0 | `scripts/demo/seed_demo.py:990-1000`: `main()` prints FAILS and returns None; `sys.exit(main())` → 0 | HOLDS |
| 9 | Worker has no healthcheck | `deploy/docker-compose.yml:99-109`: `worker` has `restart: unless-stopped` and no `healthcheck` | HOLDS |
| 10 | module-map.json stale | ids: identity, techcards, requests, procurement, receiving, warehouse, fulfillment, production, shipping, references, audit-jobs-notifications. Folders also contain `equipment_setup`, `operations`, `purchasing`. mtime 4 Oct | HOLDS |
| 11 | `.claude/plans` tracked although ignored | `git ls-files .claude/plans \| wc -l` → 34; `.gitignore:35-36` ignores it | HOLDS |
| 12 | README run block broken | `README.md:102,507,623`: `cd erp\backend` (no `erp/` folder). `README.md:20-24`: `alembic upgrade head` runs before `$env:ERP_DATABASE_URL` is set | HOLDS |
| 13 | Pester never runs in CI | `grep -i "pester\|windows\|pwsh" .github/workflows/*.yml` → nothing; 31 files under `tools/**/tests` | HOLDS |
| 14 | ARCHITECTURE.md cites dead code | `ARCHITECTURE.md:39` → `production/execution.py:215`. Lines 210-218 there are `BoxCommand`/`ReturnBoxCommand` dataclasses | HOLDS |
| 15 | Wire-type drift on `seconds_per_unit` | `production/api.py:483` `_number()` → str, `api.ts:1055` `string`. `normFactApi.ts:23` `number \| null`. `workflows/production_launch_ready_api.py:151` `float(...)` | HOLDS. Path fix: the norm-fact router is `modules/production/norm_fact_api.py`, not `workflows/` |
| 16 | Legacy plugin makes every CI check slow (233 s vs 3 s) | Latest successful main run: `frontend-build` job 14:48:57→14:50:30 = **93 s total, including npm ci**. Backend shards run 4-5 min each and start staggered by runner queue | Local timing NOT REPRODUCED in CI; see Dropped |
| 17 | ARCHITECTURE.md section sizes | Python split by `## `: Приёмка и склад **98,817 B** (lines 508-1204; the reader's 65.7 KB omitted sub-blocks), Identity 43,922, Первый контур закупки **37,438** (reader: 15,168), Производственные задания 31,155, Справочники 28,325, Комплектация 12,250, Готовая продукция 13,101, Контракт заявок 11,067, Порядок переноса 7,743; overview sections 0.6-3 KB each | HOLDS, and the problem is worse than reported |

Not verified (needs a build or a server, which this task forbids): "12 seed steps fail on a fresh base", the local 233 s / 3.3 s build timings, background-health thresholds at runtime.

## 2. Dropped or downgraded claims (4)

1. **"The legacy build costs every CI run ~4 min"** (frontend). In CI `frontend-build` takes 93 s end to end and is off the critical path: backend shards take 4-5 min each and are runner-queue bound. The local stand cost may be real on the reader's machine, but it does not justify a CI change that risks shipping a non-legacy bundle to the Chrome 70 TSDs. Moved out of the ranking. Optional later: an env switch for `npm run dev`/preview builds only.
2. **"12 demo seed steps fail on a fresh base"** (delivery, second-hand). Unverified. Only the exit-code bug (#8) and the `.venv/bin/python` path in `run-demo.sh:9` are kept.
3. **"Imports from docs/quality are a weakness"** (frontend). The reader concludes it is not a defect, and the Dockerfile COPY guard in `test/architecture.test.mjs` already covers it. Dropped.
4. **"Flat `frontend/src` layout"** (frontend). Its own fix is "do not move folders". As an action item it is dropped. The token cost is handled by splitting `api.ts`/`styles.css` and by the prefix→module map in the docs split.

Merged duplicates: workflows-as-hub (backend + docs) → item 5. Worker healthcheck (backend + delivery) → item 3. Missing modules in module-map (backend + docs) → item 1. Number/string drift and "tests can't see contract" (frontend ×2) → item 7. Big files (backend + frontend + docs) → item 8.

## 3. Ranked improvements (payoff per effort, this project)

Constraints applied: one coordinator, AI workers, a live shop, a hard token budget, a second developer (Витя) on one module, no rewrite.

### 1. Agent read path: split ARCHITECTURE.md, shorten README, regenerate module-map — S×3
- Numbers: ARCHITECTURE.md 305,796 B / 2,230 lines / 17 `##` sections, mandated by CLAUDE.md "Read first". README 68,163 B. module-map 3,143 B lists 11 ids against 14 folders (13 modules + workflows/shared not mapped). The mandated path is about 330 KB, plus README about 400 KB (~100-150K tokens, judged). The target path is 35-95 KB.
- First PR: mechanical move of each `##` section into `docs/architecture/<module>.md` with the text unchanged and dated owner quotes kept. ARCHITECTURE.md becomes an index of about 6 KB: flow, module table with links, rules. Move "Порядок переноса" (lines 68-125) to `docs/migration/`. Update the CLAUDE.md "Read first" line and references in `.claude/agents/erp-planner.md`, `.claude/skills/cross-review/SKILL.md` and `.claude/knowledge/memory/erp-merge-gotchas.md`. No migration docstring references ARCHITECTURE.md (`git grep -l ARCHITECTURE.md -- backend/migrations` → 0). `test/architecture.test.mjs` does not read it (0 hits).
- Second PR: README rewrite (the brief stayed with the coordinator; done in the same PR as the split, 08.12.2026).
- Third PR: regenerate module-map.json from folders. Add `purchasing`, `equipment_setup`, `operations` (replacing `audit-jobs-notifications`), and `workflows` and `shared` as non-module layers. Per module, add the workflow adapter files (the module each workflow file imports most). Assert in `test/architecture.test.mjs:24-33` that ids == folders.
- Seams for the split: one file per `##` section. "Приёмка и склад" (98.8 KB) is split again along its `###` sub-blocks (7 per the docs reader). Identity (43.9 KB) becomes one file.
- Risk: broken links in skills. Grep `ARCHITECTURE.md` and `README.md#` in `.claude/`, `docs/`, `deploy/` first.
- Do not touch: the wording of decision entries, dated owner quotes, SOURCE.json.
- Owner's personal files (CLAUDE.md, skills) change in the same PR. That is the owner's call, which is fine in an owner session.

### 2. Every main push gets its own check run — S (one line)
- `check.yml:16`: `group: check-${{ github.ref }}${{ github.event_name == 'push' && format('-{0}', github.sha) || '' }}`. Fix the misleading comment at :14.
- Buys: every merged SHA is checked before the 02:00/06:00 auto-update picks up `origin/main`. Cost: more CI minutes, which do not matter on a public repo.
- Do not touch: the job name `check` and `needs`.

### 3. Night-time signal — S + S + M (three PRs)
- (a) Worker healthcheck in `deploy/docker-compose.yml`: a tiny `python -m app.operations.worker_health` (or similar) that reads the dispatch heartbeat already written by `app/outbox_worker.py` and exits non-zero if it is older than 5 min. Note that Docker `restart: unless-stopped` does not restart unhealthy containers. The healthcheck makes the state visible in `erp.sh ps`/status. An autoheal-style restart is a separate decision.
- (b) Outbound alert: at the end of `deploy/update.sh`, `auto-update.sh` and `backup-loop.sh` on `ok=false`, `curl` a Telegram bot or a healthchecks.io URL whose token lives in `/opt/erp/config/.env`, wrapped in `|| true`. Add an external 5-min ping of `/api/health?db=1`. Also add a `warnings` field to update-result.json when post-steps (`update.sh:265-276`) fail. Today they leave `ok=true`.
- (c) `deploy/pull-backup.ps1`: also pull the newest `intraday` dump. Today it pulls only the newest daily, once a day at 10:00, so off-box RPO is 24-31 h.
- Do not touch: update.sh step order, exit codes, the update-result.json schema consumed by `update-server.yml` and `test/deploy/update.test.sh`; `.part` + sha256 logic in pull-backup.

### 4. Production GETs off the global lock — M (one router file per PR)
- 67 routes in `NOT_YET_SWITCHED`, 59 of them in `workflows/*`. Biggest groups per the backend reader: coax_vswr_api 7, qc_items_api 6, machines_api 3, plus the shop-floor boards (`/qc/board`, `/today`, `/workload`, `/machine-queue`, `/cutting-queue`, `/launch-ready`).
- Method: switch to `production_read_uow_factory` per file. The READ ONLY UoW (`production/infrastructure.py:3174-3280`, `_LOCKING_SQL` guard) rejects FOR UPDATE and advisory locks. The PostgreSQL read-UoW tests must stay in CI. A GET that writes (for example, issuing serial labels when an ETK opens) moves to `WRITES_ON_READ` with a reason.
- Buys: no 30 s wait or 503 on shop boards during writes (the 23.11 incident class).
- Do not touch: the read UoW itself, the `app/database.py` factories, `WRITES_ON_READ`.

### 5. Freeze the workflows hub; move one-off CLIs out — S + S
- Extend `test_architecture_imports.py` so that `app.workflows.*` is a pseudo-module. Freeze current workflows→`modules.<m>.infrastructure` and foreign-`*Row` edges in an allowlist, as `CROSS_MODULE_ALLOWLIST` (29 pairs) already does. New edges fail the test, removed ones must leave the list.
- Then move the 39 `__main__`-only workflow files (~14K LOC: `*_fix.py`, `*_cleanup.py`, `*_rollback.py`, `*_report.py`, `rename_project.py`, `purge_project_tails.py`) to `backend/scripts/` with the code unchanged. Keep thin aliases only for the ~5 `python -m app.workflows.<x>` references in deploy/README/.github.
- Later (L, not now): move the 43 single-module workflow files (6.3K LOC, 16 of them production) into their module.
- Do not touch: the ports named in ARCHITECTURE.md (`procurement_stock.py`, `supplier_directory.py`, `receipt_stage.py`, `stock_receipt.py`, `arrival_kits.py`, `shipped_tasks.py`), or the 15 workflow imports in `app/outbox_worker.py`.

### 6. Public-repo hygiene — S, then M
- PR 1 (S): `git rm --cached -r .claude/plans` (34 PNG, 4.3 MB; the ignore rule already exists).
- PR 2 (M): replace the tailnet hostname, LAN IPs of shop machines and personal emails in docs, RULES.md and memory notes with placeholders or a pointer to the private brain note. Move the real values in `update-server.yml` and the agent install scripts to config or a secret first, and run `npm run test:deploy`.
- Separate decision: review `docs/screens` (354 files, 43 MB), `docs/design` and `docs/data` (387 files, 28 MB, including "запись в прод" scripts) for real names and prices. History rewrite is the owner's call.
- Do not touch: `deploy/.env.example`, `backend/data/reference-mirror`, test fixtures until checked.

### 7. Response contract: real backend JSON as frontend fixtures — M
- Evidence: 904 route decorators, 0 `response_model`; `api<T>()` casts `response.json() as Promise<T>`, 721 typed call sites. 14 `string|number` hedges in api.ts. 1,187 `Number(...)` calls. About 200 test files mock fetch with hand-written objects, 17 use real backend dumps.
- First PR: one backend test per hot screen (production tasks, QC board, kitting, warehouse stock) writes the real response JSON to `backend/tests/<module>/<screen>_response_sample.json`, following the `harness_generated_tails_sample.json` precedent. The matching frontend test imports it. Add the path to the Dockerfile COPY list only if a non-test import needs it.
- Then add `response_model` on NEW routes only.
- Do not touch: the Decimal-as-string wire format, or `api()` (deadlines, abort, CSRF, "result unknown").

### 8. Mechanical splits of giant files — L (one file per week, M per slice)
Each slice: behaviour unchanged, old import path kept via re-export, OpenAPI paths unchanged. Run it in a quiet window with `gh pr list --json files` showing no open PR on the file, never on Витя's module while his PR is open.

| File | Lines | Seams | Hazard |
|---|---|---|---|
| `frontend/src/api.ts` | 6433 | transport `api()` (≈3093-3300) stays; types + `xxxApi` objects → `frontend/src/api/<module>.ts` (warehouse, production, procurement, ETK first); `api.ts` = transport + `export *` | 18-file import cycle; 309 importers rely on names |
| `backend/app/workflows/vna_bench_api.py` | 5262 | existing section comments at 188, 299, 676, 684, 1395, 2092, 2362, 2627, 3831, 3922, 4032, 4748, 5131 → `vna_bench/{inputs,session,adapters,kit,arinst,checks,receipts}.py`; router file keeps routes only | route paths used by `frontend/src/vnaBenchApi.ts` |
| `backend/app/modules/techcards/etk_builder.py` | 5175 | package `etk_builder/` with `coax.py` (~729 lines), `controls.py` (vswr/otk/measure), `time_norms.py`, `route.py`, `build.py`; `__init__` re-exports the 29 public names | 26 importers; golden ETK tests are the oracle |
| `backend/app/modules/production/infrastructure.py` | 3280 | `rows.py` (38 Row classes, 97-1049), `repositories/<topic>.py` (1055-3104), `uow.py` (3107-3280) | new Row files must be added to the explicit import list in `shared/persistence.py:227-244`, or `create_schema` misses tables |
| `backend/app/modules/procurement/application.py` | 3390 | `commands.py` (76 command classes) + topical files at the dated blocks 2264/2737/3154 | none special |
| `frontend/src/styles.css` | 5706 | by header comments into feature CSS files (precedent: machines.css, quality.css), same import order | cascade order; verify with `scripts/demo/shoot.mjs` before/after |
| `frontend/src/tcGenLogic.ts` | 5647 | `tcGen<topic>.ts` (precedent: tcGenMarks/Lugs/PinTable), re-export from tcGenLogic | `tcGen713k4Golden.test.ts`, `build:tcgen` entry |
| `frontend/src/harness/.../CanvasViewport.tsx` | 4384 | hooks/handlers into sibling files; markup unchanged | geometry/mouse; lowest priority |

### 9. Honest demo stand — S
`seed_demo.py`: `return 1 if FAILS else 0`. `run-demo.sh:9`: choose `.venv/Scripts/python.exe` when it exists, and pass the password via the env var as `run-demo.ps1` does. A CI smoke job comes later, after the failing steps are fixed. Keep the passwords, port 8021, `.claude/launch.json` and `backend/demo.db`.

### 10. Pester in CI — M
Add a `windows-latest` job running `Invoke-Pester` (pin Pester 3.4, as `tools/print-agent/README.md:54` documents) over `tools/{print-agent,machine-agent,vna-measure}/tests`. Tag hardware-bound tests and exclude them. Keep it out of `check`'s `needs` until it is green twice. Next step, separately: roll back to `agent.ps1.bak` when the new version fails its first heartbeat. Do not touch the `$script:AgentVersion` format, which `agent_release.py` parses with a regex.

### 11. Schema drift test — M
In the `migrations-pg` job: after `alembic upgrade head`, run `alembic.autogenerate.compare_metadata(MigrationContext, Base.metadata)` with a frozen allowlist of known diffs. New diffs fail. The first run will surface the backlog. Fix it with new migrations only.

### Not ranked / leave to their own track
- `tech_operation_records` per-tab split (RECORD_ROWS = ter, lug at `references/infrastructure.py:381-390`; 0254 coax only on a branch). This is already in progress under the live-data protocol. High risk and not an architecture-review item. Finish equipment (`ob*`) last.
- `shared/numbers.parse_decimal` and domain error base classes plus one handler: new code only, never a mass replace. 98 `replace(",", ".")` sites, 1,064 HTTPException.
- `useLoad` hook and `<Banner>` component: new screens only.
- Code rollback command (`erp-update rollback` when there are no migrations between versions): useful, M. Do it after the alerting work.

## 4. Solid — leave alone
- DB-level invariants: 668 CheckConstraint in models, 380 FK, 143 Unique, 37 partial indexes, version checks, 66 FOR UPDATE. `db_integrity.py` before/after snapshots.
- Migration chain: 250 files, single head 0253, one DESTRUCTIVE, `migrations-pg` and `restore-drill` jobs on PG16.
- Deploy protocol: `deploy/update.sh` (dump+sha256, rehearsal, DESTRUCTIVE gate, demote on pre-migration failure). The entrypoint refuses a foreign schema. `ERP_AUTO_MIGRATE=0`.
- Backups: `backup-loop.sh` with five retention classes, sha256, `pg_restore --list`, and a backup-container healthcheck.
- The outbox worker design: per-topic isolation, dead-letter after 5, heartbeats.
- Import-graph architecture test (AST, lazy imports included) for `modules/*`.
- Frontend: single fetch point, strict tsc, lazy-loaded heavy screens, the CSP-safe legacy plugin wrapper, golden ETK tests.
- CI: 10 time-balanced backend shards plus 3 frontend shards, aggregate `check` with `if: always()`.

## 5. Numbers
- Backend: 640 .py, 235,056 LOC, 253 tables, ~907 routes; workflows 173 files / 55,720 LOC; 42 files >1000 lines (31% of code), 9 >2000.
- Frontend: api.ts 6433 (309 importers, 234 touches in 60 days), styles.css 5706 (248 touches), tcGenLogic.ts 5647 (121 touches); 556 test files.
- CI: PR success median 16.4 min, main push median 12.1 min. ~25 runs per hour on 08.12. `update-server.yml`: 37/40 success, median 6.8 min.
- Docs: ARCHITECTURE.md 305,796 B; README 68,163 B; tracked repo 4,595 files / 154.9 MB; docs/screens 43 MB, docs/data 28 MB, docs/design 14 MB.
- PowerShell agents: 10,469 LOC (agent.ps1 5,286); Pester 20 files / 9,021 lines, not run in CI.
