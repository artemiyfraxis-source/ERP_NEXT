---
name: reference-lists-windowing
description: "«База данных» big lists must stay windowed — rendering all 1529 rows froze prod 42 s (08.12); preload data, not DOM"
metadata:
  type: project
---

08.12.2026: owner asked that «База данных» load the whole base on open («чтобы не ловить подгрузки»). PR #1227 preloaded
every tab's data (good) AND rendered every row (`DataTable.renderAll`, no windowing). On prod, «Монтажные провода»
(1529 rows) then took 42.5 s to paint and the page froze; the first tab waited 10 s behind ~35 parallel preload requests.
Hotfix #1235: windowing back on big lists (renderAll only on small tables), preload 3 requests at a time → first tab
~3–5 s, whole base ~5.5–7 s, tab switch 0.1–0.5 s, no «Загрузка…» flash.

**Why:** a DataTable row costs ~28 ms in the real browser (cells, render fns); jsdom tests (~0.4 ms/row) hide it.
**How to apply:** «load the whole base» = data preloaded + instant tab switch; keep IntersectionObserver windowing for
lists over a few hundred rows. Measure on prod with a Playwright timing script (login via `/api/auth/login`, click tabs,
count `tbody tr`) before claiming a screen is fast. Related: [[module-reference-db]], [[prod-screen-check]].
