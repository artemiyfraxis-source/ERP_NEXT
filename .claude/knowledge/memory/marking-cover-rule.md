---
name: marking-cover-rule
description: Owner 20.11 — printed tape or tube marks may get a clear heat-shrink cover = label length from the printer + 10 мм; heat-shrink tubes are cut on a machine
metadata:
  node_type: memory
  type: project
  originSessionId: 897930ed-5259-4948-8aa2-adab81111703
  modified: 2026-12-01T07:52:12.302Z
---

- Printed marks (Supvan TP80E: tape 6/9/12 мм AND printed marker tube Ø 2,4–8) have an option «покрыть прозрачной трубкой» (owner 20.11: «бывает поверх трубки и поверх ленты»). The cover length is computed
  automatically: printed label length (from the printer job/template) + 10 мм. Ø follows the wire.
- Heat-shrink tube pieces («нарезка трубок», e.g. protective ТУТ 35/55 мм) are cut on a machine, never «by hand» — bind
  the operation to that machine.
- Owner 20.11 was irritated by asking these («что за тупые вопросы»): shop-practice defaults like these are decided by
  the agent, not asked.

- The cover is OFF unless the КД or the owner asks for it — never assume it. 01.12 the owner: 831К. has a printed
  marker tube with NO clear cover («с чего ты взял что там трубка»); planning a clear tube for it was a mistake.

**Why:** owner's rule for the generator/ETK split per operation (TASKS «20.11 NEXT»).
**How to apply:** generator emits the cover piece + its cut/shrink steps when the option is on; ask only about things the
shop data can't settle. Related: [[factory-serial-and-grouped-tasks]], [[shrink-default-kvt]].
