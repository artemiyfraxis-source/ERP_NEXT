"""«Производство» → «Реестр изделий» (владелец 02.12.2026: «где хранилище всех сборок с их заводскими номерами — не вижу»).

Один реестр всех изделий заданий (`production_serials`) — строка на изделие: заводской номер FRX…, проект, КБ, задание,
ревизия ЭТК, статус изделия, последний замер КСВН (наибольший КСВН, вердикт) и затухание, последнее решение ОТК (дата,
контролёр), паспорт из архива, коробка и готовая продукция КБ. Только чтение: таблицы те же, что у доски ОТК, «Паспортов»
и «Приёмки с производства»; миграции нет. Видят просмотр «Производства» или «ОТК» (вход тот же, что у «Паспортов»).

Фильтры — поиск по номеру FRX, проекту, КБ и заданию, проект, статус, период. Дата строки — решение ОТК, без него —
последний замер КСВН, без него — запуск задания (по Москве). Изделий в цехе тысячи, не миллионы: строки читаются
колонками (без файлов замеров и PDF), отбираются и листаются в Python.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from app.modules.production.api import production_uow_factory
from app.modules.production.infrastructure import (
    ProductionBoxRow,
    ProductionQcReviewRow,
    ProductionSerialRow,
    ProductionTaskRow,
    ProductionVswrMeasurementRow,
)
from app.modules.production.passport_documents import SqlAlchemyPassportDocumentRepository
from app.modules.production.qc_items import STATE_NAMES, ReviewState
from app.modules.production.vswr import VERDICT_NAMES, VswrVerdict
from app.modules.shipping.infrastructure import FinishedGoodRow
from app.shared.clock import MOSCOW, as_utc
from app.shared.http_auth import Principal
from app.shared.public_url import item_passport_url
from app.workflows.coax_vswr_api import passport_print_principal

router = APIRouter(prefix="/api/production/registry", tags=["production"])
registry_principal = passport_print_principal   # просмотр «Производства» или «ОТК» — как у «Паспортов»

STATUSES = ("В работе", "Принято ОТК", "Сдано на ГП", "Брак", "На доработке")
LOSS_NAMES = {"pass": "Годно", "fail": "Не годно"}
MAX_LIMIT = 500


def _number(value: Decimal | None) -> float | None:
    return float(value) if value is not None else None


def _day(value: datetime | None) -> date | None:
    return as_utc(value).astimezone(MOSCOW).date() if value is not None else None


def _fold(text: str) -> str:
    return text.casefold().replace("ё", "е")


def _goods_state(good: FinishedGoodRow) -> str:
    """Состояние КБ на складе ГП (штуки КБ, не изделия: склад считает КБ числом)."""
    accepted, packed, sent = good.accepted or 0, good.shipped or 0, good.sent or 0
    if accepted > 0 and sent >= accepted:
        return "Отгружено"
    if sent > 0:
        return "Частично отгружено"
    if accepted > 0 and packed >= accepted:
        return "Упаковано"
    return "На складе ГП"


def _latest_by_attempt(rows) -> dict[UUID, Any]:
    latest: dict[UUID, Any] = {}
    for row in rows:
        if row.serial_id not in latest or row.attempt > latest[row.serial_id].attempt:
            latest[row.serial_id] = row
    return latest


def _registry(session) -> list[dict[str, Any]]:
    serial, task = ProductionSerialRow, ProductionTaskRow
    pairs = session.execute(select(
        serial.id, serial.position, serial.status, serial.factory_number, serial.current_box_id, serial.finished_goods_grn,
        task.id.label("task_id"), task.number.label("task_number"), task.project, task.item, task.name,
        task.created_at, task.techcard_revision, task.qc_norm_revision,
    ).join(task, task.id == serial.task_id)).all()
    if not pairs:
        return []
    measure = ProductionVswrMeasurementRow
    measurements = _latest_by_attempt(session.execute(select(
        measure.serial_id, measure.attempt, measure.max_vswr, measure.max_vswr_mhz, measure.norm_vswr_max,
        measure.verdict, measure.loss_peak_db, measure.loss_norm_db, measure.loss_verdict, measure.measured_at)).all())
    review = ProductionQcReviewRow
    reviews = _latest_by_attempt(session.execute(select(
        review.serial_id, review.attempt, review.state, review.etk_revision, review.inspector_name, review.decided_at,
        review.defect_number)).all())
    box_ids = {row.current_box_id for row in pairs if row.current_box_id is not None}
    boxes = {row.id: row for row in session.execute(select(
        ProductionBoxRow.id, ProductionBoxRow.number, ProductionBoxRow.code).where(ProductionBoxRow.id.in_(box_ids))).all()} \
        if box_ids else {}
    grns = {row.finished_goods_grn for row in pairs if row.finished_goods_grn}
    goods = {row.grn: row for row in session.scalars(select(FinishedGoodRow).where(FinishedGoodRow.grn.in_(grns)))} \
        if grns else {}
    documents = SqlAlchemyPassportDocumentRepository(session).latest_by_serial([row.id for row in pairs])

    result = []
    for row in pairs:
        measured = measurements.get(row.id)
        decided = reviews.get(row.id)
        document = documents.get(row.id)
        box = boxes.get(row.current_box_id) if row.current_box_id else None
        good = goods.get(row.finished_goods_grn) if row.finished_goods_grn else None
        decision_at = decided.decided_at if decided is not None else None
        when = decision_at or (measured.measured_at if measured is not None else None) or row.created_at
        revision = decided.etk_revision if decided is not None and decided.etk_revision is not None else (
            row.qc_norm_revision if row.qc_norm_revision is not None else row.techcard_revision)
        result.append({
            "serial_id": str(row.id), "factory_number": row.factory_number, "position": row.position,
            "project": row.project, "item": row.item, "name": row.name or "",
            "task_id": str(row.task_id), "task_number": row.task_number, "etk_revision": revision,
            "status": row.status, "date": _day(when).isoformat(),
            "vswr": None if measured is None else {
                "max_vswr": _number(measured.max_vswr), "max_vswr_mhz": _number(measured.max_vswr_mhz),
                "norm": _number(measured.norm_vswr_max), "verdict": measured.verdict,
                "verdict_name": VERDICT_NAMES.get(VswrVerdict(measured.verdict), measured.verdict),
                "loss_db": _number(measured.loss_peak_db), "loss_norm_db": _number(measured.loss_norm_db),
                "loss_verdict": measured.loss_verdict, "loss_verdict_name": LOSS_NAMES.get(measured.loss_verdict, ""),
                "measured_at": measured.measured_at.isoformat(),
            },
            "qc": None if decided is None else {
                "state": decided.state, "state_name": STATE_NAMES.get(ReviewState(decided.state), decided.state),
                "decided_at": decision_at.isoformat() if decision_at else None,
                "inspector": decided.inspector_name or "", "defect_number": decided.defect_number,
            },
            "passport": None if document is None else {
                "version": document.version, "issued_at": document.issued_at.isoformat(),
                "pdf_url": f"/api/production/vswr/tasks/{row.task_id}/serials/{row.position}/passport.pdf",
                "public_url": item_passport_url(document.factory_number),
            },
            "box": None if box is None else {"number": box.number, "code": box.code},
            "goods": None if row.finished_goods_grn is None else {
                "grn": row.finished_goods_grn,
                "state": _goods_state(good) if good is not None else "",
                "accepted": _number(good.accepted) if good is not None else None,
                "sent": _number(good.sent) if good is not None else None,
                "location": good.location if good is not None else "",
            },
        })
    return result


def _matches(row: dict[str, Any], words: list[str]) -> bool:
    text = _fold(" ".join(str(value or "") for value in (
        row["factory_number"], row["project"], row["item"], row["name"], row["task_number"])))
    return all(word in text for word in words)


@router.get("")
def production_registry(
    _principal: Annotated[Principal, Depends(registry_principal)],
    uow_factory: Annotated[Callable[[], Any], Depends(production_uow_factory)],
    q: Annotated[str, Query(max_length=200)] = "",
    project: Annotated[str, Query(max_length=255)] = "",
    status: Annotated[Literal["", "В работе", "Принято ОТК", "Сдано на ГП", "Брак", "На доработке"], Query()] = "",
    date_from: date | None = None,
    date_to: date | None = None,
    numbered: bool = False,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 100,
) -> dict:
    """Изделия, свежие первыми; `total` — сколько подошло, `counts` — по статусам без фильтра статуса, `projects` — все
    проекты реестра для фильтра."""
    with uow_factory() as uow:
        rows = _registry(uow.session)
    projects = sorted({row["project"] for row in rows}, key=_fold)
    words = [word for word in _fold(q).split() if word]
    wanted_project = _fold(project.strip())

    def kept(row: dict[str, Any]) -> bool:
        if numbered and not row["factory_number"]:
            return False
        if wanted_project and _fold(row["project"]) != wanted_project:
            return False
        if date_from and row["date"] < date_from.isoformat():
            return False
        if date_to and row["date"] > date_to.isoformat():
            return False
        return not words or _matches(row, words)

    before_status = [row for row in rows if kept(row)]
    counts = {name: 0 for name in STATUSES}
    for row in before_status:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    found = [row for row in before_status if not status or row["status"] == status]
    found.sort(key=lambda row: (row["project"], row["item"], row["position"]))
    found.sort(key=lambda row: row["date"], reverse=True)   # свежие первыми, внутри дня — по проекту, КБ и номеру
    return {"rows": found[offset:offset + limit], "total": len(found), "offset": offset, "limit": limit,
            "counts": counts, "projects": projects}
