---
name: module-warehouse
description: "Warehouse: stock first then issue, full lot names, FIFO, current intake path"
metadata:
  type: project
---

- «Склад 0.5»: table grouped by connector series. FIFO by ПТ number → [[supplymap-parity]]. Never write to live legacy
  warehouse sheets.
- Current intake: «Склад» → «Внести позиции» from a УПД scan → [[receiving-and-upd-scan]].
- **Stock first, then issue** (owner 23.11: «сначала всё помещается на склад и потом выдаётся»): a tool or equipment lot
  stays a warehouse lot; never auto-route intake to the «Оборудование» tab — it moves only by an explicit issue/move.
  Existing `OLD.*` GRN stay; a person's name in «Назначение» is a valid responsible person, not junk.
- **Full lot names** (owner 27.11: «непонятно где папа где мама»; code `backend/app/workflows/stock_name*.py`,
  `lot_names_refresh.name_needs_full`): housings «<серия> вилка (папа)|розетка (мама) <N>pin (однорядный|двухрядный)»,
  gender by contacts; fixed-pole families (XT/QS8, USB, RJ45) without «Npin»; a row-pair series picks by rows (Connfly
  DS1071 BLS = 1 row, BLD = 2); contacts «Контакт <серия> штырь (папа)|гнездо (мама), <сечение>»; a contact of a series pair is written «BLS/BLD»; КВТ «Наконечник НВИ
  1,5-4», РПИ-М/П add the gender; coax keeps «SMA-male RG-58» + R/A / bulkhead / cable. Coax names carry the maker and
  «обжим/пайка» only to tell articles apart; BLS2/BLD2 for DS1071-01. Unknown → review list, never a
  guess. Two articles never share a complete name; an audit checks names ACROSS articles. Writes: dry run → prod-copy
  rehearsal → backup `--pre-update` → apply → reconcile.
- Consumed by [[module-fulfillment]], fed by [[module-procurement]]. Decisions: `docs/migration/RUNLOG.md`.
