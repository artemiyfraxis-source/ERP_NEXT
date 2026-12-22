"""Очередь стенда ВАЦ (`GET /api/production/vna-bench/queue`): что сегодня ждёт ВАЦ — для блока «Ждут ВАЦ» рабочего экрана стенда.

Две группы:
- «Изделия»: по строке на задание (КБ) в работе, чья ЭТК требует замера КСВН, — проект, КБ, норма словами ЭТК,
  «ждут N из M» и строки изделий (заводской номер, последний вердикт, время последнего замера). Задание с непрочитанной
  ЭТК показано с этим состоянием, а не спрятано. Правила — существующие (`coax_vswr_api.task_norm` / `etk_control`,
  `otk_sample.OtkState.measured` — выборка «1 из N» считает то, что требует план), не выведены заново.
- «СИ на контроль»: карточки с замером-характеристикой, чей контроль (`instrument_control.control_due`) просрочен или
  подходит; «Не используется» не показываются.

В очередь попадают задания «Запущено»; «Выполнено» — только с изделиями, вернувшимися из доработки, которым нужен новый
замер (сдавать после доработки можно и там); «Отменено» ВАЦ уже не ждёт. Число запросов не зависит от числа
изделий: задания, изделия и замеры читаются по одному запросу на всех, ЭТК — раз на (карточку, ревизию), контроль СИ — по
карточкам с файлом замера. Только чтение: чтение идёт через `production_read_uow_factory`."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from typing import Annotated, Any, Mapping
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy import and_, func, or_, select

from app.modules.production.api import production_read_uow_factory, shipped_task_ids, techcards_uow_factory
from app.modules.production.autoplan_api import references_uow_factory
from app.modules.production.domain import ProductionStatus
from app.modules.production.infrastructure import (
    ProductionInstrumentFileRow, ProductionInstrumentRow, ProductionSerialRow, ProductionTaskRow,
    ProductionVswrMeasurementRow, box_marks,
)
from app.modules.production.mating_infrastructure import instrument_control
from app.modules.production.traceability import SerialStatus
from app.modules.production.vswr import AFTER_REWORK_GAP, HELD, readiness
from app.modules.techcards.etk_read import issued_card_for_item, pinned_card
from app.shared.clock import SHOP_TZ, shop_now
from app.workflows.otk_sample import otk_state_in
from .coax_vswr_api import (
    CoaxRefs, _current_document, _norm_result, acceptance_revision, coax_config, etk_control, task_norm,
)
from .vna_measurement_api import Person

router = APIRouter(tags=["production"])
PATH = "/api/production/vna-bench/queue"

UNIT_ROWS_LIMIT = 50           # строк изделий на задание; остальное — `units_more`
SOON_DAYS = 30                 # «подходит контроль СИ»: срок через столько дней или меньше
SOON_MATINGS = 10              # … или осталось столько сочленений
WAITING_SERIAL = ("В работе", "На доработке")   # «Принято ОТК», «Сдано на ГП», «Брак» ВАЦ уже не ждёт
UNUSED = "Не используется"

RETEST = "retest"               # изделие переделали после замера: тот замер не в счёт (`vswr.valid_now`)

STATE_OK = "ok"
STATE_ETK_UNREAD = "etk_unread"
VERDICT_NAMES = {"pass": "годен", "fail": "не годен", "held": "ждёт подтверждения", "none": "нет замера",
                 RETEST: AFTER_REWORK_GAP}
ETK_UNREAD_TEXT = "ЭТК не прочитана — норма и план замеров неизвестны"
NO_NORM_TEXT = "норма не задана"


def _shop_iso(moment: datetime | None) -> str | None:
    """SQLite отдаёт время без пояса — оно уже время цеха; PostgreSQL — с поясом."""
    if moment is None:
        return None
    return (moment.replace(tzinfo=SHOP_TZ) if moment.tzinfo is None else moment).isoformat()


def _comma(value: float) -> str:
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    return text.replace(".", ",")


def norm_text(norm: Mapping[str, Any]) -> str:
    """Норма КСВН словами ЭТК: «≤ 1,35 до 6 ГГц»; без полосы — «≤ 1,35»; нет нормы — «норма не задана»."""
    shown = _norm_result(norm)
    limit = shown["vswr_max"]
    if shown["status"] != "ok" or limit is None:
        return NO_NORM_TEXT
    text = f"≤ {_comma(limit)}"
    band = shown["band_mhz"]
    top = band[-1] if band else None
    try:
        return f"{text} до {_comma(float(top) / 1000)} ГГц" if top else text
    except (TypeError, ValueError):
        return text


def _control_text(control: Mapping[str, Any]) -> str:
    if control.get("mode") == "sample":
        return f"1 из {control.get('every')}"
    return {"none": "не проверять"}.get(str(control.get("mode")), "каждое изделие")


# --- ЭТК заданий ---------------------------------------------------------------------------------------------------------


def _documents(techcards_factory: Callable | None, tasks) -> dict[tuple, Any]:
    """Ключ задания → (документ закреплённой ревизии, документ текущей выданной, номер текущей), `None` — карточки ЭТК нет
    (или нет доступа к ЭТК), `False` — документ есть, но прочитать его нельзя. Каждая (карточка, ревизия) читается один раз."""
    found: dict[tuple, Any] = {}
    if techcards_factory is None:
        return {(task.techcard_id, acceptance_revision(task), task.project, task.item): None for task in tasks}
    by_card: dict[tuple, Any] = {}
    with techcards_factory() as techcards:
        for task in tasks:
            key = (task.techcard_id, acceptance_revision(task), task.project, task.item)
            if key in found:
                continue
            try:
                card = techcards.techcards.get(task.techcard_id) if task.techcard_id else None
                if card is None:
                    card = issued_card_for_item(techcards, task.project, task.item)
                if card is None:
                    found[key] = None
                    continue
                card_key = (card.id, acceptance_revision(task))
                if card_key not in by_card:
                    shown, _info = pinned_card(techcards, card, acceptance_revision(task))
                    current = _current_document(card, shown)
                    by_card[card_key] = (dict(shown.document or {}), current, card.revision)
            except (TypeError, ValueError, AttributeError):   # документ ЭТК не словарь: «не прочитана», а не «КСВН не требуется»
                found[key] = False
                continue
            found[key] = by_card[card_key]
    return found


# --- Изделия -------------------------------------------------------------------------------------------------------------


def _latest(rows) -> dict[UUID, tuple[str, datetime]]:
    """serial_id → (вердикт готовности, время) последней попытки: «pass» / «fail» / «held» (`vswr.readiness`); замер до
    доработки (по браку коробки или по изделию) не в счёт — `RETEST`."""
    best: dict[UUID, tuple[int, str, datetime]] = {}
    for serial_id, attempt, measured_at, verdict, loss, manual, meta, before_rework in rows:
        if serial_id not in best or attempt > best[serial_id][0]:
            state = RETEST if before_rework else readiness(verdict, loss, manual, meta)
            best[serial_id] = (attempt, "held" if state == HELD else (state if state in ("pass", RETEST) else "fail"),
                               measured_at)
    return {serial_id: (state, at) for serial_id, (_attempt, state, at) in best.items()}


def _returned_pieces():
    """EXISTS к заданию: изделие вернулось из доработки («В работе») — лежит в коробке R (у других изделий «В работе»
    коробки нет) или мерили его только до доработки."""
    serial, measure = ProductionSerialRow, ProductionVswrMeasurementRow
    stale = select(measure.id).where(measure.serial_id == serial.id, box_marks()[1]).correlate(serial).exists()
    return select(serial.id).where(
        serial.task_id == ProductionTaskRow.id, serial.status == SerialStatus.IN_PROGRESS.value,
        or_(serial.current_box_id.is_not(None), stale)).correlate(ProductionTaskRow).exists()


def _tasks_in_queue(uow, techcards_factory, refs_factory, now: datetime) -> list[dict[str, Any]]:
    session = uow.session
    running = list(session.scalars(select(ProductionTaskRow).where(or_(
        ProductionTaskRow.status == ProductionStatus.RUNNING.value,
        and_(ProductionTaskRow.status == ProductionStatus.DONE.value, _returned_pieces()),
    )).order_by(ProductionTaskRow.created_at, ProductionTaskRow.id)))
    if not running:
        return []
    shipped = shipped_task_ids(uow, running)
    running = [task for task in running if task.id not in shipped]
    documents = _documents(techcards_factory, running)
    keyed = {task.id: documents[(task.techcard_id, acceptance_revision(task), task.project, task.item)] for task in running}
    # Задание с замерами: без карточки ЭТК — сборка явно коаксиальная (мерится каждое изделие); с карточкой — «не проверять»
    # новой ревизии его не снимает (`task_norm`).
    measured_tasks: set[UUID] = set(session.scalars(
        select(ProductionSerialRow.task_id).join(ProductionVswrMeasurementRow, ProductionVswrMeasurementRow.serial_id == ProductionSerialRow.id)
        .where(ProductionSerialRow.task_id.in_([task.id for task in running])).distinct()))
    refs = CoaxRefs(refs_factory)
    plans: dict[UUID, dict[str, Any]] = {}
    for task in running:
        found = keyed[task.id]
        base = {"task_id": str(task.id), "number": task.number, "project": task.project, "kb": task.item,
                "name": task.name, "quantity": task.quantity}
        if found is False:
            plans[task.id] = {**base, "state": STATE_ETK_UNREAD, "state_text": ETK_UNREAD_TEXT, "norm_text": None,
                              "control": None, "control_text": None, "measure": None}
            continue
        if found is None:
            if task.id not in measured_tasks:
                continue
            plans[task.id] = {**base, "state": STATE_OK, "state_text": "", "norm_text": NO_NORM_TEXT,
                              "control": {"mode": "all", "every": None}, "control_text": _control_text({"mode": "all"}),
                              "measure": lambda position: True}
            continue
        document, current, current_revision = found
        if coax_config(document) is None:
            continue
        norm = task_norm(document, current, current_revision, refs, now, measured=lambda: task.id in measured_tasks)
        control = etk_control(document, norm)
        otk = otk_state_in(uow, task.id, document)
        plans[task.id] = {**base, "state": STATE_OK, "state_text": "", "norm_text": norm_text(norm), "control": control,
                          "control_text": _control_text(control),
                          "measure": (lambda position, _o=otk, _c=control: _o.measured(_c, position))}
    if not plans:
        return []
    ids = list(plans)
    serials: dict[UUID, list] = {task_id: [] for task_id in ids}
    for row in session.execute(select(ProductionSerialRow.id, ProductionSerialRow.task_id, ProductionSerialRow.position,
                                      ProductionSerialRow.status, ProductionSerialRow.factory_number,
                                      ProductionSerialRow.current_box_id)
                               .where(ProductionSerialRow.task_id.in_(ids)).order_by(ProductionSerialRow.position)):
        serials[row.task_id].append(row)
    measure = ProductionVswrMeasurementRow
    latest = _latest(session.execute(
        select(measure.serial_id, measure.attempt, measure.measured_at, measure.verdict, measure.loss_verdict,
               measure.verdict_manual, measure.file_meta, box_marks()[1])
        .join(ProductionSerialRow, ProductionSerialRow.id == measure.serial_id).where(ProductionSerialRow.task_id.in_(ids))))
    result = []
    for task in running:
        plan = plans.get(task.id)
        if plan is None:
            continue
        measured_any = any(row.id in latest for row in serials[task.id])
        if plan["control"] is not None and plan["control"].get("mode") == "none" and not measured_any:
            continue   # КСВН не измеряется и замеров нет — в очереди делать нечего
        measure_this = plan.pop("measure")
        units: list[dict[str, Any]] = []
        waiting = 0
        total = None
        if measure_this is not None:
            total = sum(1 for position in range(1, task.quantity + 1) if measure_this(position))
            for row in serials[task.id]:
                state, at = latest.get(row.id, ("none", None))
                if row.status not in WAITING_SERIAL or state in ("pass", "held"):
                    continue
                if state == RETEST and row.status != SerialStatus.IN_PROGRESS.value:
                    continue   # ещё у монтажника: замер сервер не запишет (`vswr._measurable`), пока не сдадут
                if task.status == ProductionStatus.DONE.value and state != RETEST and row.current_box_id is None:
                    continue   # «Выполнено»: ждут только вернувшиеся из доработки
                if not measure_this(row.position):
                    if state != RETEST:
                        continue
                    total += 1   # вне выборки, но мерили до доработки — без своего нового замера ОТК его не примет
                waiting += 1
                if len(units) < UNIT_ROWS_LIMIT:
                    units.append({"serial_id": str(row.id), "position": row.position, "factory_number": row.factory_number,
                                  "verdict": "none" if state == RETEST else state, "verdict_name": VERDICT_NAMES[state],
                                  "measured_at": _shop_iso(at)})
        result.append({**plan, "waiting": waiting if total is not None else None, "total": total, "units": units,
                       "units_more": max(0, waiting - len(units))})
    return result


# --- СИ на контроль -------------------------------------------------------------------------------------------------------


def _instruments_due(uow, today: date) -> list[dict[str, Any]]:
    session = uow.session
    files = ProductionInstrumentFileRow
    with_files = select(files.instrument_id).where(func.lower(files.file_name).like("%.s2p")).distinct()
    card = ProductionInstrumentRow
    rows = session.scalars(select(card).where(card.id.in_(with_files), card.status != UNUSED, card.vna_app == "")
                           .order_by(card.inventory_number))
    result = []
    for item in rows:
        control = instrument_control(session, item.id, today)
        if control is None:
            continue
        left = control.matings_left
        soon = ((control.due_on is not None and (control.due_on - today).days <= SOON_DAYS)
                or (left is not None and left <= SOON_MATINGS))
        if not control.overdue and not soon:
            continue
        result.append({
            "instrument_id": str(item.id), "inventory_number": item.inventory_number, "article": item.article or None,
            "name": item.name, "serial_number": item.serial_number.strip() or None,
            "due_on": control.due_on.isoformat() if control.due_on else None, "matings_left": left,
            "state": "overdue" if control.overdue else "soon", "line": control.line,
        })
    result.sort(key=lambda row: (row["state"] != "overdue", row["due_on"] or "9999", row["inventory_number"]))
    return result


def vna_queue(read_factory: Callable, techcards_factory: Callable | None, refs_factory: Callable | None,
              now: datetime) -> dict[str, Any]:
    with read_factory() as uow:
        tasks = _tasks_in_queue(uow, techcards_factory, refs_factory, now)
        instruments = _instruments_due(uow, now.date())
    return {"generated_at": _shop_iso(now), "waiting_total": sum(task["waiting"] or 0 for task in tasks),
            "tasks": tasks, "instruments": instruments}


@router.get(PATH)
def queue(_principal: Person, now: Annotated[datetime, Depends(shop_now)],
          factory: Annotated[Callable, Depends(production_read_uow_factory)],
          techcards_factory: Annotated[Callable | None, Depends(techcards_uow_factory)],
          refs_factory: Annotated[Callable | None, Depends(references_uow_factory)]) -> dict:
    return vna_queue(factory, techcards_factory, refs_factory, now)
