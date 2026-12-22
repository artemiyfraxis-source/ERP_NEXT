---
name: module-reference-db
description: "«База данных»: own table per tab, one list layout, junk columns, one article per row, naming rules"
metadata:
  type: project
---

- «База данных» replaces «Справочник» and «Шаблоны техкарт». Tab groups (owner 04.10): Техкарты · Разъёмы и контакты ·
  Кабели и провода · Материалы · Соответствия; every chip has a count.
- Coax: cable diameters D1–D3 belong to the cable, connectors show lengths only.
- One-off mirror dump tabs are gone from the UI; rows stay in the DB (ETK generator and warehouse read them).
- **Every tab is its own STORAGE table** (owner 28–29.10: «каждая вкладка в БД — это отдельная таблица»): own columns, own
  «+ Столбец» / «Удалить»; never two tabs in one table split by a kind flag. A new tab gets its column machinery at once.
- Lugs and each cable kind have own bases (`0165_split_lug_cable_tabs`: `lug`, `cab_coax`, `cab_multi`, `cab_lan`;
  mounting wires stay `prov`); `ter_kind` / `cable_kind` are gone. External readers use `TERMINAL_TABS` and `CABLE_TABS`,
  ordered by `(sort_key, id)` to preserve ETK stamps. Cable mark names are link keys for БД.КОАКС — never rename them.
- **One list layout** (owner 25.10, all tabs except Техкарты: Операции, Оборудование): toolbar (search, «Сортировка: …»,
  + Столбец / + Запись / Колонки / Excel), quick-filter chips, a block per group (heading + count + own table), rows
  «размер, затем наименование», same footer.
- **Junk columns** (owner 23.10): a column filled in ≤ ~5 % of the list is removed from it (values may stay in JSON); so
  are constant columns and legacy duplicates. Before removing a constant or legacy-duplicate column, copy what the
  structured field lacks. Supply columns (Поставщик, Артикул поставщика, Ссылка, Цена, Дата цены) stay —
  unless the owner unchecked them (25.10: «всё, что без галочки, удаляй»). Order: идентификация → конструкция → электрика →
  механика и условия → поставка → служебное; custom columns go into their group. Check fill % after any import.
- **One article per row, cheapest seller** (owner 19.10): offers with the same materials merge into one row, different
  materials → separate rows; never glue articles or sellers into one cell. The coax cable card is a modal window with all
  data by sections; the table shows key columns only. Never make a variant an alias of the family card.
- **Connector halves:** вилка = pins, розетка = sockets in every series, whatever the maker's plug/receptacle says. The word
  comes from `connector_housings.MATING` via `gender_title` / `GENDER_WORD`; unknown contacts → leave the name; don't
  rename articles.
- **Equipment names** (owner 17.11): say what the machine is, found by looking the article up; no shop slang («большой»),
  no seller's size range. «Автомат» = full cycle alone, «Полуавтомат» = operator loads each piece (ГОСТ 23004-78), pattern
  «<Автомат|Полуавтомат|Станок> для <операций>». Same-type machines may share a name, the article
  tells them apart; operations are named per ГОСТ 23587/23585. Rename via `edit_record` with old-value guard and journal. ОБ.036 open.
- Used by [[module-techcards]], [[module-warehouse]]. Related: [[prod-reference-write]], [[hookup-wire-suppliers]].
