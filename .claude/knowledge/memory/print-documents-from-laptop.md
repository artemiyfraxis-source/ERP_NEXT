---
name: print-documents-from-laptop
description: How to print project drawings/documents when the owner asks — through the ERP document-print queue on the warehouse Pantum; what did not work
metadata:
  node_type: memory
  type: reference
  originSessionId: 7f31ab91-14dd-44eb-ab82-16ba1cf98e9d
  modified: 2026-12-09T13:01:33.240Z
---

Working path (09.12.2026, 56 pages of 663К.2 drawings): the ERP's own document print on the warehouse МФУ.
`GET /api/stock/scan/agents` → machine ids; `GET /api/stock/devices/mfp/{machine}` → its printers («Pantum -Printer» on
the warehouse PC; the two Canon queues belong to the ОТК PC); `POST /api/stock/devices/mfp/{machine}/print?printer=…&
copies=1&color=false&idempotency_key=…` with multipart field `file` (one PDF ≤ 20 МБ, ≤ 100 pages) as a logged-in user;
then `GET /api/stock/devices/prints/{id}` until `spooled`. One combined PDF = one job, pages stay in order.

- Project drawings are attached to the КБ in the ERP project card (663К.2: 18 КБ × 2 PDF) — no Drive access needed.
- **Passports and multi-page documents go DOUBLE-SIDED** (owner 17.12.2026, after a one-sided passport: «двухсторонняя
  печать епт»). The ERP upload print has «С двух сторон» (parameter `duplex`, #1486), on by default for 2+ pages. For
  colour on the Canon: ssh to the bench PC (the Canon hangs on it, not on the ОТК PC) and run the print agent's SumatraPDF
  with `-print-to "<queue>" -print-settings "duplexlong,color" -silent`, then check `Get-PrintJob`.
- Owner wants drawings on **A4** (A3 sheets scaled down), black-and-white, sorted КБ1 → КБ n.

What did NOT work the same day:
- SSH to the ОТК PC: no silent PDF tool there (no Sumatra/Adobe), a scheduled-task PrintDocument workaround failed.
- The laptop's own queue «МФУ Canon iR C3326» (network, RAW 9100): 56 jobs spooled without error and nothing came out
  (the device probably holds jobs or waits for paper; its web UI did not answer). Do not rely on it without the owner
  at the panel.

**Why:** the owner waited ~40 minutes for «одно действие» and said to print through the warehouse («отпечатай уже через
склад»).

**How to apply:** on «распечатай …» go straight to the ERP document print on the warehouse Pantum unless he names
another printer; never put a page-count stop in front of an explicit «все». A button in the project card is queued
(lane PRINT-PROJ in TASKS.md). Related: [[otk-pc-local-account]], [[use-ssh-dont-ask-owner]].
