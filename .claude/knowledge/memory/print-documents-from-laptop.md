---
name: print-documents-from-laptop
description: "How to print project drawings and documents when the owner asks — ERP document print on the warehouse Pantum; Canon only for colour"
metadata:
  type: reference
---

Working path (09.12.2026, 56 pages of 663К.2 drawings): the ERP's own document print on the warehouse МФУ.
`GET /api/stock/scan/agents` → machine ids; `GET /api/stock/devices/mfp/{machine}` → its printers («Pantum -Printer» on
the warehouse PC; the two Canon queues belong to the ОТК PC); `POST /api/stock/devices/mfp/{machine}/print?printer=…&
copies=1&color=false&idempotency_key=…` with multipart field `file` (one PDF ≤ 20 МБ, ≤ 100 pages) as a logged-in user;
then `GET /api/stock/devices/prints/{id}` until `spooled`. One combined PDF = one job, pages stay in order.

- Project drawings are attached to the КБ in the ERP project card — no Drive access needed.
- **Passports and multi-page documents go DOUBLE-SIDED** (owner 17.12.2026: «двухсторонняя печать епт»). The ERP upload
  print has «С двух сторон» (parameter `duplex`, #1486), on by default for 2+ pages.
- Colour: the Canon hangs by USB on the ОТК PC, which is the same machine as the VNA bench PC. SSH there and run the print
  agent's SumatraPDF with `-print-to "<queue>" -print-settings "duplexlong,color" -silent`, then check `Get-PrintJob`
  → [[use-ssh-dont-ask-owner]].
- Owner wants drawings on **A4** (A3 sheets scaled down), black-and-white, sorted КБ1 → КБ n.
- Don't rely on the laptop's own network Canon queue: jobs spooled and nothing came out (09.12).

**Why:** the owner waited ~40 minutes for «одно действие» and said to print through the warehouse.
**How to apply:** on «распечатай …» go straight to the ERP document print on the warehouse Pantum unless he names another
printer; never put a page-count stop in front of an explicit «все».
