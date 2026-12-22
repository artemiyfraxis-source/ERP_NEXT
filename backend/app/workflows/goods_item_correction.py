"""«Исправить позицию: не то изделие» (владелец 22.12.2026: «мы случайно отгрузили КБ7 вместо КБ5»; 58 шт КБ5 приняли на
склад, упаковали и отгрузили как КБ7, отправка уже закрыта).

N штук одного акта приёмки ГП переходят на другую КБ того же проекта — вместе со всем, где они уже лежат: на складе, в
открытой отправке, в отгруженной или закрытой. ОДНА транзакция: всё или ничего. Правила — `shipping/item_correction.py`.

* **Акт и ГРН.** Прежние акты и ходы журнала не переписываются. У верной КБ появляется новый акт с новым ГРН на эти
  штуки (дата приёмки — прежняя), прежний акт остаётся у своей КБ с меньшим остатком и ссылкой на новый. Этикетки
  команда не печатает — решает руководитель.
* **Отправка.** Меняются строки двух КБ, их партии ГРН и состав коробов; статус, номера PL/DN, дата и адрес — нет:
  закрытая остаётся закрытой. PL, DN и этикетки коробов строятся из отправки при печати. УПД — вложенный файл, его не
  трогаем.
* **Лимиты упаковки** (0169) переезжают вместе со штуками: сколько ещё можно упаковать, у обеих КБ прежнее.
* **Проверка перед записью** — та же команда с откатом транзакции (`apply=False`): что она показала, то и запишется.
  Отпечаток увиденного (`token`) сверяется при записи: данные изменились — отказ, окно обновляется.
* **Сверка после записи** (`discrepancies`): счётчики = журнал, акты = ходы «принято», партии = набранное, короба =
  набранное, упаковано/отгружено = Σ набранного по отправкам, из акта взято не больше, чем в нём есть, исправления =
  ходы «исправление». Стало хуже хоть одно — не записывается ничего.
* **Отмена** (`undo`) возвращает прежние строки теми же записями из снимка (`snapshot`), растёт только `version`;
  журнал, аудит и новый акт остаются историей. Штуки с тех пор ушли дальше — отказ: тогда исправляют обратно.
* **Задания цеха.** КБ, которая от команды «уехала целиком» (верная — от исправления, прежняя — от отмены), закрывает
  свои «Запущено» задания тем же сообщением очереди, что и отгрузка. КБ, которая перестала быть уехавшей, свои закрытые
  отгрузкой задания не открывает — команда называет их номера: вернуть в работу решает человек.

Отказ словами: штуки со сдачей коробки цеха или заводским номером на этом акте, акт перевода ошибочного прихода,
другая единица, КБ другого проекта с тем же номером в отправке с коробами. «Больше заказа» — предупреждение, не запрет."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, fields, replace
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.modules.production.domain import ProductionStatus
from app.modules.production.infrastructure import (
    ProductionArchiveItemRow, ProductionFinishedGoodsReceiptRow, ProductionSerialRow, ProductionTaskRow,
)
from app.modules.production.plan import kit_stage_key
from app.modules.shipping.application import (
    ConcurrentShippingUpdate, ShippingConflict, publish_shipped_out, shipped_moment,
)
from app.modules.shipping.domain import (
    AcceptanceAct, FinishedGood, GoodMove, GoodsState, LineLot, MoveKind, PackPermission, Shipment, ShipmentStatus,
    journal_balance, packed_by_index,
)
from app.modules.shipping.infrastructure import (
    SHIPMENT_CORRECTED, SHIPMENT_CORRECTION_UNDONE, FinishedGoodMoveRow, FinishedGoodRow, FinishedGoodsActRow,
    FinishedGoodsItemCorrectionRow, ShipmentLineLotRow, ShipmentLineRow, ShipmentRow,
    SqlAlchemyFinishedGoodsRepository, SqlAlchemyItemCorrectionRepository, SqlAlchemyPackPermissionRepository,
    SqlAlchemyShipmentRepository, SqlAlchemyShippingUnitOfWork,
)
from app.modules.shipping.item_correction import (
    Allocation, CorrectionRefused, Holding, Share, ShipmentShare, allocate, check_pair, check_quantity, check_shipment,
    corrected_shipment, correction_moves, holdings, moved_counters, moved_limits, plain, shipment_title,
)
from app.shared.clock import as_utc
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.shared.persistence import SqlAlchemyAuditRepository, SqlAlchemyOutboxRepository
from app.shared.project_number import normalize_project_number

from .finished_goods import production_act_grn
from .receiving_stock import GRN_FIELDS

NAMESPACE = uuid5(NAMESPACE_URL, "erp-next:shipping:item-correction")
EVENT = "shipping.item_corrected"
UNDO_EVENT = "shipping.item_correction_undone"
REASON_LIMIT = 1000
ZERO = Decimal("0")
EPS = Decimal("0.000001")
UPD_NOTE = "УПД — вложенный файл, не меняется: проверьте его"


class CorrectionConflict(ShippingConflict):
    """Сейчас так сделать нельзя, повтор не поможет (HTTP 409): ключ повтора занят, исправление уже отменено, штуки ушли
    дальше. Ничего не записано."""


class CorrectionStale(ConcurrentShippingUpdate):
    """Данные изменились после проверки (HTTP 409, `code: "stale"`): окно обновляется, действие можно повторить."""


class CorrectionBroken(CorrectionConflict):
    """Сверка после записи не сошлась — транзакция откачена целиком."""


class _UnitOfWork:
    """Готовая продукция, отправки, лимиты, исправления, аудит и очередь — в одной сессии команды."""

    lock_projects = SqlAlchemyShippingUnitOfWork.lock_projects

    def __init__(self, session: Session):
        self.session = session
        self._locked_projects: set[str] = set()
        self.goods = SqlAlchemyFinishedGoodsRepository(session)
        self.shipments = SqlAlchemyShipmentRepository(session)
        self.pack_permissions = SqlAlchemyPackPermissionRepository(session)
        self.corrections = SqlAlchemyItemCorrectionRepository(session)
        self.audit = SqlAlchemyAuditRepository(session)
        self.outbox = SqlAlchemyOutboxRepository(session)

    def lock(self, projects: Iterable[str], good_ids: Iterable[UUID], shipment_ids: Iterable[UUID]) -> None:
        """Проекты (как упаковка и приёмка), затем строки КБ и отправок — всегда в порядке id, перечитанные из базы."""
        self.lock_projects(sorted({normalize_project_number(project) for project in projects}))
        for good_id in sorted(good_ids, key=str):
            if self.goods.lock(good_id) is None:
                raise CorrectionStale("КБ больше нет в готовой продукции — обновите окно")
        self.corrections.lock_shipments(shipment_ids)


# ── Команда и результат ─────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class CorrectCommand:
    """`grn` — исправляемый акт приёмки, `to_good_id` — верная КБ, `places` — где исправлять (None — по умолчанию,
    `allocate`), `token` — отпечаток проверки (пусто — без сверки: командная строка)."""

    grn: str
    to_good_id: UUID
    quantity: Decimal
    reason: str
    actor: Actor
    now: datetime
    idempotency_key: str = ""
    places: tuple[Share, ...] | None = None
    token: str = ""
    # Открыли из этой отправки: места предлагаются сначала в ней (названные `places` это не меняет).
    first: UUID | None = None


@dataclass(frozen=True)
class UndoCommand:
    correction_id: UUID
    expected_version: int
    reason: str
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class Change:
    """КБ или отправка до и после."""

    before: FinishedGood | Shipment
    after: FinishedGood | Shipment


@dataclass(frozen=True)
class LimitChange:
    item_index: str
    before: Decimal
    after: Decimal


@dataclass(frozen=True)
class CorrectionResult:
    """Что записано или было бы записано (`applied`): обе КБ, отправки, лимиты, акты, ходы журнала. У отмены «до» —
    исправленное, «после» — прежнее."""

    id: UUID
    version: int
    applied: bool
    undo: bool
    project: str
    quantity: Decimal
    unit: str
    reason: str
    # КБ, с которой штуки уходят по исправлению, и КБ, на которую приходят (у отмены — те же две, в том же порядке).
    source: Change
    target: Change
    source_grn: str
    source_act: tuple[Decimal, Decimal]
    target_grn: str
    received_at: object
    allocation: Allocation
    shipments: tuple[Change, ...]
    limits: tuple[LimitChange, ...] = ()
    moves: tuple[GoodMove, ...] = ()
    events: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    # Расхождения учёта, которые были до команды и остались прежними: команда их не создала и не исправила.
    standing: tuple[str, ...] = ()
    token: str = ""
    replayed: bool = False
    undone: bool = False


def correction_id(idempotency_key: str) -> UUID:
    return uuid5(NAMESPACE, idempotency_key)


def _reason(value: str) -> str:
    text_value = " ".join(str(value or "").split())
    if not text_value:
        raise CorrectionRefused("Укажите причину")
    if len(text_value) > REASON_LIMIT:
        raise CorrectionRefused(f"Причина — не длиннее {REASON_LIMIT} символов")
    return text_value


def fingerprint(command: CorrectCommand) -> str:
    """Отпечаток тела: тот же ключ повтора с другим телом — отказ, а не чужой результат."""
    body = {
        "grn": command.grn.strip(), "to": str(command.to_good_id), "quantity": plain(command.quantity),
        "reason": _reason(command.reason), "actor": str(command.actor.id),
        "places": None if command.places is None else sorted(
            [str(share.shipment_id or ""), share.place or 0, plain(share.quantity)] for share in command.places if share.quantity),
        **({"first": str(command.first)} if command.first and command.places is None else {}),
    }
    return sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _run(sessions: Callable[[], Session], operation: Callable[[Session], CorrectionResult], apply: bool) -> CorrectionResult:
    """Команда в своей транзакции: записать или, при проверке, откатить всё, что она сделала."""
    session = sessions()
    try:
        result = operation(session)
        if apply:
            session.commit()
        else:
            session.rollback()
        return result
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()


def correct(command: CorrectCommand, sessions: Callable[[], Session], *, apply: bool) -> CorrectionResult:
    """Исправить позицию. `apply=False` — проверка: те же записи и та же сверка, затем откат транзакции."""
    key = str(command.idempotency_key or "").strip()
    if apply and not key:
        raise CorrectionRefused("Не передан ключ повтора (Idempotency-Key)")
    operation_id = correction_id(key) if key else uuid4()
    return _run(sessions, lambda session: _correct(session, command, operation_id, apply), apply)


def undo(command: UndoCommand, sessions: Callable[[], Session], *, apply: bool) -> CorrectionResult:
    """Отменить исправление: прежние строки — из снимка. `apply=False` — проверка с откатом."""
    return _run(sessions, lambda session: _undo(session, command, apply), apply)


# ── Чем штуки акта привязаны к своей КБ ─────────────────────────────────────────────────────────────────────────


def archive_limit(session: Session, source: FinishedGood, act: AcceptanceAct) -> tuple[int, Decimal]:
    """Архивных заводских номеров КБ и сколько штук акта можно записать на другую: номера остаются у своей КБ, и столько
    же изделий должно остаться на ней принятыми."""
    archived = session.scalar(select(func.count()).select_from(ProductionArchiveItemRow).where(
        ProductionArchiveItemRow.finished_good_id == source.id)) or 0
    return archived, max(min(act.net, source.accepted - archived), ZERO)


def _archive_words(source: FinishedGood, archived: int, most: Decimal) -> str:
    return (f"{source.item_index}: на {archived} {source.unit} выданы архивные заводские номера, они остаются у своей КБ — "
            + (f"исправить можно не больше {plain(most)} {source.unit}" if most > 0 else "исправить нельзя"))


def bound_reason(session: Session, uow: _UnitOfWork, source: FinishedGood, act: AcceptanceAct, leaving: Decimal) -> str:
    """Почему штуки акта нельзя записать на другую КБ, словами; "" — можно."""
    if uow.goods.misreceipt_of_act(act.id) is not None:
        return (f"{act.grn} — акт перевода ошибочного прихода: его отменяют в карточке партии на складе "
                "(«В готовую продукцию…» → «Отменить перевод»)")
    if session.scalar(select(ProductionFinishedGoodsReceiptRow.id).where(
        ProductionFinishedGoodsReceiptRow.finished_good_id == source.id, ProductionFinishedGoodsReceiptRow.grn == act.grn,
    ).limit(1)) is not None:
        return (f"{act.grn} — сдача коробки цеха: изделия записаны на {source.item_index} и в производстве, одной "
                "готовой продукции исправить мало")
    serials = session.scalar(select(func.count()).select_from(ProductionSerialRow).where(
        ProductionSerialRow.finished_goods_grn == act.grn))
    if serials:
        return f"{act.grn}: изделий с заводскими номерами {source.item_index} — {serials}, номер другой КБ не переносится"
    archived, most = archive_limit(session, source, act)
    return _archive_words(source, archived, most) if archived and leaving > most else ""


def _tasks(session: Session, good: FinishedGood, condition) -> list[tuple[str, datetime]]:
    key = kit_stage_key(good.project, good.item_index)
    rows = session.execute(select(
        ProductionTaskRow.number, ProductionTaskRow.project, ProductionTaskRow.item, ProductionTaskRow.created_at,
    ).where(condition).order_by(ProductionTaskRow.number))
    return [(number, created_at) for number, project, item, created_at in rows if kit_stage_key(project, item) == key]


def running_tasks(session: Session, good: FinishedGood, at: datetime) -> tuple[str, ...]:
    """«Запущено» задания КБ, которые закроет её отгрузка целиком (`workflows/shipped_tasks.py`): запущенные до `at`."""
    return tuple(number for number, created_at in _tasks(
        session, good, ProductionTaskRow.status == ProductionStatus.RUNNING.value) if as_utc(created_at) <= as_utc(at))


# ── Сверка ──────────────────────────────────────────────────────────────────────────────────────────────────────


def discrepancies(uow: _UnitOfWork, good_ids: Sequence[UUID], shipment_ids: Sequence[UUID]) -> dict[str, Decimal]:
    """Где учёт этих КБ и отправок не сходится: словами → на сколько. Читается из базы (после `flush`)."""
    session = uow.session
    session.flush()
    session.expire_all()
    found: dict[str, Decimal] = {}

    def compare(what: str, left: Decimal, right: Decimal) -> None:
        difference = Decimal(left) - Decimal(right)
        if abs(difference) > EPS:
            found[what] = difference

    goods = {good_id: uow.goods.get(good_id) for good_id in good_ids}
    journal = uow.goods.journal_totals(good_ids)
    acts = uow.goods.acts(good_ids)
    taken = uow.shipments.taken_from_acts([act.id for items in acts.values() for act in items])
    for good_id, good in goods.items():
        name = f"{good.project} {good.item_index}"
        accepted, packed, shipped = journal_balance(journal.get(good_id, {}))
        compare(f"{name}: «принято» и журнал ГП", good.accepted, accepted)
        compare(f"{name}: «упаковано» и журнал ГП", good.shipped, packed)
        compare(f"{name}: «отгружено» и журнал ГП", good.sent, shipped)
        # Акты приёмки — на ходы «принято» (отгруженное до ERP акта не имеет); акты исправлений стоят на своих ходах.
        on_moves = Decimal(session.scalar(select(func.sum(FinishedGoodsActRow.quantity)).join(
            FinishedGoodMoveRow, FinishedGoodMoveRow.id == FinishedGoodsActRow.move_id,
        ).where(FinishedGoodsActRow.finished_good_id == good_id, FinishedGoodMoveRow.kind == MoveKind.ACCEPT.value)) or 0)
        received = _moved(session, good_id, MoveKind.ACCEPT, GoodsState.PRODUCTION, GoodsState.ACCEPTED)
        compare(f"{name}: акты приёмки и ходы «принято»", on_moves, max(received - good.before_erp, ZERO))
        came = _moved(session, good_id, MoveKind.REASSIGN, GoodsState.PRODUCTION, GoodsState.ACCEPTED)
        left = _moved(session, good_id, MoveKind.REASSIGN, GoodsState.ACCEPTED, GoodsState.PRODUCTION)
        compare(f"{name}: исправления позиции и их ходы", came - left, _standing_corrections(session, good_id))
        line, shipment = ShipmentLineRow, ShipmentRow
        picked = {status: Decimal(total or 0) for status, total in session.execute(select(
            shipment.status, func.sum(line.picked),
        ).join(shipment, shipment.id == line.shipment_id).where(line.finished_good_id == good_id).group_by(shipment.status))}
        gone = picked.get(ShipmentStatus.SHIPPED.value, ZERO) + picked.get(ShipmentStatus.CLOSED.value, ZERO)
        live = sum(picked.values(), ZERO) - picked.get(ShipmentStatus.CANCELLED.value, ZERO)
        compare(f"{name}: «упаковано» и набранное в отправках", good.shipped - good.before_erp, live)
        compare(f"{name}: «отгружено» и набранное в уехавших отправках", good.sent - good.before_erp, gone)
        for act in acts.get(good_id, ()):
            over = taken.get(act.id, ZERO) - act.net
            if over > EPS:
                found[f"{name}: из акта {act.grn} отправки взяли больше, чем в нём есть"] = over
    for shipment_id in shipment_ids:
        shipment = uow.shipments.get(shipment_id)
        title = shipment_title(shipment)
        for line in shipment.lines:
            compare(f"{title}, {line.item_index}: набрано и партии ГРН", line.picked,
                    sum((lot.quantity for lot in line.lots), ZERO))
        if shipment.boxes:
            packed = {item.item_index: item.quantity for item in packed_by_index(shipment.lines)}
            boxed: dict[str, Decimal] = {}
            for box in shipment.boxes:
                for item in box.items:
                    boxed[item.item_index] = boxed.get(item.item_index, ZERO) + item.quantity
            for index in sorted(packed.keys() | boxed.keys()):
                compare(f"{title}, {index}: короба и набранное", boxed.get(index, ZERO), packed.get(index, ZERO))
    return found


def _moved(session: Session, good_id: UUID, kind: MoveKind, source: GoodsState, target: GoodsState) -> Decimal:
    row = FinishedGoodMoveRow
    return Decimal(session.scalar(select(func.sum(row.quantity)).where(
        row.finished_good_id == good_id, row.kind == kind.value, row.from_state == source.value, row.to_state == target.value,
    )) or 0)


def _standing_corrections(session: Session, good_id: UUID) -> Decimal:
    """Неотменённые исправления: пришло на КБ минус ушло с неё."""
    row = FinishedGoodsItemCorrectionRow
    came, left = (Decimal(session.scalar(select(func.sum(row.quantity)).where(column == good_id, row.undone_at.is_(None))) or 0)
                  for column in (row.to_good_id, row.from_good_id))
    return came - left


# Время решения о приёмке SQLite отдаёт без пояса — его «то же ли записалось» не сравнивает.
_COMPARED = tuple(item.name for item in fields(FinishedGood) if item.name != "quality_decided_at")


def _verify(uow: _UnitOfWork, baseline: dict[str, Decimal], goods: Sequence[Change], shipments: Sequence[Change]) -> tuple[str, ...]:
    """Записанное равно задуманному, штуки никуда не делись, ни одно расхождение не появилось и не выросло; иначе
    `CorrectionBroken` — вся транзакция откатывается. Возвращает прежние расхождения словами (не наши)."""
    uow.session.flush()
    if uow.session.get_bind().dialect.name == "postgresql":
        # Ключи в базе проверяются при COMMIT (migrations/env.py): при проверке без записи — уже здесь.
        uow.session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    after = discrepancies(uow, [change.before.id for change in goods], [change.before.id for change in shipments])
    broken = [what for what, difference in after.items() if difference != baseline.get(what)]
    if broken:
        raise CorrectionBroken("Исправление нарушило бы учёт — ничего не записано: " + "; ".join(sorted(broken)))
    for change in goods:
        written = uow.goods.get(change.after.id)
        if any(getattr(written, name) != getattr(change.after, name) for name in _COMPARED):
            raise CorrectionBroken(f"{change.after.item_index}: записалось не то, что показано, — ничего не записано")
    for change in shipments:
        if uow.shipments.get(change.after.id) != change.after:
            raise CorrectionBroken(f"{shipment_title(change.after)}: записалось не то, что показано, — ничего не записано")
        if _pieces(change.before) != _pieces(change.after):
            raise CorrectionBroken(f"{shipment_title(change.after)}: число штук изменилось — ничего не записано")
    for name in ("accepted", "shipped", "sent"):
        if sum(getattr(change.before, name) for change in goods) != sum(getattr(change.after, name) for change in goods):
            raise CorrectionBroken("Число штук двух КБ вместе изменилось — ничего не записано")
    return tuple(f"{what}: расходится на {plain(difference)}" for what, difference in sorted(after.items()))


def _pieces(shipment: Shipment) -> tuple:
    """Штук в отправке и в каждом её месте — исправление меняет только КБ."""
    return (sum((line.picked for line in shipment.lines), ZERO),
            tuple((box.place, sum((item.quantity for item in box.items), ZERO)) for box in shipment.boxes))


# ── Исправление ─────────────────────────────────────────────────────────────────────────────────────────────────


def _shipments_of(session: Session, act_ids: Iterable[UUID]) -> list[UUID]:
    return sorted(set(session.scalars(select(ShipmentLineRow.shipment_id).join(
        ShipmentLineLotRow, ShipmentLineLotRow.line_id == ShipmentLineRow.id,
    ).where(ShipmentLineLotRow.act_id.in_(list(act_ids))))), key=str)


@dataclass(frozen=True)
class _Located:
    source: FinishedGood
    act: AcceptanceAct
    held: tuple[Holding, ...]
    # Штук акта на складе: не набрано в отправки.
    shelf: Decimal


def _locate(uow: _UnitOfWork, grn: str, good_id: UUID) -> _Located:
    source = uow.goods.get(good_id)
    act = next((item for item in uow.goods.acts([good_id]).get(good_id, ()) if item.grn == grn), None)
    if source is None or act is None:
        raise KeyError(f"Акт приёмки {grn} не найден")
    shipments = [uow.shipments.get(shipment_id) for shipment_id in _shipments_of(uow.session, [act.id])]
    held = holdings([item for item in shipments if item is not None], source.id, act.id)
    taken = sum((holding.quantity for holding in held), ZERO)
    if taken > act.net:
        raise CorrectionRefused(
            f"Из акта {act.grn} отправки взяли {plain(taken)} {source.unit}, а в нём {plain(act.net)} — учёт уже не "
            "сходится, сначала сверка")
    return _Located(source, act, held, max(min(act.net - taken, source.remaining), ZERO))


def _correct(session: Session, command: CorrectCommand, operation_id: UUID, apply: bool) -> CorrectionResult:
    uow = _UnitOfWork(session)
    grn, reason = command.grn.strip(), _reason(command.reason)
    source_id = uow.goods.act_owner(grn)
    if source_id is None:
        raise KeyError(f"Акт приёмки {grn} не найден")
    found = _locate(uow, grn, source_id)
    wanted = uow.goods.get(command.to_good_id)
    if wanted is None:
        raise KeyError("Верной КБ нет в готовой продукции проекта")
    check_pair(found.source, wanted)
    # Всё, что команда прочтёт и изменит, — под замками; прочитанное до них перечитывается (`lock_projects` сбрасывает).
    projects = {found.source.project, wanted.project,
                *(line.project for holding in found.held for line in holding.shipment.lines)}
    uow.lock(projects, [source_id, wanted.id], [holding.shipment.id for holding in found.held])
    done = uow.corrections.get(operation_id)
    if done is not None:
        return _replayed(uow, done, command)
    before = _locate(uow, grn, source_id)
    source, act, target = before.source, before.act, uow.goods.get(wanted.id)
    check_pair(source, target)  # проект и единица — ещё раз, уже под замком
    if {holding.shipment.id for holding in before.held} != {holding.shipment.id for holding in found.held}:
        raise CorrectionStale("Отправки с этими штуками изменились — обновите окно")
    if not act.released:
        raise CorrectionRefused(f"Акт {act.grn}: нет решения о приёмке — сначала оно")
    quantity = check_quantity(source, act, command.quantity)
    bound = bound_reason(session, uow, source, act, quantity)
    if bound:
        raise CorrectionRefused(bound)
    allocation = allocate(item_index=source.item_index, unit=source.unit, shelf=before.shelf, held=before.held,
                          quantity=quantity, chosen=command.places, first=command.first)
    shipments = {holding.shipment.id: holding.shipment for holding in before.held}
    for share in allocation.shipments:
        check_shipment(shipments[share.shipment_id], source, target)
    project_key = normalize_project_number(source.project)
    limits = {good.id: uow.pack_permissions.get(project_key, good.item_index) for good in (source, target)}
    token = _token(source, target, act, allocation, shipments, limits)
    if command.token and command.token != token:
        raise CorrectionStale("Данные изменились после проверки — посмотрите, что изменится теперь, и повторите")

    touched = [share.shipment_id for share in allocation.shipments]
    good_ids = [source.id, target.id]
    baseline = discrepancies(uow, good_ids, touched)
    states = {good_id: uow.corrections.good_state(good_id) for good_id in good_ids}
    shipment_states = {shipment_id: uow.corrections.shipment_state(shipment_id, good_ids) for shipment_id in touched}
    limit_states = {good.id: uow.corrections.limit_state(project_key, good.item_index) for good in (source, target)}

    # Ходы, новый акт и счётчики обеих КБ.
    label = f"{source.item_index} → {target.item_index}, {plain(quantity)} {source.unit}: {reason}"
    moves = correction_moves(
        operation_id, source=source, target=target, project_key=project_key, allocation=allocation,
        actor=command.actor.name, actor_id=command.actor.id, now=command.now, reason=label)
    arrival = next(move for move in moves
                   if move.finished_good_id == target.id and move.from_state is GoodsState.PRODUCTION)
    new_act = _new_act(session, source, target, act, arrival)
    source_after = replace(moved_counters(source, allocation, -1),
                           received_at=_last_receipt(uow, source, act, quantity))
    target_after = replace(
        moved_counters(target, allocation, 1), received_at=max(target.received_at or act.received_at, act.received_at),
        location=target.location or (act.location or source.location if allocation.shelf > 0 else ""))
    if target.grn is None:
        target_after = replace(target_after, grn=new_act.grn, **{name: getattr(new_act, name) for name in GRN_FIELDS})
    uow.goods.reassign(source_after, moves)
    uow.goods.reassign(target_after, moves)
    session.flush()
    uow.goods.record_act(target_after, moves, new_act)
    session.flush()

    # Отправки: строки двух КБ, их партии и состав коробов.
    changes = []
    for share in allocation.shipments:
        old = shipments[share.shipment_id]
        new = corrected_shipment(
            old, share, source=source, target=target, act_id=act.id, lot=LineLot(new_act.grn, share.quantity, new_act.id),
            line_id=uuid5(operation_id, f"line:{old.id}"))
        uow.corrections.write_shipment(old, new, good_ids, uuid5(operation_id, str(old.id)))
        changes.append(Change(old, new))
    limit_changes = _move_limits(uow, project_key, source, target, limits, allocation.packed, command, operation_id)

    snapshot = {
        "format": 1, "shelf": plain(allocation.shelf),
        "goods": {str(good_id): {"before": states[good_id], "after": uow.corrections.good_state(good_id)} for good_id in good_ids},
        "shipments": [{
            "id": str(share.shipment_id), "quantity": plain(share.quantity), "gone": share.gone,
            "boxes": [[place, plain(amount)] for place, amount in share.boxes],
            "before": shipment_states[share.shipment_id],
            "after": uow.corrections.shipment_state(share.shipment_id, good_ids),
        } for share in allocation.shipments],
        "limits": [{"before": limit_states[good.id], "after": uow.corrections.limit_state(project_key, good.item_index)}
                   for good in (source, target) if limits[good.id] is not None],
    }
    uow.corrections.add(FinishedGoodsItemCorrectionRow(
        id=operation_id, version=1, from_good_id=source.id, to_good_id=target.id, from_act_id=act.id, to_act_id=new_act.id,
        quantity=quantity, reason=reason, fingerprint=fingerprint(command), snapshot=snapshot, actor=command.actor.name,
        actor_id=command.actor.id, created_at=command.now,
    ), [(share.shipment_id, share.quantity) for share in allocation.shipments])
    events = _write_events(uow, operation_id, command.actor, command.now, reason, source, target, act.grn, new_act.grn,
                           allocation, changes, _raised(uow, project_key, source, target, act.grn, allocation, limits), undo=False)
    warnings, left = _warnings(session, uow, source, source_after, target, target_after, allocation, changes, command.now)
    if left is not None:
        publish_shipped_out(target_after, left.shipment, command.actor, command.now, uow, at=left.at)
    standing = _verify(uow, baseline, (Change(source, source_after), Change(target, target_after)), changes)
    return CorrectionResult(
        id=operation_id, version=1, applied=apply, undo=False, project=source.project, quantity=quantity, unit=source.unit,
        reason=reason, source=Change(source, source_after), target=Change(target, target_after), source_grn=act.grn,
        source_act=(act.net, act.net - quantity), target_grn=new_act.grn, received_at=act.received_at, allocation=allocation,
        shipments=tuple(changes), limits=limit_changes, moves=moves, events=events, warnings=warnings, standing=standing,
        token=token)


def _token(source: FinishedGood, target: FinishedGood, act: AcceptanceAct, allocation: Allocation,
           shipments: dict[UUID, Shipment], limits: dict[UUID, PackPermission | None]) -> str:
    """Отпечаток того, что человек видел в проверке: версии КБ, отправок и лимитов, остаток акта и выбранные места."""
    seen = {
        "goods": [[str(good.id), good.version] for good in (source, target)], "act": [str(act.id), plain(act.net)],
        "places": sorted([str(share.shipment_id or ""), share.place or 0, plain(share.quantity)] for share in allocation.shares()),
        "shipments": sorted([str(share.shipment_id), shipments[share.shipment_id].version] for share in allocation.shipments),
        "limits": [limits[good.id].version if limits[good.id] is not None else None for good in (source, target)],
    }
    return sha256(json.dumps(seen, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _new_act(session: Session, source: FinishedGood, target: FinishedGood, act: AcceptanceAct, arrival: GoodMove) -> AcceptanceAct:
    """Акт верной КБ на эти штуки: свой ГРН из реестра, дата приёмки и место — прежнего акта, решение о приёмке — его же
    (те же изделия), в основании — откуда они."""
    location = act.location or target.location
    act_id, identity = production_act_grn(session, replace(target, received_at=act.received_at, location=location), arrival)
    decided = act.quality_state == "RELEASED" and act.quality_decided_by and act.quality_decided_at
    return AcceptanceAct(
        id=act_id, finished_good_id=target.id, move_id=arrival.id, grn=identity.number, quantity=arrival.quantity,
        received_at=act.received_at, location=location, actor=arrival.actor, created_at=arrival.occurred_at,
        grn_id=identity.id, grn_category=identity.category.value, grn_context=identity.context.payload(),
        grn_contract_version=1, quality_state="RELEASED",
        quality_basis=f"Исправление позиции: принято {act.received_at:%d.%m.%Y} по акту {act.grn} как {source.item_index}",
        quality_decided_by=act.quality_decided_by if decided else arrival.actor_id,
        quality_decided_at=act.quality_decided_at if decided else arrival.occurred_at, quality_version=1, expiry_required=False)


def _last_receipt(uow: _UnitOfWork, source: FinishedGood, act: AcceptanceAct, quantity: Decimal):
    """Дата последней приёмки КБ, когда исправленный акт ушёл целиком: у оставшихся актов — самая поздняя; актов со
    штуками не осталось — прежняя (как у отката приёмки)."""
    if act.net > quantity or source.received_at != act.received_at:
        return source.received_at
    others = [item.received_at for item in uow.goods.acts([source.id]).get(source.id, ()) if item.id != act.id and item.net > 0]
    return max(others) if others else source.received_at


def _consumed(uow: _UnitOfWork, project_key: str, item_index: str) -> Decimal:
    return sum((good.shipped for good in uow.goods.for_project(project_key) if good.item_index == item_index), ZERO)


def _move_limits(
    uow: _UnitOfWork, project_key: str, source: FinishedGood, target: FinishedGood,
    limits: dict[UUID, PackPermission | None], moved: Decimal, command: CorrectCommand, operation_id: UUID,
) -> tuple[LimitChange, ...]:
    if moved <= 0:
        return ()
    uow.session.flush()
    wanted = moved_limits(
        source=limits[source.id].quantity if limits[source.id] is not None else None,
        target=limits[target.id].quantity if limits[target.id] is not None else None, moved=moved,
        source_consumed=_consumed(uow, project_key, source.item_index), target_consumed=_consumed(uow, project_key, target.item_index))
    changes = []
    for good, quantity in zip((source, target), wanted):
        limit = limits[good.id]
        if limit is None or quantity == limit.quantity:
            continue
        uow.pack_permissions.add(replace(limit, quantity=quantity, version=limit.version + 1, updated_by=command.actor.name,
                                         updated_at=command.now))
        _limit_event(uow, project_key, good.item_index, limit.quantity, quantity, limit.version + 1, command.actor,
                     command.now, operation_id, "limit")
        changes.append(LimitChange(good.item_index, limit.quantity, quantity))
    uow.session.flush()
    return tuple(changes)


def _limit_event(uow: _UnitOfWork, project_key: str, item_index: str, before: Decimal, after: Decimal, version: int,
                 actor: Actor, now: datetime, operation_id: UUID, stage: str) -> None:
    uow.audit.add(AuditEvent(
        id=uuid5(operation_id, f"{stage}:{item_index}"),
        aggregate_id=uuid5(NAMESPACE_URL, f"erp-next:packing:{project_key}:{item_index}"),
        event_type="shipping.pack_permission_changed", actor=actor, occurred_at=now, details={
            "project": project_key, "item_index": item_index, "before": plain(before), "quantity": plain(after),
            "version": version, "correction_id": str(operation_id)}))


def _raised(
    uow: _UnitOfWork, project_key: str, source: FinishedGood, target: FinishedGood, grn: str, allocation: Allocation,
    limits: dict[UUID, PackPermission | None],
) -> dict[UUID, dict]:
    """Насколько каждая отправка подняла лимиты упаковки — переходит вместе со штуками: `pack_raised` [[проект, КБ, ± штук]]
    — на лимиты обеих КБ (иначе отмена этой отправки отдала бы чужое, `shipping.application._return_raised`), `raised_with` —
    сколько поднятого ушло со штуками, есть ли у верной КБ строка лимита или нет. Разрешение, которое на эти штуки дал
    человек, отправка не поднимала — после её отмены оно остаётся у верной КБ. У прежней КБ лимита не было и штуки её
    собственные — верной лимит подняло само исправление под эту отправку, и отмена отправки его отдаёт.

    Поднятое считается по акту `grn`: штуки, пришедшие исправлением, уносят дальше ровно то, с чем пришли, а поднятое под
    собственные штуки КБ остаётся у неё — исправили туда и обратно, и лимиты снова у тех, чьи были."""
    found = {}
    for share in allocation.shipments:
        with_acts = uow.corrections.raised_with_acts(share.shipment_id, project_key, source.item_index)
        own = grn not in with_acts
        raised = written = sum((
            Decimal(amount) for project, item, amount in uow.shipments.pack_raises(share.shipment_id)
            if project == project_key and item == source.item_index), ZERO) - sum((part for _, part in with_acts.values()), ZERO)
        if not own:
            raised, written = with_acts[grn]
        given = min(share.quantity, max(raised, ZERO))
        came = share.quantity if own and limits[source.id] is None else given
        taken = min(given, max(written, ZERO))
        entries = [*([[project_key, source.item_index, plain(-taken)]] if taken > 0 else []),
                   *([[project_key, target.item_index, plain(came)]] if came > 0 and limits[target.id] is not None else [])]
        found[share.shipment_id] = {**({"pack_raised": entries} if entries else {}), **({"raised_with": plain(came)} if came > 0 else {})}
    return found


def _write_events(
    uow: _UnitOfWork, operation_id: UUID, actor: Actor, now: datetime, reason: str, source: FinishedGood,
    target: FinishedGood, from_grn: str, to_grn: str, allocation: Allocation, changes: Sequence[Change],
    raised: dict[UUID, dict], *, undo: bool,
) -> tuple[str, ...]:
    """Событие исправления (или его отмены) целиком и по событию в журнал каждой отправки: КБ, штуки, причина, короба,
    строка, которая ушла, и поднятые отправкой лимиты (`_raised`)."""
    stage = "undo" if undo else "apply"
    common = {
        "correction_id": str(operation_id), "project": source.project, "from": source.item_index, "to": target.item_index,
        "reason": reason, "from_grn": from_grn, "to_grn": to_grn,
    }
    uow.audit.add(AuditEvent(
        id=uuid5(operation_id, f"{stage}:event"), aggregate_id=operation_id, event_type=UNDO_EVENT if undo else EVENT,
        actor=actor, occurred_at=now, details={
            **common, "quantity": plain(allocation.total), "on_stock": plain(allocation.shelf),
            "goods": [str(source.id), str(target.id)],
            "shipments": [[shipment_title(change.after), plain(share.quantity)]
                          for change, share in zip(changes, allocation.shipments)],
        }))
    written = [UNDO_EVENT if undo else EVENT]
    for change, share in zip(changes, allocation.shipments):
        lines_before = {line.id: line for line in change.before.lines}
        gone = [line.item_index for line_id, line in lines_before.items() if line_id not in {item.id for item in change.after.lines}]
        event_type = SHIPMENT_CORRECTION_UNDONE if undo else SHIPMENT_CORRECTED
        uow.audit.add(AuditEvent(
            id=uuid5(operation_id, f"{stage}:{change.before.id}"), aggregate_id=change.before.id, event_type=event_type,
            actor=actor, occurred_at=now, details={
                **common, "quantity": plain(share.quantity), "status": change.after.status.value,
                "boxes": [[place, plain(amount)] for place, amount in share.boxes],
                "lines_before": _line_facts(change.before, source, target), "lines_after": _line_facts(change.after, source, target),
                **({"removed_line": gone} if gone else {}), **raised.get(change.before.id, {}),
            }))
        written.append(event_type)
    return tuple(written)


def _line_facts(shipment: Shipment, source: FinishedGood, target: FinishedGood) -> list[list[str]]:
    return [[line.item_index, plain(line.requested), plain(line.picked)] for line in shipment.lines
            if line.finished_good_id in (source.id, target.id)]


@dataclass(frozen=True)
class _Departure:
    """КБ от этой команды «уехала целиком» (до неё — нет): последняя её отправка, когда та уехала и «Запущено» задания,
    которые закроет очередь (`workflows/shipped_tasks.py`)."""

    shipment: Shipment
    at: datetime
    tasks: tuple[str, ...]


def _departure(
    session: Session, before: FinishedGood, after: FinishedGood, allocation: Allocation, changes: Sequence[Change], now: datetime,
) -> _Departure | None:
    gone = [change.after for change, share in zip(changes, allocation.shipments) if share.gone]
    if before.shipped_out or not after.shipped_out or not gone:
        return None
    last = max(gone, key=lambda item: (item.shipped_at or item.created_at.date(), str(item.id)))
    # Уехала она тогда, когда её отгрузили, а не сейчас: задание, запущенное после отгрузки, остаётся в работе.
    recorded = session.scalar(select(func.max(FinishedGoodMoveRow.occurred_at)).where(
        FinishedGoodMoveRow.shipment_id == last.id, FinishedGoodMoveRow.kind == MoveKind.SHIP.value))
    at = shipped_moment(last.shipped_at, recorded or now)
    return _Departure(last, at, running_tasks(session, after, at))


def _left_done(session: Session, before: FinishedGood, after: FinishedGood) -> list[str]:
    """КБ перестала быть уехавшей целиком, а её задания, закрытые отгрузкой, остались «Выполнено»: их тираж по-прежнему
    считается сданным, и «Из производства» снова предложит принять эти штуки. Вернуть в работу решает человек."""
    if not before.shipped_out or after.shipped_out:
        return []
    closed = [number for number, _ in _tasks(session, before, ProductionTaskRow.finish_basis == "shipment")]
    return [f"Задания цеха по {before.item_index}, закрытые отгрузкой, остаются «Выполнено»: {', '.join(closed)} — "
            "проверьте, верните в работу"] if closed else []


def _warnings(
    session: Session, uow: _UnitOfWork, source: FinishedGood, source_after: FinishedGood, target: FinishedGood,
    target_after: FinishedGood, allocation: Allocation, changes: Sequence[Change], now: datetime,
) -> tuple[tuple[str, ...], _Departure | None]:
    """Что человек должен знать до записи — и отправка, после которой верная КБ уехала целиком (её задания цеха закроет
    очередь, как при любой отгрузке)."""
    found = []
    if target_after.accepted > target_after.ordered:
        found.append(f"{target.item_index}: принято станет {plain(target_after.accepted)} при заказе "
                     f"{plain(target_after.ordered)} {target.unit} — больше заказа")
    if source_after.accepted < source_after.ordered <= source.accepted:
        found.append(f"{source.item_index}: принято останется {plain(source_after.accepted)} из "
                     f"{plain(source_after.ordered)} — КБ снова ждёт приёмки")
    found += _left_done(session, source, source_after)
    left = _departure(session, target, target_after, allocation, changes, now)
    if left is not None:
        found.append(
            f"{target.item_index} уехала целиком — закроет задания цеха по {target.item_index}: {len(left.tasks)} "
            f"({', '.join(left.tasks)}); отмена исправления их не откроет" if left.tasks
            else f"{target.item_index} уехала целиком; запущенных заданий цеха по ней нет")
    printed = [change.after for change in changes if change.after.has_documents]
    if printed:
        found.append(f"{', '.join(shipment_title(item) for item in printed)}: напечатанные PL и DN — с прежним составом; "
                     "новая печать — уже с исправленным")
    if any(change.after.upd_number.strip() or change.after.upd_url.strip() for change in changes):
        found.append(UPD_NOTE)
    return tuple(found), left


def _replayed(uow: _UnitOfWork, done: FinishedGoodsItemCorrectionRow, command: CorrectCommand) -> CorrectionResult:
    if done.fingerprint != fingerprint(command):
        raise CorrectionConflict("Этот ключ повтора уже использован для другого исправления — обновите окно")
    return replace(_recorded(uow, done), replayed=True)


def _recorded(uow: _UnitOfWork, row: FinishedGoodsItemCorrectionRow) -> CorrectionResult:
    """Записанное исправление — из снимка: повтор команды и отчёт показывают то же, что было записано."""
    snapshot = row.snapshot
    goods = {UUID(key): Change(uow.corrections.good_of(value["before"]), uow.corrections.good_of(value["after"]))
             for key, value in snapshot["goods"].items()}
    acts = {act.id: act for items in uow.goods.acts([row.from_good_id, row.to_good_id]).values() for act in items}
    allocation = _allocation_of(snapshot)
    source = goods[row.from_good_id]
    return CorrectionResult(
        id=row.id, version=row.version, applied=True, undo=False, project=source.before.project,
        quantity=Decimal(row.quantity), unit=source.before.unit, reason=row.reason, source=source,
        target=goods[row.to_good_id], source_grn=acts[row.from_act_id].grn,
        source_act=(acts[row.from_act_id].net, acts[row.from_act_id].net), target_grn=acts[row.to_act_id].grn,
        received_at=acts[row.to_act_id].received_at, allocation=allocation, shipments=(), undone=row.undone_at is not None)


def _allocation_of(snapshot: dict) -> Allocation:
    return Allocation(Decimal(snapshot["shelf"]), tuple(ShipmentShare(
        UUID(item["id"]), Decimal(item["quantity"]), bool(item["gone"]),
        tuple((int(place), Decimal(amount)) for place, amount in item["boxes"])) for item in snapshot["shipments"]))


# ── Отмена ──────────────────────────────────────────────────────────────────────────────────────────────────────


def _undo(session: Session, command: UndoCommand, apply: bool) -> CorrectionResult:
    uow = _UnitOfWork(session)
    reason = _reason(command.reason)
    row = uow.corrections.get(command.correction_id)
    if row is None:
        raise KeyError("Исправление позиции не найдено")
    source_id, target_id = row.from_good_id, row.to_good_id
    good_ids = [source_id, target_id]
    allocation = _allocation_of(row.snapshot)
    shipment_ids = [share.shipment_id for share in allocation.shipments]
    projects = {uow.goods.get(good_id).project for good_id in good_ids}
    for shipment_id in shipment_ids:
        projects |= {line.project for line in uow.shipments.get(shipment_id).lines}
    uow.lock(projects, good_ids, shipment_ids)
    row = uow.corrections.get(command.correction_id, lock=True)
    if row.undone_at is not None:
        if row.undo_reason == reason and row.undone_by_id == command.actor.id:
            done = _recorded(uow, row)
            return replace(done, undo=True, replayed=True, reason=reason, source=Change(done.source.after, done.source.before),
                           target=Change(done.target.after, done.target.before))
        raise CorrectionConflict("Исправление уже отменено")
    if row.version != command.expected_version:
        raise CorrectionStale("Исправление изменилось — обновите окно")
    source, target = uow.goods.get(source_id), uow.goods.get(target_id)
    of_goods = uow.goods.acts(good_ids)
    acts = {act.id: act for items in of_goods.values() for act in items}
    old_act, new_act = acts[row.from_act_id], acts[row.to_act_id]
    _still_there(uow, row, target, new_act, allocation)
    # Приёмки верной КБ после исправления: без него её ГРН, дату и место поставили бы они.
    since = [act for act in of_goods.get(target_id, ()) if act.id != new_act.id and act.net > 0
             and as_utc(act.created_at) >= as_utc(row.created_at)]

    baseline = discrepancies(uow, good_ids, shipment_ids)
    before = {shipment_id: uow.shipments.get(shipment_id) for shipment_id in shipment_ids}
    project_key = normalize_project_number(source.project)
    snapshot = row.snapshot
    label = f"Отмена исправления {source.item_index} → {target.item_index}: {reason}"
    moves = correction_moves(
        row.id, source=source, target=target, project_key=project_key, allocation=allocation, actor=command.actor.name,
        actor_id=command.actor.id, now=command.now, reason=label, undo=True)
    source_after = _former(uow, source, snapshot["goods"][str(source_id)], moved_counters(source, allocation, 1))
    target_after = _former(uow, target, snapshot["goods"][str(target_id)], moved_counters(target, allocation, -1), since)
    uow.goods.reassign(source_after, moves)
    uow.goods.reassign(target_after, moves)
    session.flush()
    changes = []
    for item in snapshot["shipments"]:
        shipment_id = UUID(item["id"])
        uow.corrections.restore_shipment(shipment_id, good_ids, item["before"])
        if uow.corrections.shipment_state(shipment_id, good_ids) != item["before"]:
            raise CorrectionBroken(f"{shipment_title(before[shipment_id])}: прежние строки не вернулись — ничего не записано")
        session.expire_all()
        changes.append(Change(before[shipment_id], uow.shipments.get(shipment_id)))
    limit_changes = _return_limits(uow, project_key, snapshot, allocation.packed, command, row.id)
    row = uow.corrections.get(command.correction_id)
    row.undone_at, row.undone_by, row.undone_by_id, row.undo_reason = command.now, command.actor.name, command.actor.id, reason
    row.version = row.version + 1
    session.flush()
    # Поднятое отправкой возвращается ровно тем, чем перешло: из события исправления.
    raised = {}
    for shipment_id in shipment_ids:
        applied = uow.shipments.event_details(uuid5(row.id, f"apply:{shipment_id}")) or {}
        raised[shipment_id] = {
            **({"pack_raised": [[project, item, plain(-Decimal(amount))] for project, item, amount in applied["pack_raised"]]}
               if applied.get("pack_raised") else {}),
            **({"raised_with": plain(-Decimal(applied["raised_with"]))} if applied.get("raised_with") else {})}
    events = _write_events(uow, row.id, command.actor, command.now, reason, source, target, old_act.grn, new_act.grn,
                           allocation, changes, raised, undo=True)
    warnings, left = _undo_warnings(session, source, source_after, target, target_after, allocation, changes, command.now)
    if left is not None:
        publish_shipped_out(source_after, left.shipment, command.actor, command.now, uow, at=left.at)
    result = CorrectionResult(
        id=row.id, version=row.version, applied=apply, undo=True, project=source.project, quantity=Decimal(row.quantity),
        unit=source.unit, reason=reason, source=Change(source, source_after), target=Change(target, target_after),
        source_grn=old_act.grn, source_act=(old_act.net, old_act.net + Decimal(row.quantity)), target_grn=new_act.grn,
        received_at=new_act.received_at, allocation=allocation, shipments=tuple(changes), limits=limit_changes, moves=moves,
        events=events, warnings=warnings, undone=True)
    standing = _verify(uow, baseline, (result.source, result.target), changes)
    return replace(result, standing=standing)


def _still_there(uow: _UnitOfWork, row: FinishedGoodsItemCorrectionRow, target: FinishedGood, act: AcceptanceAct,
                 allocation: Allocation) -> None:
    """Точная отмена — пока исправленные штуки лежат там, где их оставило исправление: акт цел, штуки в тех же отправках в
    том же состоянии, строки и короба не менялись. Иначе — отказ: штуки исправляют обратно новым исправлением."""
    back = f"исправьте обратно новым исправлением: {act.grn}"
    if act.net != Decimal(row.quantity):
        raise CorrectionConflict(f"Штук по акту {act.grn} уже не {plain(row.quantity)}, а {plain(act.net)} — отменить нельзя, {back}")
    held = {holding.shipment.id: holding for holding in holdings(
        [uow.shipments.get(shipment_id) for shipment_id in _shipments_of(uow.session, [act.id])], target.id, act.id)}
    expected = {share.shipment_id: share.quantity for share in allocation.shipments}
    if {shipment_id: holding.quantity for shipment_id, holding in held.items()} != expected or target.remaining < allocation.shelf:
        raise CorrectionConflict(f"Штуки акта {act.grn} после исправления ушли дальше (набраны или возвращены) — отменить нельзя, {back}")
    for share, item in zip(allocation.shipments, row.snapshot["shipments"]):
        shipment = held[share.shipment_id].shipment
        if held[share.shipment_id].gone != share.gone:
            raise CorrectionConflict(
                f"{shipment_title(shipment)}: отправка с тех пор стала «{shipment.status.value}» — отменить нельзя, {back}")
        now = uow.corrections.shipment_state(share.shipment_id, [row.from_good_id, row.to_good_id])
        if _comparable(now) != _comparable(item["after"]):
            raise CorrectionConflict(
                f"{shipment_title(shipment)}: строки или короба после исправления меняли — отменить нельзя, {back}")


def _comparable(state: dict) -> dict:
    """Порядок строк отправки меняет любая её правка — на штуки он не влияет."""
    return {**state, "lines": [{key: value for key, value in line.items() if key != "position"} for line in state["lines"]]}


def _former(uow: _UnitOfWork, current: FinishedGood, stored: dict, counted: FinishedGood,
            since: Sequence[AcceptanceAct] = ()) -> FinishedGood:
    """КБ после отмены: счётчики — на исправленные штуки назад, остальные поля, которые меняло исправление и никто не
    менял после него, — прежние. Если КБ с тех пор принимали (`since`), её ГРН, дата и место — такие, какими их оставили
    бы эти приёмки без исправления."""
    before, after = uow.corrections.good_of(stored["before"]), uow.corrections.good_of(stored["after"])
    skip = {"accepted", "shipped", "sent", "version"}
    former = {item.name: getattr(before, item.name) for item in fields(FinishedGood)
              if item.name not in skip and getattr(before, item.name) != getattr(after, item.name)
              and getattr(current, item.name) == getattr(after, item.name)}
    if since and "grn" in former:
        former |= {"grn": since[0].grn, **{name: getattr(since[0], name) for name in GRN_FIELDS}}
    if since and "received_at" in former:
        former["received_at"] = max(filter(None, (former["received_at"], *(act.received_at for act in since))))
    if since and "location" in former:
        former["location"] = next((act.location for act in reversed(since) if act.location), former["location"])
    return replace(counted, **former)


def _return_limits(uow: _UnitOfWork, project_key: str, snapshot: dict, moved: Decimal, command: UndoCommand,
                   operation_id: UUID) -> tuple[LimitChange, ...]:
    """Лимиты упаковки назад: никто не менял — прежняя строка целиком; меняли — на те же штуки, не ниже упакованного."""
    changes = []
    for item in snapshot["limits"]:
        before, after = item["before"], item["after"]
        if before["quantity"] == after["quantity"]:
            continue
        index = before["item_index"]
        current = uow.pack_permissions.get(project_key, index)
        if current is None:
            continue
        # Версия растёт и у поставленного обратно лимита (отмена более позднего исправления) — сверяется сама запись.
        if {**uow.corrections.limit_state(project_key, index), "version": None} == {**after, "version": None}:
            uow.corrections.restore_limit(before)
        else:
            delta = Decimal(before["quantity"]) - Decimal(after["quantity"])
            uow.pack_permissions.add(replace(
                current, quantity=max(current.quantity + delta, _consumed(uow, project_key, index)), version=current.version + 1,
                updated_by=command.actor.name, updated_at=command.now))
            uow.session.flush()
        restored = uow.pack_permissions.get(project_key, index)
        _limit_event(uow, project_key, index, current.quantity, restored.quantity, restored.version, command.actor, command.now,
                     operation_id, "undo-limit")
        changes.append(LimitChange(index, current.quantity, restored.quantity))
    uow.session.flush()
    return tuple(changes)


def _undo_warnings(
    session: Session, source: FinishedGood, source_after: FinishedGood, target: FinishedGood, target_after: FinishedGood,
    allocation: Allocation, changes: Sequence[Change], now: datetime,
) -> tuple[tuple[str, ...], _Departure | None]:
    """То же для отмены: прежняя КБ снова «уехала целиком» — её задания, которые после исправления вернули в работу,
    закроет очередь."""
    found = _left_done(session, target, target_after)
    left = _departure(session, source, source_after, allocation, changes, now)
    if left is not None and left.tasks:
        found.append(f"{source.item_index} снова уехала целиком — закроет задания цеха по {source.item_index}: {len(left.tasks)} "
                     f"({', '.join(left.tasks)})")
    printed = [change.after for change in changes if change.after.has_documents]
    if printed:
        found.append(f"{', '.join(shipment_title(item) for item in printed)}: PL и DN, напечатанные после исправления, "
                     "снова устареют")
    if any(change.after.upd_number.strip() or change.after.upd_url.strip() for change in changes):
        found.append(UPD_NOTE)
    return tuple(found), left


# ── Что видит окно ──────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ActPlace:
    """Где лежат штуки акта: склад, отправка без раскладки или её короб. `quantity` — сколько там штук КБ (в коробе — и из
    других актов: короба ГРН не хранят)."""

    title: str
    quantity: Decimal
    shipment_id: UUID | None = None
    status: str = ""
    place: int | None = None
    # Штук именно этого акта в отправке: больше исправить в ней нельзя.
    of_act: Decimal = ZERO


@dataclass(frozen=True)
class CorrectionWindow:
    act: AcceptanceAct
    source: FinishedGood
    targets: tuple[FinishedGood, ...]
    places: tuple[ActPlace, ...]
    blocked: str = ""
    notes: tuple = field(default_factory=tuple)
    # Сколько штук акта можно исправить; меньше, чем в нём осталось, — `available_note` говорит почему.
    available: Decimal = ZERO
    available_note: str = ""


def window(grn: str, sessions: Callable[[], Session]) -> CorrectionWindow:
    """Окно «Исправить позицию…» у акта: он сам, КБ того же проекта, где лежат его штуки, прежние исправления и почему
    исправить нельзя. Только чтение."""
    with sessions() as session:
        uow = _UnitOfWork(session)
        source_id = uow.goods.act_owner(grn)
        if source_id is None:
            raise KeyError(f"Акт приёмки {grn.strip()} не найден")
        blocked = ""
        try:
            found = _locate(uow, grn.strip(), source_id)
        except CorrectionRefused as error:
            blocked = str(error)
            source = uow.goods.get(source_id)
            act = next(item for item in uow.goods.acts([source_id])[source_id] if item.grn == grn.strip())
            found = _Located(source, act, (), ZERO)
        source, act = found.source, found.act
        archived, most = archive_limit(session, source, act)
        # Закрыто, только когда не перейдёт ни одна штука: сколько именно — проверит команда.
        blocked = blocked or bound_reason(session, uow, source, act, most or min(act.net, Decimal(1)))
        if not blocked and act.net <= 0:
            blocked = f"По акту {act.grn} штук не осталось: он уже откачен или исправлен целиком"
        # Как у короба: сколько там штук КБ всего и сколько из них — этого акта.
        places = [ActPlace("На складе", source.remaining, of_act=found.shelf)] if found.shelf > 0 else []
        for holding in found.held:
            shipment = holding.shipment
            boxes = [(box.place, sum((item.quantity for item in box.items if item.item_index == source.item_index), ZERO))
                     for box in shipment.boxes]
            for place, quantity in boxes or [(None, holding.quantity)]:
                if quantity > 0:
                    places.append(ActPlace(shipment_title(shipment), quantity, shipment.id, shipment.status.value, place,
                                           holding.quantity))
        targets = tuple(good for good in uow.goods.for_project(source.project) if good.id != source.id)
        notes = uow.corrections.notes_of_acts([act.id]).get(act.id, ())
        return CorrectionWindow(
            act, source, targets, tuple(places), blocked, notes, available=ZERO if blocked else most,
            available_note=_archive_words(source, archived, most) if not blocked and most < act.net else "")


def recorded(correction_id: UUID, sessions: Callable[[], Session]) -> CorrectionResult | None:
    """Уже записанное исправление, как его показал бы повтор команды; нет такого — None. Только чтение."""
    with sessions() as session:
        uow = _UnitOfWork(session)
        row = uow.corrections.get(correction_id)
        return None if row is None else replace(_recorded(uow, row), replayed=True)


def good_by_index(session: Session, project: str, item_index: str) -> FinishedGood | None:
    """КБ проекта по номеру — для командной строки: проект по `normalize_project_number`, КБ — без регистра и пробелов."""
    wanted = "".join(str(item_index or "").split()).casefold()
    return next((good for good in SqlAlchemyFinishedGoodsRepository(session).for_project(project)
                 if "".join(good.item_index.split()).casefold() == wanted), None)


__all__ = [
    "Change", "CorrectCommand", "CorrectionBroken", "CorrectionConflict", "CorrectionRefused", "CorrectionResult",
    "CorrectionStale", "CorrectionWindow", "Share", "UndoCommand", "correct", "correction_id", "discrepancies",
    "good_by_index", "recorded", "undo", "window",
]
