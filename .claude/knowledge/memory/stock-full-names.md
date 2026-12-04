---
name: stock-full-names
description: "Owner 27.11 — warehouse lot names must tell папа/мама, size and series apart; standard + where it lives; audits must check names across articles"
metadata:
  type: feedback
---

Owner 27.11.2026 on the warehouse audit: «непонятно где папа где мама, совершенно разные наименования… плохой аудит».
Standard (code: `backend/app/workflows/stock_name*.py`, refresh rule in `lot_names_refresh.name_needs_full`):
- housings «<серия> вилка (папа)|розетка (мама) <N>pin (однорядный|двухрядный)[, исполнение]» — gender by contacts
  ([[connector-gender-names]]); fixed-pole families (Amass XT/QS8, USB, RJ45) without «Npin» (owner: «зачем писать к XT
  кол-во пин»); a row-pair series picks by rows — Connfly DS1071 BLS = 1 row, BLD = 2 rows (BLS2/BLD2 for DS1071-01);
- contacts «Контакт <серия> штырь (папа)|гнездо (мама), <сечение>»; a contact of a series pair «BLS/BLD»;
- КВТ lugs «Наконечник НВИ 1,5-4», РПИ-М/П add «розетка (мама)/вилка (папа)»;
- coax keeps the 26.10 house style «SMA-male RG-58» + R/A / bulkhead / cable; maker and «обжим/пайка» only to tell
  articles apart. Unknown gender/series → review list, never a guess. Two articles never share a complete name.

**Why:** the first audit (23.11) only checked conflicts inside one article; 63 names were shared by different articles.
**How to apply:** any stock data audit checks names ACROSS articles (shared names, missing gender/size), not only within
one article. Writes go dry run → rehearsal on a prod copy → backup `--pre-update` → apply → reconcile. Related:
[[module-warehouse]], [[stock-first-then-issue]].
