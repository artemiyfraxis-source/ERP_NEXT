"""Паспорта ОТК — на принтер ПК ОТК через ERP (владелец 02.12.2026: Canon iR C3326 у ПК ОТК; «паспорт должен так же
печататься, как сегодня — после замера»).

Паспорт изделия — один лист с двух сторон: задание очереди документов (`warehouse/document_print.py`, источник
'passport', 0229) на очередь, выбранную «Печатать паспорта ОТК» в карточке МФУ ПК; агент печатает его двусторонним
цветным листом (2.13.7). Принтер не на связи — задание всё равно встаёт в очередь и печатается, когда агент увидит принтер (02.12.2026).
Без выбранного принтера — 422 с подсказкой, браузерная печать PDF остаётся («Открыть PDF»).

- Сразу после замера: годный окончательный замер (КСВН годен, затухание годно по своей норме, решение не ждёт
  контролёра — сообщение `production.vswr_passed` из `vswr.publish_passed`, та же транзакция, что замер; стенд ВАЦ и
  загрузка файла) воркер очереди разбирает здесь: изделие, сданное в ОТК, с остальным чек-листом «годно» принимается
  («Годен» — «автоматическая приёмка по замеру ВАЦ», контролёр «автоматически (стенд ВАЦ)», мерявший — в журнале), и
  паспорт изделия, принятого этим сообщением, уходит на принтер, если там включено «сразу после замера». Уже принятое
  изделие (его паспорт ушёл с «Годен» контролёра) — без второй печати. Не годен / на границе / затухание без нормы /
  замер уже не последний — ничего. Один замер — одно задание печати (ключ замера).
- Печать на принтер — право правки «ОТК» или «Производства»; PDF («Открыть PDF») — с просмотром, как раньше.
- «Годен» контролёром — паспорт так же сразу (ключ решения), если включено «сразу после замера»; у любого изделия, не
  только у сборки с замером (владелец 03.12.2026: «всё, что сделали, должно получить номер и типа паспорт»).
- Коробка, принятая ОТК партией (сообщение `production.qc_box_accepted` из `quality.publish_box_accepted`): паспорта её
  принятых изделий — одним заданием (по 50 листов, ключ «box:<коробка>:<n>»), если включено «сразу». Сбой печати
  приёмку не отменяет — он в журнале воркера.
- Перепечатка — «Печать паспорта» / «Печать паспортов задания» (новый ключ на каждое нажатие — новое задание).

- `POST /api/production/vswr/tasks/{task_id}/serials/{position}/passport/print` `{idempotency_key}` → задание печати.
- `POST /api/production/vswr/tasks/{task_id}/passports/print` `{idempotency_key}` → `{jobs, items, printer}`: паспорта
  всех принятых ОТК изделий задания одним PDF (по 50 листов в задании); паспорт из нечётного числа страниц
  дополняется пустой, чтобы следующий начинался с нового листа.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from io import BytesIO
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session, sessionmaker

from app.modules.production.api import production_uow_factory, techcards_uow_factory
from app.modules.production.application import ConcurrentProductionUpdate
from app.modules.production.autoplan_api import references_uow_factory
from app.modules.production.domain import ProductionValidationError
from app.modules.production.qc_items import (AUTOMATIC_INSPECTOR, DecideItemCommand, QcRefused, ReviewState, decide_item,
                                              latest_reviews)
from app.modules.production.quality import QC_BOX_ACCEPTED_TOPIC
from app.modules.production.traceability import SerialStatus
from app.modules.production.vswr import VSWR_PASSED_TOPIC, VswrVerdict
from app.modules.warehouse import document_print
from app.modules.warehouse.api import warehouse_uow_factory
from app.modules.warehouse.domain import WarehouseValidationError
from app.shared.clock import shop_now
from app.shared.http_auth import Principal, require_section
from app.shared.identity import Actor
from app.shared.persistence import SqlAlchemyOutboxRepository

from .coax_passport_archive import otk_accepted_status
from .coax_vswr_api import _task
from .item_passport import passport_pdf_of

router = APIRouter(prefix="/api/production/vswr", tags=["production"])
Factory = Annotated[Callable[[], Any], Depends(production_uow_factory)]
Techcards = Annotated[Callable[[], Any] | None, Depends(techcards_uow_factory)]
Refs = Annotated[Callable[[], Any] | None, Depends(references_uow_factory)]
Warehouse = Annotated[Callable[[], Any], Depends(warehouse_uow_factory)]
Now = Annotated[datetime, Depends(shop_now)]
# Печать на принтер ОТК — действие с бумагой: право правки «ОТК» или «Производства» (PDF открывается с просмотром).
passport_queue_principal = require_section(("quality", "production"), "edit",
                                           detail="Печатают паспорта на принтер ОТК разделы «ОТК» и «Производство» с правом правки.")
Printer = Annotated[Principal, Depends(passport_queue_principal)]
NOT_ACCEPTED = "Паспорт выдаётся только после приёмки ОТК («Годен»)"
NONE_ACCEPTED = "В задании нет принятых ОТК изделий с паспортом"
SHEETS_PER_JOB = 100  # document_print.SHEETS_MAX: 50 паспортов по 2 страницы
TASK_ITEMS_MAX = 200
log = logging.getLogger(__name__)


class PrintInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: str = Field(min_length=8, max_length=100)


def _accepted(serial) -> bool:
    status = serial.status
    return otk_accepted_status(status.value if isinstance(status, SerialStatus) else str(status),
                               serial.current_box_id is not None)


def _passed_otk(uow, serial) -> bool:
    """«Годен» ОТК: решение по изделию (коробка ещё может ждать остальные изделия) или уже принятое изделие."""
    if _accepted(serial):
        return True
    review = latest_reviews(list(uow.qc_reviews.for_serial(serial.id))).get(serial.id)
    return review is not None and review.state is ReviewState.ACCEPTED


def _queue(warehouse, pdf: bytes, title: str, actor: Actor, now: datetime, key: str, automatic: bool = False):
    try:
        return document_print.enqueue_passport(warehouse, pdf=pdf, title=title, actor=actor, now=now, key=key,
                                               automatic=automatic)
    except WarehouseValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except document_print.PrintJobClosed as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post("/tasks/{task_id}/serials/{position}/passport/print")
def print_passport(task_id: UUID, position: int, payload: PrintInput, principal: Printer, now: Now, factory: Factory,
                   techcards: Techcards, refs: Refs, warehouse: Warehouse) -> dict:
    """«Печать паспорта»: паспорт принятого изделия — на принтер паспортов ОТК."""
    task = _task(factory, task_id)
    with factory() as uow:
        serial = uow.serials.by_position(task.id, position)
        passed = serial is not None and _passed_otk(uow, serial)
    if serial is None:
        raise HTTPException(status_code=404, detail="Изделие не найдено")
    if not passed:
        raise HTTPException(status_code=409, detail=NOT_ACCEPTED)
    pdf, title = passport_pdf_of(factory, techcards, refs, task, position, issued_by=principal.actor.name, now=now)
    job = _queue(warehouse, pdf, title, principal.actor, now, f"passport:{payload.idempotency_key}")
    return {"job": job}


@router.get("/passports/queue")
def passport_queue(principal: Printer, now: Now, warehouse: Warehouse) -> dict:
    """Паспорта в очереди печати, но ещё не напечатанные: `{waiting, printer, pc, online}` (карточка ОТК)."""
    return document_print.passport_waiting(warehouse(), now)


def _even(pdf: bytes):
    """Страницы паспорта; нечётное число — с пустой в конце (двусторонний лист следующего — с новой страницы)."""
    from pypdf import PdfReader

    pages = list(PdfReader(BytesIO(pdf)).pages)
    return pages, len(pages) % 2 == 1


def merge_passports(pdfs: list[bytes]) -> list[bytes]:
    """Паспорта подряд, по SHEETS_PER_JOB страниц в PDF; паспорт не разрывается между заданиями."""
    from pypdf import PdfWriter

    chunks: list[bytes] = []
    writer, count = PdfWriter(), 0
    for pdf in pdfs:
        pages, pad = _even(pdf)
        size = len(pages) + (1 if pad else 0)
        if count and count + size > SHEETS_PER_JOB:
            chunks.append(_written(writer))
            writer, count = PdfWriter(), 0
        for page in pages:
            writer.add_page(page)
        if pad:
            box = pages[-1].mediabox
            writer.add_blank_page(width=float(box.width), height=float(box.height))
        count += size
    if count:
        chunks.append(_written(writer))
    return chunks


def _written(writer) -> bytes:
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


@router.post("/tasks/{task_id}/passports/print")
def print_task_passports(task_id: UUID, payload: PrintInput, principal: Printer, now: Now, factory: Factory,
                         techcards: Techcards, refs: Refs, warehouse: Warehouse) -> dict:
    """«Печать паспортов задания»: паспорта всех принятых ОТК изделий задания — одним PDF (по 50 листов); задание с
    паспортом на партию — один паспорт на партию."""
    from .batch_passport import batch_pdf_of, is_batch_task
    from .otk_sample import ETK_UNREAD_TEXT, read_task_etk

    task = _task(factory, task_id)
    if read_task_etk(techcards, task).unread:   # ЭТК задания не прочитана — паспортов нет ни у одного изделия
        raise HTTPException(status_code=409, detail=ETK_UNREAD_TEXT)
    if is_batch_task(techcards, task):
        content, name, _document = batch_pdf_of(factory, techcards, refs, task, issued_by=principal.actor.name, now=now)
        job = _queue(warehouse, content, name, principal.actor, now, f"passports:{payload.idempotency_key}:1")
        return {"jobs": [job], "items": [name.removeprefix("Паспорт ").removesuffix(".pdf")]}
    with factory() as uow:
        serials = sorted((serial for serial in uow.serials.list_for_task(task.id) if _passed_otk(uow, serial)),
                         key=lambda serial: serial.position)
    if len(serials) > TASK_ITEMS_MAX:
        raise HTTPException(status_code=422, detail=f"За один раз — паспорта не более {TASK_ITEMS_MAX} изделий")
    pdfs, items = [], []
    for serial in serials:
        try:
            pdf, _title = passport_pdf_of(factory, techcards, refs, task, serial.position,
                                          issued_by=principal.actor.name, now=now)
        except HTTPException as error:
            if error.status_code != 409:
                raise
            continue  # без замера паспорта нет — такое изделие пропускается
        if pdf in pdfs:
            continue  # принятые «партией ОТК» — один паспорт на партию на всех, печатается один раз
        pdfs.append(pdf)
        items.append(serial.factory_number or serial.serial_number)
    if not pdfs:
        raise HTTPException(status_code=409, detail=NONE_ACCEPTED)
    chunks = merge_passports(pdfs)
    jobs = []
    for index, chunk in enumerate(chunks, 1):
        suffix = f" ({index} из {len(chunks)})" if len(chunks) > 1 else ""
        jobs.append(_queue(warehouse, chunk, f"Паспорта {task.number}{suffix}.pdf", principal.actor, now,
                           f"passports:{payload.idempotency_key}:{index}"))
    return {"jobs": jobs, "items": items}


# --- Сразу после замера (воркер очереди) ------------------------------------------------------------------------------


def _checklist(serial, task, now, factory, techcards, refs):
    from .qc_items_api import _checklist as checklist_of
    from .qc_plan_api import build_plan

    from .otk_sample import context_vswr_rule

    plan, context = build_plan(task, now, factory, techcards, refs)
    return checklist_of(plan, context, serial), plan["etk"]["revision"], context_vswr_rule(context)


def after_pass(payload: dict, now: datetime, factory, techcards, refs, warehouse) -> str:
    """Годный замер: приёмка ОТК по замеру (если чек-лист больше ничего не ждёт) и паспорт на принтер ОТК.
    → что сделано: 'superseded' | 'already_accepted' | 'not_accepted' | 'etk_unread' | 'accepted:' + printed / print_off /
    no_printer. ЭТК задания не прочитана — автоприёмки нет, на изделии — отметка `AUTO_ACCEPT_SKIPPED` в журнале: окно
    изделия и доска ОТК показывают «автоприёмка не выполнена: ЭТК не прочитана», пока изделие не принято вручную."""
    from .otk_sample import close_measured_boxes

    serial_id, measurement_id, actor = passed_payload(payload)
    with factory() as uow:
        serial = uow.qc_reviews.serial(serial_id)
        latest = uow.vswr.latest_for_serial(serial_id) if serial is not None else None
        task = uow.production.get(serial.task_id) if serial is not None else None
        reviews = list(uow.qc_reviews.for_serial(serial_id)) if serial is not None else []
    if serial is None or task is None or latest is None or latest.id != measurement_id or latest.outcome is not VswrVerdict.PASS:
        return "superseded"
    review = latest_reviews(reviews).get(serial.id)
    # Уже «Годен» (контролёр — его «Годен» уже отправил паспорт; перемер после приёмки) — второй паспорт не печатается.
    # Замер принятого — недостававший (поздний): коробка, которую он держал, закрывается сейчас.
    if _accepted(serial) or (review is not None and review.state is ReviewState.ACCEPTED):
        close_measured_boxes(factory, techcards, task.id, now)
        return "already_accepted"
    version = review.version if review is not None and review.state is ReviewState.OPEN else 0
    # Ошибка базы при чтении ЭТК не ловится: воркер повторит сообщение (5 попыток с паузой).
    checklist, revision, rule = _checklist(serial, task, now, factory, techcards, refs)
    if rule.refusal:   # ЭТК не прочитана: отметка на изделии вместо приёмки — человек примет вручную
        from sqlalchemy import select

        from app.shared.events import AuditEvent
        from app.shared.persistence import AuditEventRow

        with factory() as uow:
            # Одна отметка на замер: повтор сообщения воркером её не дублирует.
            marked = [row.details.get("measurement_id") for row in uow.session.scalars(select(AuditEventRow).where(
                AuditEventRow.aggregate_id == serial.id, AuditEventRow.event_type == AUTO_ACCEPT_SKIPPED))]
            if str(measurement_id) not in marked:
                uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=serial.id, event_type=AUTO_ACCEPT_SKIPPED, actor=actor,
                                         occurred_at=now, details={"measurement_id": str(measurement_id),
                                                                   "reason": AUTO_ACCEPT_SKIPPED_TEXT}))
                uow.commit()
        log.info("ОТК %s: %s", serial.serial_number, AUTO_ACCEPT_SKIPPED_TEXT)
        return "etk_unread"
    # Контролёр — «автоматически (стенд ВАЦ)»; id — мерявшего (решение ОТК ссылается на пользователя), он сам — в журнале.
    automatic = Actor(id=actor.id, name=AUTOMATIC_INSPECTOR, department="ОТК")
    try:
        decide_item(DecideItemCommand(serial_id=serial.id, decision="accept", expected_version=version,
                                      checklist=checklist, etk_revision=revision, actor=automatic, now=now,
                                      automatic=True, operator=actor, vswr=rule), factory())
    except (ProductionValidationError, ConcurrentProductionUpdate, QcRefused) as error:
        log.info("ОТК %s: без автоматической приёмки — %s", serial.serial_number, error)
        close_measured_boxes(factory, techcards, task.id, now)   # замер образца покрывает и принятые изделия его группы
        return "not_accepted"
    from .batch_passport import is_batch_task, print_after_waiting, print_batch_when_complete

    if is_batch_task(techcards, task):
        # Образец выборки «Годен» по замеру — сданные изделия его группы принимаются по выборке; паспорт — на партию.
        from .otk_sample import accept_covered

        try:
            accept_covered(task, actor, now, factory, techcards, refs)
        except (ProductionValidationError, ConcurrentProductionUpdate, KeyError) as error:
            log.info("ОТК %s: приёмка по выборке не выполнена — %s", task.number, error)
        return "accepted:" + print_batch_when_complete(task, actor, now, factory, techcards, refs, warehouse)
    printed = print_after_accept(task, serial.position, f"auto:{measurement_id}", actor, now, factory, techcards, refs, warehouse)
    print_after_waiting(task, actor, now, factory, techcards, refs, warehouse)
    return "accepted:" + printed


def print_after_accept(task, position: int, key: str, actor: Actor, now: datetime, factory, techcards, refs,
                       warehouse) -> str:
    """Паспорт только что принятого изделия — на принтер ОТК, если там включено «сразу после замера». Сбой печати
    приёмку не отменяет: он в журнале воркера, паспорт перепечатывают кнопкой. Задание с паспортом на партию —
    паспорта изделий нет (`batch`). → printed | print_off | no_printer | batch."""
    from .batch_passport import is_batch_task

    if is_batch_task(techcards, task):
        return "batch"
    chosen = document_print.passport_printer(warehouse(), now)
    if chosen is None:
        return "no_printer"
    if not chosen["auto_print"]:
        return "print_off"
    try:
        pdf, title = passport_pdf_of(factory, techcards, refs, task, position, issued_by=actor.name, now=now)
        job = document_print.enqueue_passport(warehouse, pdf=pdf, title=title, actor=actor, now=now, key=key,
                                              automatic=True)
    except (HTTPException, WarehouseValidationError, document_print.PrintJobClosed) as error:
        log.warning("Паспорт %s №%s не отправлен на печать: %s", task.number, position, getattr(error, "detail", error))
        return "print_failed"
    except Exception:  # noqa: BLE001 — решение ОТК уже записано: сбой листа паспорта его не отменяет, он в журнале
        log.exception("Паспорт %s №%s не собран для печати", task.number, position)
        return "print_failed"
    return "printed" if job else "print_off"


def _box_payload(payload: dict) -> tuple[UUID, UUID, Actor]:
    """(коробка, задание, кто принял) из сообщения; испорченное сообщение — KeyError/TypeError/ValueError."""
    actor = Actor(id=UUID(payload["actor_id"]), name=str(payload.get("actor_name") or ""),
                  department=str(payload.get("actor_department") or ""))
    return UUID(payload["box_id"]), UUID(payload["task_id"]), actor


def print_box_after_accept(payload: dict, now: datetime, factory, techcards, refs, warehouse) -> str:
    """Коробка принята ОТК партией: паспорта её принятых изделий — на принтер ОТК одним заданием (по 50 листов), если
    там включено «сразу». → printed:<N> | print_off | no_printer | nothing | print_failed."""
    box_id, task_id, actor = _box_payload(payload)
    from .batch_passport import is_batch_task, print_batch_when_complete

    with factory() as uow:
        task = uow.production.get(task_id)
    if task is not None and is_batch_task(techcards, task):
        # Паспорт на партию — когда решено последнее изделие задания; паспортов изделий коробки нет.
        return "batch:" + print_batch_when_complete(task, actor, now, factory, techcards, refs, warehouse)
    chosen = document_print.passport_printer(warehouse(), now)
    if chosen is None:
        return "no_printer"
    if not chosen["auto_print"]:
        return "print_off"
    with factory() as uow:
        task = uow.production.get(task_id)
        serials = sorted((serial for serial in uow.serials.list_for_task(task_id)
                          if serial.current_box_id == box_id and _accepted(serial)),
                         key=lambda serial: serial.position) if task is not None else []
    pdfs = []
    for serial in serials[:TASK_ITEMS_MAX]:
        try:
            pdf, _title = passport_pdf_of(factory, techcards, refs, task, serial.position, issued_by=actor.name, now=now)
        except HTTPException as error:
            log.warning("Паспорт %s №%s не собран: %s", task.number, serial.position, error.detail)
            continue
        except Exception:  # noqa: BLE001 — одно изделие не должно ронять паспорта всей коробки
            log.exception("Паспорт %s №%s не собран для печати коробки", task.number, serial.position)
            continue
        pdfs.append(pdf)
    if not pdfs:
        return "nothing"
    chunks = merge_passports(pdfs)
    try:
        for index, chunk in enumerate(chunks, 1):
            suffix = f" ({index} из {len(chunks)})" if len(chunks) > 1 else ""
            document_print.enqueue_passport(warehouse, pdf=chunk, title=f"Паспорта {task.number}{suffix}.pdf", actor=actor,
                                            now=now, key=f"box:{box_id}:{index}", automatic=True)
    except (WarehouseValidationError, document_print.PrintJobClosed) as error:
        log.warning("Паспорта коробки %s не отправлены на печать: %s", box_id, error)
        return "print_failed"
    return f"printed:{len(pdfs)}"


def dispatch_next_box_accepted(now: datetime, sessions: sessionmaker[Session]):
    """Одно сообщение «коробка принята партией»: паспорта на принтер ОТК, затем отметка «обработано». Повтор безопасен:
    задание печати — по ключу коробки, паспорт — из архива."""
    from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
    from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
    from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork

    from .instrument_catalog import SqlAlchemyInstrumentReferencesUnitOfWork

    with sessions() as session:
        message = SqlAlchemyOutboxRepository(session).next_unpublished(QC_BOX_ACCEPTED_TOPIC, now)
        session.rollback()
    if message is None:
        return None
    try:
        _box_payload(dict(message.payload))
    except (KeyError, TypeError, ValueError) as error:  # испорченное сообщение — не повторять
        with sessions() as session:
            SqlAlchemyOutboxRepository(session).mark_failed(
                message.id, now, f"Некорректное сообщение приёмки коробки: {error}", max_attempts=1)
            session.commit()
        return message.id
    result = print_box_after_accept(dict(message.payload), now, lambda: SqlAlchemyProductionUnitOfWork(sessions),
                                    lambda: SqlAlchemyTechcardsUnitOfWork(sessions),
                                    lambda: SqlAlchemyInstrumentReferencesUnitOfWork(sessions),
                                    lambda: SqlAlchemyWarehouseUnitOfWork(sessions))
    log.info("Коробка %s принята ОТК: паспорта — %s", message.payload.get("box_id"), result)
    with sessions() as session:
        SqlAlchemyOutboxRepository(session).mark_published(message.id, now)
        session.commit()
    return message.id


AUTO_ACCEPT_SKIPPED = "production.qc_auto_accept_skipped"
AUTO_ACCEPT_SKIPPED_TEXT = "автоприёмка по годному замеру не выполнена: ЭТК задания не прочитана — примите изделие вручную"


def passed_payload(payload: dict) -> tuple[UUID, UUID, Actor]:
    """(изделие, замер, кто мерил) из сообщения «годный замер»; испорченное сообщение — KeyError/TypeError/ValueError."""
    actor = Actor(id=UUID(payload["actor_id"]), name=str(payload.get("actor_name") or ""),
                  department=str(payload.get("actor_department") or ""))
    return UUID(payload["serial_id"]), UUID(payload["measurement_id"]), actor


AUTO_ACCEPT_PENDING_TEXT = "замер годен, автоприёмка не выполнялась — примите"


def auto_accept_notes(uow, serial_ids, unread: Callable[[UUID], bool]) -> dict[UUID, str]:
    """{изделие: подпись} изделий, чей ПОСЛЕДНИЙ замер — тот годный замер, по которому автоприёмка не выполнена
    (`AUTO_ACCEPT_SKIPPED`, поле `measurement_id`): новый замер (новая попытка, перемер) отметку снимает, доработка после
    замера — тоже (`box_marks`: замер не в счёт). ЭТК задания
    сейчас не прочитана (`unread`) — «автоприёмка не выполнена: ЭТК не прочитана»; уже прочитана — «замер годен,
    автоприёмка не выполнялась — примите» (запись на GET не делается: принимает человек). Два запроса на всех."""
    from sqlalchemy import select

    from app.modules.production.infrastructure import ProductionVswrMeasurementRow, box_marks
    from app.shared.persistence import AuditEventRow

    ids = list(serial_ids)
    if not ids:
        return {}
    marked = {(row.aggregate_id, str((row.details or {}).get("measurement_id"))) for row in uow.session.scalars(
        select(AuditEventRow).where(AuditEventRow.event_type == AUTO_ACCEPT_SKIPPED, AuditEventRow.aggregate_id.in_(ids)))}
    if not marked:
        return {}
    measure = ProductionVswrMeasurementRow
    latest: dict[UUID, tuple[int, UUID | None]] = {}
    for serial_id, measurement_id, attempt, before_rework in uow.session.execute(
            select(measure.serial_id, measure.id, measure.attempt, box_marks()[1])
            .where(measure.serial_id.in_({serial for serial, _m in marked}))):
        if serial_id not in latest or attempt > latest[serial_id][0]:
            latest[serial_id] = (attempt, None if before_rework else measurement_id)
    return {serial_id: AUTO_ACCEPT_SKIPPED_TEXT if unread(serial_id) else AUTO_ACCEPT_PENDING_TEXT
            for serial_id, (_attempt, measurement_id) in latest.items() if (serial_id, str(measurement_id)) in marked}


def dispatch_next_vswr_passed(now: datetime, sessions: sessionmaker[Session]):
    """Одно сообщение «годный замер»: приёмка и печать (их транзакции свои), затем отметка «обработано»."""
    from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
    from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
    from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork

    from .instrument_catalog import SqlAlchemyInstrumentReferencesUnitOfWork

    with sessions() as session:
        message = SqlAlchemyOutboxRepository(session).next_unpublished(VSWR_PASSED_TOPIC, now)
        # Приёмка и печать пишут своими транзакциями: чтение очереди не держим (SQLite не даст им записать). Повтор
        # того же сообщения безопасен: решение ОТК второй раз не принимается, задание печати — по ключу замера.
        session.rollback()
    if message is None:
        return None
    try:
        passed_payload(dict(message.payload))
    except (KeyError, TypeError, ValueError) as error:  # испорченное сообщение — не повторять
        with sessions() as session:
            SqlAlchemyOutboxRepository(session).mark_failed(
                message.id, now, f"Некорректное сообщение годного замера: {error}", max_attempts=1)
            session.commit()
        return message.id
    # Ошибка в разборе ЭТК, программе или базе — не «испорченное сообщение»: она падает в воркер, и тот повторяет
    # сообщение с паузой (`outbox_worker._quarantine_head`, 5 попыток), а не отправляет его в мёртвые с одной.
    result = after_pass(dict(message.payload), now, lambda: SqlAlchemyProductionUnitOfWork(sessions),
                        lambda: SqlAlchemyTechcardsUnitOfWork(sessions),
                        lambda: SqlAlchemyInstrumentReferencesUnitOfWork(sessions),
                        lambda: SqlAlchemyWarehouseUnitOfWork(sessions))
    log.info("Годный замер %s: %s", message.payload.get("measurement_id"), result)
    with sessions() as session:
        SqlAlchemyOutboxRepository(session).mark_published(message.id, now)
        session.commit()
    return message.id
