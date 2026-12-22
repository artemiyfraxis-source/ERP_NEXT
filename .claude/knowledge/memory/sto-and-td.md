---
name: sto-and-td
description: "СТО and tech documents: ГОСТ facts easy to get wrong, code paths, ГОСТ Р 72182 series, no metrology service"
metadata:
  type: project
---

## ГОСТ facts (verified 20–22.10)
- ГОСТ 3.1102-2011 is void since 01.01.2026 → ГОСТ Р 3.102-2024 (literas); ГОСТ 2.503-2013 → ГОСТ Р 2.503-2023; ГОСТ 3.1001 →
  ГОСТ Р 3.001-2023.
- There is no «КТК» in ЕСТД: ГОСТ 3.1502 defines ОК технического контроля (code 60) and ВОП.
- 3.1201 codes: МК 10, КЭ 20, ТИ 25, ВТД 40, ВО 42, ВМ 43, КТП 50, КТО 57, ОК 60; method 85 электромонтаж, 88 сборка, 80/81
  пайка, 02/03 контроль.
- ГОСТ 3.1118 МК has no row Р (only ОК by 3.1407); ГОСТ 3.1703 does not cover электромонтаж.
- ГОСТ 23585-96 was never introduced in RF — cite 23585-79. No open standard for coax connector assembly → «по ДИ
  изготовителя (ГОСТ 3.1129, п. 6.3)». ФР 544-1ФГ is no-clean.
- Crimp: ГОСТ Р 72182.2-2025 (from 01.06.2026). Series: .2 crimp; .3 accessible IDC; .4 inaccessible IDC; .6 insulation
  piercing; .7 spring clamps; .9 ultrasonic welding; no .1/.5/.8.

## In the code and data
- СТО ФРАК-001 (typical defects, ред. 4), СТО-003 (coax defects, split out), СТО-002 (VNA methodology). Check the
  integration status in the repo before editing `backend/data/sto-frak-001-2026.json` (operation code → СТО section).
- TD issue: `techcards/td_issues*.py`, `td_sto.py`; print `tdPrintSheets.ts` / `stoPrint.ts`; backfill
  `python -m app.modules.techcards.td_backfill [--apply]`. TD print cites standard + clause; ВТД lists only cited ones.
- Template names carry «CODE | name» (print strips it, normcontrol must too); wires from БД.ПРОВ have empty `name`, the
  grade is in `art`. Template write = `apply_templates.py` by code (all A/B sides) → one ETK refresh.
- Shop codes: ОБ.071.X / ОБ.070.X = soldering irons / hot-air stations, X = unit number at the workplace; circuit tester
  ОБ.040; VNA ОБ.105. PRS_COPPER = copper-tape splice; PRS_TERMINAL_multi = all cores crimped in one cycle; GX, D-Sub, СНП
  are soldered only.
- PRS_CAP is deleted: the coax cap is PRS_CAP_COAX.
- Signature roles, org code, release conditions, how ТД revisions are issued, and the limits on folding cores and
  wire-to-wire splices: brain [[erp-next-rv-goz]]. Read it before any ТД print, revision or splice-template work.
- In `Documents\ERP-norms\`: `maps/gost72182-map.{md,json}`, `maps/corrections.md`, `maps/figure-plan.json`,
  `maps/coax-interfaces.md` (series → IEC 61169-x + MIL figure), `figures/manifest.json`, `IPC/`, `ГОСТ-доп/`,
  `ГОСТ Р 72182-2025/`.
- Standard files and maps live OUTSIDE git (`Documents\ERP-norms\`). Never commit standards or crops to this public repo;
  IPC figures are internal shop screen/print only, excluded from customer ТД.
- Implemented (12.11): standard-figure storage/API and `scripts/figures/upload_standard_figures.py`. Prod upload of the
  figures is not confirmed — verify before relying.

## Who develops (owner 03.12)
ООО «ЗЭП «ФРАКСИС» has NO metrology service and no chief-technologist department — only the technical department (the owner
as technologist). Write «РАЗРАБОТАН техническим отделом ООО «ЗЭП «ФРАКСИС»» and never assign duties to a metrology
service; before inventing any other role or department, ask the owner.
Related: [[module-techcards]], [[etk-auto-revisions]].
