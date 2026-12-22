---
name: hookup-wire-suppliers
description: "Монтажные провода are supplied from Снабкабель and Паритет; what each sells; one row per colour"
metadata:
  type: project
---

Owner 19.10.2026: «основа это снабкабель паритет» — the supply columns of «Монтажные провода» take the cheaper of
Снабкабель (snabcable.ru) and Паритет (paritet.su).

- Снабкабель: МГТФ, МГШВ, МК 26-13, МС 15-11, МС 16-13, НВ (НВ-4 = «4 600»), ПВАМ, ПГВА, ПВ-3/ПуГВ, ПуГВнг(А)-LS, also
  МС 26-13, МПО, МЛТП, БПВЛ, МПО 33-11. One page per series with a price table (row per size × colour, price = оптовая при
  1000 м с НДС, no articles); pages fetch with curl.
- Паритет: НВМ (one article per colour, price per km with VAT) and silicone «ПарСил МПРТ-180» (0,25–6 мм²).
- Sold by neither: UL series, МНВ-4, НВМ ≥ 1,0.
- Strands: Чувашкабель catalogue (МГТФ, МГШВ, МК 26-13); no maker gives them for НВ-4, ПВАМ, ПГВА, ПуГВ, МС.
- **Each colour is its own table ROW** (owner 20.10), key = mark + colour; not a list inside a cell.
Related: [[module-reference-db]], [[prod-reference-write]].
