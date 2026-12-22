---
name: supplymap-parity
description: "Deliberate legacy differences, box-number ranges and out-of-scope blocks"
metadata:
  type: feedback
---

SUPPLYMAP is legacy; current behavior comes from ERP code, data and owner decisions.

- Deliberate differences: FIFO by ПТ number; УПД upload limit 20 MB; invoice text-layer parsing; supplier return is
  distinct from return to stock; defects keep nature + description.
- Procurement: «В закупку» assigns «В работе» to the actor, grouped by supplier with one request per group; invoice and
  «Оплачено» once per PO, «Цена факт» per line.
- Out of scope: legacy commercial «Проекты» and «Расчёт и КП» belong to another block and programmer.
- Box numbers: ERP 000001–099999, legacy 100001+ (Луна in both).
- Owner 19.10: no SUPPLYMAP techcard imports or new legacy-specific techcard branches.
