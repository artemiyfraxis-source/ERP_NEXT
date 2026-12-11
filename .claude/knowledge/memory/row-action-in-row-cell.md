---
name: row-action-in-row-cell
description: "Owner 10.12.2026 — the action on a table row lives in that row's cell; table-entry windows go wide"
metadata:
  node_type: memory
  type: feedback
  originSessionId: 7f31ab91-14dd-44eb-ab82-16ba1cf98e9d
  modified: 2026-12-10T08:52:10.382Z
---

Owner, 10.12.2026, annotated screenshot of the released «Поставка» window: «переместить кнопку „принять“ в ячейку
„место“; кнопку „печать“ в ячейку „этикеток“; строку „проверить правило“ интегрировать в шапку или в каждую строку с
артикулом; и пошире».

Rule taken from it (also written into `docs/design/ux-audit-2026-12-09/PRINCIPLES.md` §3 on branch `ux-audit-1209`):
- The action on a row sits in the row, in the cell it belongs to («Принять» next to the place, «Печать» next to the
  label count, the rule check in the «Проверка» cell) — not one combined button at the bottom, not a sub-row/expander.
- A bottom button is only for an action over several rows («Принять все N») and only when there are 2+ rows — this
  bulk button is the coordinator's own addition, the owner had not confirmed it as of 10.12.
- A window where a person enters table rows is wide (up to ~96 % of the screen), so names are not cut.

**Why:** the window had passed the worker, the reviewer and the coordinator's look by the «one primary button
bottom-right» standard, and the owner still found it inconvenient within a minute: the buttons were far from the data.

**How to apply:** for every table-like window (intake, kit picking, lists with a next step) put the per-row action in
the row; see [[one-value-per-column]], [[like-intake-means-one-screen]], [[coordinator-looks-at-every-window]].

**Width, second statement (owner 10.12.2026, later the same day, on the «Набор» window):** «ширина экранов маловата для
27 дюймов где-то». The 1760 px cap I chose after «и по шире» was still too narrow. Rule now (my wording, in
PRINCIPLES.md row «Ширина»): a form keeps 560 / 960 / 1280; a window WITH A TABLE takes its table's width up to 96 % of the
screen, no pixel cap, and never scrolls sideways while the screen has room. Check every window at 2560, 1366, 390.

**Width, third statement (owner 10.12.2026):** «по ширине открывающихся окон надо как-то стандартизировать, а то где как;
надо так, чтобы они были удобные на любом экране». Standard (my wording, PRINCIPLES.md row «Ширина», commit 0c9e3ddcb): the
window's KIND sets its size, never a number in code — confirm / form S / form M / form L (each a share of the screen within
bounds) / table (table width up to 96 %); phone = full screen; own pixel widths are forbidden. Check at 2560, 1920, 1366,
1024, 390.
