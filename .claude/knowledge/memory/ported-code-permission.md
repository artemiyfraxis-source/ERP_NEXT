---
name: ported-code-permission
description: "The TECHMAP-GRAPHER author allowed his code to be used in ERP_NEXT — port or copy freely with attribution"
metadata:
  type: project
---

Owner, 2026-10-06: «[автор] дал доступ на внедрение, это его наработка для ERP». SaveOurSouls/TECHMAP-GRAPHER (the real
app is on branch `codex/integration-m5-22`, .NET 10 + SQLite + React 19; the export is `.techmap-project.zip` →
`project/snapshot.json`) may be ported or copied into ERP_NEXT despite having no LICENSE file.

**Why:** the repo has no license, so earlier agents took ideas only. The author's permission was given to the owner.
**How to apply:**
- Port its logic faithfully: export parsing, cut length/corrections/L±, strip layers, route rows. Note the original file
  path in code comments.
- Add an attribution entry in `THIRD_PARTY_NOTICES.md` («used with the author's permission», source commit).
- The QCAD hatching catalog under its `design/` is GPL-3.0 — a third party, not the author; keep it out.
- SaveOurSouls/PRODUCTION_PLANNER is the same author's: the same porting rules apply (owner sent both links 12.10).
- Owner 12.10: ERP's port «плохо похоже» on them. The yardstick is the author's «Маршрут»: a graph of semi-finished-product
  cards with drawing snapshots, auto-laid-out links and a final «Готовый жгут». ERP's flat «Схема сборки» is not that.
Related: [[module-techcards]].
