---
name: deferred-by-owner
description: "Features the owner postponed — traceability, moving boxes and defects out of resource planning; document chain"
metadata:
  type: project
---

- Traceability (lineage search): hidden from the UI (`SHOW_TRACEABILITY` in `ProductionPage.tsx`); API and data stay.
- Move «Коробки на подтверждение», «Брак цеха», «Брак ОТК» out of «Ресурсное планирование» into their own section — later.
- Document chain (owner 23.10, «на будущее, держать в голове»): design schema changes so one query can walk project →
  invoice → УПД → ВК → ГРН (FKs, not text matches). Requirements and the step list: private brain
  [[erp-next-rv-goz]] (Obsidian MCP); take the next unchecked step when there is room, tick it there.
- Tasks out of tech cards: one task per semi-finished item → [[module-techcards]].
Related: [[module-production]].
