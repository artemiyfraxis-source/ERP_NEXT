"""«Справочник: добавление (без переименования и удаления)» — the setup technician's right (owner 20.11.2026, Слава).

`erprefadd` on edit lets a person add «Справочник» rows (create, duplicate, a stock article made into a row, size rows,
crimp links) and change the cells of existing rows — except the cells that name the row: its name, article and key
(`IDENTITY_FIELDS`). Deleting rows or links, adding / removing columns, the shared column sets and the file / API
imports stay with «Справочник» on edit (`references_edit_principal`, unchanged). An API token with `refs:write` keeps
what it had: it passes the add gate and is never limited by the identity rule.

The routes take `references_add_principal`; the ones that change an existing row call `refuse_renames` /
`refuse_gauge_renames` before the write. A cell «touches» the identity only when its value really changes: the same
value sent again is no rename."""

from __future__ import annotations

from collections.abc import Iterable

from fastapi import HTTPException

from app.shared.http_auth import Principal, require_section, section_allowed

from .cable_structure import WireGauge, section_key
from .domain import ReferenceValidationError, TechOperationRecord
from .technology import schema_columns

RENAME_REFUSED = "Переименовывать записи справочника может только редактор справочника"

# The cells that name a «Справочник» row, whatever its base — one list (owner 20.11.2026: «добавлять, но не
# переименовывать»). Besides these, a row's natural key of the import (`importers.TECH_TABLES[...].key_fields`: БД.ПРОВ
# «Марка» + «Цвет», БД.КОАКС article + wire, …), the sheet column a schema key below is read from (terArticle ←
# «Артикул контакта (REEL)», opName ← «Название») and a cell that holds the row's display text are identity too.
IDENTITY_FIELDS = frozenset({
    # names: БД.МАТ / Оболочки / Термоусадка / БД.ОБ (the sheet header really says «Наменование»), БД.ПРОВ mark,
    # БД.ОБ «Для базы» (its display name), БД.ОП operation name
    "Наименование", "Наменование", "Марка", "Для базы", "opName",
    # articles: БД.ОБ / СИ «Артикул», the supplier's article (БД.ПРОВ, БД.КОАКС), contact REEL / BAG, coax connector
    "Артикул", "Артикул поставщика", "terArticle", "terArticleBag", "coaxArticle",
    # keys and codes: БД.ОП number, БД.ОБ inventory number, the applicator's code in the terminal base
    "opNumber", "Инв. номер", "Код в базе терминалов",
    # «Сечения AWG ↔ мм²» rows (PUT /wire-gauges/{id}): the size is the row itself
    "awg", "section_mm2",
})

references_add_principal = require_section(
    ("erpref", "erprefadd"), "edit", detail="Раздел «Справочник» открыт вам только на просмотр.",
    scopes=("refs:write",),
)


def may_rename(principal: Principal) -> bool:
    """«Справочник» on edit (or a full level) — every cell; a `refs:write` token kept its full row edits."""
    return principal.service or section_allowed(principal, ("erpref",), "edit")


def _same(left: object, right: object) -> bool:
    return str(left or "").strip() == str(right or "").strip()


def record_identity(record: TechOperationRecord) -> frozenset[str]:
    """The identity cells of one row (see IDENTITY_FIELDS)."""
    from .importers import TECH_TABLES  # the import's natural keys; importers imports the application module

    keys = {name for spec in TECH_TABLES.values() if spec.tab == record.tab for name in spec.key_fields}
    names = IDENTITY_FIELDS | keys
    columns = {column for key, column in schema_columns(record.tab.value, record.fields).items() if key in names}
    display = str(record.display_text or "").strip()
    shown = {field for field, value in record.fields.items() if display and _same(value, display)}
    return frozenset(names | columns | shown)


def refuse_renames(principal: Principal, record: TechOperationRecord | None, edits: Iterable[tuple[str, str]]) -> None:
    """403 when a person without «Справочник» edit changes an identity cell of `record`; `edits` — (field, new value).
    A missing record passes: the write itself answers 404."""
    if record is None or may_rename(principal):
        return
    identity = record_identity(record)
    touched = sorted({field for field, value in edits
                      if field in identity and not _same(record.fields.get(field, ""), value)})
    if touched:
        raise HTTPException(status_code=403, detail=f"{RENAME_REFUSED}: {', '.join(touched)}")


def refuse_gauge_renames(principal: Principal, before: WireGauge | None, awg: str, section_mm2: str) -> None:
    """A size row keeps its AWG and section for a person without «Справочник» edit; Ø жилы is theirs to fill."""
    if before is None or may_rename(principal):
        return
    try:
        after = WireGauge.create(awg=awg, section_mm2=section_mm2, id=before.id, position=before.position)
    except ReferenceValidationError:
        return  # the save answers 422 with its own words
    touched = [name for name, same in (("awg", after.awg == before.awg),
                                       ("section_mm2", section_key(after.section_mm2) == section_key(before.section_mm2)))
               if not same]
    if touched:
        raise HTTPException(status_code=403, detail=f"{RENAME_REFUSED}: {', '.join(touched)}")
