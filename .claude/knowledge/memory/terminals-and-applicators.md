---
name: terminals-and-applicators
description: "БД.ТЕР contacts and applicators: import rules, M/A/S codes, series union; agents never write applicators"
metadata:
  type: feedback
---

## Applicators (owner 29.10)
- Three kinds, by letter: M = ОТП format (pre-stripped wires only), A = automatic machines, S = crimps unstripped wires.
  Never matrices («Матрицы», ОСН./КВТ die sets) or hand tools — those have no БД.ТЕР code.
- Every M/A/S code of БД.ТЕР «Аппликатор» is one record of type «Аппликаторы» with the code in «Код в базе терминалов».
- **Agents never create or write applicator records or codes** (owner 11.11: «этого аппликатора нет у нас»; from 12.11 he
  does applicator edits himself until he says otherwise).
- One series (manufacturer + «Серия») shares all its A* codes (owner 16.10): union to every contact; an empty cell takes the
  series value when the others agree. S* and M* follow the wire range — never merge. Script `docs/data` «Терминалы —
  аппликаторы по серии 16.10 запись в прод.py»: after the 12.11 rule run it dry only and give the owner the list.
  Run it (dry) after any terminal load or new contact in a series.

## Importing contacts (`POST /api/references/import/ter`; owner's old protocol v5.2 — input to weigh)
- One row = one physical terminal article × base housing series (not per pin count, unless the series code changes).
- REEL and BAG of one terminal = one record with two article fields.
- A crimp value not in the official crimp spec / ATS stays empty: never average, interpolate or guess.
- Official maker sites only (molex.com, jst-mfg.com, te.com, hirose.com); no Mouser, Digi-Key or forums.
- Pull force stored in N (kgf × 9.8, lbf × 4.448); crimp height and insulation OD are min–max per AWG; AWG without «#».
- Material «Металл / Покрытие».
- Applicator, pneumatics, ОТР, «с зачисткой» and mm² are the technologist's; an importer never fills them, mm² is not
  converted from AWG. Exception — lugs (owner 16.11: «сечения все есть в артикулах»): agents fill mm² from article and
  maker catalogue through `edit_record` (old-value guard). НШВ, НШВИ, ПМ, ТМЛ: one section, from = to; insulated
  ring/fork, РПИ, НКИ, НВИ: the catalogue range. КВТ НВИ/НКИ ПРОФИ and EasyFix are separate rows.
- A female housing on a wire-to-wire link needs its male mate added too.

## Where ERP differs
- Molex articles keep their hyphens as the datasheet and warehouse write them; matching ignores hyphens, spaces and case.
- Both decimal separators are accepted.
- `TerminalRecord` (`references/technology.py`) carries BAG article, gender, insulation crimp height and OD, material, max
  current and datasheet (checked 22.12); wire insertion depth has no field (check whether l_plus/l_minus already mean it).
Related: [[module-reference-db]], [[module-techcards]], [[prod-reference-write]].
