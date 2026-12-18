"""«В архив» для операции (БД.ОП и шаблон карточки): убрать из выбора, ничего не удаляя.

Операция — строка БД.ОП и шаблон карточки с одним кодом (`new_operation.py`). Архивное состояние живёт на коде — в записи
справочника `ReferenceKind.OPERATION_ARCHIVE` (ключ — код, значение — причина): так в архив уходит и строка без шаблона,
и шаблон без строки, а уникальный индекс (вид, ключ) не даёт заархивировать код дважды. Саму строку и шаблон команда не
трогает: выданные ЭТК, черновики, их автоматические ревизии, нормы времени, скорости станков и журнал читают их по коду
напрямую из таблиц и архива не замечают. Скрывают операцию только списки, которые экран получает для выбора
(`GET /references/tech-operations?tab=op`, `GET /techcards/templates`), пока не включён «Показать архив».

«Версия» команды — состояние, которое видел человек: архивирует он «действующую», возвращает «архивную». Если за это время
кто-то уже сделал то же или обратное, это 409 и ничего не записано; сама строка и шаблон при архивации не меняются, так что
их собственная правка за это время архиву не мешает. Каждое действие пишет событие в журнал (код, причина, кто)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.exc import IntegrityError

from app.modules.references.application import operation_code
from app.modules.references.domain import (
    ReferenceEntry, ReferenceKind, ReferenceValidationError, TechOperationTab, archive_aggregate, archive_key, archived_operations,
)
from app.modules.techcards.operation_cards import takes_template
from app.modules.techcards.project_cards import TechcardStatus
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.workflows.new_operation import NewOperationUnitOfWork

REASON_MAX = 500
_NO_TEMPLATE = "\x00no-template"  # `takes_template` compares ids as given: a template-less code must match no operation's id


class OperationArchiveConflict(Exception):
    """The operation is not in the state the person saw (409)."""


@dataclass(frozen=True)
class ArchiveCommand:
    code: str
    reason: str
    actor: Actor
    now: datetime
    archive: bool  # True — «В архив» (the person saw it active), False — «Вернуть» (the person saw it archived)


def _clean_code(code: str) -> str:
    clean = str(code or "").strip()
    if not clean:
        raise ReferenceValidationError("Код операции обязателен")
    return clean


def _parts(code: str, uow: NewOperationUnitOfWork):
    key = archive_key(code)
    rows = [row for row in uow.tech_operations.list(tab=TechOperationTab.OPERATION, query="", limit=100_000)
            if archive_key(operation_code(row.fields)) == key]
    sheets = [sheet for sheet in uow.operation_cards.sheets() if archive_key(sheet.code) == key]
    return rows, sheets


def _label(code: str, rows, sheets) -> str:
    name = next((str(row.fields.get("opName") or row.fields.get("Название") or "").strip() for row in rows), "")
    return name or next((str(sheet.name or "").strip() for sheet in sheets), "") or code


def set_archived(command: ArchiveCommand, uow: NewOperationUnitOfWork) -> dict[str, Any]:
    code = _clean_code(command.code)
    reason = " ".join(str(command.reason or "").split())
    if len(reason) > REASON_MAX:
        raise ReferenceValidationError(f"Причина длиннее {REASON_MAX} знаков")
    with uow:
        uow.serialise()
        rows, sheets = _parts(code, uow)
        # «Вернуть» работает и без строки и шаблона: запись архива, оставшаяся без них (шаблон удалили, снимок заменили),
        # иначе навсегда держала бы код занятым.
        if command.archive and archive_key(code) != code.strip().casefold():
            # a code with «|» or a side mark cannot be matched safely: «X (А)» and «X» would be one key
            raise ReferenceValidationError(f"Код «{code}» содержит «|» или пометку стороны — такую операцию в архив не переносят")
        if command.archive and not rows and not sheets:
            raise ReferenceValidationError(f"Операции «{code}» нет ни в БД.ОП, ни среди шаблонов техкарт")
        key = archive_key(code)
        current = archived_operations(uow.references.list())
        if command.archive and key in current:
            raise OperationArchiveConflict(f"Операция «{code}» уже в архиве — список устарел, обновите его")
        if not command.archive and key not in current:
            raise OperationArchiveConflict(f"Операции «{code}» уже нет в архиве — список устарел, обновите его")
        if command.archive:
            position = len(current)
            try:
                uow.references.add(ReferenceEntry(uuid4(), ReferenceKind.OPERATION_ARCHIVE, code, key, reason, position))
            except IntegrityError as error:  # a second «В архив» of the same code, in the same moment
                raise OperationArchiveConflict(f"Операция «{code}» уже в архиве — список устарел, обновите его") from error
        else:
            reason = current[key]
            uow.references.discard(ReferenceKind.OPERATION_ARCHIVE, key)
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=archive_aggregate(code),
            event_type="references.operation_archived" if command.archive else "references.operation_restored",
            actor=command.actor, occurred_at=command.now,
            details={"code": code, "name": _label(code, rows, sheets), "reason": reason,
                     "rows": [str(row.id) for row in rows], "templates": [sheet.id for sheet in sheets]},
        ))
        uow.commit()
    return {"code": code, "archived": command.archive, "reason": reason if command.archive else ""}


def archive_usage(code: str, uow: NewOperationUnitOfWork, *, with_cards: bool = True) -> dict[str, Any]:
    """What the window shows before the confirmation: whether the row and the template exist, the archive state and the
    ETKs that use the operation (issued and drafts) — read-only, one pass over the stored documents."""
    code = _clean_code(code)
    with uow:
        rows, sheets = _parts(code, uow)
        key = archive_key(code)
        state = archived_operations(uow.references.list())
        template_id = sheets[0].id if sheets else _NO_TEMPLATE
        found = uow.operation_cards.card_documents_using(template_id, code)
        label = _label(code, rows, sheets)
        template_ids = [sheet.id for sheet in sheets]
    cards = []
    for card_id, project, item, product, status, revision, _manual, document, _inputs in found:
        count = sum(1 for op in document.get("operations") or []
                    if isinstance(op, dict) and any(takes_template(op, own, code) for own in template_ids or [_NO_TEMPLATE]))
        if count:
            cards.append({"card_id": str(card_id), "project": project, "item_index": item, "product_name": product,
                          "status": status, "revision": revision, "operations": count})
    issued = sum(1 for card in cards if card["status"] == TechcardStatus.ISSUED.value)
    return {
        "code": code, "name": label, "has_row": bool(rows), "has_template": bool(sheets),
        "archived": key in state, "reason": state.get(key, ""),
        "issued": issued, "drafts": len(cards) - issued,
        "cards": cards if with_cards else [], "restricted": not with_cards,
    }


def archived_of_unit(uow: Any) -> dict[str, str]:
    """Casefolded code → reason read on the session of an entered techcards unit of work: the guards of the template save and
    delete use it, so they hold whether or not the references unit of work is wired."""
    from app.modules.references.infrastructure import SqlAlchemyReferenceRepository
    return archived_operations(SqlAlchemyReferenceRepository(uow.session).list())
