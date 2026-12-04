---
name: module-reference-db
description: «База данных» section (was Справочник) — coax, terminals, operations/equipment as cards, AWG picker
metadata:
  type: project
---

- «База данных» replaces «Справочник» and «Шаблоны техкарт» (owner request).
- Coax: cable diameters D1–D3 belong to the cable, connectors show lengths only (PR #65).
- «Операции» (PR #76) and «Оборудование» (PR #85) shown as cards; AWG with wire pick by brand and cross-section (PR #85).
- Tab groups (owner 04.10): Техкарты · Разъёмы и контакты · Кабели и провода · Материалы · Соответствия; every chip has a count.
- «Кабели и провода» (04.10): БД.ПРОВ + D-table first split into коаксиальные / монтажные / прочие by a rule in
  `references/cables.py` with `cable_kind` entries — SUPERSEDED: migration `0165_split_lug_cable_tabs` split the lug and cable
  tabs into their own tables and `cable_kind` is gone. D1–D3 are still edited in the coax tab (`edited_in_erp`, survives mirror
  reload). Old keys `prov`/`kab_coax` open the new tabs.
- One-off mirror dump tabs removed from the UI; rows stay in the DB because the ETK generator and the warehouse read them.
- Used by [[module-techcards]] and [[module-warehouse]]. Decisions: `docs/migration/RUNLOG.md`. Hub: [[erp-next-hub]].
