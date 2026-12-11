---
name: cut-length-allowance
description: Owner 07.12 — wire cut length = drawing dim + 10 мм per lug or splice end, solder-cup ends +0; mark tubes 6/3, protective tubes per КД
metadata:
  type: feedback
---

Owner 07.12.2026, reviewing 663К.2 КБ1 cut lists one by one:
- Cut length = drawing dimension + 10 мм for EACH end that goes into a crimp lug/terminal or into a splice/branch
  («ответвление пайкой»); an end soldered into a connector cup gets no allowance (the drawing dimension already runs to
  the solder point). Calc lengths that differ are overridden.
- Strip: lug ends per БД.ТЕР (5–6 → set 6); splice/branch end 5 мм; solder cups XT30 4 мм, XT90 6 мм (my proposal, not
  objected to).
- Printed marks: marker tube size is automatic by Ø (smallest ≥ Ø under the mark + 0,5) from what is in stock — on
  07.12 only Ø3,2 and Ø6 were left; length = automatic, whatever our TP80E printer prints for the text — never the
  drawing's 15*/20*, never a fixed number («длина маркировок авто будет как наш принтер напечатает»). Protective
  (non-printed) tubes follow the КД exactly.
- Several inscriptions drawn with separate leaders onto ONE tube = one printed tube with several lines, in the
  drawing's top-to-bottom order (owner 07.12: splitting them onto separate tubes was a defect).
- Mark texts exactly as on the drawing (even when they look inconsistent); «Зав.ном.» → `FRX.<project>.КБn.{№}`.
- The drawing wins 100% over calc and bom (wire type, lugs, lengths, mark texts, serial only where drawn); add
  missing drawing parts to the bom. Don't dig into crimp cards etc. when cutting is the goal («дальше разберёмся»).
- Process: the owner approves each КБ's cut + marking list before the ETK is built («через меня по одной»).

**Why:** the owner checks preparation (cutting, tube printing) per assembly before launching tasks.
**How to apply:** build cut lists with this rule and show per wire: drawing dim, end types, cut length, strip.
Related: [[marking-cover-rule]], [[factory-serial-and-grouped-tasks]], [[module-techcards]].
