---
name: receiving-and-upd-scan
description: "Goods come in by «Внести позиции» with УПД scan now, «Приёмка» later; scanning, recognition, learning"
metadata:
  type: project
---

## Path (owner 26.10)
«Приёмка» is on hold — Витя does not buy through ERP yet. NOW: the storekeeper takes goods in by the paper УПД through
«Склад → + Внести позиции» (the «Поставка» window: scan → model reads the УПД → accept per row). LATER: paid lines
(«Оплачено») land in «Приёмка», where scanning the УПД matches them to the purchased lines with the full history (заявка →
КП → счёт → оплата → УПД → ВК → ГРН). Every accepted «Поставка» file also lands in purchasing's «Реестр УПД» (ЭДО as `edo`,
paper as `scan`); the registry is Витя's to process — don't build matching there.
**How to apply:** improve the «Поставка» scan as the interim path and plan its reuse in «Приёмка».

## «Приёмка» decisions for when it resumes (owner 05.10)
ВК act one per line, not per delivery; недовоз: delivered qty goes to stock at once, the remainder becomes the `-Д`
backorder with the buyer's confirmation; fact quantity only on a discrepancy (empty = «как в УПД»); one УПД may cover
several orders of one supplier; mass, manufacture date and quality document are NOT mandatory. Goal then: minimal chain
«закупка → приёмка → выдача», fewer actions, warnings rather than blocks, no new mandatory fields.

## Scanning
- One shared scan component everywhere (owner 28.10: «вдруг ПК сменять»): the job goes to the agent of the PC the browser
  runs on (PC name, LAN IP, detected WIA scanner), else a remembered choice; no agent → an install guide, not an error. Never
  add a scan path bound to one machine.
- Warehouse scanner: Pantum BM2300W by **USB** (owner 23.10), agent without `-Scanner` scans through WIA and sends a PDF.
  Never ask for a printer IP; troubleshoot with the Pantum driver / WIA list and `agent.ps1 -TestScan`.

## Recognition
- `app.modules.warehouse.receipt_llm` + `app.shared.doc_reader` (OpenAI-compatible): the model reads header and lines, ERP
  validates, the storekeeper confirms. Main model, then fallback; unread pages → tesseract; without a key: PDF text layer,
  then tesseract. Settings «Склад → Распознавание УПД»; `ERP_UPD_LLM_*` override field by field. Keys stay outside git.
- Owner 23.10 «пусть учится»: compare recent scans with what was accepted (`warehouse_scan_jobs.result` vs `warehouse_lots`
  via `receipt_id`; model reading in `warehouse_receipt_files.recognition`), read-only. Each systematic miss → parser rule +
  test on anonymised text (no prices, ИНН, addresses). Planned: remember corrections per supplier.
- Lessons (26.10): «упак» + «N шт» in the name → ×N шт; unbranded lugs/tubes/wires: article = the mark, not the seller's
  pack code; our name without the pack count; lugs are type «Наконечник», not «Терминал».
Related: [[module-warehouse]], [[module-procurement]], [[use-ssh-dont-ask-owner]], [[vitya-work]].
