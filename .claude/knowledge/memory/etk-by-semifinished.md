---
name: etk-by-semifinished
description: "Owner decision 13.10 with the TECHMAP-GRAPHER author — the ETK is split into one document per semi-finished item (ПФ); a fitter's task = one ПФ document"
metadata:
  node_type: memory
  type: project
  originSessionId: f5ce03c5-b2c5-4435-a865-846dccd1108d
  modified: 2026-10-16T16:51:51.268Z
---

Owner agreed with the TECHMAP-GRAPHER author on 13.10.2026: generating a techcard yields as many documents as there are semi-finished items (ПФ). The operation list is cut into ПФ groups (ПФ-1 cut, ПФ-2 crimp, … final), configured right in the ETK's left operation list (drag ops between ПФ groups, own order inside, pictures attached). Inputs/outputs between ПФ come automatically.

A fitter's task = one ПФ document: its operations (e.g. 5-6-7), quantity (e.g. 1000), quality/time requirements, the inputs taken from the previous ПФ task; the typical-operation instruction opens in detail on demand. A document may hold a single operation. Everything flows into the plan and the daily assignment.

16.10 (owner, 713К.4 КБ1): «Сложная сборка» is auto-split by the generator stages too (PR #486) — the 13.10 «owner splits complex by hand» rule is gone. The owner thinks in hierarchy: parallel work (all cuts) is ONE ПФ whose internal order does not matter; never «a ПФ per operation».

**Why:** the flat ETK «простыня» doesn't map to how work is handed out; the ПФ is the unit of work, handover (boxes) and planning.
**How to apply:** design techcard/production changes around ПФ documents, not single ETK operations; reuse ETK blocks if they already equal ПФ. Related: [[module-techcards]], [[module-production]], [[vasily-code-permission]].
