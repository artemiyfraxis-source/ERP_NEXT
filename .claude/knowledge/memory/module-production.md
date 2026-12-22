---
name: module-production
description: "Production — «Ресурсное планирование» is the master screen, fitters by site, operation shares, boxes"
metadata:
  type: project
---

- «Ресурсное планирование» is the master screen (owner 29.09): after the tech card, projects split into operations; the
  master assigns them to fitters; load shown as Gantt. Production plan with Gantt is separate.
- A master sees only his site → [[staff-and-sites]].
- Boxes as in SUPPLYMAP; numbering → [[supplymap-parity]].
- Operation shares (migration 0077): each fitter has a share — crew (no quantity, one window) or pieces (own window by
  norm). Assigning places from the first free time with the tail on next working days and pushes the fitter's later work
  (`production/dispatch.py` place/reflow). Fact moves the plan: «▶ Начать» = took it, all own pieces submitted = finished;
  earlier pulls adjacent work (gap ≤ 1 h), later pushes. «Назначить на день» appends after the day's work.
- Redesign 07.12 (#1214): Gantt by people (`ResourceGantt.tsx`) + projects → КБ panel (`ResourceProjects.tsx`) + «Схема ПФ»
  (`ResourceScheme.tsx`, built from operation `inputs`) + autoplan preview/apply + undo. Rejected earlier: per-operation
  queue and per-КБ table. Dropped on purpose: «По оборудованию», «Назначить только», «Записать готовыми» for an unlaunched
  КБ. Confirmed 08.12: production fact only on a launched task.
- Postponed items → [[deferred-by-owner]]. Operations come from [[module-techcards]]. Decisions: `docs/migration/RUNLOG.md`.
