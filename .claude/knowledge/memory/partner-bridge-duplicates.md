---
name: partner-bridge-duplicates
description: "Partner feed bridge creates a duplicate when our card number differs from the partner's; how to diagnose and fix"
metadata:
  type: project
---

The partner bridge (`app.workflows.partner_projects`, prod `PARTNER_PROJECTS_MODE=full`) creates every open partner project
we lack, paid or not; the feed has no `deadline` field, so created projects have no ДЛ. A card we loaded under a mistyped
number is not matched and gets a duplicate (07.12: 831К. typed on 18.11 vs the partner's 830К.).

**Diagnose** before deleting anything: compare compositions (articles + customer) against our cards and the calc title.

**Fix (rename, owner's choice):** stop api+worker, take an own pg_dump, rehearse on a throwaway postgres restored from a
pre-update dump, `delete_kitset` of the duplicate (API path) → clear the partner link's
`our_project_key/adopted_at/last_applied_version` (rename refuses while any table holds NEW) → `rename_project` OLD→NEW →
start; the next poll re-adopts by number. Since #1592 the first step is refused (`KitsetHeld`, 409) when the duplicate has an
issued ЭТК or a ТД issue past its draft: such a duplicate is closed as «Отменён» and keeps the number until the rename tool
gets a «take the released number» mode. PL/DN keep the old number as document history; a wrong 1С invoice or УПД basis
is a bookkeeping fix, not ERP.

Remote commands with quotes or Cyrillic: send the script base64-encoded over ssh; `erp.sh cli -e X` fails — use
`erp.sh run --rm -e X api …`. Related: [[live-data-protocol]], [[erp-server]], [[module-projects]].
