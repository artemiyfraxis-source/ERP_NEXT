---
name: vswr-norm-rounding
description: "Owner 01.12 — a computed VSWR norm is rounded to the NEAREST 0,05 (1,44 → 1,45; 1,96 → 1,95); never print arbitrary digits"
metadata:
  node_type: memory
  type: feedback
  originSessionId: 897930ed-5259-4948-8aa2-adab81111703
  modified: 2026-12-01T17:59:23.140Z
---

A VSWR acceptance norm computed «по комплектующим» is written and applied rounded to the NEAREST 0,05
(1,44 → 1,45, 1,42 → 1,40, 1,96 → 1,95; half-way 1,425 → 1,45). A customer/КД norm is kept exactly as written.

**Why:** owner 01.12.2026: «не принято писать 1,44, нужно округлять до 1,45», then «не обязательно вверх, 1,96 можно
и вниз» — industry practice of round limit values.
**How to apply:** in the norm calculator (ETK, VNA bench, passport all use the rounded value); СТО ФРАК-002 §13.2.
Related: [[coax-vswr-acceptance]].
