---
name: release-look-opens-the-screens
description: A pre-release comparison of API answers is not enough — open every screen that reads the changed fields; a field that changes type breaks the UI
metadata:
  node_type: memory
  type: feedback
  originSessionId: 7f31ab91-14dd-44eb-ab82-16ba1cf98e9d
  modified: 2026-12-18T01:17:06.846Z
---

Before releasing a change to a read model, open the screens that read it — on a stand or the production copy — and after the release open them on production too, every tab, not only the first view of the section.

**Why:** release 92 (18.12.2026, #1508 shipping rules) made the server return `null` instead of a string for carrier and address of a pickup. The production-copy rehearsal compared API answers and print forms (all as expected), the reviewer read the backend four times, CI was green — and the tab «Приёмка с производства → Данные отправок» crashed on production with «Раздел не открылся», because the table calls `.trim()` on those fields. The board (first view of the section) worked, so a look at the section alone would have missed it too. Found by the after-release look, fixed by #1510 (empty string instead of `null`).

**How to apply:**
- A reviewer brief for a change in a read model must ask: which frontend files read each changed field, and does any of them assume the old type (string methods, `.length`, sorting, `includes`)? A type change `string → null` is a contract change even when TypeScript types were not touched.
- The pre-release rehearsal for such a change includes the built frontend against the candidate API: load each tab of the section and collect page errors (script pattern: `erp-coord-1208\look\r92\err.mjs`, read-only, all non-GET blocked).
- The after-release look clicks every tab of the changed section ([[prod-screen-check]], [[coordinator-looks-at-every-window]]).
