---
name: crimp-contacts-protocol
description: "Owner's old crimp-contact DB protocol v5.2 (28 columns) — what to keep for terminal imports via API, what ERP does differently, field gaps vs TerminalRecord"
metadata:
  node_type: memory
  type: project
  originSessionId: 3604d195-140f-4ea7-b7bb-8743a45761a9
  modified: 2026-10-12T10:05:20.006Z
---

On 12.10.2026 the owner pasted an old agent protocol, «СИСТЕМНЫЙ ПРОТОКОЛ ИИ-АГЕНТА v5.2», for a crimp-contact database. His words: «старая разработка… может быть не правильно местами, но можно взять на разбор». Treat it as input to weigh, not as a spec.

**Keep these rules for any terminal/contact import (API `POST /api/references/import/ter`):**
- One row = one physical terminal article × base housing series. Don't create one row per pin count unless the housing series code changes.
- REEL and BAG packaging of the same terminal go in one record as two article fields, not two records.
- Null-spec: a crimp value that is not in the official crimp spec / ATS PDF stays empty. Never average, interpolate or guess.
- Sources: official maker sites only (molex.com, jst-mfg.com, te.com, hirose.com). No Mouser, Digi-Key or forums.
- Pull force is stored in N: kgf × 9.8, lbf × 4.448. Crimp heights and insulation OD are min–max ranges per AWG of that article. AWG values carry no «#».
- Material is written «Металл / Покрытие» (e.g. Brass / Gold 0,76µm).
- Applicator, pneumatics, ОТР, «с зачисткой» and mm² are filled by the technologist. An importer must not fill them; mm² is not converted from AWG.
- Exception — lugs («Наконечники», owner 16.11.2026: «сечения все есть в артикулах»): agents fill mm² from the article and
  the maker catalogue through the card-edit path (`edit_record`, old-value guard; the importer still refuses mm²). НШВ,
  НШВИ, ПМ, ТМЛ — one section, from = to; insulated ring/fork/РПИ/НКИ/НВИ — the catalogue range. Applicators stay off-limits.
  КВТ НВИ/НКИ exist in two lines (ПРОФИ, EasyFix) with different articles and specs — separate rows, never merged.
- Wire-to-wire: a female housing needs its male mate added too.

**Where ERP deliberately differs:**
- Molex articles: the protocol strips hyphens. ERP keeps the article exactly as the datasheet and the warehouse write it, and matches on a normalized key that ignores hyphens, spaces and case. Otherwise warehouse and techcard links break.
- Decimal comma: that is a display and sheet convention. Storage and the API accept both separators (`technology.py` does `replace(",", ".")`).

**Gaps vs `TerminalRecord` (`references/technology.py`, class around :199–226)** — it has article, step, strip, l_plus/l_minus, applicator, crimp_height, pull_force_min/max, awg_from/to, mm2_from/to, and (technology.py:219-226) contact gender, BAG article, material/plating and datasheet URL. Still missing or unverified (re-check the class before relying):
- insulation crimp height (queued);
- insulation OD from/to;
- max current;
- wire insertion depth (check whether l_plus/l_minus already mean this).

Related: [[module-reference-db]], [[module-techcards]].
