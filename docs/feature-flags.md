# Release gate: equipment setup and exact production resources

## ERP_EQUIPMENT_SETUP_ENABLED

- Name: `ERP_EQUIPMENT_SETUP_ENABLED` (strict `0` or `1`; default `0`).
- Type: Release. Owner: ERP integration maintainer (root), introduced 2026-11-03.
- Scope: one composition-root decision for production resource factory, setup factory/router and rollback CLI.
- Rollout: 0% until UI, additive migration 0170, PostgreSQL rehearsal/races, independent review and full gate pass; then one explicitly approved activation, not per-user cohorts sharing resources.
- Readiness: all 12 tables and the generation singleton must exist. Missing schema never falls back to unprotected writes.
- Kill switch trigger: resource integrity error or failed deployment validation. Abort by stopping API/CLI writers and investigating/restoring a verified copy; do not switch back to legacy writing after resource accounting has been used. Disabled startup rejects nonzero generation or any persisted setup/resource data.
- Monitoring dashboard: existing deployment health and server error logs; inspect resource conflict/error reports and generation state during release smoke. No new dashboard service.
- Retirement: owner reviews removal after seven stable days at 100%; initial review date 2026-11-17. Remove disabled write path only after explicit release-owner approval.
- No production environment value is changed by this development slice.

## ERP_MACHINE_SIGNED_ONLY

- Name: `ERP_MACHINE_SIGNED_ONLY` — inventory numbers through a comma (`ОБ.019` or `ОБ.019,ОБ.099.1`); default empty: every machine agent is accepted in both forms.
- Type: Permanent, per machine. Read on every request from the API's environment (`config/.env`, then recreate the `api` container: a plain restart keeps the old value). Code: `backend/app/workflows/machine_channel.py`.
- Meaning: requests of the agent of a named machine are accepted only signed; the token form gets 403 on all four agent routes (snapshots, press records, next command, command result).
- Rollout: update the agent on the machine PC → the machine card, «Подключение» → «Обмен с сервером» says «подписанный, прежний тоже принимается» → name the machine here → the same line says «только подписанный» → issue a new `machine:report` token and revoke the old one.
- Kill switch: remove the machine from the list and recreate `api`; an agent of either form works again within a minute.
