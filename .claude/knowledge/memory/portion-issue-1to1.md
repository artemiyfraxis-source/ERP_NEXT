---
name: portion-issue-1to1
description: "Handout in portions of N pieces, exactly by norm; over-report is warned, not blocked"
metadata:
  type: project
---

Owner 07.12.2026 (handout board, docs/design/kitting-board-2026-12-07/): a КБ kit is handed out in portions of N pieces,
material written off 1:1 by the per-piece norm; the rest stays reserved until the next portion; no return between
portions. Only N pieces are «in work».

Shop reporting more finished pieces than issued: «такого быть не должно», but closing is allowed with a warning, not a
block → [[flexible-stages-while-testing]]. If the shop really made more, the КБ's remaining need shrinks by the excess (the
excess reserve goes back to stock) — only after a person confirms the over-report.

Per-piece norm = the request line's need ÷ КБ quantity; request quantities are already exact, no techcard recalculation.

Owner 08.12: «для чего нам вообще сейчас "В цехе" и "Возвращено"? мы же выдаём 1 к 1 … мы выдали и всё». Issued in full =
closed: no «В цехе» / «Возвращено» stages. (Coordinator's reading, not the owner's words: a return stays a rare action from
the card; old stuck requests are closed by status only, no stock movement.)

**Why:** the shop works on part of a КБ at a time; returns of leftovers were busywork.
**How to apply:** show «сдано больше, чем выдано на X шт» on the board and in the close window; never refuse the report or
the close for it.
