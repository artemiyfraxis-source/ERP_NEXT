"""«Производство» → «Реестр изделий» (владелец 02.12.2026: «где хранилище всех сборок с их заводскими номерами — не вижу»;
v2 после просмотра на сервере: группы по заказу и КБ, колонки по типу сборки, карточка КБ, без отменённых заданий;
v4 08.12.2026: архивные номера и заказы по 350 000 шт).

Список — группа на КБ заказа (проект → КБ): наименование, количество, изделия по статусам, сколько проверено и принято,
паспорта, период, чем контролировали. Заказы — свежие первыми (последнее событие его КБ), КБ в заказе — по номеру. Карточка КБ
(`/kb`) — «что и как мерится»: чек-лист ОТК из ЭТК задания (что, норма, чем, по какой методике), ревизия ЭТК и основание
нормы, режим КСВН («каждое», «1 из N», «не проверять»), и изделия с результатами ровно тех проверок, что есть в плане:
у коаксиальной сборки — КСВН и затухание с нормами, у жгута — прозвонка, изоляция, размеры; КСВН там, где плана КСВН нет,
не показывается. Изделия карточки идут страницами (`offset`, `limit` до 500): сначала изделия заданий (по заданию и
позиции), затем архивные (по k); `shown` — сколько всего изделий под отбором карточки.

Склад ГП ведёт КБ штуками и серийных номеров не трогает, поэтому статусы «Сдано на ГП» и «Отгружено» (владелец 07.12.2026:
отгруженные КБ в реестре не видны) не хранятся, а выводятся при чтении по строке `finished_goods` той же КБ (ключ
`kit_stage_key`): из подходящих изделий (не «Брак», не «На доработке», не отменённое задание; сначала «Сдано на ГП», затем
«Принято ОТК», затем «В работе»; внутри — по заданию и позиции) первые `отгружено` получают «Отгружено», следующие
`принято − отгружено` — «Сдано на ГП». Такое изделие помечено `derived`, записанный статус — в `stored_status`; отгруженное
без решения ОТК — `no_qc` («без ОТК»). Изделия отменённых заданий в реестр не идут (`cancelled=true` — показать); статус
такого изделия — «Задание отменено», а не «В работе».

Архивные номера (миграция 0246, владелец 07.12.2026: «так присвой им номера»): КБ, отгруженные до заводских номеров,
имеют по строке на изделие в `production_archive_items`. Они входят в КБ после изделий заданий: из штук склада, которых
изделиям заданий не хватило, архивные изделия по порядку k получают «Отгружено», затем «Сдано на ГП»; остальные — свой
записанный статус (снимок миграции). Архивная строка помечена `archive`, ОТК у неё нет (и «без ОТК» не считается), дата —
последняя отгрузка КБ (для «Отгружено») или приёмка на склад. У группы `archive` — сколько в ней архивных изделий, они же в
`numbered`. Штуки склада сверх изделий заданий и архива — `unnumbered` («без номеров»); КБ, у которой нет ни изделий, ни
архивных номеров, идёт группой `no_serials` со штуками склада. Счётчики и вкладки статусов — в штуках. У каждой группы
`goods` — строка склада ГП и дата последней отгрузки.

Объём (владелец: «заказы по 350 000 шт ещё будут»): изделия в Python не читаются. Список считается в SQL — по заданию и
статусу (COUNT/SUM/MIN/MAX, последняя попытка ОТК и замера — по max(attempt), место изделия в порядке выдачи —
ROW_NUMBER), архив — GROUP BY по строке склада и диапазонами k; Python складывает сотни строк заданий в группы. Поиск по
заводскому номеру (изделия или архивному) — точным совпадением по UNIQUE-индексу: только это изделие (группа его КБ,
счётчики — по нему одному, `exact`; в карточке — только оно); иначе изделие подходит по словам (изделие задания —
проект, КБ, наименование и номер задания; архивное — проект, КБ и наименование строки склада) или по части заводского
номера («КБ1.10», «0042» — подстрока номера), одинаково в списке и карточке; штуки склада без номеров — только когда
КБ нашлась словами (её задание, проект, наименование, строка склада), не номером. Архив и штуки без номеров идут к одной группе КБ (`_owner`): первому
написанию КБ, чьи изделия прошли отбор, иначе — своей группе строки склада. Карточка читает
результаты проверок, паспорта и коробки только для изделий своей страницы. Только чтение по таблицам доски ОТК,
«Паспортов», «Приёмки с производства» и архива номеров; миграции нет. Видят просмотр «Производства» или «ОТК» (вход тот
же, что у «Паспортов»). Дата изделия — решение ОТК, без него — последний замер КСВН, без него — запуск задания (по времени цеха).
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import Integer, String, Uuid, and_, case, cast, column, false, func, literal, null, or_, select, union_all, values
from sqlalchemy.orm import aliased

from app.modules.production.api import production_read_uow_factory, production_uow_factory, techcards_uow_factory
from app.modules.production.archive_numbers import stored_number_candidates
from app.modules.production.autoplan_api import references_uow_factory
from app.modules.production.domain import ProductionStatus
from app.modules.production.infrastructure import (
    ProductionArchiveItemRow,
    ProductionBoxRow,
    ProductionQcReviewCheckRow,
    ProductionQcReviewRow,
    ProductionSerialRow,
    ProductionTaskRow,
    ProductionVswrMeasurementRow,
    box_marks,
)
from app.modules.production.passport_documents import ProductionPassportDocumentRow, SqlAlchemyPassportDocumentRepository
from app.modules.production.qc_items import STATE_NAMES, ReviewState
from app.modules.production.vswr import AFTER_REWORK_GAP, HELD, HELD_NAME, VERDICT_NAMES, VswrVerdict, readiness
from app.modules.production.plan import kit_stage_key
from app.modules.shipping.infrastructure import FinishedGoodMoveRow, FinishedGoodRow
from app.shared.clock import SHOP_TZ, as_utc, shop_now
from app.shared.http_auth import Principal
from app.shared.public_url import item_passport_url
from app.workflows.coax_vswr_api import _task, passport_print_principal

router = APIRouter(prefix="/api/production/registry", tags=["production"])
logger = logging.getLogger(__name__)
registry_principal = passport_print_principal   # просмотр «Производства» или «ОТК» — как у «Паспортов»

SHIPPED, HANDED = "Отгружено", "Сдано на ГП"
STATUSES = ("В работе", "Принято ОТК", HANDED, SHIPPED, "Брак", "На доработке")
CANCELLED_STATUS = "Задание отменено"
CANCELLED_TASK = ProductionStatus.CANCELLED.value
ACCEPTED = frozenset({"Принято ОТК", HANDED})
DEFECTIVE = ("Брак", "На доработке")
SHIP_ORDER = {HANDED: 0, "Принято ОТК": 1, "В работе": 2}
ELIGIBLE = tuple(SHIP_ORDER)
LOSS_NAMES = {"pass": "Годно", "fail": "Не годно"}
CHECK_NAMES = {"visual": "Осмотр", "dimensions": "Размеры", "marking": "Маркировка", "vswr": "КСВН",
               "continuity": "Прозвонка", "insulation": "Изоляция", "passport": "Паспорт"}
CHECK_ORDER = tuple(CHECK_NAMES)
MAX_LIMIT = 500
ALL_POSITIONS = 2**31 - 1   # граница «весь отрезок» (позиция изделия меньше)
_LOOKALIKE = str.maketrans("ABCEHKMOPTXY", "АВСЕНКМОРТХУ")
_KB_TYPED = re.compile(r"КВ(?=\d)")
CHUNK = 500

Factory = Annotated[Callable[[], Any], Depends(production_uow_factory)]
# Новые экраны чтения — на единице работы только для чтения (не ждут писателя за блокировкой ресурсов).
ReadFactory = Annotated[Callable[[], Any], Depends(production_read_uow_factory)]
StatusFilter = Annotated[Literal["", "В работе", "Принято ОТК", "Сдано на ГП", "Отгружено", "Брак", "На доработке",
                                 "Задание отменено"],
                         Query()]


def _number(value: Decimal | None) -> float | None:
    return float(value) if value is not None else None


def _day(value: datetime | None) -> date | None:
    return as_utc(value).astimezone(SHOP_TZ).date() if value is not None else None


def _fold(text: str) -> str:
    return text.casefold().replace("ё", "е")


def _natural(text: str) -> tuple[tuple[int, int, str], ...]:
    """Ключ «по номеру»: числа — числами (КБ2 раньше КБ10)."""
    return tuple((0, int(part), "") if part.isdigit() else (1, 0, _fold(part)) for part in re.findall(r"\d+|\D+", text))


def _zero_counts() -> dict[str, int]:
    return {name: 0 for name in (*STATUSES, CANCELLED_STATUS)}


def _in_period(moment: datetime | None, date_from: date | None, date_to: date | None) -> bool:
    if not date_from and not date_to:
        return True
    day = _day(moment)
    return day is not None and (not date_from or day >= date_from) and (not date_to or day <= date_to)


def _goods_state(good) -> str:
    """Состояние КБ на складе ГП (штуки КБ, не изделия: склад считает КБ числом)."""
    accepted, packed, sent = good.accepted or 0, good.shipped or 0, good.sent or 0
    if accepted > 0 and sent >= accepted:
        return "Отгружено"
    if sent > 0:
        return "Частично отгружено"
    if accepted > 0 and packed >= accepted:
        return "Упаковано"
    return "На складе ГП" if accepted > 0 else "Не принято складом"


def _vswr_verdict(measured) -> dict[str, str]:
    """КСВН вердикт строки реестра: «held» — «Годно» через переход без подтверждённых данных ждёт контролёра."""
    if measured.before_rework:   # изделие с тех пор переделали — «Годно» прежнего замера о нём ничего не говорит
        return {"verdict": "none", "verdict_name": AFTER_REWORK_GAP}
    if readiness(measured.verdict, measured.loss_verdict or "", measured.verdict_manual, measured.file_meta) == HELD:
        return {"verdict": HELD, "verdict_name": HELD_NAME}
    return {"verdict": measured.verdict, "verdict_name": VERDICT_NAMES.get(VswrVerdict(measured.verdict), measured.verdict)}


def _latest_by_attempt(rows) -> dict[UUID, Any]:
    latest: dict[UUID, Any] = {}
    for row in rows:
        if row.serial_id not in latest or row.attempt > latest[row.serial_id].attempt:
            latest[row.serial_id] = row
    return latest


@dataclass
class _Agg:
    """Изделия заданий одной строки SQL-свода (задание × статус) или их сумма по группе."""
    items: int = 0
    numbered: int = 0
    measured: int = 0
    passed: int = 0
    no_qc: int = 0
    awaiting: int = 0   # принято попыткой ОТК, но ждёт замера КСВН, которого требует ЭТК
    passports: int = 0
    vswr: bool = False
    kinds: set[str] = field(default_factory=set)
    first: datetime | None = None
    last: datetime | None = None

    def add(self, other: _Agg) -> None:
        self.items += other.items
        self.numbered += other.numbered
        self.measured += other.measured
        self.passed += other.passed
        self.no_qc += other.no_qc
        self.awaiting += other.awaiting
        self.passports += other.passports
        self.vswr = self.vswr or other.vswr
        self.kinds |= other.kinds
        self.first = min(filter(None, (self.first, other.first)), default=None)
        self.last = max(filter(None, (self.last, other.last)), default=None)


def _tasks(session, *, cancelled: bool, project: str | None = None, item: str | None = None) -> dict[UUID, dict[str, Any]]:
    """Задания с изделиями (сотни строк): по ним — группы, поиск по словам и план ОТК карточки."""
    task, serial = ProductionTaskRow, ProductionSerialRow
    query = select(task.id, task.number, task.project, task.item, task.name, task.quantity, task.status, task.created_at,
                   task.techcard_revision, task.qc_norm_revision).where(
        select(serial.id).where(serial.task_id == task.id).exists())
    if not cancelled:
        query = query.where(task.status != CANCELLED_TASK)
    if project is not None:
        query = query.where(task.project == project)
    if item is not None:
        query = query.where(task.item == item)
    return {row.id: {
        "id": str(row.id), "number": row.number, "project": row.project, "item": row.item, "name": row.name or "",
        "quantity": row.quantity, "cancelled": row.status == CANCELLED_TASK, "created_at": row.created_at,
        "revision": row.qc_norm_revision if row.qc_norm_revision is not None else row.techcard_revision,
    } for row in session.execute(query).all()}


def _allocation(session, goods: dict[str, dict[str, Any]], task_ids: set[UUID] | None = None
                ) -> tuple[dict[tuple[UUID, str], tuple[int, int]], dict[str, tuple[int, int]]]:
    """Какие изделия заданий — «Отгружено» и «Сдано на ГП», и сколько штук склада КБ ушло на изделия заданий. Свод по
    заданию и записанному статусу (строк — задания, не изделия): порядок выдачи КБ (статус, задание) режется на отрезки
    «задание × статус»; в отрезке первые по месту — «Отгружено», следующие — «Сдано на ГП». Место изделия в отрезке
    (`_ranked`): сначала изделия с решением ОТК, затем по позиции — склад не берёт «без ОТК» изделие, пока в отрезке есть
    принятое ОТК. Возвращает {(задание, статус): (штук «Отгружено», штук «Сдано на ГП»)} — только непустые. `task_ids` —
    только задания этих КБ (все задания КБ, иначе порядок выдачи неполон)."""
    serial, task = ProductionSerialRow, ProductionTaskRow
    query = (select(task.id, task.project, task.item, task.number, serial.status, func.count().label("count"))
             .join(task, task.id == serial.task_id).where(task.status != CANCELLED_TASK, serial.status.in_(ELIGIBLE))
             .group_by(task.id, task.project, task.item, task.number, serial.status))
    if task_ids is not None:
        query = query.where(task.id.in_(task_ids or {None}))
    by_kb: dict[str, list[Any]] = defaultdict(list)
    for row in session.execute(query).all():
        by_kb[kit_stage_key(row.project, row.item)].append(row)
    cuts: dict[tuple[UUID, str], tuple[int, int]] = {}
    served: dict[str, tuple[int, int]] = {}
    for key, segments in by_kb.items():
        entry = goods.get(key)
        if entry is None:
            continue
        sent, accepted = int(entry["row"].sent or 0), int(entry["row"].accepted or 0)
        fit = sum(int(segment.count) for segment in segments)
        shipped = min(sent, fit)
        handed = min(max(accepted - sent, 0), fit - shipped)
        served[key] = (shipped, handed)
        ship_left, hand_left = shipped, handed
        for segment in sorted(segments, key=lambda segment: (SHIP_ORDER[segment.status], segment.number)):
            size = int(segment.count)
            ship = min(ship_left, size)
            hand = min(hand_left, size - ship)
            ship_left, hand_left = ship_left - ship, hand_left - hand
            if ship or hand:
                cuts[(segment.id, segment.status)] = (ship, hand)
    return cuts, served


class Held(frozenset):
    """Удержанные изделия (статус «Принято ОТК» не получают) и среди них `unread` — удержанные потому, что ЭТК задания не
    прочитана: они не «ждут замера КСВН» (у шапки КБ — свой счётчик «ЭТК не прочитана»)."""
    unread: frozenset

    def __new__(cls, items=(), unread=()):
        made = super().__new__(cls, items)
        made.unread = frozenset(unread)
        return made


def _held(uow_factory, techcards, *, project: str | None = None, item: str | None = None) -> frozenset[UUID]:
    return _held_reasons(uow_factory, techcards, project=project, item=item)[0]


def _held_reasons(uow_factory, techcards, *, project: str | None = None, item: str | None = None,
                  with_box: bool = False, etk_cache: dict[tuple, Any] | None = None,
                  ) -> tuple[frozenset[UUID], dict[UUID, str], frozenset[UUID], frozenset[UUID]]:
    """(удержанные — статус «Принято ОТК» не получают; {изделие: почему} по всем проверенным; проверенные изделия;
    задания, чью ЭТК прочитали). `with_box` — заодно проверить у тех же заданий принятые коробкой изделия без паспорта
    (их паспорт «ждёт» по тому же правилу): ЭТК задания читается один раз на запрос."""
    """Изделия, принятые попыткой ОТК, но без годного замера КСВН, которого требует ЭТК (`qc_items_api.withheld_serials` — то
    же правило, что в окне изделия и у коробки ОТК): «Принято ОТК» они не получают. Смотрятся только принятое «В работе»
    без коробки — изделий мало, ЭТК читается лишь у их заданий (`project`/`item` — задания одной КБ)."""
    from app.workflows.qc_items_api import withheld_serials

    serial, task, review = ProductionSerialRow, ProductionTaskRow, ProductionQcReviewRow
    last = select(review.serial_id, func.max(review.attempt).label("attempt")).group_by(review.serial_id).subquery("held_last")
    query = (select(serial.id, serial.task_id).join(task, task.id == serial.task_id)
             .join(last, last.c.serial_id == serial.id)
             .join(review, and_(review.serial_id == serial.id, review.attempt == last.c.attempt))
             .where(review.state == ReviewState.ACCEPTED.value, serial.status == "В работе", task.status != CANCELLED_TASK))
    if project is not None:
        query = query.where(task.project == project, task.item == item)
    with uow_factory() as uow:
        pending = [(row.id, row.task_id) for row in uow.session.execute(query).all()]
        task_ids = {task_id for _serial_id, task_id in pending}
        boxed = [row.id for row in uow.session.execute(select(serial.id).where(
            serial.task_id.in_(task_ids), serial.id.not_in({serial_id for serial_id, _task_id in pending}),
            serial.status.not_in(DEFECTIVE),
            # Решение ОТК есть: приёмка коробкой или принятая попытка (паспорту строки нужен ответ, `_needs_withheld`).
            or_(serial.status == "Принято ОТК", and_(serial.status == HANDED, serial.current_box_id.is_not(None)),
                select(review.serial_id).where(review.serial_id == serial.id, review.state == ReviewState.ACCEPTED.value).exists()),
            ~select(ProductionPassportDocumentRow.serial_id).where(ProductionPassportDocumentRow.serial_id == serial.id)
            .exists())).all()] if with_box and task_ids else []
    if not pending:
        return Held(), {}, frozenset(), frozenset()
    from app.workflows.otk_sample import ETK_UNREAD, reason_code

    checked = {serial_id for serial_id, _task_id in pending} | set(boxed)
    withheld = withheld_serials(uow_factory, techcards, task_ids, checked, etk_cache)
    pending_ids = {serial_id for serial_id, _task_id in pending}
    held = [key for key in withheld if key in pending_ids]
    return (Held(held, (key for key in held if reason_code(withheld[key]) == ETK_UNREAD)), withheld, frozenset(checked),
            frozenset(task_ids))


def _unread_tasks(uow_factory, techcards, task_ids: list[UUID], etk_cache: dict[tuple, Any]) -> dict[UUID, str]:
    """{задание: вид причины} заданий, чью ЭТК не прочитать (`EtkCase.UNREAD`): задания — одним запросом, ЭТК — раз на
    ЭТК (`etk_cache`)."""
    from types import SimpleNamespace

    from app.workflows.qc_items_api import _read_once

    task = ProductionTaskRow
    with uow_factory() as uow:
        rows = uow.session.execute(select(task.id, task.number, task.project, task.item, task.techcard_id,
                                          task.techcard_revision, task.qc_norm_revision).where(task.id.in_(task_ids))).all()
    found = {row.id: _read_once(techcards, SimpleNamespace(**row._asdict()), etk_cache) for row in rows}
    return {task_id: read.kind for task_id, read in found.items() if read.unread}


def _ranked(cuts: dict[tuple[UUID, str], tuple[int, int]], *, cancelled: bool, project: str | None = None,
            item: str | None = None, held: frozenset[UUID] = frozenset()):
    """Изделия заданий строками SQL (не Python): последняя попытка ОТК и замера (max(attempt)), виды проверок,
    паспорт, дата и выведенный статус — по числам отрезков «задание × статус» (`_allocation`). `held` — изделия, принятые попыткой ОТК,
    но без годного замера КСВН, которого требует ЭТК (`qc_items_api.withheld_serials`): «Принято ОТК» не получают."""
    serial, task = ProductionSerialRow, ProductionTaskRow
    review = ProductionQcReviewRow.__table__.alias("latest_review")
    measure = ProductionVswrMeasurementRow.__table__.alias("latest_measure")
    check = ProductionQcReviewCheckRow.__table__
    review_last = select(ProductionQcReviewRow.serial_id, func.max(ProductionQcReviewRow.attempt).label("attempt")) \
        .group_by(ProductionQcReviewRow.serial_id).subquery("review_last")
    measure_last = select(ProductionVswrMeasurementRow.serial_id,
                          func.max(ProductionVswrMeasurementRow.attempt).label("attempt")) \
        .group_by(ProductionVswrMeasurementRow.serial_id).subquery("measure_last")
    kinds = select(check.c.review_id, func.count().label("checks"),
                   *(func.max(case((check.c.kind == kind, 1), else_=0)).label(f"k_{kind}") for kind in CHECK_ORDER)) \
        .group_by(check.c.review_id).subquery("check_kinds")
    passport = ProductionPassportDocumentRow
    # Решение ОТК по изделию («Годен») само статус серийного номера не меняет (он пишется при приёмке коробкой): изделие
    # «В работе» с принятой попыткой реестр показывает «Принято ОТК» (REG-1217-01).
    decided = and_(serial.status.not_in(DEFECTIVE), review.c.state == ReviewState.ACCEPTED.value)
    # Принятая попытка без замера, которого требует ЭТК, — не «принято»: коробка такое изделие не принимает (`finalize_task_boxes`).
    accepted_review = and_(decided, serial.id.not_in(list(held))) if held else decided
    # «Ждёт замера КСВН» — только удержанные замером; удержанные непрочитанной ЭТК (`Held.unread`) — свой счётчик КБ.
    vswr_held = list(held - getattr(held, "unread", frozenset()))
    waiting_vswr = and_(decided, serial.status == "В работе", serial.id.in_(vswr_held)) if vswr_held else false()
    effective = case((and_(task.status == CANCELLED_TASK, serial.status.in_(("В работе", "На доработке"))), CANCELLED_STATUS),
                     (and_(serial.status == "В работе", accepted_review), "Принято ОТК"),
                     else_=serial.status)
    # «Принято ОТК» — только решение ОТК: принятая попытка или приёмка коробкой. «Сдано на ГП» без попытки и без коробки
    # (склад принял сам) принятым не считается (REG-1217-04).
    box_accepted = or_(serial.status == "Принято ОТК", and_(serial.status == HANDED, serial.current_box_id.is_not(None)))
    qc_ok = case((box_accepted, 1), (accepted_review, 1), else_=0)
    by_review = case((accepted_review, 1), else_=0)
    source = serial.__table__.join(task.__table__, task.id == serial.task_id) \
        .outerjoin(review_last, review_last.c.serial_id == serial.id) \
        .outerjoin(review, and_(review.c.serial_id == review_last.c.serial_id, review.c.attempt == review_last.c.attempt)) \
        .outerjoin(measure_last, measure_last.c.serial_id == serial.id) \
        .outerjoin(measure, and_(measure.c.serial_id == measure_last.c.serial_id,
                                 measure.c.attempt == measure_last.c.attempt)) \
        .outerjoin(kinds, kinds.c.review_id == review.c.id)
    # Место изделия в отрезке «задание × записанный статус»: сначала с решением ОТК, затем по позиции.
    place = func.row_number().over(partition_by=(serial.task_id, serial.status),
                                   order_by=(qc_ok.desc(), serial.position)).label("place")
    if cuts:
        cut = values(column("task_id", Uuid()), column("status", String), column("ship", Integer), column("hand", Integer),
                     name="cuts").data([(task_id, name, ship, hand) for (task_id, name), (ship, hand) in cuts.items()]) \
            .cte("cuts")
        source = source.outerjoin(cut, and_(cut.c.task_id == serial.task_id, cut.c.status == serial.status))
        shipped = place <= func.coalesce(cut.c.ship, 0)
        taken = place <= func.coalesce(cut.c.ship, 0) + func.coalesce(cut.c.hand, 0)
    else:
        shipped = taken = false()
    query = select(
        serial.id.label("serial_id"), serial.position, serial.factory_number, serial.task_id,
        task.number.label("task_number"), task.project, task.item, qc_ok.label("qc_ok"),
        func.coalesce(review.c.decided_at, measure.c.measured_at, task.created_at).label("activity"),
        case((measure_last.c.serial_id.is_not(None), 1), else_=0).label("vswr"),
        func.coalesce(kinds.c.checks, 0).label("checks"),
        *(func.coalesce(kinds.c[f"k_{kind}"], 0).label(f"k_{kind}") for kind in CHECK_ORDER),
        case((select(passport.serial_id).where(passport.serial_id == serial.id).exists(), 1), else_=0).label("passport"),
        case((shipped, SHIPPED), (taken, HANDED), else_=effective).label("status"),
        case((taken, 1), else_=0).label("derived"),
        case((and_(or_(shipped, taken), qc_ok == 0), 1), else_=0).label("no_qc"),
        by_review.label("by_review"), case((waiting_vswr, 1), else_=0).label("awaiting_vswr"),
    ).select_from(source)
    if not cancelled:
        query = query.where(task.status != CANCELLED_TASK)
    if project is not None:
        query = query.where(task.project == project)
    if item is not None:
        query = query.where(task.item == item)
    return query.subquery("registry_rows")


def _period_where(rows, date_from: date | None, date_to: date | None) -> list[Any]:
    """Дата изделия (по времени цеха) в периоде — как граница по времени UTC, без чтения строк."""
    where = []
    if date_from:
        where.append(rows.c.activity >= datetime.combine(date_from, time.min, tzinfo=SHOP_TZ).astimezone(UTC))
    if date_to:
        where.append(rows.c.activity < datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=SHOP_TZ).astimezone(UTC))
    return where


def _task_stats(session, cuts, *, cancelled: bool, date_from: date | None, date_to: date | None,
                project: str | None = None, item: str | None = None,
                where: Callable[[Any], list[Any]] | None = None,
                held: frozenset[UUID] = frozenset()) -> dict[UUID, dict[str, _Agg]]:
    """Свод изделий по заданию и (выведенному) статусу — строк столько, сколько заданий × статусов; `where` — отбор
    изделий поиском (`_serial_where`)."""
    rows = _ranked(cuts, cancelled=cancelled, project=project, item=item, held=held)
    query = select(
        rows.c.task_id, rows.c.status, func.count().label("items"),
        func.sum(rows.c.awaiting_vswr).label("awaiting"),
        func.sum(case((rows.c.factory_number.is_not(None), 1), else_=0)).label("numbered"),
        func.sum(case((or_(rows.c.vswr == 1, rows.c.checks > 0), 1), else_=0)).label("measured"),
        func.sum(rows.c.qc_ok).label("passed"), func.sum(rows.c.no_qc).label("no_qc"),
        func.sum(rows.c.passport).label("passports"), func.max(rows.c.vswr).label("vswr"),
        *(func.max(rows.c[f"k_{kind}"]).label(f"k_{kind}") for kind in CHECK_ORDER),
        func.min(rows.c.activity).label("first"), func.max(rows.c.activity).label("last"),
    ).where(*_period_where(rows, date_from, date_to), *(where(rows) if where else ())).group_by(rows.c.task_id, rows.c.status)
    result: dict[UUID, dict[str, _Agg]] = defaultdict(dict)
    for row in session.execute(query).all():
        result[row.task_id][row.status] = _Agg(
            items=int(row.items), numbered=int(row.numbered or 0), measured=int(row.measured or 0),
            passed=int(row.passed or 0), no_qc=int(row.no_qc or 0), awaiting=int(row.awaiting or 0), passports=int(row.passports or 0),
            vswr=bool(row.vswr), kinds={kind for kind in CHECK_ORDER if getattr(row, f"k_{kind}")},
            first=as_utc(row.first) if row.first is not None else None,
            last=as_utc(row.last) if row.last is not None else None)
    return result


def _goods_by_kb(session) -> dict[str, dict[str, Any]]:
    """Склад ГП по КБ (`kit_stage_key`): строка, первый и последний ход журнала и последний ход «в отгружено». Строк ~300,
    ходы — агрегатами, не построчно."""
    moves = FinishedGoodMoveRow
    span = {row.finished_good_id: (row.first, row.last) for row in session.execute(select(
        moves.finished_good_id, func.min(moves.occurred_at).label("first"), func.max(moves.occurred_at).label("last"),
    ).group_by(moves.finished_good_id)).all()}
    shipped = {row.finished_good_id: row.last for row in session.execute(select(
        moves.finished_good_id, func.max(moves.occurred_at).label("last"),
    ).where(moves.to_state == "shipped", moves.kind != "reassign").group_by(moves.finished_good_id)).all()}
    # Исправление позиции (0272) приносит КБ штуки, которые уехали раньше: дата — отгрузки той отправки, не исправления.
    left = aliased(FinishedGoodMoveRow)
    for row in session.execute(select(moves.finished_good_id, func.max(left.occurred_at).label("last")).join(
            left, left.shipment_id == moves.shipment_id).where(
            moves.kind == "reassign", moves.to_state == "shipped", left.kind == "ship").group_by(moves.finished_good_id)).all():
        shipped[row.finished_good_id] = max(shipped.get(row.finished_good_id, row.last), row.last)
    result = {}
    columns = (FinishedGoodRow.id, FinishedGoodRow.project, FinishedGoodRow.item_index, FinishedGoodRow.name, FinishedGoodRow.grn,
               FinishedGoodRow.ordered, FinishedGoodRow.accepted, FinishedGoodRow.shipped, FinishedGoodRow.sent,
               FinishedGoodRow.received_at, FinishedGoodRow.location)
    for good in session.execute(select(*columns)).all():   # колонками: строки живут после закрытия сессии
        first, last = span.get(good.id, (None, None))
        result[kit_stage_key(good.project, good.item_index)] = {
            "row": good, "first": first, "last": last, "shipped": shipped.get(good.id)}
    return result


def _goods_info(entry: dict[str, Any] | None) -> dict[str, Any] | None:
    """Строка склада ГП для группы: штуки КБ (не изделия) и дата последней отгрузки."""
    if entry is None:
        return None
    good = entry["row"]
    return {"grn": good.grn or "", "ordered": _number(good.ordered), "accepted": _number(good.accepted),
            "packed": _number(good.shipped), "sent": _number(good.sent), "state": _goods_state(good),
            "shipped_at": _day(entry["shipped"]).isoformat() if entry["shipped"] is not None else None}


@dataclass
class _Archive:
    """Архивные изделия КБ и штуки склада сверх изделий: первые `shipped` по k — «Отгружено», следующие `handed` —
    «Сдано на ГП», хвост (`tail`, k > `k_hand`) — записанный статус; `extra` — штуки склада без номеров. Границы по k
    (`bounds`): 0 — таких изделий нет, ALL_POSITIONS — все."""
    entry: dict[str, Any]
    total: int
    shipped: int
    handed: int
    tail: dict[str, int]
    extra: dict[str, int]
    k_ship: int | None = None
    k_hand: int | None = None

    def moment(self, status: str) -> datetime | None:
        """Дата архивного изделия: «Отгружено» — последняя отгрузка КБ, иначе — приёмка на склад ГП."""
        good = self.entry["row"]
        received = datetime.combine(good.received_at, time.min, tzinfo=UTC) if good.received_at else self.entry["first"]
        sent = self.entry["shipped"] or self.entry["last"]
        moment = (sent or received) if status == SHIPPED else (received or sent)
        return as_utc(moment) if moment is not None else None

    def counts(self) -> dict[str, int]:
        return {SHIPPED: self.shipped + self.tail.get(SHIPPED, 0), HANDED: self.handed + self.tail.get(HANDED, 0)}

    def parts(self, date_from: date | None, date_to: date | None) -> dict[str, tuple[int, datetime | None]]:
        """Все архивные изделия КБ по статусу под отбором периода: {статус: (штук, дата)}."""
        return {name: (count, self.moment(name)) for name, count in self.counts().items()
                if count and _in_period(self.moment(name), date_from, date_to)}

    def k_at(self, session, rank: int) -> int:
        if rank <= 0:
            return 0
        return ALL_POSITIONS if rank >= self.total else _k_at(session, self.entry["row"].id, rank)

    def bounds(self, session) -> tuple[int, int]:
        """(последний k «Отгружено», последний k «Сдано на ГП») из выведенных — поиском по индексу (finished_good_id, k)."""
        if self.k_ship is None:
            self.k_ship = self.k_at(session, self.shipped)
        if self.k_hand is None:
            self.k_hand = self.k_at(session, self.shipped + self.handed)
        return self.k_ship, self.k_hand

    def derive(self, k: int, stored: str) -> tuple[str, bool]:
        """(статус, выведен ли) архивного изделия по его k; границы уже прочитаны (`bounds`)."""
        if k <= self.k_ship:
            return SHIPPED, True
        if k <= self.k_hand:
            return HANDED, True
        return stored, False

    def status_sql(self, k_ship=None, k_hand=None):
        """Выведенный статус архивного изделия в SQL — одно правило для карточки (границы этой КБ) и списка изделий
        (`k_ship`/`k_hand` — колонки VALUES-CTE границ всех архивных КБ)."""
        archive = ProductionArchiveItemRow
        return case((archive.item_serial <= (self.k_ship if k_ship is None else k_ship), SHIPPED),
                    (archive.item_serial <= (self.k_hand if k_hand is None else k_hand), HANDED), else_=archive.status)


def _k_at(session, good_id: UUID, rank: int) -> int:
    """k архивного изделия на месте `rank` (с 1) по индексу (finished_good_id, k)."""
    archive = ProductionArchiveItemRow
    return session.scalar(select(archive.item_serial).where(archive.finished_good_id == good_id)
                          .order_by(archive.item_serial).offset(rank - 1).limit(1))


def _archives(session, goods: dict[str, dict[str, Any]], served: dict[str, tuple[int, int]],
              with_serials: set[str], *, keys: set[str] | None = None) -> dict[str, _Archive]:
    """Архив и штуки сверх изделий по КБ: число архивных изделий — COUNT по индексу (finished_good_id, k), граница
    выведенных — одним поиском по тому же индексу, записанные статусы — GROUP BY только хвоста после границы (обычно
    его нет: склад отгрузил и сдал весь архив). Изделия не читаются."""
    archive = ProductionArchiveItemRow
    wanted = {key: entry for key, entry in goods.items() if keys is None or key in keys}
    query = select(archive.finished_good_id, func.count()).group_by(archive.finished_good_id)
    if keys is not None:
        query = query.where(archive.finished_good_id.in_([entry["row"].id for entry in wanted.values()] or [None]))
    totals = {good_id: int(count) for good_id, count in session.execute(query).all()}
    result = {}
    for key, entry in wanted.items():
        good = entry["row"]
        total = totals.get(good.id, 0)
        if not total and key not in with_serials:
            continue
        sent, accepted = int(good.sent or 0), int(good.accepted or 0)
        served_ship, served_hand = served.get(key, (0, 0))
        shipped = min(max(sent - served_ship, 0), total)
        handed = min(max(max(accepted - sent, 0) - served_hand, 0), total - shipped)
        extra = {SHIPPED: sent - served_ship - shipped, HANDED: max(accepted - sent, 0) - served_hand - handed}
        found = _Archive(entry=entry, total=total, shipped=shipped, handed=handed, tail={}, extra=extra)
        if shipped + handed < total:
            found.k_hand = found.k_at(session, shipped + handed)
            found.tail = {status: int(count) for status, count in session.execute(
                select(archive.status, func.count()).where(archive.finished_good_id == good.id,
                                                           archive.item_serial > found.k_hand)
                .group_by(archive.status)).all()}
        result[key] = found
    return result


@dataclass(frozen=True)
class _Hit:
    """Найденный точным номером: КБ (ключ), группа изделия задания или архивное изделие; ключ None — номера нет."""
    key: str | None
    raw: tuple[str, str] | None = None
    serial_id: UUID | None = None
    archive: Any = None


@dataclass(frozen=True)
class _Search:
    """Поиск реестра — одно правило для списка и карточки. Точный заводской номер (`hit`) — только его КБ (в карточке —
    только это изделие). Иначе изделие подходит, если все слова есть в его тексте (у изделия задания — проект, КБ,
    наименование и номер задания; у архивного — проект, КБ и наименование строки склада: задания у него нет) или если
    его заводской номер содержит набранное (`patterns` — часть номера одним словом с цифрой: «КБ1.10», «0042»)."""
    hit: _Hit | None = None
    words: tuple[str, ...] = ()
    patterns: tuple[str, ...] = ()
    dialect: str = ""

    @property
    def narrows(self) -> bool:
        return self.hit is not None or bool(self.words)

    def numbers(self, number_column) -> list[Any]:
        """Номер содержит набранное — поиском подстроки с учётом регистра (номера хранятся в верхнем): на SQLite
        instr() вчетверо быстрее LIKE, на PostgreSQL — strpos()."""
        if self.dialect == "sqlite":
            return [func.instr(number_column, pattern) > 0 for pattern in self.patterns]
        if self.dialect == "postgresql":
            return [func.strpos(number_column, pattern) > 0 for pattern in self.patterns]
        return [number_column.contains(pattern, autoescape=True) for pattern in self.patterns]


def _search(uow, q: str, *, cancelled: bool) -> _Search:
    hit = _find_number(uow, q, cancelled=cancelled)
    if hit is not None:
        return _Search(hit=hit)
    token = q.strip()
    patterns: tuple[str, ...] = ()
    if token and not any(char.isspace() for char in token) and any(char.isdigit() for char in token):
        # Хранимые номера — в верхнем регистре, «FRX.» латиницей, проект и изделие кириллицей (латинские двойники
        # набранного — как у ключа скана 0222).
        upper = token.upper()
        cyrillic = upper.translate(_LOOKALIKE).replace("FRХ", "FRX")
        patterns = tuple(dict.fromkeys((upper, cyrillic, _KB_TYPED.sub("КБ", cyrillic))))
    return _Search(words=tuple(word for word in _fold(q).split() if word), patterns=patterns,
                   dialect=uow.session.get_bind().dialect.name)


def _find_number(uow, q: str, *, cancelled: bool) -> _Hit | None:
    """Заводской номер в поиске — точным совпадением по UNIQUE (изделие задания или архив); не номер — None."""
    candidates = stored_number_candidates(q)
    if not candidates:
        return None
    serial, task = ProductionSerialRow, ProductionTaskRow
    query = select(serial.id, task.project, task.item).join(task, task.id == serial.task_id) \
        .where(serial.factory_number.in_(candidates))
    if not cancelled:
        query = query.where(task.status != CANCELLED_TASK)
    row = uow.session.execute(query.limit(1)).first()
    if row is not None:
        return _Hit(key=kit_stage_key(row.project, row.item), raw=(row.project, row.item), serial_id=row.id)
    archived = uow.serials.archive_by_factory_number(q)
    if archived is not None:
        return _Hit(key=kit_stage_key(archived.project, archived.item_index), archive=archived)
    return _Hit(key=None)


def _hit_part(session, found: _Archive, hit: _Hit, date_from: date | None, date_to: date | None
              ) -> dict[str, tuple[int, datetime | None]]:
    """Архивное изделие, найденное точным номером, по выведенному статусу: {статус: (1, дата)} или {}, если номер — не
    архивный этой КБ или изделие не в периоде."""
    item = hit.archive
    if item is None or not found.total or item.finished_good_id != found.entry["row"].id:
        return {}
    found.bounds(session)
    name, _derived = found.derive(item.item_serial, item.status)
    moment = found.moment(name)
    return {name: (1, moment)} if _in_period(moment, date_from, date_to) else {}


def _no_serial_group(entry: dict[str, Any]) -> dict[str, Any]:
    """КБ, принятая или отгруженная складом без заводских номеров: штуки склада вместо изделий."""
    good = entry["row"]
    sent, accepted = int(good.sent or 0), int(good.accepted or 0)
    received = datetime.combine(good.received_at, time.min, tzinfo=UTC) if good.received_at else None
    first = as_utc(received) if received else (as_utc(entry["first"]) if entry["first"] is not None else None)
    last = as_utc(entry["last"]) if entry["last"] is not None else first   # даты группы: приёмка … последний ход журнала
    counts = _zero_counts()
    counts["Отгружено"], counts["Сдано на ГП"] = sent, max(accepted - sent, 0)
    return {
        "key": f"{good.project}␟{good.item_index}", "project": good.project, "item": good.item_index, "name": good.name or "",
        "tasks": [], "quantity": int(good.ordered or 0), "items": 0, "counts": counts, "numbered": 0, "measured": 0,
        "passed": 0, "accepted_qc": 0, "no_qc": 0, "handed_without_qc": 0, "awaiting_vswr": 0, "unaccounted": max(int(good.ordered or 0) - sent - max(accepted - sent, 0), 0),
        "warehouse_conflict": None, "passports": 0, "controls": [], "date_from": _day(first).isoformat() if first else "",
        "date_to": _day(last).isoformat() if last else "", "last": last.isoformat() if last else "",
        "cancelled": False, "no_serials": True, "unnumbered": 0, "archive": 0, "goods": _goods_info(entry),
    }


def _keep_group(group: dict[str, Any], *, q: str, project: str, date_from: date | None, date_to: date | None) -> bool:
    """Отбор группы без изделий: проект, слова по проекту, КБ и наименованию, период пересекается с датами группы."""
    if _fold(project.strip()) and _fold(group["project"]) != _fold(project.strip()):
        return False
    if (date_from or date_to) and not group["date_to"]:
        return False
    if date_from and group["date_to"] < date_from.isoformat():
        return False
    if date_to and group["date_from"] > date_to.isoformat():
        return False
    text = _fold(f"{group['project']} {group['item']} {group['name']}")
    return all(word in text for word in _fold(q).split())


def _controls(agg: _Agg) -> list[str]:
    """Чем изделия КБ проверяли (виды проверок попыток ОТК и замер КСВН) — по порядку чек-листа."""
    seen = agg.kinds | ({"vswr"} if agg.vswr else set())
    return [kind for kind in CHECK_ORDER if kind in seen]


def _settle_extra(extra: dict[str, int], stats: dict[str, _Agg], archive: dict[str, tuple[int, datetime | None]],
                  entry: dict[str, Any] | None) -> tuple[dict[str, int], dict[str, int] | None]:
    """Штуки склада сверх изделий КБ минус брак: склад принимает коробку целиком, а забракованное изделие лежит в ней же
    (приёмка ОТК коробкой), поэтому «склад принял 40, годных 39» — не «+1 без №». Возвращает штуки без номеров (уже без
    объяснённых браком) и `{accepted, good}`, когда что-то объяснено (REG-1217-03)."""
    surplus = sum(max(pieces, 0) for pieces in extra.values())
    defects = stats["Брак"].items if "Брак" in stats else 0   # только брак: «На доработке» вернётся, склад его не принимал
    absorbed = min(surplus, defects)
    if not absorbed or entry is None:
        return extra, None
    net, left = dict(extra), absorbed
    for name in (HANDED, SHIPPED):
        take = min(max(net.get(name, 0), 0), left)
        net[name] = net.get(name, 0) - take
        left -= take
    # Годные — принятые ОТК и сданные/отгруженные; «В работе» (ещё не принято) в годные не идёт.
    good = sum(stats[name].items for name in ("Принято ОТК", HANDED, SHIPPED) if name in stats) \
        + sum(pieces for pieces, _m in archive.values())
    return net, {"accepted": int(entry["row"].accepted or 0), "good": good}


def _group(project: str, kb: str, tasks: list[dict[str, Any]], stats: dict[str, _Agg], goods: dict[str, Any] | None = None,
           extra: dict[str, int] | None = None, status: str = "",
           archive: dict[str, tuple[int, datetime | None]] | None = None, quantity: int | None = None,
           conflict: dict[str, int] | None = None, complete: bool = True) -> dict[str, Any]:
    """Группа КБ из свода изделий по статусам (`stats`, уже под вкладкой), архивных изделий по статусам (`archive`) и
    штук склада без номеров (`extra`, в счётчики — по выбранному статусу). `complete` — счётчики без отбора: только
    тогда считается `unaccounted` (заказано минус всё учтённое по статусам)."""
    agg, counts = _Agg(), _zero_counts()
    for name, part in stats.items():
        agg.add(part)
        counts[name] = counts.get(name, 0) + part.items
    archive = archive or {}
    archived = 0
    for name, (pieces, _moment) in archive.items():
        counts[name] += pieces
        archived += pieces
    unnumbered = 0
    for name, pieces in (extra or {}).items():
        if pieces and (not status or name == status):
            counts[name] += pieces
            unnumbered += pieces
    shipped = as_utc(goods["shipped"]) if goods is not None and goods["shipped"] is not None else None
    own = [moment for moment in (agg.first, agg.last) if moment is not None] + [
        moment for pieces, moment in archive.values() if pieces and moment is not None]
    moments = own + ([shipped] if shipped else [])
    if not agg.items and not archived and goods is not None:   # под вкладкой — только штуки склада: даты из журнала
        moments += [as_utc(goods[key]) for key in ("first", "last") if goods[key] is not None]
    dates = sorted(_day(moment).isoformat() for moment in (own or moments)) or [""]
    ordered = sorted(tasks, key=lambda task: task["number"])
    total = quantity if quantity is not None else sum(task["quantity"] for task in tasks if not task["cancelled"])
    accounted = sum(value for name, value in counts.items() if name != CANCELLED_STATUS)
    return {
        "key": f"{project}␟{kb}", "project": project, "item": kb,
        "name": next((task["name"] for task in ordered if task["name"]), (goods["row"].name or "") if goods is not None else ""),
        "tasks": [{"id": task["id"], "number": task["number"], "quantity": task["quantity"], "cancelled": task["cancelled"]}
                  for task in ordered],
        "quantity": total,
        # Заказано, но нигде не учтено (ни изделием, ни штукой склада): шапка «460 шт» против строк по 60 (REG-LIST).
        "unaccounted": max(total - accounted, 0) if complete and not status else None,
        "warehouse_conflict": conflict,
        "items": agg.items + archived, "counts": counts,
        "numbered": agg.numbered + archived,
        "measured": agg.measured,
        "passed": agg.passed,
        "accepted_qc": agg.passed,   # принято решением ОТК (попытка «Годен» или приёмка коробкой)
        # Сдано на ГП / отгружено без решения ОТК — только изделия заданий: у архивных ОТК не было по определению (тег «номера в ERP»).
        "no_qc": agg.no_qc,
        "handed_without_qc": agg.no_qc,
        "awaiting_vswr": agg.awaiting,
        "passports": agg.passports,
        "controls": _controls(agg),
        "date_from": dates[0], "date_to": dates[-1],
        "last": max(moments).isoformat() if moments else "",
        "cancelled": bool(tasks) and all(task["cancelled"] for task in tasks),
        "no_serials": False, "unnumbered": unnumbered, "archive": archived, "goods": _goods_info(goods),
    }


def _task_matches(task: dict[str, Any], words: tuple[str, ...]) -> bool:
    text = _fold(" ".join(str(value or "") for value in (task["project"], task["item"], task["name"], task["number"])))
    return all(word in text for word in words)


def _goods_matches(entry: dict[str, Any], words: tuple[str, ...], wanted_project: str) -> bool:
    good = entry["row"]
    if wanted_project and _fold(good.project) != wanted_project:
        return False
    text = _fold(f"{good.project} {good.item_index} {good.name or ''}")
    return all(word in text for word in words)


def _owner(spellings, entry: dict[str, Any] | None) -> tuple[str, str] | None:
    """Группа, к которой идут архивные изделия и штуки склада без номеров КБ — одно правило для списка и карточки, от
    отбора не зависит: первое (по проекту и КБ) написание КБ, у которого есть изделия заданий (`spellings` — группы
    заданий с изделиями, `_tasks`); ни одного — своя группа строки склада. Отбор решает только, видна ли эта группа и
    что из неё проходит: изделия её заданий не прошли, а архив прошёл — она показывается как группа одного архива."""
    raws = sorted(spellings)
    if raws:
        return raws[0]
    return (entry["row"].project, entry["row"].item_index) if entry is not None else None


def _serial_where(rows, search: _Search, matched: list[UUID] | None) -> list[Any]:
    """Отбор изделий заданий по словам и части номера (`matched` — задания, чей текст содержит все слова; None — все)."""
    if not search.words or matched is None:
        return []
    found = ([rows.c.task_id.in_(matched)] if matched else []) + search.numbers(rows.c.factory_number)
    return [or_(*found) if found else false()]


def _archive_match(found: _Archive, search: _Search) -> str:
    """Какие архивные изделия КБ проходят поиск по словам: «all» — слова есть в КБ, «numbers» — только те, чей номер
    содержит набранное, «none» — никакие."""
    if _goods_matches(found.entry, search.words, ""):
        return "all"
    return "numbers" if search.patterns else "none"


def _number_parts(session, found: list[_Archive], search: _Search, date_from: date | None, date_to: date | None
                  ) -> dict[UUID, dict[str, tuple[int, datetime | None]]]:
    """Архивные изделия КБ, чей номер содержит набранное, по выведенному статусу — один проход по номерам архива
    (границы k всех КБ — VALUES-CTE), GROUP BY по КБ и статусу."""
    archive = ProductionArchiveItemRow
    if not found or not search.patterns:
        return {}
    by_good = {entry.entry["row"].id: entry for entry in found}
    bounds = (values(column("good_id", Uuid()), column("k_ship", Integer), column("k_hand", Integer), name="bounds")
              .data([(good_id, *entry.bounds(session)) for good_id, entry in by_good.items()]).cte("bounds"))
    derived = (select(archive.finished_good_id.label("good_id"), found[0].status_sql(bounds.c.k_ship, bounds.c.k_hand)
                      .label("derived")).join(bounds, bounds.c.good_id == archive.finished_good_id)
        .where(or_(*search.numbers(archive.factory_number))).subquery())
    result: dict[UUID, dict[str, tuple[int, datetime | None]]] = defaultdict(dict)
    for good_id, name, count in session.execute(select(derived.c.good_id, derived.c.derived, func.count())
                                                .group_by(derived.c.good_id, derived.c.derived)).all():
        moment = by_good[good_id].moment(name)
        if count and _in_period(moment, date_from, date_to):
            result[good_id][name] = (int(count), moment)
    return result


@router.get("")
def production_registry(
    _principal: Annotated[Principal, Depends(registry_principal)],
    uow_factory: Factory,
    techcards: Annotated[Callable[[], Any] | None, Depends(techcards_uow_factory)] = None,
    q: Annotated[str, Query(max_length=200)] = "",
    project: Annotated[str, Query(max_length=255)] = "",
    status: StatusFilter = "",
    date_from: date | None = None,
    date_to: date | None = None,
    cancelled: bool = False,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 100,
) -> dict:
    """Группы «проект → КБ» с изделиями по отбору, свежие первыми; `counts` — изделия по статусам без фильтра статуса,
    `projects` — проекты реестра для фильтра."""
    wanted_project = _fold(project.strip())
    held = _held(uow_factory, techcards)
    with uow_factory() as uow:
        session = uow.session
        goods = _goods_by_kb(session)
        tasks = _tasks(session, cancelled=cancelled)
        search = _search(uow, q, cancelled=cancelled)
        hit = search.hit
        # Точный номер: свод только КБ номера (все её задания, и отменённые — порядок выдачи их не берёт).
        cuts, served = _allocation(session, goods, None if hit is None else {
            task_id for task_id, task in _tasks(session, cancelled=True).items()
            if hit.key == kit_stage_key(task["project"], task["item"])})
        task_keys = {kit_stage_key(task["project"], task["item"]) for task in tasks.values()}
        archives = _archives(session, goods, served, task_keys, keys=None if hit is None else {hit.key})
        if hit is None:
            matched = [task_id for task_id, task in tasks.items() if _task_matches(task, search.words)]
            stats = _task_stats(session, cuts, cancelled=cancelled, date_from=date_from, date_to=date_to, held=held,
                                where=lambda rows: _serial_where(rows, search, None if len(matched) == len(tasks) else matched))
        else:   # точный номер: свод только этого изделия (счётчики и вкладки — по нему одному, не по всей КБ)
            stats = {}
            if hit.serial_id is not None and hit.raw is not None:
                ids = {task_id for task_id, task in tasks.items() if (task["project"], task["item"]) == hit.raw}
                stats = _task_stats(session, {cut: bounds for cut, bounds in cuts.items() if cut[0] in ids},
                                    cancelled=cancelled, date_from=date_from, date_to=date_to, held=held,
                                    project=hit.raw[0], item=hit.raw[1],
                                    where=lambda rows: [rows.c.serial_id == hit.serial_id])

        def task_kept(task: dict[str, Any]) -> bool:
            if wanted_project and _fold(task["project"]) != wanted_project:
                return False
            raw = (task["project"], task["item"])
            return hit is None or (raw == hit.raw if hit.raw is not None else kit_stage_key(*raw) == hit.key)

        # Свод по группам: задания под отбором, их изделия по статусам (статус уже выведен в SQL).
        stats_of: dict[tuple[str, str], dict[str, _Agg]] = defaultdict(lambda: defaultdict(_Agg))
        statuses_of: dict[tuple[str, str], dict[UUID, set[str]]] = defaultdict(dict)
        for task_id, by_status in stats.items():
            task = tasks.get(task_id)
            if task is None or not task_kept(task):
                continue
            raw = (task["project"], task["item"])
            for name, part in by_status.items():
                stats_of[raw][name].add(part)
            statuses_of[raw][task_id] = set(by_status)
        counts = _zero_counts()
        for by_status in stats_of.values():
            for name, part in by_status.items():
                counts[name] = counts.get(name, 0) + part.items
        # Архив и штуки склада без номеров — к одной группе КБ (`_owner`), чтобы два написания проекта не удвоили их.
        spellings: dict[str, set[tuple[str, str]]] = defaultdict(set)
        for task in tasks.values():
            spellings[kit_stage_key(task["project"], task["item"])].add((task["project"], task["item"]))
        extra_of: dict[tuple[str, str], dict[str, int]] = {}
        conflict_of: dict[tuple[str, str], dict[str, int]] = {}
        archive_of: dict[tuple[str, str], dict[str, tuple[int, datetime | None]]] = {}
        archive_only: set[tuple[str, str]] = set()
        # КБ, чьи задания подходят словами поиска (без поиска — все): у них в отборе вся КБ, со штуками без номеров.
        word_keys = set() if hit is not None else {
            kit_stage_key(task["project"], task["item"]) for task in tasks.values() if _task_matches(task, search.words)}
        owners = {key: _owner(spellings.get(key, ()), found.entry) for key, found in archives.items()}
        owners = {key: owner for key, owner in owners.items() if not wanted_project or _fold(owner[0]) == wanted_project}
        matches = {key: _archive_match(archives[key], search) for key in owners if archives[key].total and hit is None}
        by_number = _number_parts(session, [archives[key] for key, match in matches.items() if match == "numbers"],
                                  search, date_from, date_to)
        for key, owner in owners.items():
            found = archives[key]
            parts: dict[str, tuple[int, datetime | None]] = {}
            if hit is not None:
                # Точный номер — только это изделие: архивный номер — одна строка архива, номер изделия задания — архив
                # КБ не показываем (в карточке тоже только это изделие).
                parts = _hit_part(session, found, hit, date_from, date_to) if hit.key == key else {}
            elif matches.get(key) == "all":
                parts = found.parts(date_from, date_to)
            elif matches.get(key) == "numbers":
                parts = by_number.get(found.entry["row"].id, {})
            if owner not in stats_of and not parts:   # группа владельца под отбором не видна
                continue
            if owner not in stats_of:
                archive_only.add(owner)
            if parts:
                archive_of[owner] = parts
            # Штуки склада без номеров — когда КБ нашлась словами (её задание, проект, наименование или строка склада); найдена
            # только номером или его частью — штук без номеров в отборе нет.
            extra = found.extra if hit is None and (key in word_keys or _goods_matches(found.entry, search.words, "")) else {}
            extra, conflict = _settle_extra(extra, stats_of.get(owner, {}), parts, found.entry)
            if conflict is not None:
                conflict_of[owner] = conflict
            extra_of[owner] = extra
            for name, (pieces, _moment) in parts.items():
                counts[name] += pieces
            for name, pieces in extra.items():
                counts[name] += pieces

    bare_all = [_no_serial_group(entry) for key, entry in goods.items()
                if key not in task_keys and not (key in archives and archives[key].total)
                and ((entry["row"].accepted or 0) > 0 or (entry["row"].sent or 0) > 0)]
    projects = sorted({task["project"] for task in tasks.values()} | {group["project"] for group in bare_all}
                      | {found.entry["row"].project for key, found in archives.items()
                         if found.total and key not in task_keys}, key=_fold)
    bare = [] if hit is not None else [
        group for group in bare_all if _keep_group(group, q=q, project=project, date_from=date_from, date_to=date_to)]
    for group in bare:   # штуки склада без изделий
        for name in ("Сдано на ГП", "Отгружено"):
            counts[name] += group["counts"][name]
    # Под вкладкой статуса у группы без номеров — только штуки этого статуса, как у групп с изделиями.
    bare = [{**group, "unaccounted": None,
             "counts": {name: (value if name == status else 0) for name, value in group["counts"].items()}}
            if status else group for group in bare if not status or group["counts"].get(status)]

    # Без отбора (статус, период, слова) счётчики группы полные — только тогда «не учтено» что-то значит.
    complete = not status and not date_from and not date_to and not q.strip() and hit is None
    groups = []
    for raw in set(stats_of) | set(archive_of) | set(extra_of):
        found_stats = {name: part for name, part in stats_of.get(raw, {}).items()
                       if part.items and (not status or name == status)}
        parts = {name: part for name, part in archive_of.get(raw, {}).items() if not status or name == status}
        extra = extra_of.get(raw, {})
        if not found_stats and not parts and not any(pieces for name, pieces in extra.items() if not status or name == status):
            continue
        group_tasks = [tasks[task_id] for task_id, names in statuses_of.get(raw, {}).items()
                       if not status or status in names]
        entry = goods.get(kit_stage_key(*raw))
        groups.append(_group(raw[0], raw[1], group_tasks, found_stats, entry, extra, status, parts,
                             quantity=int(entry["row"].ordered or 0) if raw in archive_only and entry is not None else None,
                             conflict=conflict_of.get(raw), complete=complete))
    groups.extend(bare)
    # Заказы — свежие первыми (последнее событие его КБ), КБ внутри заказа — по номеру: КБ1, КБ2, …, КБ10.
    fresh: dict[str, str] = {}
    for group in groups:
        fresh[group["project"]] = max(fresh.get(group["project"], ""), group["last"])
    groups.sort(key=lambda group: (group["project"], _natural(group["item"])))
    groups.sort(key=lambda group: fresh[group["project"]], reverse=True)
    pieces = sum(group["counts"][name] for group in bare for name in (("Сдано на ГП", "Отгружено") if not status else (status,)))
    pieces += sum(group["items"] + group["unnumbered"] for group in groups if not group["no_serials"])
    return {"groups": groups[offset:offset + limit], "total": len(groups), "items": pieces, "offset": offset,
            "unaccounted": sum(group["unaccounted"] or 0 for group in groups),
            "limit": limit, "counts": counts, "projects": projects, "exact": hit is not None and hit.key is not None}


def _plan(task_id: str, factory, techcards, refs, now: datetime) -> dict[str, Any] | None:
    """Чек-лист ОТК КБ из ЭТК задания — тот, по которому карточка изделия ОТК открывает попытку."""
    from app.modules.production.qc_checklist import build_checklist, checklist_points
    from app.workflows.qc_items_api import _facts
    from app.workflows.qc_plan_api import build_plan

    task = _task(factory, UUID(task_id))
    with factory() as uow:
        serials = list(uow.serials.list_for_task(task.id))
    if not serials:
        return None
    plan, context = build_plan(task, now, factory, techcards, refs)
    facts = _facts(plan, context, serials[0])
    checks = build_checklist(facts)
    # Пункты критерия списком из ЭТК: сам пункт может содержать «; », резать текст критерия нельзя.
    points = checklist_points(facts).by_kind
    vswr = plan.get("vswr") or None
    loss = context.get("loss_norm") or {}
    return {
        "task_number": task.number,
        "etk": plan["etk"],
        "checks": [{"kind": check.kind, "title": check.title, "criterion": check.criterion,
                    "points": list(dict.fromkeys(points.get(check.kind) or [check.criterion])), "source": check.source,
                    "tools": check.tools, "required": check.required} for check in checks],
        "vswr": None if vswr is None else {
            "mode": vswr["mode"], "every": vswr.get("every"), "norm": vswr.get("norm_vswr_max"),
            "band_mhz": vswr.get("band_mhz"), "norm_status": vswr.get("norm_status"), "norm_reason": vswr.get("norm_reason"),
            "basis": context.get("basis"), "source": context.get("source"),
            "loss_norm_db": loss.get("loss_max_db"), "loss_reason": loss.get("reason") or "",
        },
        "instruments": [{"name": entry.get("name") or "", "number": entry.get("inventory_number") or "",
                         "purpose": entry.get("purpose") or ""} for entry in plan.get("instruments") or ()],
        "missing_instruments": list(plan.get("missing_instruments") or ()),
    }


def _plans(tasks: list[dict[str, Any]], factory, techcards, refs, now: datetime) -> tuple[dict[str, Any] | None, list[str], str]:
    """(план ОТК последнего неотменённого задания КБ, виды проверок по всем ревизиям ЭТК заданий КБ, ошибка плана).
    Задания на разных ревизиях ЭТК: колонки — объединение видов проверок, план считается раз на ревизию. Сломанная ЭТК
    или справочник не роняют карточку: план пустой, причина — в `plan_error`, колонки — по записанным проверкам."""
    live = [task for task in tasks if not task["cancelled"]] or tasks
    by_revision: dict[Any, dict[str, Any]] = {}
    for task in sorted(live, key=lambda task: task["created_at"], reverse=True):
        by_revision.setdefault(task["revision"], task)
    latest = max(live, key=lambda task: task["created_at"])
    primary: dict[str, Any] | None = None
    kinds: set[str] = set()
    errors: list[str] = []
    for revision, task in by_revision.items():
        try:
            plan = _plan(task["id"], factory, techcards, refs, now)
        except Exception as error:  # noqa: BLE001 — карточка КБ только читает: план не собрался — показать без него
            logger.exception("registry: ОТК-план задания %s (ЭТК ред. %s) не собран", task["number"], revision)
            errors.append(f"план ОТК задания {task['number']} не собран: {error}")
            continue
        if plan is None:
            continue
        if task["id"] == latest["id"]:
            primary = plan
        kinds.update(check["kind"] for check in plan["checks"]
                     if not (check["kind"] == "vswr" and plan["vswr"] is not None and plan["vswr"]["mode"] == "none"))
    return primary, [kind for kind in CHECK_ORDER if kind in kinds], "; ".join(errors)


def _needs_withheld(row: dict[str, Any]) -> bool:
    """Строке нужен ответ «удержано ли замером КСВН» (`_passport_state`): изделие задания с решением ОТК без паспорта,
    не брак, не доработка, не отменённое задание."""
    if row.get("archive") or row.get("passport") is not None:
        return False
    decided = row.get("accepted_by") or row.get("awaiting_vswr") or (row.get("qc") or {}).get("state") == "accepted"
    return bool(decided) and row.get("status") not in ("Брак", "На доработке", CANCELLED_STATUS)


def _passport_state(row: dict[str, Any], withheld: dict[UUID, str]) -> tuple[str | None, str]:
    """(паспорт, почему ждёт) строки реестра — то же правило, что в окне изделия ОТК (`qc_items_api.passport_ready`):
    «issued» — документ паспорта есть; «ready» — принято ОТК, документа ещё нет (печатается из окна изделия); «waiting» —
    ОТК решило, но годного замера КСВН, которого требует ЭТК (с выборкой группы, `withheld_serials`), нет, или ЭТК задания
    не прочитана (`otk_sample.UNREAD_REASON` — принятое коробкой тоже ждёт) — причина текстом; иначе None."""
    if row.get("passport") is not None:
        return "issued", ""
    decided = row.get("accepted_by") or row.get("awaiting_vswr") or (row.get("qc") or {}).get("state") == "accepted"
    if not decided or row.get("status") in ("Брак", "На доработке", CANCELLED_STATUS):
        return None, ""
    reason = withheld.get(UUID(row["serial_id"])) if row.get("serial_id") else None
    return ("waiting", reason) if reason is not None else ("ready", "")


def passport_reason(state: str | None, gap: str) -> str:
    """Код причины «паспорт ждёт» для экрана: `ETK_UNREAD` — ЭТК задания не прочитана, `VSWR` — нет годного замера КСВН,
    которого требует ЭТК; не ждёт — ""."""
    from app.workflows.otk_sample import reason_code

    return reason_code(gap) if state == "waiting" else ""


def _set_passport_states(rows: list[dict[str, Any]], uow_factory, techcards, reasons: dict[UUID, str],
                         checked: frozenset[UUID], read_tasks: frozenset[UUID],
                         etk_cache: dict[tuple, Any] | None = None) -> None:
    """Паспорт строк страницы (`passport_state`, `vswr_gap`) — по правилу окна изделия (удержанные замером КСВН — «ждёт»).
    Ответ нужен только строкам с решением ОТК без паспорта (не брак, не доработка, не отменённое): у заданий, чью ЭТК уже
    прочитал `_held_reasons` (`read_tasks`, проверены все их изделия с решением без паспорта — `checked`), он есть; ЭТК
    остальных заданий страницы читается один раз. Одно правило для карточки КБ и списка «По изделиям»."""
    from app.workflows.qc_items_api import withheld_serials

    rest = [row for row in rows if _needs_withheld(row)
            and UUID(row["serial_id"]) not in checked and UUID(row["task_id"]) not in read_tasks]
    withheld = dict(reasons)
    if rest:
        withheld.update(withheld_serials(uow_factory, techcards, {UUID(row["task_id"]) for row in rest},
                                         {UUID(row["serial_id"]) for row in rest}, etk_cache))
    for row in rows:
        row["passport_state"], row["vswr_gap"] = _passport_state(row, withheld)
        row["passport_reason"] = passport_reason(row["passport_state"], row["vswr_gap"])


def _set_open_words(rows: list[dict[str, Any]], uow_factory, techcards, etk_cache: dict[tuple, Any]) -> None:
    """Начатая проверка ОТК — теми же словами, что на доске и в окне изделия («Ждёт замера», «Проверяется»): одно состояние —
    одно слово (`qc_items_api.open_state_names`). Страница без начатых проверок не читает ничего."""
    from app.workflows.qc_items_api import open_state_names

    started = [row for row in rows if (row.get("qc") or {}).get("state") == ReviewState.OPEN.value and row["status"] == "В работе"]
    if not started:
        return
    words = open_state_names(uow_factory, techcards, {UUID(row["serial_id"]): UUID(row["task_id"]) for row in started}, etk_cache)
    for row in started:
        row["qc"]["state_name"] = words[UUID(row["serial_id"])]


def _items(session, ids: list[UUID]) -> dict[UUID, dict[str, Any]]:
    """Изделия страницы карточки со всем, что о них известно (не больше `MAX_LIMIT` строк, чтение кусками по IN)."""
    if not ids:
        return {}
    serial, task = ProductionSerialRow, ProductionTaskRow
    chunks = [ids[start:start + CHUNK] for start in range(0, len(ids), CHUNK)]
    pairs = [row for chunk in chunks for row in session.execute(select(
        serial.id, serial.position, serial.status, serial.factory_number, serial.current_box_id, serial.finished_goods_grn,
        task.id.label("task_id"), task.number.label("task_number"), task.status.label("task_status"), task.quantity,
        task.project, task.item, task.name, task.created_at, task.techcard_revision, task.qc_norm_revision,
    ).join(task, task.id == serial.task_id).where(serial.id.in_(chunk))).all()]
    measure = ProductionVswrMeasurementRow
    measurements = _latest_by_attempt(row for chunk in chunks for row in session.execute(select(
        measure.serial_id, measure.attempt, measure.max_vswr, measure.max_vswr_mhz, measure.norm_vswr_max,
        measure.verdict, measure.loss_peak_db, measure.loss_norm_db, measure.loss_verdict, measure.measured_at,
        measure.verdict_manual, measure.file_meta, box_marks()[1],
    ).where(measure.serial_id.in_(chunk))).all())
    review = ProductionQcReviewRow
    reviews = _latest_by_attempt(row for chunk in chunks for row in session.execute(select(
        review.id, review.serial_id, review.attempt, review.state, review.etk_revision, review.inspector_name,
        review.decided_at, review.defect_number).where(review.serial_id.in_(chunk))).all())
    checks: dict[UUID, dict[str, dict[str, Any]]] = defaultdict(dict)
    review_ids = [row.id for row in reviews.values()]
    for start in range(0, len(review_ids), CHUNK):
        for row in session.execute(select(
                ProductionQcReviewCheckRow.review_id, ProductionQcReviewCheckRow.kind, ProductionQcReviewCheckRow.result,
                ProductionQcReviewCheckRow.value, ProductionQcReviewCheckRow.checked_by, ProductionQcReviewCheckRow.checked_at,
        ).where(ProductionQcReviewCheckRow.review_id.in_(review_ids[start:start + CHUNK]))).all():
            checks[row.review_id][row.kind] = {
                "result": row.result, "value": row.value or "", "checked_by": row.checked_by or "",
                "checked_at": row.checked_at.isoformat() if row.checked_at else None}
    box_ids = {row.current_box_id for row in pairs if row.current_box_id is not None}
    boxes = {row.id: row for row in session.execute(select(
        ProductionBoxRow.id, ProductionBoxRow.number, ProductionBoxRow.code).where(ProductionBoxRow.id.in_(box_ids))).all()} \
        if box_ids else {}
    grns = {row.finished_goods_grn for row in pairs if row.finished_goods_grn}
    goods = {row.grn: row for row in session.scalars(select(FinishedGoodRow).where(FinishedGoodRow.grn.in_(grns)))} \
        if grns else {}
    documents = SqlAlchemyPassportDocumentRepository(session).latest_by_serial(ids)

    result = {}
    for row in pairs:
        measured = measurements.get(row.id)
        decided = reviews.get(row.id)
        document = documents.get(row.id)
        box = boxes.get(row.current_box_id) if row.current_box_id else None
        good = goods.get(row.finished_goods_grn) if row.finished_goods_grn else None
        decision_at = decided.decided_at if decided is not None else None
        activity = decision_at or (measured.measured_at if measured is not None else None) or row.created_at
        revision = decided.etk_revision if decided is not None and decided.etk_revision is not None else (
            row.qc_norm_revision if row.qc_norm_revision is not None else row.techcard_revision)
        task_cancelled = row.task_status == CANCELLED_TASK
        # Отменили задание — его незаконченные изделия не «в работе» (владелец 02.12, 708К. КБ11–13).
        status = CANCELLED_STATUS if task_cancelled and row.status in ("В работе", "На доработке") else row.status
        result[row.id] = {
            "serial_id": str(row.id), "archive": False, "factory_number": row.factory_number, "position": row.position,
            "project": row.project, "item": row.item, "name": row.name or "",
            "task_id": str(row.task_id), "task_number": row.task_number, "task_cancelled": task_cancelled,
            "etk_revision": revision, "status": status, "stored_status": status, "derived": False, "no_qc": False,
            "date": _day(activity).isoformat(),
            "checks": checks.get(decided.id, {}) if decided is not None else {},
            "vswr": None if measured is None else {
                "max_vswr": _number(measured.max_vswr), "max_vswr_mhz": _number(measured.max_vswr_mhz),
                # «Годно», ждущее подтверждения контролёра (`vswr.readiness`), — не «Годно».
                **_vswr_verdict(measured),
                "loss_db": _number(measured.loss_peak_db), "loss_norm_db": _number(measured.loss_norm_db),
                **({"loss_verdict": "undefined", "loss_verdict_name": ""} if measured.before_rework else {
                    "loss_verdict": measured.loss_verdict, "loss_verdict_name": LOSS_NAMES.get(measured.loss_verdict, "")}),
                "measured_at": measured.measured_at.isoformat(),
            },
            "qc": None if decided is None else {
                "state": decided.state, "state_name": STATE_NAMES.get(ReviewState(decided.state), decided.state),
                "decided_at": decision_at.isoformat() if decision_at else None,
                "inspector": decided.inspector_name or "", "defect_number": decided.defect_number,
            },
            "passport": None if document is None else {
                "version": document.version, "issued_at": document.issued_at.isoformat(),
                "issued_local": document.issued_local.isoformat(),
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
        }
    return result


def _archive_row(row, found: _Archive, status: str, derived: bool) -> dict[str, Any]:
    """Архивное изделие строкой карточки — в форме изделия задания: заданий, проверок, паспорта и коробки нет."""
    good = found.entry["row"]
    moment = found.moment(status)
    return {
        "serial_id": str(row.id), "archive": True, "factory_number": row.factory_number, "position": row.item_serial,
        "project": row.project, "item": row.item_index, "name": good.name or "",
        "task_id": "", "task_number": "", "task_cancelled": False, "etk_revision": None,
        "status": status, "stored_status": row.status, "derived": derived, "no_qc": False,
        "date": _day(moment).isoformat() if moment is not None else "",
        "checks": {}, "vswr": None, "qc": None, "passport": None, "box": None,
        "goods": {"grn": good.grn or "", "state": _goods_state(good), "accepted": _number(good.accepted),
                  "sent": _number(good.sent), "location": good.location or ""},
    }


def _archive_page(session, found: _Archive, *, status: str, date_from: date | None, date_to: date | None,
                  search: _Search, offset: int, limit: int) -> tuple[int, list[dict[str, Any]]]:
    """(сколько архивных изделий под отбором, страница по k). Без поиска по номеру выведенные статусы — диапазоны k до
    границ, хвост — по записанному статусу: страница читается по индексу (finished_good_id, k) без подсчёта строк. С
    частью номера — COUNT и страница по строкам КБ, чей номер содержит набранное."""
    archive = ProductionArchiveItemRow
    good_id = found.entry["row"].id
    if not found.total:
        return 0, []
    k_ship, k_hand = found.bounds(session)

    def passes(name: str) -> bool:
        return (not status or name == status) and _in_period(found.moment(name), date_from, date_to)

    if search.hit is not None:   # точный номер: только это изделие, если оно этой КБ и проходит отбор
        item = search.hit.archive
        if item is None or item.finished_good_id != good_id:
            return 0, []
        name, derived = found.derive(item.item_serial, item.status)
        if not passes(name):
            return 0, []
        row = session.scalars(select(archive).where(archive.id == item.id)).first()
        return 1, ([_archive_row(row, found, name, derived)] if offset == 0 and row is not None else [])
    match = _archive_match(found, search)
    if match == "none":
        return 0, []
    if match == "numbers":
        allowed = [name for name in (SHIPPED, HANDED) if passes(name)]
        if not allowed:
            return 0, []
        where = (archive.finished_good_id == good_id, or_(*search.numbers(archive.factory_number)),
                 found.status_sql().in_(allowed))
        shown = session.scalar(select(func.count()).select_from(archive).where(*where)) or 0
        rows = session.scalars(select(archive).where(*where).order_by(archive.item_serial).offset(offset).limit(limit))
        return shown, [_archive_row(row, found, *found.derive(row.item_serial, row.status)) for row in rows]
    segments: list[tuple[int, Any, str | None]] = []   # (штук, условие по k и статусу, выведенный статус или None)
    if found.shipped and passes(SHIPPED):
        segments.append((found.shipped, archive.item_serial <= k_ship, SHIPPED))
    if found.handed and passes(HANDED):
        segments.append((found.handed, and_(archive.item_serial > k_ship, archive.item_serial <= k_hand), HANDED))
    allowed = [name for name, pieces in found.tail.items() if pieces and passes(name)]
    if allowed:
        tail = [archive.item_serial > k_hand]
        if len(allowed) < sum(1 for pieces in found.tail.values() if pieces):
            tail.append(archive.status.in_(allowed))
        segments.append((sum(found.tail[name] for name in allowed), and_(*tail), None))
    shown, rows = sum(pieces for pieces, _where, _name in segments), []
    for pieces, where, name in segments:
        if len(rows) >= limit:
            break
        if offset >= pieces:
            offset -= pieces
            continue
        query = select(archive).where(archive.finished_good_id == good_id, where)
        for row in session.scalars(query.order_by(archive.item_serial).offset(offset).limit(limit - len(rows))):
            rows.append(_archive_row(row, found, name or row.status, name is not None))
        offset = 0
    return shown, rows


def _serial_filters(rows, search: _Search, raw: tuple[str, str], own: dict[UUID, dict[str, Any]],
                    date_from: date | None, date_to: date | None) -> list[Any]:
    """Отбор изделий заданий группы `raw` в карточке — тот же, что в списке: период, точный номер, слова, часть номера."""
    where = _period_where(rows, date_from, date_to)
    if search.hit is not None:
        found = search.hit.serial_id is not None and search.hit.raw == raw
        where.append(rows.c.serial_id == search.hit.serial_id if found else false())
    else:
        matched = [task_id for task_id, task in own.items() if _task_matches(task, search.words)]
        where += _serial_where(rows, search, None if len(matched) == len(own) else matched)
    return where


@router.get("/kb")
def production_registry_kb(
    _principal: Annotated[Principal, Depends(registry_principal)],
    uow_factory: Factory,
    techcards: Annotated[Callable[[], Any] | None, Depends(techcards_uow_factory)],
    refs: Annotated[Callable[[], Any] | None, Depends(references_uow_factory)],
    now: Annotated[datetime, Depends(shop_now)],
    project: Annotated[str, Query(min_length=1, max_length=255)],
    item: Annotated[str, Query(min_length=1, max_length=255)],
    cancelled: bool = False,
    q: Annotated[str, Query(max_length=200)] = "",
    status: StatusFilter = "",
    date_from: date | None = None,
    date_to: date | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 200,
) -> dict:
    """Карточка КБ: что и как мерится (план ОТК из ЭТК её заданий) и изделия КБ по тому же отбору, что у списка
    (поиск, статус, период), с результатами этих проверок — страницей: изделия заданий, затем архивные. Шапка — группа
    КБ без отбора; архив и штуки без номеров — у той же группы, что в списке (`_owner`)."""
    raw, key = (project, item), kit_stage_key(project, item)
    # Удержанные замером КСВН — только принятые попыткой ОТК «В работе» без коробки (от них зависят статусы и шапка КБ);
    # ответ «ждёт ли паспорт» — только изделиям страницы (`_set_passport_states`), не всем принятым коробкой изделиям КБ.
    # ЭТК — раз на ЭТК за запрос (`etk_cache`), правило замера — пакетом по всем заданиям (`withheld_serials`).
    etk_cache: dict[tuple, Any] = {}
    held, reasons, checked, read_tasks = _held_reasons(uow_factory, techcards, project=project, item=item, etk_cache=etk_cache)
    with uow_factory() as uow:
        session = uow.session
        goods = _goods_by_kb(session)
        entry = goods.get(key)
        tasks = _tasks(session, cancelled=cancelled)
        by_raw: dict[tuple[str, str], dict[UUID, dict[str, Any]]] = defaultdict(dict)
        for task_id, task in tasks.items():
            if kit_stage_key(task["project"], task["item"]) == key:
                by_raw[(task["project"], task["item"])][task_id] = task
        own = by_raw.get(raw, {})
        cuts, served = _allocation(session, goods, {task_id for task_id, task in _tasks(session, cancelled=True).items()
                                                    if kit_stage_key(task["project"], task["item"]) == key})
        cuts = {cut: bounds for cut, bounds in cuts.items() if cut[0] in own}
        search = _search(uow, q, cancelled=cancelled)
        owner = _owner(by_raw, entry)   # от отбора не зависит — как в списке
        found = (_archives(session, goods, served, {key} if by_raw else set(), keys={key}).get(key)
                 if entry is not None and raw == owner else None)
        if not own and (found is None or not found.total):
            if entry is not None and not by_raw and ((entry["row"].accepted or 0) > 0 or (entry["row"].sent or 0) > 0):
                return {**_no_serial_group(entry), "shown": 0, "plan": None, "plan_error": "", "columns": [], "rows": [],
                        "offset": offset, "limit": limit}
            raise HTTPException(status_code=404, detail=f"У КБ {item} проекта {project} нет изделий")
        whole: dict[str, _Agg] = defaultdict(_Agg)
        task_stats = (_task_stats(session, cuts, cancelled=cancelled, date_from=None, date_to=None,
                                  project=project, item=item, held=held) if own else {})
        for by_status in task_stats.values():
            for name, part in by_status.items():
                whole[name].add(part)
        shown, rows = 0, []
        if own:
            ranked = _ranked(cuts, cancelled=cancelled, project=project, item=item, held=held)
            where = _serial_filters(ranked, search, raw, own, date_from, date_to)
            if status:
                where.append(ranked.c.status == status)
            if where:
                shown = session.scalar(select(func.count()).select_from(ranked).where(*where)) or 0
            else:
                shown = sum(part.items for part in whole.values())
            page = session.execute(select(ranked.c.serial_id, ranked.c.status, ranked.c.derived, ranked.c.no_qc,
                                          ranked.c.qc_ok, ranked.c.by_review, ranked.c.awaiting_vswr)
                                   .where(*where).order_by(ranked.c.task_number, ranked.c.position)
                                   .offset(offset).limit(limit)).all()
            details = _items(session, [row.serial_id for row in page])
            for row in page:
                rows.append({**details[row.serial_id], "status": row.status, "derived": bool(row.derived),
                             "no_qc": bool(row.no_qc),
                             "accepted_by": "review" if row.by_review else "box" if row.qc_ok else None,
                             "awaiting_vswr": bool(row.awaiting_vswr)})
        if found is not None and found.total and raw == owner:
            archived, archive_rows = _archive_page(
                session, found, status=status, date_from=date_from, date_to=date_to, search=search,
                offset=max(offset - shown, 0), limit=limit - len(rows))
            rows.extend(archive_rows)
            shown += archived
    plan, planned, plan_error = _plans(list(own.values()), uow_factory, techcards, refs, now) if own else (None, [], "")
    agg = _Agg()
    for part in whole.values():
        agg.add(part)
    # Колонки — проверки плана КБ (все её ревизии ЭТК); без плана — те, что записаны в попытках ОТК и замерах.
    columns = planned or _controls(agg)
    if "vswr" not in columns and agg.vswr:
        columns = [kind for kind in CHECK_ORDER if kind in {*columns, "vswr"}]
    # Шапка — вся КБ; строки — страница изделий по отбору списка.
    whole_parts = found.parts(None, None) if found is not None else {}
    extra, conflict = _settle_extra(found.extra if found is not None else {}, whole, whole_parts, entry)
    header = _group(project, item, list(own.values()), dict(whole), entry, extra, "", whole_parts or None,
                    quantity=int(entry["row"].ordered or 0) if not own and entry is not None else None, conflict=conflict)
    # Паспорт строк страницы — по правилу окна изделия; читаются только изделия страницы (в КБ их может быть 50 000).
    _set_passport_states(rows, uow_factory, techcards, reasons, checked, frozenset(), etk_cache)
    _set_open_words(rows, uow_factory, techcards, etk_cache)
    # «ЭТК не прочитана» — изделия заданий КБ, чью ЭТК не прочитать (`otk_sample.read_task_etk`), в любом статусе. ЭТК
    # читается только у заданий, чьим изделиям нужен ответ про паспорт (решение ОТК без паспорта — `_held_reasons`,
    # строки страницы): их ЭТК уже в `etk_cache`; КБ без таких изделий — ни одного чтения техкарт, как на main.
    pending = set(read_tasks) | {UUID(row["task_id"]) for row in rows if row.get("task_id") and _needs_withheld(row)}
    unread = _unread_tasks(uow_factory, techcards, [task_id for task_id in own if task_id in pending], etk_cache) \
        if pending else {}
    header["etk_unread"] = sum(part.items for task_id, by_status in task_stats.items() if task_id in unread
                               for part in by_status.values())
    header["etk_unread_kinds"] = sorted(set(unread.values()))   # почему — для администратора
    return {**header, "shown": shown, "plan": plan, "plan_error": plan_error, "columns": columns, "rows": rows,
            "offset": offset, "limit": limit}


def _bounds_all(session, founds: list[_Archive]) -> None:
    """Границы k «Отгружено» / «Сдано на ГП» всех архивных КБ одним SQL (ROW_NUMBER по КБ, места — VALUES-CTE), а не
    двумя поисками на КБ (`_Archive.bounds`): список изделий видит все архивные КБ на каждой странице."""
    archive = ProductionArchiveItemRow
    wanted: list[tuple[UUID, int]] = []
    for found in founds:
        for rank in (found.shipped, found.shipped + found.handed):
            if 0 < rank < found.total:
                wanted.append((found.entry["row"].id, rank))
    known: dict[tuple[UUID, int], int] = {}
    if wanted:
        places = values(column("good_id", Uuid()), column("rank", Integer), name="archive_places").data(
            list(dict.fromkeys(wanted))).cte("archive_places")
        numbered = select(archive.finished_good_id.label("good_id"), archive.item_serial.label("k"), func.row_number().over(
            partition_by=archive.finished_good_id, order_by=archive.item_serial).label("rank")).where(
            archive.finished_good_id.in_({good_id for good_id, _rank in wanted})).subquery("archive_numbered")
        known = {(row.good_id, int(row.rank)): int(row.k) for row in session.execute(
            select(numbered.c.good_id, numbered.c.rank, numbered.c.k).join(
                places, and_(places.c.good_id == numbered.c.good_id, places.c.rank == numbered.c.rank))).all()}

    def at(found: _Archive, rank: int) -> int:
        if rank <= 0:
            return 0
        return ALL_POSITIONS if rank >= found.total else known[(found.entry["row"].id, rank)]

    for found in founds:
        found.k_ship = at(found, found.shipped)
        found.k_hand = at(found, found.shipped + found.handed)


def _archive_bounds(session, archives: dict[str, _Archive], keep: Callable[[_Archive], bool]):
    """Архивные КБ под отбором списка изделий — VALUES-CTE (КБ склада, граница k «Отгружено» и «Сдано на ГП»): статус
    архивного изделия выводится в том же SQL, что и у изделия задания (`_Archive.status_sql`). Границы всех КБ — одним
    SQL (`_bounds_all`), строки архива не читаются."""
    wanted = [found for found in archives.values() if found.total and keep(found)]
    if not wanted:
        return None, {}
    by_good = {found.entry["row"].id: found for found in wanted}
    _bounds_all(session, wanted)
    bounds = (values(column("good_id", Uuid()), column("k_ship", Integer), column("k_hand", Integer), name="archive_bounds")
              .data([(good_id, found.k_ship, found.k_hand) for good_id, found in by_good.items()]).cte("archive_bounds"))
    return bounds, by_good


@router.get("/items")
def production_registry_items(
    _principal: Annotated[Principal, Depends(registry_principal)],
    uow_factory: ReadFactory,
    techcards: Annotated[Callable[[], Any] | None, Depends(techcards_uow_factory)] = None,
    q: Annotated[str, Query(max_length=200)] = "",
    project: Annotated[str, Query(max_length=255)] = "",
    status: StatusFilter = "",
    date_from: date | None = None,
    date_to: date | None = None,
    cancelled: bool = False,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 100,
) -> dict:
    """«Реестр изделий» → «По изделиям» (REG-LIST): плоский список изделий заданий и архивных номеров по тому же отбору и
    тем же правилам, что список КБ и карточка КБ (статус из склада ГП — `_allocation`/`_ranked`, «Принято ОТК» только
    решением ОТК и без удержанных замером КСВН — `_held`, поиск — `_search`: точный номер, слова, часть номера через
    instr/strpos, без LIKE-шаблонов). Одним заходом: один SQL — страница строк (изделия заданий и архив UNION ALL, новые
    первыми), один SQL — штуки по статусам для вкладок (без отбора статуса); подробности строк страницы — `_items`
    кусками по IN. `total` — строк под отбором со статусом."""
    wanted_project = _fold(project.strip())
    etk_cache: dict[tuple, Any] = {}
    held, reasons, checked, read_tasks = _held_reasons(uow_factory, techcards, with_box=True, etk_cache=etk_cache)
    with uow_factory() as uow:
        session = uow.session
        goods = _goods_by_kb(session)
        tasks = _tasks(session, cancelled=cancelled)
        search = _search(uow, q, cancelled=cancelled)
        hit = search.hit
        cuts, served = _allocation(session, goods)
        task_keys = {kit_stage_key(task["project"], task["item"]) for task in tasks.values()}
        ranked = _ranked(cuts, cancelled=cancelled, held=held)
        # Изделия заданий: проект, период, поиск.
        own = [*_period_where(ranked, date_from, date_to)]
        if wanted_project:
            projects = sorted({task["project"] for task in tasks.values() if _fold(task["project"]) == wanted_project})
            own.append(ranked.c.project.in_(projects) if projects else false())
        if hit is not None:
            own.append(ranked.c.serial_id == hit.serial_id if hit.serial_id is not None else false())
        else:
            matched = [task_id for task_id, task in tasks.items() if _task_matches(task, search.words)]
            own += _serial_where(ranked, search, None if len(matched) == len(tasks) else matched)
        task_rows = select(
            ranked.c.serial_id, ranked.c.status, ranked.c.derived, ranked.c.no_qc, ranked.c.qc_ok, ranked.c.by_review,
            ranked.c.awaiting_vswr, ranked.c.activity, ranked.c.project, ranked.c.item, ranked.c.factory_number,
            ranked.c.task_number, ranked.c.position, literal(0, Integer).label("archive"),
        ).where(*own)
        # Архивные номера: их КБ — к той же группе, что в списке (`_owner`), отбор проекта — по ней; поиск — как в карточке.
        archives = _archives(session, goods, served, task_keys)
        spellings: dict[str, set[tuple[str, str]]] = defaultdict(set)
        for task in tasks.values():
            spellings[kit_stage_key(task["project"], task["item"])].add((task["project"], task["item"]))

        def archive_kept(found: _Archive) -> bool:
            owner = _owner(spellings.get(kit_stage_key(found.entry["row"].project, found.entry["row"].item_index), ()),
                           found.entry)
            if wanted_project and (owner is None or _fold(owner[0]) != wanted_project):
                return False
            if hit is not None:
                return hit.archive is not None and hit.archive.finished_good_id == found.entry["row"].id
            return _archive_match(found, search) != "none"

        bounds, by_good = _archive_bounds(session, archives, archive_kept)
        statements = [task_rows]
        if bounds is not None:
            archive = ProductionArchiveItemRow
            derived = next(iter(by_good.values())).status_sql(bounds.c.k_ship, bounds.c.k_hand)
            loose = case((archive.item_serial <= bounds.c.k_hand, 1), else_=0)
            where: list[Any] = []
            if hit is not None:
                where.append(archive.id == hit.archive.id)
            else:
                by_numbers = [good_id for good_id, found in by_good.items() if _archive_match(found, search) == "numbers"]
                if by_numbers:
                    where.append(or_(archive.finished_good_id.not_in(by_numbers), *search.numbers(archive.factory_number)))
            # Период архивного изделия — по дате его статуса (`_Archive.moment`): статусы, чья дата в периоде, по КБ.
            if date_from or date_to:
                passing = [and_(archive.finished_good_id == good_id, derived.in_(names)) for good_id, found in by_good.items()
                           if (names := [name for name in (SHIPPED, HANDED, *found.tail)
                                         if _in_period(found.moment(name), date_from, date_to)])]
                where.append(or_(*passing) if passing else false())
            statements.append(select(
                archive.id.label("serial_id"), derived.label("status"), loose.label("derived"), literal(0, Integer).label("no_qc"),
                literal(0, Integer).label("qc_ok"), literal(0, Integer).label("by_review"), literal(0, Integer).label("awaiting_vswr"),
                cast(null(), ranked.c.activity.type).label("activity"), archive.project.label("project"),
                archive.item_index.label("item"), archive.factory_number,
                cast(null(), ranked.c.task_number.type).label("task_number"), archive.item_serial.label("position"),
                literal(1, Integer).label("archive"),
            ).select_from(archive).join(bounds, bounds.c.good_id == archive.finished_good_id).where(*where))
        rows = (statements[0] if len(statements) == 1 else union_all(*statements)).subquery("registry_items")
        # Вкладки — штуки по статусам под всем отбором, кроме самого статуса: один SQL.
        counts = _zero_counts()
        for name, count in session.execute(select(rows.c.status, func.count()).group_by(rows.c.status)).all():
            counts[name] = counts.get(name, 0) + int(count)
        total = counts.get(status, 0) if status else sum(counts.values())
        # Страница: изделия заданий — новые первыми (внутри одной даты — по проекту, КБ, заданию и месту), затем архивные
        # номера — по проекту и КБ, внутри КБ по k (номера одной КБ — подряд); `serial_id` — однозначный хвост порядка.
        page = session.execute(select(rows).where(*([rows.c.status == status] if status else []))
                               .order_by(rows.c.archive, rows.c.activity.desc(), rows.c.project, rows.c.item, rows.c.task_number,
                                         rows.c.position, rows.c.serial_id)
                               .offset(offset).limit(limit)).all()
        details = _items(session, [row.serial_id for row in page if not row.archive])
        archive_ids = [row.serial_id for row in page if row.archive]
        status_of = {row.serial_id: row.status for row in page}
        derived_of = {row.serial_id: bool(row.derived) for row in page}
        archived = {item.id: _archive_row(item, by_good[item.finished_good_id], status_of[item.id], derived_of[item.id])
                    for item in session.scalars(select(ProductionArchiveItemRow).where(
                        ProductionArchiveItemRow.id.in_(archive_ids)))} if archive_ids else {}
    result = []
    for row in page:
        if row.archive:
            result.append(archived[row.serial_id])
            continue
        result.append({**details[row.serial_id], "status": row.status, "derived": bool(row.derived), "no_qc": bool(row.no_qc),
                       "accepted_by": "review" if row.by_review else "box" if row.qc_ok else None,
                       "awaiting_vswr": bool(row.awaiting_vswr)})
    _set_passport_states(result, uow_factory, techcards, reasons, checked, read_tasks, etk_cache)
    _set_open_words(result, uow_factory, techcards, etk_cache)
    return {"rows": result, "total": total, "counts": counts, "offset": offset, "limit": limit,
            "exact": hit is not None and hit.key is not None}
