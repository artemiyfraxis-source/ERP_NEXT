---
name: like-intake-means-one-screen
description: "«как приёмка с производства» = one section with one board over the whole flow, not two boards in that style"
metadata:
  node_type: memory
  type: feedback
  originSessionId: 89b455a6-6551-4240-9f16-41a708d2d90b
  modified: 2026-12-08T09:40:24.066Z
---

Owner 07–08.12.2026: asked to make «Запросы на комплектацию» and «Выдача со списанием» «по подобии приёмки с
производства». I shipped two boards styled like intake (#1215); owner: «я же просил свести в один?».

**Why:** «Приёмка с производства» is one menu item whose board walks the whole flow (принять · упаковать · отгрузить).
«По подобию» meant the same shape — one section, one board from first step to last — not only the look.

**How to apply:** when the owner points at a screen as the model, copy its structure (number of sections, one board for
the flow, where actions live) as well as its style; if two existing sections cover one flow, propose merging them in the
first render. Then walk every user path end to end before shipping ([[portion-issue-1to1]], [[erp-screens-rules]]).
