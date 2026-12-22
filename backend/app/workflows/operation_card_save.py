"""«Править» карточки операции (обход 08.12, TCT-1): шаблон БД.ТК и строка БД.ОП — одной транзакцией.

Операция — две записи по одному коду: строка БД.ОП (references: «Номер», «Название», нормы и параметры) и шаблон
карточки (techcards: шаги, оснастка, дефекты, безопасность). Раньше экран писал их тремя запросами, и переименование
расходилось: шаблон отказывал (правка поверх чужой), а строка БД.ОП уже носила новое имя; у технолога без права на
«Справочник» строка не менялась вовсе. Здесь, как в `new_operation.py`, всё на одной сессии:

1. версия карточки — та, на которой открыли форму (иначе 409, ничего не записано);
2. строки БД.ОП этого кода — параметры с формы и новое название (`opName` / «Название»); старые значения сверяет
   references (`_edit_in`), расхождение — 409;
3. шаблон — правка записи.

Переименование при строке БД.ОП и правка параметров требуют права на «Справочник»: без него — 403 с объяснением, а не
полупереименование.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from app.modules.references.application import FieldEdit, _edit_in, operation_code
from app.modules.references.domain import TechOperationRecord, TechOperationTab
from app.modules.techcards.application import OperationCardChanged, card_version
from app.modules.techcards.operation_cards import OperationCardTemplate, normalize_record_edit
from app.modules.techcards.project_cards import TechcardValidationError
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.workflows.new_operation import NewOperationUnitOfWork

LIBRARY_AGGREGATE = UUID("00000000-0000-0000-0000-000000000018")
NAME_FIELDS = ("opName", "Название")
NO_REFERENCE_RIGHT = (
    "Название операции хранится и в строке БД.ОП («Справочник»), а она открыта вам только на просмотр. Ничего не "
    "записано: сохраните карточку без переименования или попросите переименовать того, у кого есть право на «Справочник».")
NO_PARAMS_RIGHT = "Параметры операции — строка БД.ОП («Справочник»), а она открыта вам только на просмотр. Ничего не записано."


@dataclass(frozen=True)
class SaveOperationCard:
    source_id: str
    record: dict
    base_version: str
    actor: Actor
    now: datetime
    can_edit_references: bool
    # Параметры с формы: строка БД.ОП и правки её полей (старое значение сверяется).
    op_record_id: UUID | None = None
    op_edits: tuple[FieldEdit, ...] = ()


@dataclass(frozen=True)
class SavedOperationCard:
    card: OperationCardTemplate
    records: tuple[TechOperationRecord, ...]


def save_operation_card(command: SaveOperationCard, uow: NewOperationUnitOfWork) -> SavedOperationCard:
    try:
        edit = normalize_record_edit(command.record)
    except ValueError as error:
        raise TechcardValidationError(str(error)) from error
    with uow:
        current = uow.operation_cards.get(command.source_id)
        if current is None:
            raise KeyError(f"Operation card not found: {command.source_id}")
        if command.base_version != card_version(current):
            when = ""
            if current.changed_at:
                who = f", {current.changed_by}" if current.changed_by else ""
                when = f" ({current.changed_at:%d.%m.%Y %H:%M}{who})"
            raise OperationCardChanged(
                f"Карточку операции {current.code} изменили после того, как вы открыли правку{when}. Ваша правка не "
                "записана и осталась в форме: скопируйте нужное, нажмите «Отмена» и откройте карточку заново.")
        rows = [row for row in uow.tech_operations.list(tab=TechOperationTab.OPERATION, query="", limit=100_000)
                if operation_code(row.fields) == current.code]
        renamed = edit.name != current.name
        renaming = {row.id for row in rows if renamed and any(
            key in row.fields and row.fields[key] != edit.name for key in NAME_FIELDS)}
        if command.op_edits and command.op_record_id not in {row.id for row in rows}:
            raise TechcardValidationError("Строка БД.ОП не относится к этой операции — откройте карточку заново")
        if not command.can_edit_references and renaming:
            raise PermissionError(NO_REFERENCE_RIGHT)
        if not command.can_edit_references and command.op_edits:
            raise PermissionError(NO_PARAMS_RIGHT)
        written: list[UUID] = []
        for row in rows:
            edits = {item.field: item for item in command.op_edits if row.id == command.op_record_id}
            if row.id in renaming:
                for key in NAME_FIELDS:
                    if key in row.fields and row.fields[key] != edit.name:
                        edits[key] = FieldEdit(key, row.fields[key], edit.name)
            if edits:
                _edit_in(row.id, tuple(edits.values()), command.now, uow)
                written.append(row.id)
        if not uow.operation_cards.edit(current.code, edit, changed_at=command.now, changed_by=command.actor.name, over=current):
            raise OperationCardChanged(  # another save came first
                f"Карточку операции {current.code} изменили после того, как вы открыли правку. Ваша правка не "
                "записана и осталась в форме: скопируйте нужное, нажмите «Отмена» и откройте карточку заново.")
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=LIBRARY_AGGREGATE, event_type="techcards.operation_record_edited",
            actor=command.actor, occurred_at=command.now,
            details={"code": current.code, "steps": str(len(edit.steps)), "tooling": str(len(edit.tooling)),
                     **({"name": f"{current.name} → {edit.name}"} if renamed else {}),
                     **({"records": [str(item) for item in written],
                         "fields": sorted({item.field for item in command.op_edits} | (set(NAME_FIELDS) if renaming else set()))}
                        if written else {})},
        ))
        saved = uow.operation_cards.get(command.source_id) or current
        records = tuple(record for record in (uow.tech_operations.get(item) for item in written) if record is not None)
        uow.commit()
    return SavedOperationCard(card=saved, records=records)
