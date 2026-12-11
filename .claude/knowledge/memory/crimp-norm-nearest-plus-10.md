---
name: crimp-norm-nearest-plus-10
description: "Terminal has no crimp norm for the wire section — take the nearest section's norm +10 %, not «не задано»"
metadata:
  node_type: memory
  type: project
  originSessionId: 7f31ab91-14dd-44eb-ab82-16ba1cf98e9d
  modified: 2026-12-10T18:33:19.262Z
---

Owner, 10.12.2026, on the ETK warning «нет нормы терминала SYM-001T-P0.6 для 0,5 мм² (20 AWG)» (713К.4 КБ1; the
maker's table ends at 22 AWG): «в таких случаях берём от ближайшего +10% где-то».

**Why:** the shop does crimp wires outside the maker's range; an ETK with «высота обжима не задано» gives the
operator nothing to set up and check against.

**How to apply:** when a terminal has no crimp norm for the wire's section, the ETK takes the norm of the nearest
section in the terminal's table and adds about 10 %, and says in the card that the value is calculated (outside the
maker's range), to be confirmed on trial samples. Never write the calculated value into the maker's table in БД.ТЕР
([[maker-docs-over-shop-values]]). Pull-off force is NOT scaled (owner, same day: «отрыв вообще можно смотреть как у других JST, потому что отрыв так-то
фиксированный на сечение»): take the value other terminals of the same maker carry for that section (my choice: the most
frequent one; no data for the maker → the most frequent across makers). My interpretation, not confirmed: +10 % applies to the
conductor crimp height for a wire thicker than the range; the direction for a thinner wire was not stated. Example: SYM-001T-P0.6, 22 AWG 0,90–1,00 мм → 20 AWG
≈ 0,99–1,10 мм, pull-off 63,7 Н (JST terminals at 20 AWG in БД.ТЕР: 63,7 ×8, 60 ×4). Related: [[crimp-contacts-protocol]], [[713k4-accepted-deviations]].
