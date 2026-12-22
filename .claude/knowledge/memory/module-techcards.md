---
name: module-techcards
description: "Techcards: ПФ documents, generator facts from the owner, heat-shrink and crimp-norm defaults, bulk commands"
metadata:
  type: project
---

- Coax: D1–D3 come from the cable (СПР.КАБ), the connector carries only lengths L1–L3, L+, L− → [[module-reference-db]].
- «Шаблоны техкарт» live under «База данных».
- **One ETK document per semi-finished item (ПФ)** (owner 13.10, with the TECHMAP-GRAPHER author): a fitter's task = one ПФ
  document (its operations, quantity, quality and time requirements, inputs from the previous ПФ). Parallel work (all cuts)
  is ONE ПФ; never «a ПФ per operation». «Сложная сборка» is auto-split by the generator stages too (16.10). The ПФ is the
  unit of work, handover (boxes) and planning.

## Generator facts (owner)
- 25.10: «XP-3»/«XP-6» and «Оплетка XS-n» = braided sleeving; a calc kit row's type can be wrong — trust the reference
  title; a ТТК next to soldered USB connectors = shrink over the connector body. КД is in the project's Drive folder
  (subfolder «КД» / «КД новое»).
- 25.10: marking is printed on heat-shrink tubes (INS_MARK_TUBE_AUTO on ZCUT-RT660, then INS_MARK) — never hand marking;
  no lacquer even when a customer drawing asks.
- 25.10: ПМ lugs (ПМ6-6, ПМ10-6, ПМ16-6) are soldered (SDR_НК) even where a title says «Контакт обжимной».
- 25.10: the «Ручная сборка» tab is NOT in use — prefill the generator tabs (Межплатная / Сложная сборка / КОАКС) instead.
- 26.10 USB: CCCU-4G etc. is a jacketed multicore. Jacket strip: USB-A plug 15 mm, the other end 10 mm; core strip 3–4 mm.
  One USB 2.0 card (SDR_USB_A_2.0) for USB-A plug/receptacle and micro-USB, pinout per КД.
- 26.10 «нет работы с БД»: wire vs cable (cores, colours, screen, Ø) is decided from БД data (монтажный, multi, lan,
  coax), not name patterns; the headless batch loads the same reference bases as the form.

## Defaults
- Heat-shrink (owner 17.11: «квт если не читается по базе»): exact match first (article, КВТ number or series inside the
  name), else the КВТ row of the same type, size and colour, and the ETK says КВТ is the default. Generic ТУТ = КВТ ТУТнг-LS
  2:1 (90…120 °C); transparent = КВТ ТУТ(HF) прозрачная (art. 83266, 80…110 °C); generic ТТК = КВТ ТТК 3:1 (115…140 °C).
  ТТ-150, ТНТ and other special series are never a default; series that differ in temperature are all shown, never averaged.
- No crimp norm for the section (owner 10.12: «берём от ближайшего +10% где-то»): take the nearest section of the
  terminal's table and add about 10 % (applying it to the conductor crimp height of a thicker wire is the agent's
  interpretation, NOT confirmed by the owner; the thinner direction was not stated), say in the card that it is calculated
  and needs trial samples. Pull-off is NOT scaled: the most frequent value of the same maker's contacts for that section;
  none → the most frequent across makers. Never write a calculated value into БД.ТЕР.

## Bulk work
- ТК are needed for every non-shipped КБ, incl. «Упаковано», ХОЛД and СТОП (owner 25.10); skip only «Отгружено».
- Projects are loaded one at a time on request; no automatic loading or batch run. Stock, reserves and КД must survive.
- `scripts/load-project.ps1 <№>` / `deploy/load-real-data.sh projects <№>` (scoped to that project).
- `python -m app.workflows.techcards_all generate|refresh [--dry-run] [--project №]`: `generate` builds missing ETKs,
  `refresh` rebuilds eligible issued generator ETKs from saved configuration. Same form logic as the screen
  (`tcGenBatch.ts` + `tcGenLogic.ts`, `npm run build:tcgen`). Calc КБn cut lengths need the erp-reader key
  (`backend/google-key.path`).
- Before overwriting a shared generator draft compare its version/updated_at with your last write and save a copy; a newer
  draft needs the owner's decision.
Related: [[module-production]], [[module-projects]], [[techcards-project-by-project]], [[etk-auto-revisions]].
