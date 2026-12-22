---
name: module-procurement
description: "Requests, supplier purchase orders, receipt stages and stored documents"
metadata:
  type: project
---

- «Заявки» is a list; requests originate from a project calc → [[module-projects]].
- Owner goals (05.10), in force now: 1) a minimal chain «закупка → приёмка → выдача»; judge EVERY change in procurement,
  receiving, warehouse and fulfillment by «fewer actions from order to issue»; warnings rather than blocks; no new
  mandatory fields; ask only about real domain forks. 2) Production end to end: techcards → planning → «Мои задания» → the
  work in them.
- Purchasing groups lines by supplier, invoice and payment belong to the PO → [[supplymap-parity]].
- Invoice text-layer parsing and УПД scans are separate paths; model recognition → [[receiving-and-upd-scan]]. УПД limit 20 MB.
- Receiving stores manufacturer, country and documents; `sync_receipt_stages` advances «В пути» → «Карантин» → «Готово»
  only forward. Files live in `receiving_files`, not Drive.
- Receiving redesign is on hold. Stock destination: [[module-warehouse]]. Decisions: `docs/migration/RUNLOG.md`.
