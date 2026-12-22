---
name: fakra-708k
description: "708К. (FAKRA/HFM) owner decisions and open items; never VSWR-checked; КБ41 stays without an ETK"
metadata:
  type: project
---

708К. = 41 КБ, Rosenberger FAKRA/HFM on RTK 031, 6 drawing groups. Drawings are in ERP (project card «КД» per КБ); maker
docs `docs/data/FAKRA 708К — *.md`.

Owner decisions:
- 16.11: cut+strip for straight and angled; cut = L from the drawing + L+ per end. L+ is the technologist's decision —
  never «align» it to the calc (the calc habitually adds +50/+60). Labels on Vell VL-S641 tape (ZCUT-RT660), optional clear
  TUT; print and TUT cut are separate ops. The label tape always lies at the printer — never a BOM/kitting row.
- 16.11 (technologist): HFM and Amphenol 2FA1 — full strip at cut, support sleeve crimped AFTER strip («сначала зачистить,
  потом фиксировать»). This deliberately OVERRIDES the maker's MA_AMV003 partial-strip order: do not
  «correct» it to the document. Not in the generator as of 16.11; verify.
- L+ in БД.КОАКС (30 / 25 mm) is an agent's estimate: refine on the first article.
- 16.11: КБ41 (harness 121501) stays WITHOUT an ETK — exclude it from regeneration, cut lists and grouping.
- 16.11: the calc sheet is never corrected; wrong calc data is corrected in ERP (project BOM) after intake.
- 17.11: clear ТУТ over tape labels — END labels (connector A/B) 35 mm, CENTRAL label (FRX serial) 55 mm.
- 19.11: **no VSWR check at all** — there are no FAKRA/HFM/Amphenol → VNA adapters. ETK «Контроль КСВН: не проверять»; a
  regeneration must keep «не проверять». Never add a VSWR check to 708К. or other FAKRA/HFM work without the owner
  confirming adapters exist. Launched tasks follow the current revision for «Контроль КСВН»; their cut recipe stays pinned.
  The generator default «Контроль КСВН: все» adds it to every coax ETK; set «не проверять».

Open (status unknown since 16.11 — verify before relying): tooling «пока не определён»; calc RTK 031 4.8 m < cut 4.855;
RTK 031 has no D3, so the generator picks the big machine by default.
Related: [[module-techcards]], [[coax-data-sources]], [[etk-auto-revisions]], [[coax-vswr-acceptance]].
