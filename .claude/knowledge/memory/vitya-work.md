---
name: vitya-work
description: "Verify Витя's requests before building; the purchasing hybrid is permanent, no feature flags"
metadata:
  type: feedback
---

## His requests (owner 23.10.2026: «ты только проверяй его тейки, а то сломаем что-то»)
**Why:** requests to remove tabs, move topics or copy Roller_Buyer screens can drop working functions, routes, rights or
data the shop uses.
**How to apply:** for each item check first — who uses it on prod, what links, routes, rights, tests and data depend on
it, what disappears. Do the safe ones; bring the risky ones to the owner with the consequence in one line before
building. Removal only when every function is kept or moved.

## The hybrid (owner 22.10: «вырезать вообще — мы же приняли апдейт»)
PR #627 merged `vitya/hybrid` into `main`; #641 removed the stage-options mechanism. All blocks are permanent: «Сегодня»,
«Заявки», «Запросы КП», «Счета и поставки», УПД, the document chain, nomenclature, word search, quantities only by
movements, scan, «Отменить последнее», labels, TSD, dark theme, Ctrl+K. There is no feature-flag mechanism: don't
reintroduce per-block toggles; new hybrid work lands as normal PRs on `main`. PR #628 is superseded except the «Перенос
закупок из Roller_Buyer» commit (b5657470). Label queue: [[use-ssh-dont-ask-owner]].
Related: [[module-procurement]], [[module-warehouse]], [[owner-working-rules]].
