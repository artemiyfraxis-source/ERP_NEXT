---
name: module-projects
description: "Production projects from a «Расчёт» link, project cards, copied calc numbers, renumbering"
metadata:
  type: project
---

- Production projects are created from a «Расчёт» Google-sheet link.
- Project cards: `frontend/src/ProjectCard.tsx`; «Оформить заявку из расчёта» → [[module-procurement]].
- Project КД lives in the project's Google Drive folder, not the ERP DB (owner 25.10) → [[google-wiring]], [[module-techcards]].
- Kit sets and names feed techcards → [[module-techcards]].
- Repeat-order calc copies may keep the old № inside. Before loading a «missing» project compare the Drive calc filename,
  the internal № and the ERP card's `calc_source`; pass the correct `number` to `POST /api/techcards/kitsets/load`. An
  empty № matching a card from another calc is rejected (422). Do not refresh the old card to create a repeat order.
- Renumber via `python -m app.workflows.rename_project OLD NEW [--apply]`: dry run, rehearse on a dump copy, backup, stop
  api/worker, apply, restart.
- PostgreSQL gotcha: rewriting a legacy row rechecks even `NOT VALID` constraints. `rename_project` drops and re-adds only
  those checks inside its transaction; do not validate unrelated legacy rows.
- Decisions to review: `docs/migration/RUNLOG.md`.
