---
name: module-shipping
description: "Shipping: sent vs shipped, inherited addresses, warehouse edits inline, auto-close, column words"
metadata:
  type: project
---

- Managers create shipment requests; the warehouse executes, including partial shipments.
- `shipped` = picked/packed out of ГП stock; `sent` = left the plant («Отгружена»/«Закрыта»); `before_erp` = pre-ERP
  shipments, included in accepted/shipped/sent. КБ «Отгружено» follows `sent`.
- A shipment stores effective addresses + `inherited` fields; project addressee changes update open shipments only.
  Closed/cancelled stay frozen. `PUT /shipments/{id}/head`, empty = inherit from the project card.
- Words (owner 17.11: «организация и получатель — разные вещи»): `receiver` = «Организация», `contact` = «Получатель» (the
  person), shown together in that order with Телефон, Адрес.
- Owner 12.11: the storekeeper sees ALL shipping data at once and can enter it — never hidden in «Колонки» or a read-only
  window. Lists are grouped by shipment («Отгрузка k из n», number, date, quantity in normal text). No manual «Закрыть»: a
  shipped shipment closes once № УПД, файл УПД, трек (if needed) and ship date exist; address/receiver/phone don't block.
- Owner 02.12: «who does it» on the board is a ROLE, never a person's name — each user sees their own role's actions;
  directors and the owner see both, labelled «менеджер» / «склад»; production-column cards show no deadline or
  forecast.
- Takes finished goods from [[module-production]]. Decisions: `docs/migration/RUNLOG.md`.
