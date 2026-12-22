---
name: cut-and-marking
description: "Cut length allowance, strip, printed marks and tubes, FRX serial label, grouped cutting tasks"
metadata:
  type: project
---

## Cut lists (owner 07.12, 663К.2)
- Cut length = drawing dimension + 10 мм for EACH end going into a crimp lug/terminal or a splice/branch; an end soldered
  into a connector cup gets none. Calc lengths that differ are overridden.
- Strip: lug ends per БД.ТЕР (5–6 → 6); splice/branch 5 мм; solder cups XT30 4 мм, XT90 6 мм (my proposal, not objected to).
- Marker tube Ø is automatic: smallest in stock ≥ Ø under the mark + 0,5 (07.12 only Ø3,2 and Ø6 were left); its length is
  whatever our TP80E prints for the text, never the drawing's 15*/20*. Protective (non-printed) tubes follow the КД exactly.
- Inscriptions with separate leaders onto ONE tube = one printed tube with several lines, top to bottom as drawn.
- Mark texts exactly as on the drawing; «Зав.ном.» → `FRX.<project>.КБn.{№}`.
- The drawing wins over calc and bom (wire type, lugs, lengths, mark texts, serial only where drawn); add missing parts to
  the bom. The owner approves each КБ's cut + marking list before the ETK is built. When cutting is the goal, don't dig into crimp
  cards («дальше разберёмся»).
- **How to apply:** show per wire: drawing dimension, end types, cut length, strip. Clear covers: [[marking-cover-rule]].

## Factory serial and grouped tasks
- Coax assembly centre label = factory number `FRX.<project>.<product PN>.<serial>` (serial 1–999999 within the order),
  printed WITHOUT padding (owner 17.11): template `{№}`, not `{№:6}`. A serial template filled at print, never fixed text.
- Only cutting is grouped (owner 16.11): КБ whose cut differs only in length go into ONE cutting task with a per-КБ table;
  later stages stay per КБ, each КБ keeps its counts and stage. The grouped preparation task is ONE task (one start/submit).
- One combined label list for all КБ of the group, printed in one go by one person (17.11). `<product PN>` = the customer PN
  from the assembly name.
- Owner 20.11 (supersedes 17.11 on task shape): cutting, label printing and tube cutting must not sit in one task — group
  across КБ, split by operation/machine (exact shape to confirm with the owner).
Related: [[fakra-708k]], [[module-techcards]], [[module-production]].
