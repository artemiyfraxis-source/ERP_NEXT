---
name: prod-reference-write
description: "Writing reference-DB values straight into prod: recipe, natural keys, old-value guard, source precedence"
metadata:
  type: project
---

Owner 14.10.2026: reference-DB fills go straight to the server, not as a file for him to review first.

## Recipe
- ssh with Windows OpenSSH (recipe: brain [[erp-next-infra]]), everything under `sudo -n`; app at `/opt/erp/app`, env file
  `/opt/erp/config/.env` (root-only), DB URL variable `ERP_DATABASE_URL`.
- Pipe a python script into `docker compose --env-file /opt/erp/config/.env -f docker-compose.yml run --rm -T api python - <arg>`
  from `/opt/erp/app/deploy`: `build_references_uow_factory(build_engine(url))` + `importers.import_rows(table, uow,
  [ImportRowIn(fields=…, old=…)], Actor(...), moscow_now(), dry_run=…)`.
- Key by the table's natural key (`import_schema`), never by record ID. `old={field: ""}` makes a filled cell come back
  «refused» instead of overwritten.
- Order: dry run (created must be 0) → verify the newest pre-update `-final` or intraday dump in `/opt/erp/backups` (never
  `erp.sh backup-now`) → apply → dry run again (all refused = written).
- Keep the cell list (key, field, old, new, source) in `docs/data/` as the rollback record.
- Pipe the script with `< file.py` from Bash (PowerShell pipes add a BOM); `docker compose exec -T` inside `bash -s` eats
  stdin — give it `</dev/null`.
- Renaming a БД.КОАКС «Артикул» breaks links (lots, kits, generator match by name); supplier codes go to «Артикул поставщика».
- `GET /api/references/tech-operations?tab=…` returns 200 rows by default — always pass `&limit=5000`.
**Why:** no prod API token for `refs:write`; the xlsx round-trip is keyed by ID and breaks on prod.

## Precedence (owner 17.10: «нет, документация превыше»)
- A maker's document for that exact part beats a filled cell, shop's or analog: overwrite with the old-value check, append
  «было по цеху …» to the source, keep the rollback CSV. Analog or other-series documents don't override a filled cell.
- Owner 19.10 («если есть опора на что-то, то ты имеешь право переписывать»): a value backed by a verified source (evidence
  found verbatim in the saved page of that exact product) may overwrite too. Priority: maker's document → page of the row's
  own supplier → other suppliers. Agents only collect; the main session verifies every value before writing.
- Agents never write applicators → [[terminals-and-applicators]].
Related: [[live-data-protocol]], [[module-reference-db]].
