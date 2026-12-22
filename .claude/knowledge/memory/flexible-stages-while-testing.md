---
name: flexible-stages-while-testing
description: "Owner 29.10 — production stages and quantities stay flexible while testing: warn, don't refuse"
metadata:
  type: feedback
---

Owner 29.10.2026 («пока что гибкая система, потом будем закручивать … пока мы тестируем и пробуем, это может мешать
работе»): manual stage marks and per-KB partial quantities (Начато / Готово / На ОТК / ОТК прошло) must not block work.
Refuse only junk: negative numbers, unknown stage words and any count above the KB run («больше тиража нет»). A later
counter above an earlier one auto-raises the earlier ones with a visible notice, in the same journal entry; lowering never
cascades. Stage order is never enforced. Manual marks win over computed ones.

**Why:** the shop is still learning the ERP; counts are entered by hand and will be wrong at first.
**How to apply:** store what people enter, compute stages from it, flag contradictions as a warning chip; keep
«constraints, not rollbacks» for data integrity (FK, NOT NULL, ≥ 0, version checks), not for workflow order, until the
owner says to tighten. Related: [[module-production]], [[owner-working-rules]].
