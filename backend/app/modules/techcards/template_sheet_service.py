"""Сценарии шаблонов-листов БД.ТК: каталог, черновик, правка, сохранение, отмена, удаление.

Порт SUPPLYMAP ErpTechmap.gs portalTcTplList/Draft/Save/DropDraft/Delete → TcTemplates.gs
tcTemplateCatalogForPortal, tcTemplateOpenDraft, tcTemplateNewDraft, tcTemplateSaveFromDraft,
tcTemplateDropDraft, deleteTemplate. Лист-черновик Google Sheets здесь — запись с сеткой значений.

Правки не теряются (обход 08.12.2026, TCT-1):
- лист открывается таким, какой он действует, — вместе с правкой из карточки операции (`sheet_in_effect`); сохранение
  листа заменяет эту правку содержимым листа, а не прячется под ней;
- ✏️ у листа с открытым черновиком открывает этот черновик, а не пересоздаёт его;
- черновик, открытый до чужой правки шаблона, не сохраняется поверх неё (409, черновик остаётся);
- шаблон, по которому собраны ЭТК, не удаляется (409 со списком карточек); удаление черновика и шаблона — в журнале.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
from typing import Any, Callable, Mapping, Sequence
from uuid import UUID, uuid4

from app.shared.events import AuditEvent
from app.shared.identity import Actor

from .operation_cards import (
    SPECIAL_CODES,
    TOOL_COLUMNS,
    OperationCardTemplate,
    OperationRecordEdit,
    parse_operation_template,
)
from .project_cards import TechcardValidationError
from .template_sheets import (
    DRAFT_PREFIX,
    TemplateDraft,
    TemplateDraftConflict,
    TemplateSheetNotFound,
    captured_block,
    draft_name,
    make_template_id,
    new_draft_title,
    normalize_grid,
    normalize_text,
    size_label,
)

LIBRARY_AGGREGATE = UUID("00000000-0000-0000-0000-000000000018")
# Сколько ЭТК назвать в отказе удалить шаблон; остальные — числом.
USAGE_NAMED = 5

_SAFETY_CELL = re.compile(r"^ВАЖНО!\s*ТРЕБОВАНИЕ БЕЗОПАСНОСТИ", re.IGNORECASE)
_DEFECTS_CELL = re.compile(r"^ТИПОВЫЕ ДЕФЕКТЫ", re.IGNORECASE)
# Где на бланке ЭТК стоят требование безопасности и дефекты, если в листе их ещё нет (шаблоны БД.ТК).
_SAFETY_AT, _DEFECTS_AT, _REVISION_AT = (1, 7), (5, 7), (2, 5)
_STEP_KINDS = ("Операция", "Контроль")
_STEP_COLUMNS = {"kind": 0, "number": 1, "text": 2, "tolerance": 6}
# Порядок разделов оснастки на бланке и шапки их таблиц (как в листах БД.ТК).
_TOOL_ORDER = ("Инструмент", "Матрицы", "Оснастка", "Оборудование", "Расходники")
_TOOL_HEAD = ("", "№ ", "Наименование ", "", "", "", "№ Инв.")
_TOOL_HEADERS = {
    "Инструмент": _TOOL_HEAD, "Матрицы": _TOOL_HEAD, "Оснастка": _TOOL_HEAD,
    "Оборудование": ("", "№ ", "Наименование ", "", "", "№ Инв.", "№ Прог."),
    "Расходники": ("", "№ ", "Наименование ", "Параметры", "Норма", "Факт", "Ед.изм."),
}


def draft_result(draft: TemplateDraft, *, with_rows: bool = False, stale: bool = False) -> dict[str, Any]:
    result: dict[str, Any] = {
        "id": str(draft.id),
        "draftSheet": draft.name,
        "existingTemplateId": draft.existing_template_id,
        "title": draft.title,
        "category": draft.category,
        "description": draft.description,
        "createdAt": draft.created_at.isoformat(),
        "createdBy": draft.created_by,
        "updatedAt": draft.updated_at.isoformat(),
        # Шаблон изменили после того, как открыли черновик: сохранить его поверх нельзя (409).
        "stale": stale,
    }
    if with_rows:
        result["rows"] = [list(row) for row in draft.rows]
        result["images"] = [dict(image) for image in draft.images]
    return result


def _later(left: datetime, right: datetime) -> bool:
    if (left.tzinfo is None) != (right.tzinfo is None):
        left, right = left.replace(tzinfo=None), right.replace(tzinfo=None)
    return left > right


def last_change(row: Any) -> tuple[datetime, str]:
    """Когда и кем шаблон менялся в последний раз: загрузка библиотеки, сохранение листа или правка карточки."""
    when, who = row.imported_at, ""
    for at, by in ((row.saved_at, row.saved_by), (row.edited_at, row.edited_by)):
        if at is not None and not _later(when, at):
            when, who = at, by or ""
    return when, who


def _changed_since(row: Any, draft: TemplateDraft) -> bool:
    return _later(last_change(row)[0], draft.created_at)


# Время ERP — московское; SQLite отдаёт его без пояса, PostgreSQL и ответы API — с поясом.
MOSCOW = timezone(timedelta(hours=3))


def _instant(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=MOSCOW)


def sheet_fingerprint(row: Any) -> str:
    """Отпечаток шаблона, каким его открывает черновик: сетка листа, правка из карточки, заголовок, раздел, описание и
    картинки. Черновик хранит отпечаток своего открытия; другой отпечаток при сохранении — шаблон изменили после."""
    content = {"title": row.title, "category": row.category, "description": row.description or "",
               "raw_rows": row.raw_rows, "images": row.images or [], "edited": row.edited}
    text = json.dumps(content, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def draft_problem(row: Any, draft: TemplateDraft) -> str | None:
    """Почему черновик нельзя сохранить в шаблон `row` (None — можно). Черновик, открытый этим экраном, несёт отпечаток
    шаблона (`base_version`): другой отпечаток — шаблон изменили после открытия. Черновик без отпечатка (новый шаблон с
    тем же названием или открытый старым экраном — из листа без правки из карточки) не сохраняется поверх шаблона с
    правкой из карточки: правка молча откатилась бы. Без правки из карточки — сверка по отметкам времени."""
    when, who = last_change(row)
    by = f", {who}" if who else ""
    changed = (f"Шаблон «{row.title}» изменили после того, как открыли черновик ({when:%d.%m.%Y %H:%M}{by}): черновик "
               "не может быть сохранён — он затёр бы ту правку. Откройте лист заново; этот черновик остаётся для сверки.")
    if draft.base_version and draft.existing_template_id == row.id:
        return None if sheet_fingerprint(row) == draft.base_version else changed
    if row.edited and row.edited_at is not None:
        edited = f"{row.edited_at:%d.%m.%Y %H:%M}{', ' + row.edited_by if row.edited_by else ''}"
        if not draft.existing_template_id:
            return (f"Шаблон «{row.title}» правили в карточке операции ({edited}) — новый черновик с тем же названием "
                    "стёр бы эту правку. Сохраните его под другим названием или откройте лист через ✏️.")
        return (f"Черновик шаблона «{row.title}» открыт без правки из карточки операции ({edited}) — его сохранение "
                "стёрло бы её. Откройте лист заново: он откроется вместе с правкой; этот черновик остаётся для сверки.")
    return changed if _changed_since(row, draft) else None


def renamed_title(title: str, code: str, name: str) -> str:
    """Заголовок листа «КОД | Наименование» после переименования операции. Особый заголовок (его код не префикс —
    SPECIAL_CODES) и заголовок с чужим кодом не трогаются: код операции читается из заголовка."""
    clean = normalize_text(title)
    name = normalize_text(name)
    if not name or clean in SPECIAL_CODES or clean.split(" | ", 1)[0].strip() != code:
        return clean
    return f"{code} | {name}"


class _Unfit(ValueError):
    """Правку карточки нельзя показать в сетке этого листа без потерь."""


def _cell(grid: list[list[str]], row: int, column: int) -> str:
    return grid[row][column].strip() if row < len(grid) and column < len(grid[row]) else ""


def _put(grid: list[list[str]], row: int, column: int, value: str) -> None:
    while len(grid) <= row:
        grid.append([])
    while len(grid[row]) <= column:
        grid[row].append("")
    grid[row][column] = value


def _find(grid: list[list[str]], pattern: re.Pattern[str]) -> tuple[int, int] | None:
    for row_index, row in enumerate(grid):
        for column in range(len(row)):
            if pattern.match(_cell(grid, row_index, column)):
                return row_index, column
    return None


def _put_text(grid: list[list[str]], pattern: re.Pattern[str], at: tuple[int, int], value: str) -> None:
    """Ячейка требования безопасности / дефектов: там, где она в листе; нет — на её место на бланке, если оно свободно."""
    found = _find(grid, pattern)
    if found is None:
        if not value:
            return
        if _cell(grid, *at):
            raise _Unfit("нет места для текста")
        found = at
    _put(grid, *found, value)


def _block(grid: list[list[str]], labels: Sequence[str]) -> list[int]:
    """Строки раздела подряд; пустые строки между ними входят в раздел, любая другая — лист не того вида."""
    indices = [index for index in range(len(grid)) if _cell(grid, index, 0) in labels]
    if not indices:
        return []
    span = list(range(indices[0], indices[-1] + 1))
    if any(index not in indices and any(str(cell).strip() for cell in grid[index]) for index in span):
        raise _Unfit("строки раздела идут не подряд")
    return span


def _head_above(grid: list[list[str]], index: int) -> int:
    """Строка-шапка таблицы («№ | Наименование …») над первой строкой раздела — вставка идёт перед ней."""
    return index - 1 if index > 0 and _cell(grid, index - 1, 1).startswith("№") else index


def _row(original: list[str] | None, label: str, values: dict[int, str]) -> list[str]:
    row = list(original) if original is not None else [""] * 7
    for column, value in {0: label, **values}.items():
        while len(row) <= column:
            row.append("")
        row[column] = value
    return row


def _replace(grid: list[list[str]], images: list[dict], start: int, old: int, rows: list[list[str]]) -> None:
    grid[start:start + old] = rows
    delta = len(rows) - old
    if delta:
        for image in images:
            if int(image.get("row") or 0) >= start + old:
                image["row"] = int(image.get("row") or 0) + delta


def _tool_anchor(grid: list[list[str]], section: str) -> int:
    """Куда вставить раздел оснастки, которого в листе ещё нет: перед следующим по бланку разделом, иначе перед
    полуфабрикатом-входом, иначе перед ходом операции."""
    steps = _block(grid, _STEP_KINDS)
    later = _TOOL_ORDER[_TOOL_ORDER.index(section) + 1:]
    for other in later:
        found = _block(grid, (other,))
        if found:
            return _head_above(grid, found[0])
    inputs = [index for index in range(len(grid)) if _cell(grid, index, 0) == "Полуфабрикат"
              and (not steps or index < steps[0])]
    if inputs:
        return _head_above(grid, inputs[0])
    if steps:
        return _head_above(grid, steps[0])
    raise _Unfit("в листе нет места для оснастки")


def _comparable(card: OperationCardTemplate) -> tuple:
    return (card.code, card.name, card.designation, card.revision, card.safety, card.defects, card.steps, card.tooling)


def sheet_in_effect(row: Any) -> tuple[str, list[list[str]], list[dict]]:
    """Заголовок, сетка и картинки листа такими, какими шаблон действует: правка из карточки операции (БД.ОП-ТК
    «ИЗМЕНЕНО») переносится в ячейки — название в заголовок, ревизия, требование безопасности, дефекты, оснастка по
    разделам и ход операции. Перенос проверяется разбором: сетка должна читаться ровно как действующая карточка;
    иначе — 409 (лист не открывается, а не показывает устаревшее)."""
    grid = [["" if cell is None else str(cell) for cell in item] for item in row.raw_rows]
    images = [dict(image) for image in row.images or []]
    if not (row.edited and row.edited_at is not None):
        return row.title, grid, images
    edit = OperationRecordEdit.from_json(row.edited)
    base = parse_operation_template(source_id=row.id, title=row.title, category=row.category, rows=row.raw_rows)
    expected = base.with_edit(edit, changed_at=row.edited_at, changed_by=row.edited_by or "")
    title = renamed_title(row.title, row.code, edit.name)
    try:
        if grid and grid[0] and grid[0][0].strip() == row.title.strip():
            grid[0][0] = title
        if edit.revision != base.revision:
            _put(grid, *_REVISION_AT, edit.revision or "‹рев.›")
        _put_text(grid, _SAFETY_CELL, _SAFETY_AT, edit.safety)
        _put_text(grid, _DEFECTS_CELL, _DEFECTS_AT, edit.defects)
        for section in _TOOL_ORDER:
            tools = [tool for tool in edit.tooling if tool.section == section]
            found = _block(grid, (section,))
            original = [grid[index] for index in found]
            label = original[0][0] if original else section
            rows = [_row(original[index] if index < len(original) else None, label, {
                column: str(getattr(tool, key)) for key, column in TOOL_COLUMNS[section].items()
            }) for index, tool in enumerate(tools)]
            if found:
                _replace(grid, images, found[0], len(found), rows)
            elif rows:
                _replace(grid, images, _tool_anchor(grid, section), 0, [list(_TOOL_HEADERS[section]), *rows])
        found = _block(grid, _STEP_KINDS)
        if not found:
            raise _Unfit("в листе нет хода операции")
        original = [grid[index] for index in found]
        steps = [_row(original[index] if index < len(original) else None, step.kind, {
            column: str(getattr(step, key)) for key, column in _STEP_COLUMNS.items() if key != "kind"
        }) for index, step in enumerate(edit.steps)]
        _replace(grid, images, found[0], len(found), steps)
        shown = parse_operation_template(source_id=row.id, title=title, category=row.category, rows=grid)
    except ValueError as error:
        raise _unfit_conflict(row) from error
    if _comparable(shown) != _comparable(expected):
        raise _unfit_conflict(row)
    return title, grid, images


def _unfit_conflict(row: Any) -> TemplateDraftConflict:
    when = row.edited_at.strftime("%d.%m.%Y %H:%M") if row.edited_at else ""
    who = f", {row.edited_by}" if row.edited_by else ""
    return TemplateDraftConflict(
        f"Операцию «{row.title}» правили в карточке ({when}{who}), и эту правку не удаётся показать в листе без потерь. "
        "Лист не открыт, чтобы правка не пропала: правьте операцию в её карточке.")


def template_sheet_catalog(uow) -> dict[str, Any]:
    """tcTemplateCatalogForPortal: список шаблонов + открытые черновики. «Обновлён» — последняя правка шаблона,
    листом или в карточке операции."""
    with uow:
        rows = uow.operation_cards.sheets()
        drafts = uow.operation_cards.drafts()
        by_id = {row.id: row for row in rows}
        listed = []
        for row in rows:
            when, who = last_change(row)
            listed.append({
                "id": row.id,
                "title": row.title,
                "category": row.category or "",
                "description": row.description or "",
                "size": size_label(row.raw_rows),
                "updatedAt": when.isoformat(),
                "savedBy": who,
            })
        return {
            "list": listed,
            "drafts": [draft_result(draft, stale=_draft_stale(draft, by_id)) for draft in drafts],
        }


def _draft_stale(draft: TemplateDraft, by_id: dict[str, Any]) -> bool:
    row = by_id.get(draft.existing_template_id) if draft.existing_template_id else None
    return row is not None and draft_problem(row, draft) is not None


def open_template_draft(
    uow, *, template_id: str, title: str, actor: Actor, now: datetime,
) -> tuple[TemplateDraft, bool, bool]:
    """templateId задан → черновик правки существующего шаблона: уже открытый черновик этого шаблона открывается
    как есть (его правки не стираются), иначе новый — из листа, каким он действует (`sheet_in_effect`); без
    templateId — новый пустой черновик с названием title (занятое название — ошибка).
    Returns (draft, reopened, stale)."""
    template_id = normalize_text(template_id)
    with uow:
        repo = uow.operation_cards
        if template_id:
            row = repo.sheet(template_id)
            if row is None:
                raise TemplateSheetNotFound(f'Шаблон "{template_id}" не найден.')
            old = repo.draft_for_template(row.id)
            if old is not None:
                return old, True, draft_problem(row, old) is not None
            sheet_title, rows, images = sheet_in_effect(row)
            name = draft_name(sheet_title)
            if repo.draft_by_name(name) is not None:
                raise TemplateDraftConflict(
                    f"Черновик «{sheet_title}» уже открыт как новый шаблон — заверши или удали его.")
            draft = TemplateDraft(
                id=uuid4(), name=name, existing_template_id=row.id, title=sheet_title,
                category=row.category or "", description=row.description or "",
                rows=tuple(tuple(cell for cell in item) for item in rows),
                images=tuple(images),
                created_at=now, created_by=actor.name, updated_at=now, base_version=sheet_fingerprint(row),
            )
        else:
            clean = new_draft_title(title, now)
            name = draft_name(clean)
            if repo.draft_by_name(name) is not None:
                raise TemplateDraftConflict(f"Черновик «{clean}» уже открыт — заверши или удали его.")
            draft = TemplateDraft(
                id=uuid4(), name=name, existing_template_id="", title=clean, category="", description="",
                rows=(), images=(), created_at=now, created_by=actor.name, updated_at=now,
            )
        repo.put_draft(draft)
        uow.commit()
        return draft, False, False


def get_template_draft(uow, draft_id: UUID) -> tuple[TemplateDraft, bool]:
    """Черновик и признак «шаблон изменили после его открытия»."""
    with uow:
        draft = uow.operation_cards.draft(draft_id)
        if draft is None:
            raise TemplateSheetNotFound("Черновик не найден (уже сохранён или удалён?).")
        row = uow.operation_cards.sheet(draft.existing_template_id) if draft.existing_template_id else None
        return draft, row is not None and draft_problem(row, draft) is not None


def edit_template_draft(
    uow, draft_id: UUID, *, rows: Sequence[Sequence[Any]], now: datetime, base_updated_at: str | None = None,
) -> TemplateDraft:
    """Правка сетки черновика — то, что в SUPPLYMAP инженер делает в листе «Черновик — …». `base_updated_at` —
    «Изменён» черновика, который правили на экране (обязателен): черновик с тех пор сохранили из другого окна — 409,
    сетка не затирается. Сверка и запись идут под блокировкой строки черновика (`for_update`): две записи с одной
    отметкой не проходят обе."""
    if not normalize_text(base_updated_at):
        raise TechcardValidationError(
            "Сетка не записана: не передано, с какой записи черновика начата правка. Обновите страницу и откройте "
            "черновик заново.")
    try:
        grid = normalize_grid(rows)
    except ValueError as error:
        raise TechcardValidationError(str(error)) from error
    with uow:
        draft = uow.operation_cards.draft(draft_id, for_update=True)
        if draft is None:
            raise TemplateSheetNotFound("Черновик не найден (уже сохранён или удалён?).")
        if _instant(_parsed_time(base_updated_at)) != _instant(draft.updated_at):
            raise TemplateDraftConflict(
                "Черновик сохранили из другого окна после того, как вы его открыли. Ваша сетка не записана — "
                "откройте черновик заново и перенесите правку.")
        # The template changed since the draft was opened (a card edit in another tab): say so at «Сохранить черновик»,
        # not only at the final save, when the work is already done (walk 21.12, TCT-16).
        row = uow.operation_cards.sheet(draft.existing_template_id) if draft.existing_template_id else None
        problem = draft_problem(row, draft) if row is not None else None
        if problem:
            raise TemplateDraftConflict(problem)
        draft = replace(draft, rows=grid, updated_at=now)
        uow.operation_cards.put_draft(draft)
        uow.commit()
        return draft


def _parsed_time(text: str) -> datetime:
    """«updatedAt» черновика, как его отдал API («…+03:00»), или без пояса (московское время)."""
    try:
        return datetime.fromisoformat(normalize_text(text).replace("Z", "+00:00"))
    except ValueError as error:
        raise TechcardValidationError("Не удалось прочитать время черновика — откройте черновик заново.") from error


def archived_code_problem(existing_code: str, new_code: str, archived: Mapping[str, str]) -> str:
    """The sheet save may not move an archived operation to another code, nor take the code of one («В архив»)."""
    old, new = existing_code.strip().casefold(), new_code.strip().casefold()
    if old and old != new and old in archived:
        return f"Операция «{existing_code}» в архиве: её номер не меняется. Верните её из архива, затем правьте"
    if new != old and new in archived:
        return f"Операция «{new_code}» уже есть, но она в архиве. Верните её из архива, заново заводить её не нужно"
    return ""


def _unchanged(row: Any, draft: TemplateDraft, block: Sequence[Sequence[str]], *, title: str, category: str,
               description: str) -> bool:
    """The draft is the template as it acts now (`sheet_in_effect`): same filled block, pictures, title, category and
    description (edge spaces and empty tails of rows are no change — the save would only trim them)."""
    try:
        sheet_title, grid, images = sheet_in_effect(row)
        same_block = captured_block(grid) == tuple(tuple(item) for item in block)
    except (ValueError, TemplateDraftConflict):
        return False
    return (same_block and [dict(image) for image in draft.images] == images
            and normalize_text(title) == normalize_text(sheet_title)
            and normalize_text(category) == normalize_text(row.category)
            and normalize_text(description) == normalize_text(row.description))


def save_template_draft(
    uow, draft_id: UUID, *, title: str, category: str, description: str, actor: Actor, now: datetime,
    archived_of: Callable[[Any], Mapping[str, str]] | None = None,
) -> dict[str, Any]:
    """tcTemplateSaveFromDraft → saveSelectedRangeAsTemplateImpl_: блок черновика → каталог, черновик сносится.
    Существующий шаблон — тот, из которого открыт черновик (или, как в портале, с тем же названием). Шаблон
    изменили после открытия черновика — 409, черновик остаётся."""
    clean_title = normalize_text(title)
    if not clean_title:
        raise TechcardValidationError("Укажите название шаблона.")
    with uow:
        repo = uow.operation_cards
        # Locked until the commit: a grid write from another window waits and then finds the draft saved (404), it is
        # never lost between this read and the delete below.
        draft = repo.draft(draft_id, for_update=True)
        if draft is None:
            raise TemplateSheetNotFound("Черновик не найден (уже сохранён или удалён?).")
        try:
            block = captured_block(draft.rows)
        except ValueError as error:
            raise TechcardValidationError(str(error)) from error
        catalog = repo.sheets()
        existing = next((row for row in catalog if draft.existing_template_id and row.id == draft.existing_template_id), None)
        if existing is None:
            existing = next((row for row in catalog if row.title == draft.title), None)
        template_id = existing.id if existing is not None else make_template_id(clean_title, (row.id for row in catalog))
        try:
            card = parse_operation_template(
                source_id=template_id, title=clean_title, category=normalize_text(category),
                rows=block, images=list(draft.images),
            )
        except ValueError as error:
            raise TechcardValidationError(str(error)) from error
        problem = draft_problem(existing, draft) if existing is not None else None
        if problem:
            raise TemplateDraftConflict(problem)
        locked = archived_code_problem(existing.code if existing is not None else "", card.code, archived_of(uow) if archived_of else {})
        if locked:
            raise TechcardValidationError(locked)
        if existing is not None and _unchanged(existing, draft, block, title=clean_title, category=category, description=description):
            # Nothing differs from the template as it acts now: nothing is written — not the grid, not the card edit, not
            # «Изменено» — so the nightly ETK refresh sees no change and no issued card gets a revision.
            repo.delete_draft(draft.id)
            uow.commit()
            return {"action": "unchanged", "id": existing.id, "title": existing.title,
                    "sizeLabel": size_label(block).replace("×", " x ")}
        created = repo.save_sheet(card, description=normalize_text(description), saved_at=now, saved_by=actor.name)
        repo.delete_draft(draft.id)
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=LIBRARY_AGGREGATE,
            event_type="techcards.template_sheet_saved", actor=actor, occurred_at=now,
            details={"id": template_id, "title": clean_title, "action": "created" if created else "updated",
                     "size": size_label(block)},
        ))
        uow.commit()
    return {
        "action": "created" if created else "updated",
        "id": template_id,
        "title": clean_title,
        "sizeLabel": size_label(block).replace("×", " x "),
    }


def drop_template_draft(uow, draft_id: UUID, *, actor: Actor, now: datetime) -> dict[str, bool]:
    """tcTemplateDropDraft: отмена черновика без сохранения (в журнале); нет такого — {dropped: false}."""
    with uow:
        draft = uow.operation_cards.draft(draft_id)
        dropped = draft is not None and draft.name.startswith(DRAFT_PREFIX) and uow.operation_cards.delete_draft(draft_id)
        if dropped:
            uow.audit.add(AuditEvent(
                id=uuid4(), aggregate_id=LIBRARY_AGGREGATE,
                event_type="techcards.template_draft_dropped", actor=actor, occurred_at=now,
                details={"draft": draft.name, "template": draft.existing_template_id,
                         "opened": draft.created_at.isoformat(), "opened_by": draft.created_by},
            ))
        uow.commit()
    return {"dropped": bool(dropped)}


def usage_text(title: str, cards: Sequence[tuple[str, str, str, str]]) -> str:
    named = ", ".join(f"{project} {item} ({status.lower()})" for project, item, status, _card in cards[:USAGE_NAMED])
    more = f" и ещё {len(cards) - USAGE_NAMED}" if len(cards) > USAGE_NAMED else ""
    return (f"Шаблон «{title}» используют ЭТК ({len(cards)}): {named}{more}. Удалять его нельзя — карточки потеряют "
            "шаги, требование безопасности и дефекты этой операции. Отредактируйте шаблон или выпустите ЭТК без "
            "этой операции.")


def template_sheet_usage(uow, template_id: str) -> dict[str, Any]:
    """Где стоит шаблон: ЭТК (выданные и черновики), чьи операции его называют, — для окна подтверждения удаления."""
    template_id = normalize_text(template_id)
    with uow:
        row = uow.operation_cards.sheet(template_id)
        if row is None:
            raise TemplateSheetNotFound(f"Шаблон «{template_id}» не найден.")
        cards = uow.operation_cards.cards_using(row.id, row.code)
        return {"id": row.id, "title": row.title,
                "cards": [{"id": card, "project": project, "item": item, "status": status}
                          for project, item, status, card in cards]}


def delete_template_sheet(
    uow, template_id: str, *, actor: Actor, now: datetime, archived_of: Callable[[Any], Mapping[str, str]] | None = None,
) -> dict[str, Any]:
    """deleteTemplateImpl_: шаблон уходит из каталога целиком — только если ни одна ЭТК (выданная или черновик) его
    не использует: иначе автообновление ЭТК выпустило бы карточки без этой операции (REFB-01). Отказ — 409 со
    списком карточек, ничего не меняется."""
    template_id = normalize_text(template_id)
    if not template_id:
        raise TechcardValidationError("Не передан идентификатор шаблона.")
    with uow:
        repo = uow.operation_cards
        row = repo.sheet(template_id)
        if row is None:
            raise TemplateSheetNotFound(f"Шаблон «{template_id}» не найден.")
        title = row.title or template_id
        if row.code.strip().casefold() in (archived_of(uow) if archived_of else {}):
            raise TemplateDraftConflict(
                f"Операция «{row.code}» в архиве: шаблон не удаляется. Верните её из архива или оставьте в архиве")
        cards = repo.cards_using(row.id, row.code)
        if cards:
            raise TemplateDraftConflict(usage_text(title, cards))
        repo.delete_sheet(template_id)
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=LIBRARY_AGGREGATE,
            event_type="techcards.template_sheet_deleted", actor=actor, occurred_at=now,
            details={"id": template_id, "title": title, "code": row.code},
        ))
        uow.commit()
    return {"deleted": True, "id": template_id, "title": title}
