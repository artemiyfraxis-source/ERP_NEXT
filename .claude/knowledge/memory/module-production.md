---
name: module-production
description: "Production — master screen in «Ресурсное планирование», plan with Gantt, fitters by site, boxes like SUPPLYMAP"
metadata:
  node_type: memory
  type: project
  originSessionId: c9bd31a9-cede-4fc2-94e9-945a16f0b0af
  modified: 2026-12-07T14:29:02.931Z
---

- «Ресурсное планирование» is the master screen (owner 2026-09-29): after the tech card, projects split into operations; the master assigns them to fitters; load shown as Gantt (PR #75, per site #78, cards #88, compact buttons #89). Production plan with Gantt — PR #62.
- A master sees only his site → [[staff-and-sites]].
- Boxes as in SUPPLYMAP (PX-6); numbering → [[supplymap-parity]].
- Bug fixed in #50: second single-operation assign gave 500 (naive vs aware datetime in `_result`).
- Operation shares (2026-09-30, migration 0077): each fitter on an operation has a share — crew (no quantity, one window) or pieces (own window by norm). Assigning places from the first free time with the tail on next working days and pushes the fitter's later work (`production/dispatch.py` place/reflow). Fact moves the plan: «▶ Начать» = took it, all own pieces submitted = finished; earlier pulls adjacent work (gap ≤ 1 h), later pushes, incl. the next stage. «Назначить на день» appends after the day's work.
- Redesign shipped 07.12.2026 (PR #1214, owner: «давай уже сам проработай»): «Ресурсное планирование» = Gantt by people
  (`ResourceGantt.tsx`) + projects → КБ panel (`ResourceProjects.tsx`) + «Схема ПФ» of the selected КБ (`ResourceScheme.tsx`,
  `pfGraph.ts`, built from operation `inputs`, not the ETK document) + autoplan preview/apply (`useBoardAutoplan.ts`) +
  undo via `POST /api/production/board/{move,unassign,restore}` and `before[]`. Old MasterBoard/LaunchReady/ProductionToday
  deleted (helpers in `masterBoardModel.ts`); tabs moved to «Производственный план» and «ОТК → Паспорта». Rejected earlier:
  per-operation queue (v1) and per-КБ table (v2). Dropped on purpose (RUNLOG 07.12): «По оборудованию», «Назначить только»,
  «Записать готовыми» for an unlaunched КБ, project stage block. Confirmed final 08.12 (coordinator for the owner): production fact only on a launched task; no «По оборудованию» on the board.
- Postponed items → [[deferred-by-owner]]. Operations come from [[module-techcards]]. Decisions: `docs/migration/RUNLOG.md`. Hub: [[erp-next-hub]].
