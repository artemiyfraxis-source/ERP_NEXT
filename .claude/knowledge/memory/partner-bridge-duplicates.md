---
name: partner-bridge-duplicates
description: Partner feed bridge (mode full since 04.12.2026) creates a duplicate when our card number differs from the partner's; how 830К/831К was fixed
metadata:
  type: project
---

The partner bridge (`app.workflows.partner_projects`, prod `PARTNER_PROJECTS_MODE=full`) creates every open partner project
we lack, paid or not; the feed has no `deadline` field (checked 07.12.2026), so created projects have no ДЛ. A card we
loaded under a mistyped number is not matched and gets a duplicate: 07.12 our 831К. (calc titled «830К. Расчет», number
typed wrong on 18.11) vs partner 830К — duplicate created 04.12, a manager marked it «Отгружено» by hand.

Fix applied 07.12 (owner chose rename): stop api+worker, own pg_dump to `/opt/erp/backups/fix830-20261207/`,
`delete_kitset` of the duplicate (API path) → clear the partner link's `our_project_key/adopted_at/last_applied_version`
(rename refuses while any table holds NEW) → `rename_project` OLD→NEW → start; next poll re-adopted by number.
Rehearsed first on a throwaway postgres container restored from `/opt/erp/backups/pre-update/*.dump`.

Confirmed 08.12: the project Drive folder files (КП, invoice PDF, calc) are all «830К.», so 830К. is right. The 1С
invoice was typed with 831К. and the УПД cites it as basis; PL/DN keep the old number as document history. That is a
bookkeeping fix, not ERP.

**Why:** owner asked where the error was; the other 13 created projects had no twin by composition.
**How to apply:** for a suspected bridge duplicate compare compositions (articles + customer) against our cards and the
calc title before deleting anything. Remote commands with quotes/Cyrillic: send scripts base64-encoded over ssh;
`erp.sh cli -e X` fails — use `erp.sh run --rm -e X api …`. Related: [[live-data-protocol]], [[erp-server]].
