---
name: coax-contact-depth
description: "Coax «заглубление контакта»: body front face → contact, traced along extension lines; mm; MIL-STD-348B first"
metadata:
  type: feedback
---

«Заглубление контакта» (straight, non-angled coax connectors; shown on the ETK «Монтаж корпуса» sketch and its КОНТРОЛЬ) is
the distance from the BODY's front face to the centre contact, millimetres only (inch sheets ×25,4, marked «пересчитано из
дюймов»).

- Read the maker's «Габаритно-присоединительные размеры» drawing by tracing extension lines from the body face to the
  contact tip and summing every dimension on the path (min of mins, max of maxes). Store the formula in the source note.
- Plugs (owner 19.10): from the pin's shoulder (pin base) to REF; the nut face ≈ REF, subtract nothing.
- SMA: вилка E = 0,38…1,14; розетка 1,88…2,23 = H 1,88…1,98 + G 0,00…0,25 (MIL-STD-348B fig. 310-2).
- **MIL-STD-348B beats the maker/radiolab sheet** where it gives the interface dimension (owner 24.10).
- One-sided limits are written as such («не менее X мм», «не более», «(номинал)», owner 20.10); a gender or series with no
  usable value stays empty. SMB gender is the industry one («розетка» = jack WITH the pin).
- Ambiguous chain → don't write the value, list it for the owner.

**Why:** three times I took the wrong letters by table position or symmetry instead of following the lines.
**How to apply:** write the path «торец → … → контакт» before taking numbers. Written values live in the prod DB and the
`docs/data/` journals. Related: [[coax-data-sources]], [[prod-reference-write]].
