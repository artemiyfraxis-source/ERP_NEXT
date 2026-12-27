"""Pure finished-goods and shipment rules ported from Shipment.gs."""

from __future__ import annotations

from dataclasses import dataclass, replace
from collections.abc import Collection, Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
import re
from uuid import UUID, uuid4, uuid5

from app.shared.units import unit_key

from .normalize_rules import _PICKUP, normalize_address, normalize_company, normalize_contact


class ShippingValidationError(ValueError):
    """A finished-goods or shipment operation breaks traceability."""


def _text(value: str | None, label: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise ShippingValidationError(f"{label} обязательно")
    return normalized


def _positive(value: Decimal, label: str) -> Decimal:
    normalized = Decimal(value)
    if not normalized.is_finite() or normalized <= 0:
        raise ShippingValidationError(f"{label} должно быть положительным числом")
    return normalized


def require_whole(unit: str | None, quantity: Decimal, label: str = "", closing: Sequence[Decimal] = ()) -> Decimal:
    """Штуки — только целым числом (владелец 17.12.2026: «2,5 шт» упаковывали и принимали). Одно правило для приёмки,
    набора, заявки, упаковки и прихода запаса; метры и прочие единицы остаются дробными. Возвращает количество.

    Старая запись с дробным остатком не должна застревать: количество, равное всему остатку этой записи (`closing`:
    остаток склада, недоприёмка, набранное), проходит — её закрывают одним шагом. Новая дробь остаётся отказом."""
    amount = Decimal(quantity)
    if amount.is_finite() and unit_key(unit) == "шт" and amount != amount.to_integral_value() \
            and amount not in {Decimal(item) for item in closing}:
        raise ShippingValidationError(f"{label + ': ' if label else ''}штуки — только целым числом")
    return amount


class BeyondOrder(ShippingValidationError):
    """Заявка или упаковка больше остатка заказа без подтверждения (`confirm_beyond_order`). Ничего не записано.
    Это отказ домена (не RuntimeError): вызывающий, не разобравший его, отдаёт 422/409 со словами, а не 500.
    `rows` — [{good_id, project, item_index, ordered, remainder, requested}], числа текстом."""

    kind = "beyond_order"

    def __init__(self, rows: list[dict]):
        self.rows = rows
        super().__init__("; ".join(
            f"{row['project']} {row['item_index']}: в заказе {row['ordered']}, к отгрузке осталось {row['remainder']}, "
            f"в заявке {row['requested']} — больше заказа" for row in rows) + ". Подтвердите, если так и нужно.")


def normalized_name(key: str, value: object) -> str:
    """Одно написание при записи (владелец 17.12.2026): организация — кавычки «ёлочки» и пробелы, контакт — регистр имени.
    Что правила не берутся менять (кавычки не сходятся, имя вперемешку с названием), остаётся как есть."""
    text = str(value or "").strip()
    if key in ("customer", "receiver"):
        return normalize_company(text).text
    if key == "contact":
        return normalize_contact(text).text
    return text


class ShipmentStatus(str, Enum):
    NEW = "Новая"
    ASSEMBLED = "Собрана"
    PACKED = "Упакована"
    SHIPPED = "Отгружена"
    CLOSED = "Закрыта"
    CANCELLED = "Отменена"


class DeliveryTerms(str, Enum):
    PICKUP = "САМОВЫВОЗ"
    CARRIER = "ДОСТАВКА ТК"


OWN_COURIER = "Курьер (наш)"
# Кто уезжает без трек-номера (владелец 20.11.2026): наш курьер и Яндекс Доставка трек не выдают; самовывоз — `is_pickup`.
NO_TRACK_CARRIERS = frozenset({OWN_COURIER, "Яндекс Доставка"})


class UpdType(str, Enum):
    EDO = "ЭДО"
    PAPER = "БУМАГА"
    # «Без УПД» сам по себе отгрузку больше не открывает (владелец 29.10.2026, вместо решения 14.10): нужна отметка
    # «Отгрузка без УПД — разрешение» по PIN (`Shipment.approve_no_upd`), а закрыть отправку можно только с УПД.
    NONE = "БЕЗ УПД"


# Без файла УПД груз уезжает только по ЭДО или «без УПД» (`shipGateMiss_`).
UPD_WITHOUT_FILE = frozenset({UpdType.EDO, UpdType.NONE})


LOCATION_MAX = 255


@dataclass(frozen=True)
class PackPermission:
    """Absolute packing ceiling. Consumption is FinishedGood.shipped, including sent goods."""

    project: str
    item_index: str
    quantity: Decimal = Decimal("0")
    version: int = 0
    updated_by: str = ""
    updated_at: datetime | None = None

    def remaining(self, consumed: Decimal) -> Decimal:
        return max(self.quantity - consumed, Decimal("0"))

    def effective_quantity(self, accepted: Decimal, consumed: Decimal, whole_order: bool) -> Decimal:
        """Automatic allowance is accepted stock; stored permissions remain explicit and versioned."""
        return accepted if whole_order else max(self.quantity, consumed)

    def change(self, quantity: Decimal, consumed: Decimal, actor: str, now: datetime) -> PackPermission:
        quantity = Decimal(quantity)
        if not quantity.is_finite() or quantity < 0 or quantity > Decimal("999999999999.999999"):
            raise ShippingValidationError("Разрешённое количество должно быть неотрицательным числом")
        if quantity.as_tuple().exponent < -6:
            raise ShippingValidationError("Разрешённое количество: не более 6 знаков после запятой")
        if quantity < consumed:
            raise ShippingValidationError("Разрешение нельзя уменьшить ниже уже упакованного, включая отгруженное")
        if self.version and quantity == self.quantity:
            return self
        return replace(self, quantity=quantity, version=self.version + 1, updated_by=actor, updated_at=now)


@dataclass(frozen=True)
class FinishedGood:
    id: UUID
    version: int
    project: str
    item_index: str
    customer: str
    article: str
    name: str
    ordered: Decimal
    unit: str
    accepted: Decimal = Decimal("0")
    # Отобрано в отправки (ГП ОТГРУЖЕНО `shipPick_`): уменьшает остаток склада ГП уже при «Упаковать».
    shipped: Decimal = Decimal("0")
    received_at: date | None = None
    grn: str | None = None
    note: str = ""
    # Уехало с завода: набранное в отправках «Отгружена»/«Закрыта». Этап КБ «Отгружено» считается по нему,
    # а не по `shipped` — упакованное ещё стоит на складе (решено агентом 30.09, в SUPPLYMAP — по ОТГРУЖЕНО).
    sent: Decimal = Decimal("0")
    # Отгружено ещё в Google, до ERP (комментарий строки «ОТГРУЖЕН» листа цеха «ЗАГРУЗ»); входит в accepted/shipped/sent.
    before_erp: Decimal = Decimal("0")
    # Место хранения принятого на складе ГП (стеллаж, полка): одно на КБ, последняя приёмка с местом его заменяет.
    location: str = ""
    # Передано в КБ из запаса без заказа (0232): входит в accepted ходом «transfer» без акта и нового ГРН — штуки
    # остаются под ГРН партии запаса. Откат приёмки их не трогает.
    transferred: Decimal = Decimal("0")

    grn_id: UUID | None = None
    grn_category: str | None = None
    grn_context: dict | None = None
    grn_contract_version: int | None = None
    material_owner_id: UUID | None = None
    quality_state: str | None = None
    quality_basis: str | None = None
    quality_decided_by: UUID | None = None
    quality_decided_at: datetime | None = None
    quality_version: int | None = None
    expiry_required: bool | None = None

    @classmethod
    def create(
        cls, *, project: str, item_index: str, customer: str, article: str,
        name: str, ordered: Decimal, unit: str, note: str = "",
    ) -> FinishedGood:
        return cls(
            id=uuid4(), version=1, project=_text(project, "Проект"),
            item_index=_text(item_index, "КБ"), customer=str(customer or "").strip(),
            article=str(article or "").strip(), name=_text(name, "Наименование"),
            ordered=require_whole(unit, _positive(ordered, "Количество в заказе"), "Количество в заказе"), unit=_text(unit, "Единица"),
            note=str(note or "").strip(),
        )

    @property
    def remaining(self) -> Decimal:
        return max(self.accepted - self.shipped, Decimal("0"))

    @property
    def shipped_out(self) -> bool:
        """КБ уехала с завода целиком: отгружено (`sent`, в т. ч. до ERP) не меньше заказанного, заказ известен."""
        return self.ordered > 0 and self.sent >= self.ordered

    def accept(self, quantity: Decimal, received_at: date, grn: str, location: str = "") -> FinishedGood:
        """Пустое место хранения оставляет прежнее."""
        place = str(location or "").strip()
        if len(place) > LOCATION_MAX:
            raise ShippingValidationError(f"Место хранения — не длиннее {LOCATION_MAX} символов")
        return replace(
            self,
            accepted=self.accepted + _positive(quantity, "Количество"),
            received_at=received_at,
            grn=self.grn or _text(grn, "ГРН"),
            location=place or self.location,
            version=self.version + 1,
        )

    def take(self, quantity: Decimal) -> FinishedGood:
        amount = _positive(quantity, "Количество отбора")
        if amount > self.remaining:
            raise ShippingValidationError("Нельзя отобрать больше остатка готовой продукции")
        return replace(self, shipped=self.shipped + amount, version=self.version + 1)

    def reorder(self, ordered: Decimal) -> FinishedGood:
        if self.shipped > 0:
            raise ShippingValidationError("Позиция уже отгружалась: количество в заказе не меняется")
        return replace(self, ordered=require_whole(self.unit, _positive(ordered, "Количество в заказе"), "Количество в заказе"),
                       version=self.version + 1)

    @property
    def has_movement(self) -> bool:
        """Accepted or shipped goods outlive the project card (`shipGpDropProject_`)."""
        return self.accepted > 0 or self.shipped > 0

    def dispatch(self, quantity: Decimal) -> FinishedGood:
        """Отправка с этой КБ уехала: набранное в ней покинуло завод."""
        amount = _positive(quantity, "Количество отгрузки")
        if self.sent + amount > self.shipped:
            raise ShippingValidationError("Уехало больше, чем отобрано в отправки")
        return replace(self, sent=self.sent + amount, version=self.version + 1)

    def ship_before_erp(self, total: Decimal) -> FinishedGood:
        """Отгружено ещё в Google: приход на склад ГП и уход с завода разом, без ГРН. `total` — итог по листу цеха,
        не приращение: повтор с тем же числом ничего не меняет, меньшее число уже записанное не откатывает."""
        delta = _positive(total, "Отгружено до ERP") - self.before_erp
        if delta <= 0:
            return self
        return replace(
            self, accepted=self.accepted + delta, shipped=self.shipped + delta, sent=self.sent + delta,
            before_erp=self.before_erp + delta, version=self.version + 1,
        )

    def put_back(self, quantity: Decimal) -> FinishedGood:
        amount = _positive(quantity, "Количество возврата")
        if amount > self.shipped - self.sent:
            raise ShippingValidationError("Возврат не может превышать отобранное количество")
        return replace(self, shipped=self.shipped - amount, version=self.version + 1)

    def undispatch(self, quantity: Decimal) -> FinishedGood:
        """Откат «Отгружено» (руководитель, с причиной): уехавшее снова числится упакованным на складе."""
        amount = _positive(quantity, "Количество отката")
        if amount > self.sent - self.before_erp:
            raise ShippingValidationError("Откатить можно только отгруженное в ERP, не больше уехавшего")
        return replace(self, sent=self.sent - amount, version=self.version + 1)

    def unaccept(self, quantity: Decimal) -> FinishedGood:
        """Откат приёмки (руководитель, с причиной): принятое снова «В производстве». Только то, что лежит на складе
        неупакованным и принято в ERP: упакованное и отгруженное сначала возвращают своими откатами."""
        amount = _positive(quantity, "Количество отката приёмки")
        if amount > self.accepted - self.shipped or amount > self.accepted - self.before_erp - self.transferred:
            raise ShippingValidationError("Откатить приёмку можно только принятое в ERP и не упакованное")
        return replace(self, accepted=self.accepted - amount, version=self.version + 1)

    def transfer_in(self, quantity: Decimal) -> FinishedGood:
        """Штуки из запаса без заказа (0233) — в принятое КБ заявки ходом «transfer»: не больше, чем заказу ещё нужно
        (`ordered − accepted`), — КБ сверх заказа не заполняется."""
        amount = _positive(quantity, "Количество из запаса")
        if self.accepted + amount > self.ordered:
            left = max(self.ordered - self.accepted, Decimal("0"))
            raise ShippingValidationError(
                f"{self.project} {self.item_index}: заказано {_plain(self.ordered)} {self.unit}, уже принято "
                f"{_plain(self.accepted)} — из запаса можно взять не больше {_plain(left)}")
        return replace(self, accepted=self.accepted + amount, transferred=self.transferred + amount,
                       version=self.version + 1)

    @property
    def register(self) -> GoodsRegister:
        return GoodsRegister(
            needed=self.ordered, accepted_total=self.accepted, packed_total=self.shipped, shipped_total=self.sent,
        )


# ── Регистр готовой продукции (владелец 12.10.2026): штуки КБ по состояниям, сквозные статусы ─────────────────
# В производстве → Принято складом → Упаковано → Отгружено. Остаток по состояниям хранят счётчики строки ГП
# (accepted — принято всего, shipped — упаковано всего, sent — отгружено всего), каждое их изменение пишет ход
# в журнал `finished_goods_moves` в той же транзакции (SqlAlchemyFinishedGoodsRepository.add).


def whole_order_accepted(goods: Sequence[FinishedGood], planned: Mapping[str, Decimal]) -> bool:
    """Every ordered KB must have a known positive run and enough accepted goods (including sent)."""
    accepted: dict[str, Decimal] = {}
    for good in goods:
        key = good.item_index.strip().upper()
        accepted[key] = accepted.get(key, Decimal("0")) + good.accepted
    return bool(planned) and all(
        quantity.is_finite() and quantity > 0 and accepted.get(index, Decimal("0")) >= quantity
        for index, quantity in planned.items()
    )


class GoodsState(str, Enum):
    PRODUCTION = "production"
    ACCEPTED = "accepted"
    PACKED = "packed"
    SHIPPED = "shipped"


GOODS_STATE_LABELS = {
    GoodsState.PRODUCTION: "В производстве",
    GoodsState.ACCEPTED: "Принято складом",
    GoodsState.PACKED: "Упаковано",
    GoodsState.SHIPPED: "Отгружено",
}


class MoveKind(str, Enum):
    ACCEPT = "accept"
    PACK = "pack"
    # Возврат упакованного на склад: «вернуть на склад» строки отправки, отмена отправки.
    UNPACK = "unpack"
    SHIP = "ship"
    # Откат назад руками руководителя, всегда с причиной.
    CORRECTION = "correction"
    # Штуки из запаса без заказа переданы в КБ (0232): без акта, под ГРН партии запаса. Новые виды — в конец: сеялка CI
    # берёт первое значение CHECK (infrastructure.py, FINISHED_GOODS_MOVE_CHECKS).
    TRANSFER = "transfer"
    # «Исправить позицию: не то изделие» (0272): штуки акта были записаны не той КБ. У одной КБ они уходят по состояниям
    # назад, у другой — приходят вперёд, тем же числом; отдельный вид, чтобы исправление не читалось приёмкой, упаковкой
    # или отгрузкой этого дня. Всегда с причиной; строки — `item_correction.correction_moves`.
    REASSIGN = "reassign"


MOVE_KIND_LABELS = {
    MoveKind.ACCEPT: "Принято складом",
    MoveKind.PACK: "Упаковано",
    MoveKind.UNPACK: "Возврат на склад",
    MoveKind.SHIP: "Отгружено",
    MoveKind.CORRECTION: "Откат",
    MoveKind.TRANSFER: "Из запаса без заказа",
    MoveKind.REASSIGN: "Исправление позиции",
}

# Какой ход из какого состояния в какое ведёт (та же таблица — CHECK журнала в миграции 0111).
MOVE_ROUTES: dict[MoveKind, frozenset[tuple[GoodsState, GoodsState]]] = {
    MoveKind.ACCEPT: frozenset({(GoodsState.PRODUCTION, GoodsState.ACCEPTED)}),
    MoveKind.PACK: frozenset({(GoodsState.ACCEPTED, GoodsState.PACKED)}),
    MoveKind.UNPACK: frozenset({(GoodsState.PACKED, GoodsState.ACCEPTED)}),
    MoveKind.SHIP: frozenset({(GoodsState.PACKED, GoodsState.SHIPPED)}),
    MoveKind.CORRECTION: frozenset({
        (GoodsState.SHIPPED, GoodsState.PACKED),
        (GoodsState.PACKED, GoodsState.ACCEPTED),
        (GoodsState.ACCEPTED, GoodsState.PRODUCTION),
    }),
    MoveKind.TRANSFER: frozenset({(GoodsState.PRODUCTION, GoodsState.ACCEPTED)}),
    MoveKind.REASSIGN: frozenset({
        (GoodsState.PRODUCTION, GoodsState.ACCEPTED),
        (GoodsState.ACCEPTED, GoodsState.PACKED),
        (GoodsState.PACKED, GoodsState.SHIPPED),
        (GoodsState.SHIPPED, GoodsState.PACKED),
        (GoodsState.PACKED, GoodsState.ACCEPTED),
        (GoodsState.ACCEPTED, GoodsState.PRODUCTION),
    }),
}


@dataclass(frozen=True)
class GoodsRegister:
    """Штуки одной КБ по состояниям. `*_total` — сколько всего дошло до состояния (и дальше), из них выводится,
    сколько стоит в каждом сейчас. Этапы лестницы: принято ≥ нужно, упаковано ≥ нужно, отгружено ≥ нужно."""

    needed: Decimal
    accepted_total: Decimal
    packed_total: Decimal
    shipped_total: Decimal
    delivered: Decimal | None = None

    @property
    def in_production(self) -> Decimal:
        """Ещё не принято складом (до тиража)."""
        return max(self.needed - self.accepted_total, Decimal("0"))

    @property
    def waiting(self) -> Decimal:
        """Сдано цехом, склад ещё не принял (None — сданное не считалось)."""
        if self.delivered is None:
            return Decimal("0")
        return max(self.delivered - self.accepted_total, Decimal("0"))

    @property
    def accepted(self) -> Decimal:
        """Лежит на складе ГП, не упаковано."""
        return self.accepted_total - self.packed_total

    @property
    def packed(self) -> Decimal:
        """Упаковано в отправки, ещё не уехало."""
        return self.packed_total - self.shipped_total

    @property
    def shipped(self) -> Decimal:
        return self.shipped_total


@dataclass(frozen=True)
class MoveContext:
    """Кто и почему меняет остаток ГП: без него счётчики строки ГП не меняются (`balance_moves`)."""

    actor: str
    occurred_at: datetime
    actor_id: UUID | None = None
    shipment_id: UUID | None = None
    reason: str = ""
    # Ход назад — откат руководителя (CORRECTION); без флага упакованное возвращается на склад обычным UNPACK.
    correction: bool = False
    # Ключ повтора: id ходов выводятся из него, повтор той же команды не пишет журнал второй раз.
    id_seed: UUID | None = None


@dataclass(frozen=True)
class GoodMove:
    id: UUID
    finished_good_id: UUID
    project_key: str
    item_index: str
    kind: MoveKind
    quantity: Decimal
    from_state: GoodsState
    to_state: GoodsState
    actor: str
    occurred_at: datetime
    shipment_id: UUID | None = None
    actor_id: UUID | None = None
    reason: str = ""

    def __post_init__(self) -> None:
        if not Decimal(self.quantity) > 0:
            raise ShippingValidationError("Ход готовой продукции — только положительное количество")
        if (self.from_state, self.to_state) not in MOVE_ROUTES[self.kind]:
            raise ShippingValidationError(f"Ход «{MOVE_KIND_LABELS[self.kind]}» не ведёт из «{GOODS_STATE_LABELS[self.from_state]}» в «{GOODS_STATE_LABELS[self.to_state]}»")
        if self.kind is MoveKind.CORRECTION and not str(self.reason or "").strip():
            raise ShippingValidationError("Откат без причины не записывается")
        if self.kind is MoveKind.REASSIGN and not str(self.reason or "").strip():
            raise ShippingValidationError("Исправление позиции без причины не записывается")


def balance_moves(
    before: FinishedGood | None, after: FinishedGood, context: MoveContext | None, project_key: str,
) -> tuple[GoodMove, ...]:
    """Ходы журнала, которые объясняют разницу счётчиков строки ГП `before` → `after`.

    Вперёд: принято (+accepted), упаковано (+shipped), отгружено (+sent). Назад: отгружено → упаковано (−sent) и
    принято → в производство (−accepted) — только откатом руководителя; упаковано → на склад (−shipped) — возврат
    отбора, при откате — ход отката. Счётчики изменились, а контекста нет — отказ: остаток ГП без журнала не меняется.
    """
    zero = Decimal("0")
    old = (before.accepted, before.shipped, before.sent) if before is not None else (zero, zero, zero)
    accepted, packed, shipped = (after.accepted - old[0], after.shipped - old[1], after.sent - old[2])
    # Передача из запаса (0232) — часть прироста «принято» ходом TRANSFER, без акта; назад её не откатывают.
    transfer = after.transferred - (before.transferred if before is not None else zero)
    if not (accepted or packed or shipped or transfer):
        return ()
    if context is None:
        raise ShippingValidationError("Остаток готовой продукции меняется только с записью в журнал ГП")
    if (accepted < 0 or shipped < 0) and not context.correction:
        raise ShippingValidationError("Назад по состояниям ГП — только откат руководителя с причиной")
    if transfer < 0 or (transfer > 0 and accepted < transfer):
        raise ShippingValidationError("Переданное из запаса входит в принятое и назад не откатывается")
    steps: list[tuple[MoveKind, Decimal, GoodsState, GoodsState]] = []
    if accepted - transfer > 0:
        steps.append((MoveKind.ACCEPT, accepted - transfer, GoodsState.PRODUCTION, GoodsState.ACCEPTED))
    if transfer > 0:
        steps.append((MoveKind.TRANSFER, transfer, GoodsState.PRODUCTION, GoodsState.ACCEPTED))
    if packed > 0:
        steps.append((MoveKind.PACK, packed, GoodsState.ACCEPTED, GoodsState.PACKED))
    if shipped > 0:
        steps.append((MoveKind.SHIP, shipped, GoodsState.PACKED, GoodsState.SHIPPED))
    if shipped < 0:
        steps.append((MoveKind.CORRECTION, -shipped, GoodsState.SHIPPED, GoodsState.PACKED))
    if packed < 0:
        kind = MoveKind.CORRECTION if context.correction else MoveKind.UNPACK
        steps.append((kind, -packed, GoodsState.PACKED, GoodsState.ACCEPTED))
    if accepted < 0:
        steps.append((MoveKind.CORRECTION, -accepted, GoodsState.ACCEPTED, GoodsState.PRODUCTION))
    moves = []
    for kind, quantity, source, target in steps:
        move_id = uuid5(context.id_seed, f"{after.id}:{kind.value}:{source.value}") if context.id_seed else uuid4()
        moves.append(GoodMove(
            id=move_id, finished_good_id=after.id, project_key=project_key, item_index=after.item_index,
            kind=kind, quantity=quantity, from_state=source, to_state=target, actor=context.actor,
            occurred_at=context.occurred_at, shipment_id=context.shipment_id, actor_id=context.actor_id,
            reason=str(context.reason or "").strip(),
        ))
    return tuple(moves)


@dataclass(frozen=True)
class AcceptanceAct:
    """Акт приёмки ГП: каждая новая приёмка КБ — свой FRX/R&D ГРН; исторические «ГП.YY.NNNNNNN» сохраняются. Когда КБ
    принимают частями. Первый акт КБ носит ГРН самой КБ (`FinishedGood.grn` — его видят этикетки, PL/DN, строки
    отправок), следующие — новые номера. Акт ровно один на ход «принято» журнала (`move_id`) или на ход исправления
    позиции «в принято» (0272: те же штуки под новым ГРН у верной КБ); отгруженное до ERP акта не получает.
    `rolled_back` — сколько штук акта вернул в производство откат руководителя (`roll_back_acts`), `reassigned` —
    сколько ушло в другую КБ исправлением позиции (0272): там они под актом с новым ГРН."""

    id: UUID
    finished_good_id: UUID
    move_id: UUID
    grn: str
    quantity: Decimal
    received_at: date
    location: str
    actor: str
    created_at: datetime
    rolled_back: Decimal = Decimal("0")
    grn_id: UUID | None = None
    grn_category: str | None = None
    grn_context: dict | None = None
    grn_contract_version: int | None = None
    material_owner_id: UUID | None = None
    quality_state: str | None = None
    quality_basis: str | None = None
    quality_decided_by: UUID | None = None
    quality_decided_at: datetime | None = None
    quality_version: int | None = None
    expiry_required: bool | None = None
    reassigned: Decimal = Decimal("0")


    @property
    def net(self) -> Decimal:
        """Штук акта на складе с учётом откатов «принято → в производство» и исправлений позиции."""
        return self.quantity - self.rolled_back - self.reassigned

    @property
    def released(self) -> bool:
        if self.grn_contract_version is None:
            return True
        return bool(self.quality_state == "RELEASED" and self.quality_basis and self.quality_decided_by
                    and self.quality_decided_at and self.grn_id)

    def assert_released(self) -> None:
        if not self.released:
            raise ShippingValidationError(f"Акт {self.grn}: нет решения о приёмке, отгрузка заблокирована")


def acceptance_act(good: FinishedGood, moves: tuple[GoodMove, ...], grn: str) -> AcceptanceAct | None:
    """Акт для хода «принято» из `moves` (ходы одного `FinishedGoodsRepository.add`); нет такого хода — нет акта."""
    move = next((item for item in moves if item.kind is MoveKind.ACCEPT), None)
    if move is None:
        return None
    return AcceptanceAct(
        id=uuid5(move.id, "acceptance-act"), finished_good_id=good.id, move_id=move.id, grn=_text(grn, "ГРН"),
        quantity=move.quantity, received_at=good.received_at or move.occurred_at.date(), location=good.location,
        actor=move.actor, created_at=move.occurred_at,
    )


def roll_back_acts(
    acts: tuple[AcceptanceAct, ...], rollbacks: tuple[tuple[datetime, Decimal], ...],
    reassigned: tuple[tuple[datetime, UUID, Decimal], ...] = (),
) -> tuple[AcceptanceAct, ...]:
    """Акты КБ (старые первыми) за вычетом откатов «принято → в производство» [(когда, штук)]: откат снимает штуки
    с самого нового акта, принятого к его моменту, остаток — с предыдущего. Акт и откат в один момент — акт раньше.

    `reassigned` — исправления позиции (0272) [(когда, акт, штук)]: известно, из какого акта, поэтому снимаются именно с
    него; отмена исправления — той же записью с минусом. Идут по времени вперемешку с откатами: откат после исправления
    не снимает с акта то, чего в нём уже нет."""
    taken = [Decimal("0")] * len(acts)
    moved = [Decimal("0")] * len(acts)
    position = {act.id: index for index, act in enumerate(acts)}
    order = sorted(range(len(acts)), key=lambda index: acts[index].created_at)
    events = sorted([
        *((when, 0, act_id, Decimal(quantity)) for when, act_id, quantity in reassigned if act_id in position),
        *((when, 1, None, Decimal(quantity)) for when, quantity in rollbacks),
    ], key=lambda item: (item[0], item[1]))
    for when, _kind, act_id, quantity in events:
        if act_id is not None:
            moved[position[act_id]] += quantity
            continue
        left = quantity
        for index in reversed([index for index in order if acts[index].created_at <= when]):
            take = min(left, acts[index].quantity - taken[index] - moved[index])
            if take > 0:
                taken[index] += take
                left -= take
            if left <= 0:
                break
    return tuple(
        replace(act, rolled_back=taken[index], reassigned=moved[index]) if taken[index] or moved[index] else act
        for index, act in enumerate(acts)
    )


# ── Запас ГП без заказа (0232) ──────────────────────────────────────────────────────────────────────────────────
# Партия готовых изделий на складе ГП, не привязанная к КБ заказа: свой ГРН и этикетка при приходе, «годная», как только
# лежит на складе (выпущена актом кладовщика, как приёмка из производства). Позже штуки передаются в КБ заявки на
# отгрузку (ход TRANSFER); `assigned` — сколько уже передано, свободно `quantity − assigned`.


class LotOrigin(str, Enum):
    # Остаток: сделано под заказ КБ, лишнее осталось на складе (КБ-источник — для истории, остаток КБ не меняет).
    LEFTOVER = "leftover"
    # Сделано на склад, без заказа.
    STOCK = "stock"
    # Излишек цеха: при приёмке из производства сверх заказа КБ — принимается сам, отдельной партией (владелец 02.12).
    SURPLUS = "surplus"


LOT_ORIGIN_LABELS = {
    LotOrigin.LEFTOVER: "остаток",
    LotOrigin.SURPLUS: "излишек",
    LotOrigin.STOCK: "на склад, без заказа",
}
LOT_ARTICLE_MAX, LOT_NAME_MAX, LOT_UNIT_MAX = 255, 512, 64


def lot_origin_text(origin: LotOrigin, project: str = "", item_index: str = "") -> str:
    """«остаток 394К.8 · КБ2», «излишек 394К.8 · КБ2», «на склад, без заказа» — КБ-источник берётся при чтении."""
    label = LOT_ORIGIN_LABELS[origin]
    if origin is LotOrigin.STOCK:
        return label
    return f"{label} {' · '.join(part for part in (str(project or '').strip(), str(item_index or '').strip()) if part)}".strip()


def kb_lot_article(article: str, project: str, item_index: str) -> str:
    """Артикул партии из КБ: её артикул КД, а у КБ без артикула — «проект КБ», как в строке артикула этикетки акта."""
    return str(article or "").strip() or f"{str(project or '').strip()} {str(item_index or '').strip()}".strip()


def _bounded(value: str | None, label: str, limit: int) -> str:
    text = _text(value, label)
    if len(text) > limit:
        raise ShippingValidationError(f"{label} — не длиннее {limit} символов")
    return text


@dataclass(frozen=True)
class StockLot:
    id: UUID
    version: int
    origin: LotOrigin
    origin_good_id: UUID | None
    article: str
    name: str
    unit: str
    quantity: Decimal
    reason: str
    received_at: date
    actor: str
    actor_id: UUID
    created_at: datetime
    location: str = ""
    assigned: Decimal = Decimal("0")
    grn: str = ""
    grn_id: UUID | None = None
    grn_category: str | None = None
    grn_context: dict | None = None
    grn_contract_version: int | None = None
    material_owner_id: UUID | None = None
    quality_state: str | None = None
    quality_basis: str | None = None
    quality_decided_by: UUID | None = None
    quality_decided_at: datetime | None = None
    quality_version: int | None = None
    expiry_required: bool | None = None

    @classmethod
    def create(
        cls, *, id: UUID, origin: LotOrigin, origin_good_id: UUID | None, article: str, name: str, unit: str,
        quantity: Decimal, reason: str, received_at: date, actor: str, actor_id: UUID | None, created_at: datetime,
        location: str = "",
    ) -> StockLot:
        origin = LotOrigin(origin)
        if (origin is LotOrigin.STOCK) != (origin_good_id is None):
            raise ShippingValidationError(
                "Остаток и излишек ссылаются на КБ, откуда они; запас «на склад» — без КБ")
        amount = _positive(quantity, "Количество")
        if origin is not LotOrigin.SURPLUS:  # излишек считается из заказа КБ: старая дробь не должна запирать приёмку
            amount = require_whole(unit, amount, "Количество")
        if amount.as_tuple().exponent < -6:
            raise ShippingValidationError("Количество: не более 6 знаков после запятой")
        place = str(location or "").strip()
        if len(place) > LOCATION_MAX:
            raise ShippingValidationError(f"Место хранения — не длиннее {LOCATION_MAX} символов")
        if actor_id is None:
            raise ShippingValidationError("Для прихода ГП нужен идентификатор ответственного")
        return cls(
            id=id, version=1, origin=origin, origin_good_id=origin_good_id,
            article=_bounded(article, "Артикул", LOT_ARTICLE_MAX), name=_bounded(name, "Наименование", LOT_NAME_MAX),
            unit=_bounded(unit, "Единица", LOT_UNIT_MAX), quantity=amount, reason=_text(reason, "Причина"),
            received_at=received_at, actor=_text(actor, "Кто принял"), actor_id=actor_id, created_at=created_at,
            location=place,
        )

    @property
    def free(self) -> Decimal:
        """Ещё не передано в КБ заявок."""
        return self.quantity - self.assigned

    def assign(self, quantity: Decimal) -> StockLot:
        """Передать штуки партии в КБ заявки: не больше свободного (CHECK `assigned <= quantity` — страховка)."""
        amount = _positive(quantity, "Количество из запаса")
        if amount > self.free:
            raise ShippingValidationError(
                f"Партия {self.grn}: свободно {_plain(self.free)} {self.unit}, запрошено {_plain(amount)}")
        return replace(self, assigned=self.assigned + amount, version=self.version + 1)


@dataclass(frozen=True)
class LotTransfer:
    """Передача штук партии запаса в КБ (0233): ход «transfer» КБ (`move_id`) без акта; штуки КБ остаются под ГРН
    партии (`grn`, читается из партии). `shipment_id` — заявка, для которой передали."""

    id: UUID
    lot_id: UUID
    finished_good_id: UUID
    move_id: UUID
    quantity: Decimal
    shipment_id: UUID | None
    actor: str
    actor_id: UUID
    created_at: datetime
    grn: str = ""


ADDRESSEE_CONTACT_FIELDS =("shipping_point", "contact", "phone")
PICKUP_REFUSAL = "Самовывоз — способ доставки: укажите его в условиях доставки, а не как {what}"
_NOT_PICKUP = {"contact": "получателя", "shipping_point": "адрес", "carrier": "перевозчика"}
_ONLY_PICKUP = re.compile(r"(?i)[\W_]*само[\W_]?вывоз[\W_]*")  # всё значение — это слово, в любом написании


def refuse_pickup_words(typed: Mapping[str, object], terms: DeliveryTerms | None, *known: object) -> None:
    """Получателем, адресом или перевозчиком вписали одно слово «Самовывоз» (обход 26.12.2026, INT-05) — отказ, как в справочнике
    заказчиков. Отказ — только полю, которое запрос меняет: `known` — отправка, карточка, доставка КБ, где это значение уже
    стоит; старое проходит как прежде. При самовывозе адрес и перевозчика не хранят вовсе, а «Самовывоз» перевозчиком экран
    шлёт как метку условия — их здесь не проверяем. Слово внутри текста — не отказ, а вопрос (`pickup_mentions`)."""
    for key, what in _NOT_PICKUP.items():
        text = str(typed.get(key) or "")
        if not _ONLY_PICKUP.fullmatch(text) or (key != "contact" and terms == DeliveryTerms.PICKUP):
            continue
        if not any(_ONLY_PICKUP.fullmatch(str(getattr(holder, key, "") or "")) for holder in known if holder is not None):
            raise ShippingValidationError(PICKUP_REFUSAL.format(what=what))


def pickup_mentions(typed: Mapping[str, object], terms: DeliveryTerms | None) -> list[str]:
    """«Терминал ТК, самовывоз с терминала» — настоящий адрес, а «сами заберут» — способ доставки: решает человек, ответ спрашивает."""
    if terms == DeliveryTerms.PICKUP:
        return []
    return [f"«{text}» — это {name}? Если груз забирает сам заказчик, выберите условие «Самовывоз»"
            for key, name in (("contact", "получатель"), ("shipping_point", "адрес доставки"), ("carrier", "перевозчик"))
            if _PICKUP.search(text := str(typed.get(key) or "").strip()) and not _ONLY_PICKUP.fullmatch(text)]


def without_pickup_delivery(terms: object, carrier: str, shipping_point: str) -> tuple[str, str]:
    """Самовывоз — клиент забирает сам: ни перевозчика, ни адреса доставки (владелец 17.12.2026). Остальные условия —
    без изменений. Кого хранили до правила (ТК «Самовывоз» при другом условии), `is_pickup` по-прежнему узнаёт."""
    if terms == DeliveryTerms.PICKUP:
        return "", ""
    return carrier, shipping_point


ADDRESSEE_CARD_FIELDS = ("receiver", "shipping_point", "contact", "phone", "terms", "carrier", "upd_type")
# Шапка отправки, которую правят руками (`SHIP_HEAD_FIELDS_` без УПД и трека — они в «Документах»).
SHIPMENT_HEAD_FIELDS = ("receiver", "shipping_point", "contact", "phone", "terms", "carrier", "deadline", "note")
HISTORY_CORRECTION_LIMITS = {
    "receiver": 512, "shipping_point": 5000, "contact": 255, "phone": 128,
    "carrier": 255, "track_number": 255,
}
# Реквизиты отгрузочной ведомости (форма 04.1) в карточке проекта: `SHIP_PROJ_COLS_` «ЗАКАЗ №» … «ВРЕМЯ РАБОТЫ».
ADDRESSEE_REQUISITE_FIELDS = ("po", "contract", "spec", "invoice", "pays", "customer_address", "hours")
# План отгрузки в карточке проекта (владелец 14.10.2026): склад и менеджер заносят его заранее, пока КБ в цехе;
# новая отправка берёт из него срок и комментарий, если свои пусты. `upd_url` (0125) — бумажная УПД, приложенная
# заранее: новая отправка с бумажной УПД берёт её, если своей нет и файл ещё не ушёл с другой отправкой.
# Откуда в справочнике взят текст доставки (0279) и какое разобранное значение поставило эту ссылку (0280): пусто — её
# выбрал человек.
MARKS = {"address_id": "address_value_id", "contact_id": "contact_value_id"}
ID_FIELDS = tuple(MARKS)
RECORD_FIELDS = (*ID_FIELDS, *MARKS.values())
ADDRESSEE_PLAN_FIELDS = ("plan_date", "note", "upd_url", "upd_number", "upd_date")


def same_address(before: str, after: str) -> bool:
    return before == after or normalize_address(before).text.casefold() == normalize_address(after).text.casefold()


def _phone_identity(phone: str) -> tuple[str, str]:
    """(номер, добавочный): «8 900 …» и «+7 900 …» — один номер, «доб. 12» и «доб. 13» — разные."""
    text, extension = phone.strip(), ""
    found = _PHONE_EXTENSION.search(text)
    if found:
        text, extension = text[:found.start()], found.group(1)
    digits = re.sub(r"\D", "", text)
    if len(digits) == 11 and digits[0] == "8" and not text.startswith("+"):
        digits = "7" + digits[1:]
    return ("7" + digits if len(digits) == 10 and not text.startswith("+") else digits), extension


def same_contact(before: tuple[str, str], after: tuple[str, str]) -> bool:
    return before == after or (" ".join(before[0].split()).casefold(), _phone_identity(before[1])) == (
        " ".join(after[0].split()).casefold(), _phone_identity(after[1]))


PICKUP_HIDES = ("carrier", "shipping_point")


def hidden_by_pickup(before: DeliveryTerms | None, edited, typed: Collection[str]) -> dict[str, str]:
    """Что правка стирает у карточки или отправки: при самовывозе — перевозчика и адрес; ушли с самовывоза — тех, кого под ним
    хранили до правила и никто сейчас не вписал: экран их не показывал, и груз не должен уехать по ним."""
    if edited.terms == DeliveryTerms.PICKUP:
        return dict.fromkeys(PICKUP_HIDES, "")
    return {key: "" for key in PICKUP_HIDES if before == DeliveryTerms.PICKUP and key not in typed}


def kept_records(before, after, chosen: Mapping[str, UUID | None] | None = None) -> dict[str, UUID | None]:
    """Из каких записей справочника взят текст доставки после правки: `chosen` — выбранное (или снятое, None) сейчас;
    прежняя ссылка живёт, пока текст тот же, — переписали его руками, и он больше не из справочника. Без текста (и при
    самовывозе) ссылки на адрес нет. Отметка разбора (`MARKS`) — рядом со своей ссылкой: выбрал человек — её нет.
    Годится карточке, доставке КБ и отправке."""
    chosen = chosen or {}
    kept: dict[str, UUID | None] = {}
    for key, same, present in (
        ("address_id", lambda: same_address(before.shipping_point, after.shipping_point),
         bool(after.shipping_point) and after.terms != DeliveryTerms.PICKUP),
        ("contact_id", lambda: same_contact((before.contact, before.phone), (after.contact, after.phone)), bool(after.contact)),
    ):
        source = chosen if key in chosen else {name: getattr(before, name) for name in (key, MARKS[key])} \
            if getattr(before, key) is not None and same() else {}
        kept[key] = source.get(key) if present else None
        kept[MARKS[key]] = source.get(MARKS[key]) if kept[key] is not None else None
    return kept


@dataclass(frozen=True)
class ProjectAddressee:
    """Project card's shipping defaults (`ОТГРУЗКА.ПРОЕКТЫ`): one row per project."""

    project: str
    version: int = 0
    receiver: str = ""
    shipping_point: str = ""
    contact: str = ""
    phone: str = ""
    terms: DeliveryTerms | None = None
    carrier: str = ""
    upd_type: UpdType | None = None
    updated_by: str = ""
    updated_at: datetime | None = None
    po: str = ""
    contract: str = ""
    spec: str = ""
    invoice: str = ""
    pays: str = ""
    customer_address: str = ""
    hours: str = ""
    plan_date: date | None = None
    note: str = ""
    upd_url: str = ""
    # № и дата УПД в карточке проекта (0162): новая отправка берёт их, как `upd_url`, если своих нет.
    upd_number: str = ""
    upd_date: date | None = None
    # Флаг «упаковывать» по проекту (0162) — только история: с 0169 упаковку разрешает лимит по КБ (`PackPermission`).
    # Колонки остаются, ERP их больше не ставит.
    pack_decided_by: str = ""
    pack_decided_at: datetime | None = None
    # Записи справочника заказчиков, из которых взяты адрес и получатель (0279); показывают и печатают текст.
    address_id: UUID | None = None
    contact_id: UUID | None = None
    address_value_id: UUID | None = None
    contact_value_id: UUID | None = None

    @property
    def pack_decided(self) -> bool:
        return self.pack_decided_at is not None

    @classmethod
    def empty(cls, project: str) -> ProjectAddressee:
        return cls(project=_text(project, "Проект"))

    def remember(self, *, shipping_point: str, contact: str, phone: str) -> ProjectAddressee:
        """`shipProjPatch_` without replace: a non-empty value wins, an empty one never erases."""
        patch = {"shipping_point": shipping_point, "contact": contact, "phone": phone}
        changes = {}
        for key in ADDRESSEE_CONTACT_FIELDS:
            value = str(patch[key] or "").strip()
            if key == "shipping_point" and self.terms == DeliveryTerms.PICKUP:
                continue
            if value and value != getattr(self, key):
                changes[key] = value if value == getattr(self, key) else normalized_name(key, value)
        return replace(self, **changes) if changes else self

    def edit(self, fields: dict, chosen: Mapping[str, UUID | None] | None = None, *known: object) -> ProjectAddressee:
        """Card edit (`shipProjectSet_(…, replace)`, `shipProjShipFields_`): a sent field replaces, empty erases.
        `chosen` — записи справочника, чей текст стоит в `fields`; `known` — где ещё эти значения уже стоят."""
        unknown = set(fields) - set(ADDRESSEE_CARD_FIELDS) - set(ADDRESSEE_REQUISITE_FIELDS) - set(ADDRESSEE_PLAN_FIELDS)
        if unknown:
            raise ShippingValidationError("Неизвестное поле адресата: " + ", ".join(sorted(unknown)))
        changes = {}
        for key, value in fields.items():
            if key == "terms":
                changes[key] = DeliveryTerms(value) if value else None
            elif key == "upd_type":
                changes[key] = UpdType(value) if value else None
            elif key == "plan_date":
                changes[key] = _day(value)
            elif key == "upd_date":
                changes[key] = _day(value, "Дата УПД")
            elif key == "phone":
                text = str(value or "").strip()
                changes[key] = text if text == self.phone else normalize_phone_input(text)  # сохранённое не переписывается
            else:
                text = str(value or "").strip()
                # Имя, которого человек не трогал, не переписывается: нормализуется только присланное новое.
                changes[key] = text if text == getattr(self, key, None) else normalized_name(key, text)
        edited = replace(self, **changes)
        refuse_pickup_words(changes, edited.terms, self, *known)
        edited = replace(edited, **hidden_by_pickup(self.terms, edited, changes))
        return replace(edited, **kept_records(self, edited, chosen))

    def differs(self, other: ProjectAddressee) -> bool:
        return any(
            getattr(self, key) != getattr(other, key)
            for key in ADDRESSEE_CARD_FIELDS + ADDRESSEE_REQUISITE_FIELDS + ADDRESSEE_PLAN_FIELDS + RECORD_FIELDS
        )

    def dispatch_gap_codes(self) -> tuple[str, ...]:
        """Коды пробелов «Данных отправки» проекта — те же правила, что у отправки (`shipping_gap_codes`), без трека
        и без разрешения «без УПД» (его дают отправке по PIN)."""
        return dispatch_gap_codes(
            terms=self.terms, receiver=self.receiver, phone=self.phone, carrier=self.carrier,
            shipping_point=self.shipping_point, upd_type=self.upd_type, upd_number=self.upd_number,
            upd_url=self.upd_url, no_upd_approval=False,
        )

    def dispatch_gaps(self) -> tuple[str, ...]:
        """Чего не хватает в «Данных отправки» (владелец 14.10.2026) — словами отправки (`shipping_gaps`): «заполнено»
        у проекта значит, что отправка с этими данными тоже готова (кроме PIN «без УПД» и трека ТК)."""
        return gap_labels(self.dispatch_gap_codes())


def _day(value: object, label: str = "Дата отгрузки по плану") -> date | None:
    """Дата из карточки: date, ISO-строка или пусто (стирает)."""
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError as error:
        raise ShippingValidationError(f"{label} — в виде ГГГГ-ММ-ДД") from error


@dataclass(frozen=True)
class ItemAddressee:
    """An explicit field mask distinguishes clearing a value from inheriting it."""

    project: str
    item_index: str
    version: int = 0
    receiver: str = ""
    shipping_point: str = ""
    contact: str = ""
    phone: str = ""
    terms: DeliveryTerms | None = None
    carrier: str = ""
    upd_type: UpdType | None = None
    overridden: frozenset[str] = frozenset()
    updated_by: str = ""
    updated_at: datetime | None = None
    address_id: UUID | None = None
    contact_id: UUID | None = None
    address_value_id: UUID | None = None
    contact_value_id: UUID | None = None

    def terms_under(self, project_terms: DeliveryTerms | None) -> DeliveryTerms | None:
        """Действующее условие доставки: своё (хотя бы и пустое), иначе — карточки проекта."""
        return self.terms if "terms" in self.overridden else project_terms

    def own_delivery(self) -> tuple[str, ...]:
        """Что из «куда и чем везти» у КБ своё, не из проекта: адрес, перевозчик, способ доставки."""
        return tuple(key for key in ("shipping_point", "carrier", "terms") if key in self.overridden and getattr(self, key))

    def without_hidden_delivery(self) -> ItemAddressee:
        """Действует самовывоз: своих адреса и перевозчика у КБ больше нет — ни значения, ни отметки «своё»."""
        held = replace(self, **dict.fromkeys(PICKUP_HIDES, ""), overridden=self.overridden - set(PICKUP_HIDES))
        return replace(held, **kept_records(self, held))

    def edit(self, fields: dict, inherit: Sequence[str], chosen: Mapping[str, UUID | None] | None = None,
             card: ProjectAddressee | None = None) -> ItemAddressee:
        """`card` — карточка проекта: самовывоз решает действующее условие, а не только присланное (INT-01).
        Под ним КБ не хранит ни адреса, ни перевозчика; ушли с него — невписанное снова из карточки проекта."""
        unknown = (set(fields) | set(inherit)) - set(ADDRESSEE_CARD_FIELDS)
        if unknown or set(fields) & set(inherit):
            raise ShippingValidationError("Поля доставки не должны повторяться или быть неизвестными")
        project_terms = card.terms if card is not None else None
        before = self.terms_under(project_terms)
        terms = project_terms if "terms" in inherit else before
        parsed = ProjectAddressee(self.project, terms=terms, **{key: getattr(self, key) for key in ("receiver", "contact", "phone", *PICKUP_HIDES)}).edit(
            fields, None, card)
        values = {key: getattr(parsed, key) for key in fields}
        for key in inherit:
            values[key] = None if key in {"terms", "upd_type"} else ""
        edited = replace(self, **values, overridden=frozenset((self.overridden | fields.keys()) - set(inherit)))
        dropped = {key for key in PICKUP_HIDES if DeliveryTerms.PICKUP in (before, parsed.terms)
                   and (parsed.terms == DeliveryTerms.PICKUP or key not in fields)}
        if edited != self:  # ничего не изменили — записанное раньше не трогаем
            edited = replace(edited, **dict.fromkeys(dropped, ""), overridden=edited.overridden - dropped)
        return replace(edited, **kept_records(self, edited, chosen))


def item_delivery(card: ProjectAddressee | None, item: ItemAddressee | None, customer: str = "",
                  own: dict | None = None) -> tuple[dict, dict[str, str]]:
    values, provenance = {}, {}
    for key in ADDRESSEE_CARD_FIELDS:
        value = (own or {}).get(key)
        if isinstance(value, str) and not isinstance(value, Enum):
            value = value.strip()
        if value:
            source = "shipment"
        elif item is not None and key in item.overridden:
            value, source = getattr(item, key), "item"
        else:
            value = getattr(card, key) if card else None
            source = "project" if value else "empty"
            if key == "receiver" and not value and customer:
                value, source = customer, "customer"
        values[key] = value if value is not None else (None if key in {"terms", "upd_type"} else "")
        provenance[key] = source
    values["carrier"], values["shipping_point"] = without_pickup_delivery(
        values.get("terms"), values["carrier"], values["shipping_point"])
    for key in ("carrier", "shipping_point"):
        if values["terms"] == DeliveryTerms.PICKUP:
            provenance[key] = "empty"
    return values, provenance


def delivery_records(card: ProjectAddressee | None, item: ItemAddressee | None, provenance: Mapping[str, str]) -> dict[str, UUID | None]:
    """Ссылки доставки КБ — от того же, от кого текст (`item_delivery`): получатель — когда и имя, и телефон оттуда."""
    source = {"project": card, "item": item}
    point, person = source.get(provenance["shipping_point"]), source.get(provenance["contact"])
    if person is not None and provenance["phone"] != provenance["contact"] and (person.phone or provenance["phone"] != "empty"):
        person = None
    return {name: getattr(holder, name) if holder is not None else None
            for key, holder in (("address_id", point), ("contact_id", person)) for name in (key, MARKS[key])}


@dataclass(frozen=True)
class EffectiveAddress:
    receiver: str
    shipping_point: str
    contact: str
    phone: str
    terms: DeliveryTerms | None
    carrier: str
    upd_type: UpdType | None
    inherited: frozenset[str]


def effective_address(
    *, receiver: str, shipping_point: str, contact: str, phone: str,
    terms: DeliveryTerms | None, carrier: str, upd_type: UpdType | None,
    project: ProjectAddressee | None, customer_fallback: str = "",
) -> EffectiveAddress:
    """`shipAddrEff_` + `shipUpdEff_`: the shipment's own non-empty field wins, an empty one inherits.

    The receiver also falls back to the customer, like `shipPackProject_`. Unlike `shipAddrEff_` the
    project receiver does not override a typed one: ERP never writes the customer as a placeholder.
    """
    own = {
        "receiver": str(receiver or "").strip(), "shipping_point": str(shipping_point or "").strip(),
        "contact": str(contact or "").strip(), "phone": str(phone or "").strip(),
        "terms": terms, "carrier": str(carrier or "").strip(), "upd_type": upd_type,
    }
    result = {}
    inherited = set()
    for key in ADDRESSEE_CARD_FIELDS:
        theirs = getattr(project, key) if project is not None else None
        if own[key]:
            result[key] = own[key]
        elif theirs:
            result[key] = theirs
            inherited.add(key)
        else:
            result[key] = own[key]
    if not result["receiver"]:
        result["receiver"] = str(customer_fallback or "").strip()
    return EffectiveAddress(**result, inherited=frozenset(inherited))


@dataclass(frozen=True)
class ProjectAssembly:
    """One КБ of the project card: what the finished-goods queue is built from."""

    item_index: str
    name: str
    run: Decimal
    article: str = ""


@dataclass(frozen=True)
class QueuePlan:
    add: tuple[ProjectAssembly, ...]
    update: tuple[tuple[FinishedGood, Decimal], ...]
    skipped: tuple[str, ...]


def _index_key(value: str | None) -> str:
    return str(value or "").strip().upper()


def plan_project_queue(assemblies: tuple[ProjectAssembly, ...] | list[ProjectAssembly], existing: list[FinishedGood] | tuple[FinishedGood, ...]) -> QueuePlan:
    """`shipQueuePlan_`: a row per new КБ, the run follows the card until something ships.

    Idempotent: queuing the same card twice adds and updates nothing. A КБ without an index is
    ignored; a КБ without a positive run cannot become a finished-goods row and is reported.
    """
    by_index = {_index_key(good.item_index): good for good in existing}
    add: list[ProjectAssembly] = []
    update: list[tuple[FinishedGood, Decimal]] = []
    skipped: list[str] = []
    seen: set[str] = set()
    for assembly in assemblies:
        key = _index_key(assembly.item_index)
        if not key or key in seen:
            continue
        seen.add(key)
        run = Decimal(assembly.run or 0)
        current = by_index.get(key)
        if current is not None and current.shipped > 0:
            continue
        if not run.is_finite() or run <= 0:
            skipped.append(assembly.item_index.strip())
            continue
        if current is None:
            add.append(replace(assembly, item_index=assembly.item_index.strip(), run=run))
        elif current.ordered.quantize(Decimal("0.01")) != run.quantize(Decimal("0.01")):
            update.append((current, run))
    return QueuePlan(add=tuple(add), update=tuple(update), skipped=tuple(skipped))


@dataclass(frozen=True)
class LineLot:
    """Сколько штук строки отправки взято из одного акта приёмки ГП (0173): ГРН акта и его id. `act_id` пуст, когда у
    КБ нет ни одного акта (принято до актов) — тогда штуки идут под ГРН самой КБ."""

    grn: str
    quantity: Decimal
    act_id: UUID | None = None
    # Штуки из передачи запаса без заказа в КБ (0233) — под ГРН партии запаса; тогда `act_id` пуст.
    transfer_id: UUID | None = None

    @property
    def source(self) -> tuple[UUID | None, UUID | None]:
        return self.act_id, self.transfer_id


@dataclass(frozen=True)
class ActStock:
    """Свободные штуки акта приёмки ГП: принято актом (за вычетом откатов в производство) минус взятое строками
    отправок. Свободное не уходит ниже нуля. С `transfer_id` — штуки передачи запаса в КБ (ГРН партии запаса)."""

    act_id: UUID | None
    grn: str
    free: Decimal
    transfer_id: UUID | None = None

    @property
    def source(self) -> tuple[UUID | None, UUID | None]:
        return self.act_id, self.transfer_id


@dataclass(frozen=True)
class GoodLots:
    """Из каких актов КБ набирать (владелец 06.11.2026): `acts` — по порядку FIFO (дата акта, номер), `fallback` —
    первый ГРН КБ: на него ложится то, что акты не покрывают (принятое до актов, расхождение журнала)."""

    acts: tuple[ActStock, ...]
    fallback: ActStock
    available: Decimal | None = None

    def take(self, quantity: Decimal, held: tuple[LineLot, ...] = ()) -> tuple[tuple[LineLot, ...], GoodLots]:
        """`held` — партии, уже стоящие в строке. В строке один ГРН — одна партия (UNIQUE строка+ГРН): вторая передача
        той же партии запаса в эту строку не берётся, недобранное остаётся недобором строки (Σ взятого может быть меньше
        `quantity`). Исторический остаток КБ без акта под её же ГРН сливается с актом этого ГРН, как раньше."""
        left = Decimal(quantity)
        if self.available is not None and left > self.available:
            raise ShippingValidationError("Нельзя набрать больше освобождённого остатка актов")
        sources = {lot.grn: lot.source for lot in held}
        lots: list[LineLot] = []
        acts = []
        skipped = False
        for act in self.acts:
            take = min(left, max(act.free, Decimal("0")))
            if take > 0 and act.grn in sources and _clash(sources[act.grn], act.source):
                skipped, take = True, Decimal("0")
            if take > 0:
                sources.setdefault(act.grn, act.source)
                lots.append(LineLot(act.grn, take, act.act_id, act.transfer_id))
                left -= take
                act = replace(act, free=act.free - take)
            acts.append(act)
        fallback = self.fallback
        if left > 0 and not skipped and not (fallback.grn in sources and _clash(sources[fallback.grn], fallback.source)):
            lots.append(LineLot(fallback.grn, left, fallback.act_id, fallback.transfer_id))
            left = Decimal("0")
        got = Decimal(quantity) - left
        return merge_lots((), tuple(lots)), replace(self, acts=tuple(acts),
            available=self.available - got if self.available is not None else None)


def _clash(held: tuple[UUID | None, UUID | None], added: tuple[UUID | None, UUID | None]) -> bool:
    """Тот же ГРН из другого источника нельзя слить, только когда в деле передача запаса (штуки потеряли бы свою
    передачу); акт и исторический остаток КБ под её ГРН (без акта) сливаются в партию акта, как до 0233."""
    return held != added and (held[1] is not None or added[1] is not None)


def merge_lots(current: tuple[LineLot, ...], added: tuple[LineLot, ...]) -> tuple[LineLot, ...]:
    """Партии строки после добора: тот же ГРН складывается (источник — у первой), новые — в конец. Тот же ГРН из другой
    передачи запаса слить нельзя (`_clash`) — штуки потеряли бы свою передачу."""
    merged: dict[str, LineLot] = {lot.grn: lot for lot in current}
    for lot in added:
        held = merged.get(lot.grn)
        if held is not None and _clash(held.source, lot.source):
            raise ShippingValidationError(f"ГРН {lot.grn}: в строке уже есть штуки этой партии из другого источника")
        merged[lot.grn] = replace(held, quantity=held.quantity + lot.quantity) if held else lot
    return tuple(merged.values())


def upd_identity(shipment: Shipment) -> tuple[str, str, bool]:
    """Чем отправка закрыта по УПД: документ, разрешение «без УПД» (пусто/нет — ничем). Документ с № — это № и дата:
    один УПД, загруженный файлом в каждую отправку дважды (503К.7, 03.12.2026), — тот же УПД, копии файла не в счёт.
    Без № документ узнаётся только по файлу."""
    number = _delivery_key(shipment.upd_number)
    if number:
        return number, shipment.upd_date.isoformat() if shipment.upd_date else "", shipment.no_upd_approved_at is not None
    return "", _delivery_key(shipment.upd_url), shipment.no_upd_approved_at is not None


def upd_text(shipment: Shipment) -> str:
    """«УПД № 599» / «файл УПД» / «разрешение «без УПД»» / «нет УПД» — для отказов и предупреждений."""
    if shipment.upd_number.strip():
        return f"УПД № {shipment.upd_number.strip()}"
    if shipment.upd_url.strip():
        return "файл УПД"
    return "разрешение «без УПД»" if shipment.no_upd_approved_at is not None else "нет УПД"


def lots_cover_picked(line: ShipmentLine) -> bool:
    """Партии строки покрывают набранное ровно (0173): только такие строки можно складывать при объединении."""
    return sum((lot.quantity for lot in line.lots), Decimal("0")) == line.picked


# Поля доставки, которые сверяются при упаковке в существующую отправку и объединении отправок (владелец 03.12.2026).
DELIVERY_FIELD_LABELS = {
    "receiver": "организация", "shipping_point": "адрес", "contact": "получатель", "phone": "телефон",
    "terms": "способ доставки", "carrier": "ТК", "upd_type": "тип УПД",
}


def _delivery_key(value: object) -> str:
    """Значение поля для сравнения: перечисление — его значение, регистр и лишние пробелы не важны; пусто — ""."""
    text = str(getattr(value, "value", value) or "")
    return " ".join(text.split()).casefold()


def delivery_conflicts(ours: Mapping[str, object], theirs: Mapping[str, object]) -> tuple[str, ...]:
    """Поля доставки, где внесено с обеих сторон и по-разному. Пустое с одной стороны — не расхождение: штуки уходят
    по внесённому (владелец 03.12.2026: «одним лотом отправляем»); «—» — внесённое значение («данных нет»). Самовывоз с
    одной стороны, адрес или ТК с другой — тоже расхождение: одно из них пришлось бы молча выбросить; «—» — не адрес.
    То же правило у экрана (`deliveryConflicts.ts`): обоих сверяет одна таблица случаев, `deliveryConflicts.json`."""
    ours, theirs = _shown_delivery(ours), _shown_delivery(theirs)
    away = any(one.get("terms") == DeliveryTerms.PICKUP and any(_delivery_key(other.get(key)) not in ("", "—") for key in PICKUP_HIDES)
               for one, other in ((ours, theirs), (theirs, ours)))
    return tuple(
        label for key, label in DELIVERY_FIELD_LABELS.items()
        if (away and key == "terms") or (
            _delivery_key(ours.get(key)) and _delivery_key(theirs.get(key))
            and _delivery_key(ours.get(key)) != _delivery_key(theirs.get(key)))
    )


def _shown_delivery(values: Mapping[str, object]) -> dict[str, object]:
    """Доставка, какой её видит человек: самовывоз — и по условию, и по старой записи «Самовывоз» перевозчиком без условий
    (`is_pickup`); ТК и адреса у него нет, даже если они остались."""
    if not is_pickup(values.get("terms"), str(values.get("carrier") or "")):
        return dict(values)
    return {**values, "terms": DeliveryTerms.PICKUP, "carrier": "", "shipping_point": ""}


@dataclass(frozen=True)
class ShipmentLine:
    id: UUID
    finished_good_id: UUID
    project: str
    item_index: str
    article: str
    name: str
    requested: Decimal
    picked: Decimal
    unit: str
    # Первый ГРН партий строки (совместимость: экраны и печать до 0173 читали один ГРН).
    grn: str | None = None
    # Из каких актов приёмки ГП набрана строка (0173): Σ штук = `picked`; пусто, пока ничего не набрано.
    lots: tuple[LineLot, ...] = ()

    @property
    def grns(self) -> tuple[str, ...]:
        """ГРН строки — по партиям, без пустых и повторов; до 0173-партий — один записанный ГРН."""
        found = tuple(dict.fromkeys(lot.grn for lot in self.lots if lot.grn))
        return found or ((self.grn,) if self.grn and not self.lots else ())

    @classmethod
    def create(cls, good: FinishedGood, quantity: Decimal) -> ShipmentLine:
        return cls(
            id=uuid4(), finished_good_id=good.id, project=good.project,
            item_index=good.item_index, article=good.article, name=good.name,
            requested=require_whole(good.unit, _positive(quantity, "Заказанное количество"), good.item_index,
                                    closing=(good.remaining,)),
            picked=Decimal("0"), unit=good.unit,
        )

    @property
    def shortage(self) -> Decimal:
        return max(self.requested - self.picked, Decimal("0"))


@dataclass(frozen=True)
class Shipment:
    id: UUID
    number: str
    version: int
    created_at: datetime
    status: ShipmentStatus
    customer: str
    receiver: str
    shipping_point: str
    contact: str
    phone: str
    # Условия доставки и тип УПД могут быть пустыми, как в SUPPLYMAP (shipRequestCreate_ требует только
    # получателя и точку). Пустой тип УПД — не ЭДО: без файла УПД груз не уедет (shipGateMiss_).
    terms: DeliveryTerms | None
    carrier: str
    deadline: date | None
    upd_type: UpdType | None
    upd_number: str
    upd_date: date | None
    upd_url: str
    pl_number: str
    dn_number: str
    track_number: str
    packed_at: date | None
    shipped_at: date | None
    manager: str
    note: str
    lines: tuple[ShipmentLine, ...]
    # МЕНЕДЖЕР as a user: the track number goes to this id; None = the name matched nobody (→ all pm).
    manager_id: UUID | None = None
    # «ПРИМЕЧАНИЯ ДЛЯ ТК» и места (`ОТГРУЗКА.МЕСТА`) из окна «Сформировать отгрузочные».
    tk_note: str = ""
    boxes: tuple[ShipmentBox, ...] = ()
    # Поля адресата, не заданные в самой отправке: идут за карточкой проекта до отгрузки
    # (`shipHeadEff_` считает их при каждом чтении; ERP хранит итог и обновляет его при правке карточки).
    inherited: frozenset[str] = frozenset()
    # «Отгрузка без УПД — разрешение» (0162): кто разрешил своим PIN и когда; пусто — не разрешено. Откат «Отгружено»
    # снимает разрешение.
    no_upd_approved_by: str = ""
    no_upd_approved_at: datetime | None = None
    delivery_snapshot_at: datetime | None = None
    # Заказчик и записи справочника, из которых взят текст доставки (0279): без записей нет и заказчика.
    customer_id: UUID | None = None
    address_id: UUID | None = None
    contact_id: UUID | None = None
    address_value_id: UUID | None = None
    contact_value_id: UUID | None = None

    def with_records(self, records: Mapping[str, UUID | None], customer_id: UUID | None = None) -> Shipment:
        """Ссылки на справочник; `customer_id` — чьи это записи (не передан — прежний заказчик)."""
        held = any(records[key] is not None for key in ID_FIELDS)
        return replace(self, **records, customer_id=(customer_id or self.customer_id) if held else None)

    @property
    def label(self) -> str:
        """Человеческое имя отправки без служебного номера: «828К. · КБ3 · PL828К.-1» (владелец 27.11: «ОТГ» не нужен)."""
        projects = list(dict.fromkeys(line.project for line in self.lines))
        taken = [line for line in self.lines if line.picked > 0] or list(self.lines)
        items = list(dict.fromkeys(line.item_index for line in taken))
        what = ", ".join(items[:3]) + (f" и ещё {len(items) - 3}" if len(items) > 3 else "")
        # Времени в имени нет (17.12.2026: в уведомлении и в списке стояло разное): до упаковки — «без PL».
        stamp = "" if self.pl_number else "без PL"
        return " · ".join(part for part in (" + ".join(projects), what, self.pl_number, stamp) if part)

    @classmethod
    def create(
        cls, *, number: str, created_at: datetime, customer: str, receiver: str,
        shipping_point: str, contact: str, phone: str, terms: DeliveryTerms | None,
        carrier: str, deadline: date | None, upd_type: UpdType | None, upd_number: str,
        upd_date: date | None, upd_url: str, manager: str, note: str,
        lines: tuple[ShipmentLine, ...], manager_id: UUID | None = None,
        inherited: frozenset[str] = frozenset(), id: UUID | None = None,
        delivery_snapshot_at: datetime | None = None, records: Mapping[str, UUID | None] | None = None,
        customer_id: UUID | None = None,
    ) -> Shipment:
        """`id` задаёт вызывающий, когда отправку надо узнать повторно (ключ повтора «Отгрузить»)."""
        if not lines:
            raise ShippingValidationError("Не выбрано ни одной позиции с количеством")
        if len({line.finished_good_id for line in lines}) != len(lines):
            raise ShippingValidationError("Позиция готовой продукции указана дважды")
        carrier, shipping_point = without_pickup_delivery(
            terms, str(carrier or "").strip(), str(shipping_point or "").strip())
        created = cls(
            id=id or uuid4(), number=_text(number, "Номер отгрузки"), version=1,
            created_at=created_at, status=ShipmentStatus.NEW,
            customer=normalized_name("customer", customer), receiver=normalized_name("receiver", _text(receiver, "Организация")),
            # Адрес может быть пуст: упаковывает кладовщик, адрес и телефон вносит менеджер позже (владелец 28.10.2026);
            # без него отправка не уедет — `shipping_gaps`.
            shipping_point=shipping_point,
            contact=normalized_name("contact", contact), phone=str(phone or "").strip(),
            terms=terms, carrier=carrier, deadline=deadline,
            upd_type=upd_type, upd_number=str(upd_number or "").strip(), upd_date=upd_date,
            upd_url=str(upd_url or "").strip(), pl_number="", dn_number="",
            track_number="", packed_at=None, shipped_at=None,
            manager=_text(manager, "Менеджер"), note=str(note or "").strip(), lines=lines,
            manager_id=manager_id, inherited=frozenset(inherited) & frozenset(ADDRESSEE_CARD_FIELDS),
            delivery_snapshot_at=delivery_snapshot_at,
        )
        return created.with_records(kept_records(created, created, records), customer_id) if records else created

    def pick(
        self, available: dict[UUID, Decimal], stock: dict[UUID, GoodLots | str],
    ) -> tuple[Shipment, dict[UUID, Decimal]]:
        """Набор: каждой строке — сколько есть, штуки берутся из актов КБ по FIFO (`GoodLots.take`). Голая строка
        вместо `GoodLots` — один ГРН КБ без актов (тесты домена, КБ до актов)."""
        if self.status in {ShipmentStatus.PACKED, ShipmentStatus.SHIPPED, ShipmentStatus.CLOSED, ShipmentStatus.CANCELLED}:
            raise ShippingValidationError("В текущем статусе набор недоступен")
        taken: dict[UUID, Decimal] = {}
        updated: list[ShipmentLine] = []
        for line in self.lines:
            amount = min(line.shortage, max(available.get(line.finished_good_id, Decimal("0")), Decimal("0")))
            available[line.finished_good_id] = available.get(line.finished_good_id, Decimal("0")) - amount
            if amount <= 0:
                updated.append(line)
                continue
            source = stock.get(line.finished_good_id)
            if not isinstance(source, GoodLots):
                source = GoodLots(acts=(), fallback=ActStock(None, str(source or ""), Decimal("0")))
            added, stock[line.finished_good_id] = source.take(amount, line.lots)
            # Взять удалось меньше (вторая передача той же партии в строку не идёт) — остальное остаётся недобором.
            got = sum((lot.quantity for lot in added), Decimal("0"))
            available[line.finished_good_id] += amount - got
            amount = got
            if amount <= 0:
                updated.append(line)
                continue
            taken[line.finished_good_id] = taken.get(line.finished_good_id, Decimal("0")) + amount
            lots = merge_lots(line.lots, added)
            updated.append(replace(line, picked=line.picked + amount, lots=lots, grn=lots[0].grn or None))
        if not taken:
            return self, {}
        return replace(self, lines=tuple(updated), status=ShipmentStatus.ASSEMBLED, version=self.version + 1), taken

    def unpick(self, line_id: UUID) -> tuple[Shipment, UUID, Decimal]:
        if self.status in {ShipmentStatus.PACKED, ShipmentStatus.SHIPPED, ShipmentStatus.CLOSED, ShipmentStatus.CANCELLED}:
            raise ShippingValidationError("В текущем статусе возврат отбора недоступен")
        updated: list[ShipmentLine] = []
        released: tuple[UUID, Decimal] | None = None
        for line in self.lines:
            if line.id == line_id:
                if line.picked <= 0:
                    raise ShippingValidationError("По позиции ничего не набрано")
                released = (line.finished_good_id, line.picked)
                updated.append(replace(line, picked=Decimal("0"), grn=None, lots=()))
            else:
                updated.append(line)
        if released is None:
            raise ShippingValidationError("Позиция отгрузки не найдена")
        status = ShipmentStatus.ASSEMBLED if any(line.picked > 0 for line in updated) else ShipmentStatus.NEW
        return replace(self, lines=tuple(updated), status=status, version=self.version + 1), released[0], released[1]

    def pack(self, pl_number: str, dn_number: str, day: date) -> Shipment:
        if not any(line.picked > 0 for line in self.lines):
            raise ShippingValidationError("Нельзя упаковать: ни одна позиция не набрана")
        if self.status != ShipmentStatus.ASSEMBLED:
            raise ShippingValidationError("В текущем статусе упаковка недоступна")
        # Пустой DN — «PL отдельно» (владелец 20.11.2026): уже выданный DN сохраняется, свежий не выдаётся.
        # Старый самовывоз с хранимыми ТК/адресом: в момент выдачи документа они очищаются, чтобы печаталось то, что видел человек.
        base = self if self.has_documents else self._without_pickup_delivery()  # перепаковка с выданным PL/DN бумагу не меняет
        return replace(
            base, status=ShipmentStatus.PACKED, pl_number=_text(pl_number, "Номер PL"),
            dn_number=str(dn_number or "").strip() or self.dn_number, packed_at=day, version=self.version + 1,
        )

    def issue_dn(self, dn_number: str) -> Shipment:
        """«Сформировать» DN отдельно от PL (владелец 20.11.2026): статус не меняется, номер выдаётся один раз."""
        if self.status not in {ShipmentStatus.ASSEMBLED, ShipmentStatus.PACKED}:
            raise ShippingValidationError("DN формируется у набранной или упакованной отправки")
        if self.dn_number:
            raise ShippingValidationError(f"DN уже сформирован: {self.dn_number}")
        base = self if self.has_documents else self._without_pickup_delivery()  # как у `pack`: чистим, пока документов нет
        return replace(base, dn_number=_text(dn_number, "Номер DN"), version=self.version + 1)

    def update_documents(
        self, *, upd_type: UpdType | None, upd_number: str, upd_date: date | None,
        upd_url: str, track_number: str, card: ProjectAddressee | None = None,
    ) -> Shipment:
        """Пустой тип УПД — из карточки до отгрузки; после отгрузки сохраняет записанный тип."""
        if self.status in {ShipmentStatus.CLOSED, ShipmentStatus.CANCELLED}:
            raise ShippingValidationError("Закрытую или отменённую отгрузку нельзя менять")
        inherited = self.inherited - {"upd_type"} if upd_type is not None else self.inherited | {"upd_type"}
        if (self.delivery_snapshot_at is not None or self.status == ShipmentStatus.SHIPPED) and upd_type is None:
            upd_type, inherited = self.upd_type, self.inherited
        edited = replace(
            self, upd_type=upd_type, upd_number=str(upd_number or "").strip(),
            upd_date=upd_date, upd_url=str(upd_url or "").strip(),
            track_number=str(track_number or "").strip(), inherited=inherited,
        )._followed(card)
        if edited.terms == DeliveryTerms.PICKUP:  # правка УПД не приносит самовывозу адрес и ТК карточки; напечатанное и уехавшее — как было
            printed = self.has_documents or self.status == ShipmentStatus.SHIPPED
            carrier, point = (self.carrier, self.shipping_point) if printed else ("", "")
            edited = replace(edited, carrier=carrier, shipping_point=point)
        if self.status == ShipmentStatus.SHIPPED and filled(self.track_number, dash=False) and edited.track_number != self.track_number:
            raise ShippingValidationError("Трек отгруженной отправки меняют через исправление истории")
        if edited.track_number and edited.track_number != self.track_number:
            if self.status != ShipmentStatus.SHIPPED:
                _check_track(edited)
            edited = replace(edited, track_number=normalize_track_input(edited.track_number))
        edited = edited.with_records(kept_records(self, edited, self._shared_records(card)))
        return replace(edited, version=self.version + 1)

    def edit_head(self, fields: dict[str, object], card: ProjectAddressee | None,
                  chosen: Mapping[str, UUID | None] | None = None, customer_id: UUID | None = None) -> Shipment:
        """`shipSetHead_`: менеджер или кладовщик правит шапку отправки. Присланное поле адресата с
        значением — своё у отправки; пустое — снова из карточки проекта. После отгрузки — исправление истории."""
        if self.status in {ShipmentStatus.SHIPPED, ShipmentStatus.CLOSED, ShipmentStatus.CANCELLED}:
            raise ShippingValidationError("Шапку отгруженной отправки меняют через исправление истории; отменённую менять нельзя")
        unknown = set(fields) - set(SHIPMENT_HEAD_FIELDS)
        if unknown:
            raise ShippingValidationError("Эти поля отправки править нельзя: " + ", ".join(sorted(unknown)))
        inherited = set(self.inherited)
        values: dict[str, object] = {}
        for key, value in fields.items():
            # Тип доставки — str-перечисление: `strip()` превратил бы его в голую строку (HTTP 500 при записи, 29.10).
            value = value.strip() if isinstance(value, str) and not isinstance(value, Enum) else value
            own_phone = key == "phone" and bool((chosen or {}).get("contact_id"))  # у выбранного получателя телефона нет — и чужого не берём
            if key in ADDRESSEE_CARD_FIELDS and value in (None, "") and self.delivery_snapshot_at is None and not own_phone:
                inherited.add(key)
                continue
            if key in ADDRESSEE_CARD_FIELDS and value is None and key not in {"terms", "upd_type"}:
                value = ""
            if key == "phone" and isinstance(value, str) and value != self.phone:
                value = normalize_phone_input(value)
            if key in ("receiver", "contact") and isinstance(value, str) and value != getattr(self, key):
                value = normalized_name(key, value)  # сохранённое не переписывается: нормализуется только присланное новое
            inherited.discard(key)
            values[key] = value
        edited = replace(self, **values, inherited=frozenset(inherited))._followed(card)
        refuse_pickup_words(values, edited.terms, self, card)
        edited = replace(edited, **hidden_by_pickup(self.terms, edited, values.keys() | edited.inherited))
        if customer_id is not None and customer_id != self.customer_id:
            chosen = {**dict.fromkeys(ID_FIELDS), **(chosen or {})}  # выбрали запись другого заказчика — прежние ссылки сняты
        edited = edited.with_records(kept_records(self, edited, chosen), customer_id)
        if edited == self:
            return self
        if not edited.receiver:
            raise ShippingValidationError("Организация не может быть пустой")
        return replace(edited, version=self.version + 1)

    def paper_text(self, card: ProjectAddressee | None) -> dict[str, object]:
        """Доставка, какой её печатают документы (`documents._delivery_fields`): своя, а у отправки без снимка пустое — из
        карточки. Телефон получателя, выбранного из справочника, — только его собственный."""
        text = self.delivery()
        if self.delivery_snapshot_at is None and card is not None:
            for key in ("terms", "shipping_point", "contact", "phone", "carrier"):
                if not text[key] and not (key == "phone" and self.contact_id is not None):
                    text[key] = getattr(card, key)
        return text

    def frozen(self, card: ProjectAddressee | None, now: datetime) -> Shipment:
        """Зафиксировать доставку, которая стоит на бумаге: отправка больше не идёт за карточкой. `card` — карточка до её
        изменения."""
        return replace(self, **self.paper_text(card), inherited=frozenset(), delivery_snapshot_at=now, version=self.version + 1)

    @property
    def holds_text(self) -> bool:
        """Данные доставки уже на бумаге или у ТК: упакована, выдан PL/DN, записан трек, уехала — сами они не меняются."""
        return self.status not in {ShipmentStatus.NEW, ShipmentStatus.ASSEMBLED} or self.has_documents or bool(self.track_number.strip())

    @property
    def has_documents(self) -> bool:
        """PL или DN уже выданы: бумага ушла к клиенту, и хранимые значения доставки больше не «чистятся»."""
        return bool(self.pl_number or self.dn_number)

    def _without_pickup_delivery(self) -> Shipment:
        """Самовывоз: перевозчик и адрес доставки не хранятся. Отгруженное и закрытое не переписывается."""
        if self.status in {ShipmentStatus.SHIPPED, ShipmentStatus.CLOSED, ShipmentStatus.CANCELLED}:
            return self
        carrier, point = without_pickup_delivery(self.terms, self.carrier, self.shipping_point)
        if (carrier, point) == (self.carrier, self.shipping_point):
            return self
        return replace(self, carrier=carrier, shipping_point=point)

    def follow(self, card: ProjectAddressee | None) -> Shipment:
        """Карточка проекта изменилась: активная отправка следует за ней до отгрузки."""
        followed = self._followed(card)._without_pickup_delivery()
        if followed.terms != self.terms and not self.has_documents:  # выданный PL/DN уже с этим адресом — бумага сама не меняется
            followed = replace(followed, **hidden_by_pickup(self.terms, followed, followed.inherited))
        followed = followed.with_records(kept_records(self, followed, self._shared_records(card)))
        return self if followed == self else replace(followed, version=self.version + 1)

    def _shared_records(self, card: ProjectAddressee | None) -> dict[str, UUID | None]:
        """Ссылки, которые у отправки и у карточки одни, а текст идёт за карточкой: запись та же, хоть текст и новый."""
        return {name: getattr(self, name) for key, fields in (("address_id", {"shipping_point"}), ("contact_id", {"contact", "phone"}))
                if card is not None and getattr(self, key) is not None and getattr(self, key) == getattr(card, key) and fields <= self.inherited
                for name in (key, MARKS[key])}

    def _followed(self, card: ProjectAddressee | None) -> Shipment:
        if self.delivery_snapshot_at is not None or self.status in {ShipmentStatus.SHIPPED, ShipmentStatus.CLOSED, ShipmentStatus.CANCELLED}:
            return self
        values: dict[str, object] = {}
        for key in self.inherited:
            theirs = getattr(card, key) if card is not None else None
            if key == "receiver":
                theirs = theirs or self.customer or self.receiver  # как при заведении: заказчик вместо пустого
            values[key] = theirs or (None if key in {"terms", "upd_type"} else "")
        return replace(self, **values) if values else self

    def correct_history(self, fields: dict[str, object], *, respelling: bool = False) -> Shipment:
        """Explicit historical header correction: omitted fields stay, empty strings clear. Самовывозу адрес и перевозчика не
        вписать (INT-02): они ушли бы на перепечатанные DN и PL; убрать записанное раньше можно. `respelling` — только
        другое написание уже записанного (`address_normalize`)."""
        if self.status not in {ShipmentStatus.SHIPPED, ShipmentStatus.CLOSED}:
            raise ShippingValidationError("Исправление истории доступно только отгруженной или закрытой отправке")
        unknown = set(fields) - HISTORY_CORRECTION_LIMITS.keys()
        if unknown:
            raise ShippingValidationError("Эти поля истории править нельзя: " + ", ".join(sorted(unknown)))
        changed = {}
        for key, value in fields.items():
            if not isinstance(value, str) or len(value) > HISTORY_CORRECTION_LIMITS[key]:
                raise ShippingValidationError(f"Поле {key}: требуется строка не длиннее {HISTORY_CORRECTION_LIMITS[key]} символов")
            value = value.strip()
            if value != getattr(self, key):
                if key == "phone":
                    value = normalize_phone_input(value)
                elif key == "track_number":
                    value = normalize_track_input(value)
                if value != getattr(self, key):
                    changed[key] = value
        if not changed:
            return self
        if self.terms == DeliveryTerms.PICKUP and any(changed.get(key) and not (respelling and getattr(self, key)) for key in PICKUP_HIDES):
            raise ShippingValidationError("Самовывоз: адрес доставки и перевозчика в историю не вписывают — убрать прежние можно")
        if not respelling:
            refuse_pickup_words(changed, self.terms, self)
        corrected = replace(self, **changed, inherited=self.inherited - changed.keys(), version=self.version + 1)
        return corrected.with_records(kept_records(self, corrected))

    def mark_shipped(self, day: date, *, allow_missing: bool = False) -> Shipment:
        """`shipShipped_`: груз уехал из любого активного статуса; гейт — `shipGateMiss_('Отгружена')`:
        набрана хоть одна позиция и все данные отправки на месте (`shipping_gaps`).

        `allow_missing` (владелец 18.11.2026, «отгрузить без данных»): пробелы данных доставки не держат; контроль
        «Без УПД» остаётся — если самого УПД нет, нужно разрешение по PIN."""
        if self.status not in {ShipmentStatus.NEW, ShipmentStatus.ASSEMBLED, ShipmentStatus.PACKED}:
            raise ShippingValidationError("Отгрузить можно только активную заявку")
        if not any(line.picked > 0 for line in self.lines):
            raise ShippingValidationError("Нельзя отгрузить: ни одна позиция не набрана")
        if allow_missing:
            if upd_absent_unapproved(self):
                raise ShippingValidationError(
                    "Нельзя отгрузить: УПД нет — нужно разрешение «Без УПД…» по PIN, даже при отгрузке без данных"
                )
            gaps = ()
        else:
            gaps = shipping_gaps(self)
        if gaps:
            raise ShippingValidationError("Нельзя отгрузить: не хватает — " + ", ".join(gaps))
        return replace(self, status=ShipmentStatus.SHIPPED, shipped_at=self.shipped_at or day, version=self.version + 1)

    def unship(self) -> Shipment:
        """Откат «Отгружена»/«Закрыта» (руководитель, с причиной): груз снова на складе — «Упакована», а без PL/DN
        «Собрана»; дата отгрузки снимается, набранное остаётся в отправке."""
        if self.status not in {ShipmentStatus.SHIPPED, ShipmentStatus.CLOSED}:
            raise ShippingValidationError("Откатить можно только отгруженную или закрытую отправку")
        status = ShipmentStatus.PACKED if self.pl_number else ShipmentStatus.ASSEMBLED
        # Разрешение «без УПД» — на одну отгрузку: после отката его дают снова.
        return replace(
            self, status=status, shipped_at=None, no_upd_approved_by="", no_upd_approved_at=None,
            version=self.version + 1,
        )

    def approve_no_upd(self, approver: str, now: datetime) -> Shipment:
        """«Отгрузить без УПД»: разрешил человек с разделом «Отгрузка без УПД — разрешение» (PIN проверен снаружи).
        После этого УПД (тип, файл, №) не входит в `shipping_gaps` этой отправки — DN формируется и печатается «без УПД»;
        ТК и трек по-прежнему нужны."""
        if self.status not in {ShipmentStatus.NEW, ShipmentStatus.ASSEMBLED, ShipmentStatus.PACKED}:
            raise ShippingValidationError("Разрешить отгрузку без УПД можно только до отгрузки")
        if self.no_upd_approved_at is not None:
            raise ShippingValidationError(f"Отгрузку без УПД уже разрешил {self.no_upd_approved_by}")
        if not no_upd_offered(self):
            raise ShippingValidationError("УПД у отправки есть — разрешение «без УПД» не нужно")
        return replace(
            self, no_upd_approved_by=_text(approver, "Кто разрешил"), no_upd_approved_at=now, version=self.version + 1,
        )

    @property
    def ready_for_track(self) -> bool:
        """Можно вписать трек: отправка «Упакована» и всё, что вносит менеджер, на месте (УПД, ТК; самовывозу ТК не нужна)."""
        return self.status == ShipmentStatus.PACKED and not shipping_gaps(self, with_track=False)

    @property
    def ready_to_ship(self) -> bool:
        """«На отгрузку»: набрано и все данные отправки на месте, трек ТК тоже (самовывозу трек и ТК не нужны)."""
        return (
            self.status in {ShipmentStatus.ASSEMBLED, ShipmentStatus.PACKED}
            and any(line.picked > 0 for line in self.lines) and not shipping_gaps(self)
        )

    def set_requested(self, line_id: UUID, quantity: Decimal) -> Shipment:
        """`shipItemSetQty_`: менеджер передумал — «Заказано» не ниже уже набранного, пока отправка не уехала.

        Уехавшая, закрытая и отменённая отправка — история: «Заказано» в ней не меняется (INT-CARD, 21.12.2026; раньше
        запрет держал только экран). Выше заказа клиента «Заказано» по-прежнему не проверяется — отдельная задача.
        """
        if self.status in {ShipmentStatus.SHIPPED, ShipmentStatus.CLOSED}:
            raise ShippingValidationError("Отправка уже отгружена — «Заказано» не меняется")
        if self.status == ShipmentStatus.CANCELLED:
            raise ShippingValidationError("Отправка отменена — «Заказано» не меняется")
        amount = _round2(Decimal(quantity))
        if not amount.is_finite() or amount <= 0:
            raise ShippingValidationError("Количество должно быть больше нуля")
        updated = []
        found = False
        for line in self.lines:
            if line.id == line_id:
                found = True
                require_whole(line.unit, amount, line.item_index, closing=(line.picked,))
                if amount < line.picked:
                    raise ShippingValidationError(f"По позиции уже набрано {_plain(line.picked)} — сначала верни на склад")
                updated.append(replace(line, requested=amount))
            else:
                updated.append(line)
        if not found:
            raise ShippingValidationError("Позиция отгрузки не найдена")
        return replace(self, lines=tuple(updated), version=self.version + 1)

    def attach_upd(self, url: str) -> Shipment:
        """`shipUpdAttach_`: файл УПД к отправке — в любом статусе, кроме отменённой."""
        if self.status == ShipmentStatus.CANCELLED:
            raise ShippingValidationError("Отправка отменена.")
        return replace(self, upd_url=_text(url, "Ссылка на файл УПД"), version=self.version + 1)

    def lay_out(self, boxes: tuple[ShipmentBox, ...], tk_note: str) -> Shipment:
        """`portalShipDocs`: раскладка по коробам и примечания для ТК перед сборкой PL/DN."""
        if self.status in {ShipmentStatus.CLOSED, ShipmentStatus.CANCELLED}:
            raise ShippingValidationError("Закрытую или отменённую отгрузку нельзя менять")
        return replace(self, boxes=boxes, tk_note=str(tk_note or "").strip(), version=self.version + 1)

    def set_tk_note(self, tk_note: str) -> Shipment:
        """Комментарий для перевозчика без раскладки по коробам (владелец 26.11): только у неотгруженной отправки,
        короба, PL/DN и статус не меняются."""
        if self.status in {ShipmentStatus.SHIPPED, ShipmentStatus.CLOSED, ShipmentStatus.CANCELLED}:
            raise ShippingValidationError("Комментарий для перевозчика у отгруженной или отменённой отправки не меняют")
        text = str(tk_note or "").strip()
        return self if text == self.tk_note else replace(self, tk_note=text, version=self.version + 1)

    @property
    def track_required(self) -> bool:
        return (
            self.terms == DeliveryTerms.CARRIER and not is_pickup(self.terms, self.carrier)
            and self.carrier.strip() not in NO_TRACK_CARRIERS
        )

    def close(self) -> Shipment:
        if self.status != ShipmentStatus.SHIPPED:
            raise ShippingValidationError("Закрыть можно только отгруженную заявку")
        # Закрывается только с УПД (владелец 29.10.2026): уехавшая без УПД по разрешению ждёт его «Отгруженной».
        missing = []
        if not filled(self.upd_number, dash=False):
            missing.append("№ УПД")
        if not self.upd_url:
            missing.append("файл УПД")
        if self.track_required and not filled(self.track_number):
            missing.append("трек-номер")
        if not self.shipped_at:
            missing.append("дата отгрузки")
        if missing:
            raise ShippingValidationError("Нельзя закрыть: не хватает — " + ", ".join(missing))
        return replace(self, status=ShipmentStatus.CLOSED, version=self.version + 1)

    def cancel(self) -> tuple[Shipment, dict[UUID, Decimal]]:
        if self.status in {ShipmentStatus.SHIPPED, ShipmentStatus.CLOSED, ShipmentStatus.CANCELLED}:
            raise ShippingValidationError("Отгруженную, закрытую или отменённую заявку нельзя отменить")
        released: dict[UUID, Decimal] = {}
        lines = []
        for line in self.lines:
            if line.picked > 0:
                released[line.finished_good_id] = released.get(line.finished_good_id, Decimal("0")) + line.picked
            lines.append(replace(line, picked=Decimal("0"), grn=None, lots=()))
        return replace(self, status=ShipmentStatus.CANCELLED, lines=tuple(lines), version=self.version + 1), released

    def delivery(self) -> dict[str, object]:
        """Данные доставки отправки — те же поля, что у карточки проекта и доставки КБ."""
        return {key: getattr(self, key) for key in ADDRESSEE_CARD_FIELDS}

    def _delivery_filled(self, values: Mapping[str, object], records: Mapping[str, UUID | None] | None = None,
                         customer_id: UUID | None = None) -> Shipment:
        """Пустые поля доставки — из `values`; внесённое не меняется. Взятое больше не идёт за карточкой проекта.
        Взятый текст приносит и свою ссылку на справочник — если она того же заказчика."""
        taken: dict[str, object] = {}
        values = _shown_delivery(values)
        pickup = values.get("terms") == DeliveryTerms.PICKUP or is_pickup(self.terms, self.carrier)
        for key in ADDRESSEE_CARD_FIELDS:
            value = values.get(key)
            if _delivery_key(getattr(self, key)) or not _delivery_key(value) or (pickup and key in PICKUP_HIDES):
                continue
            if key == "terms":
                value = DeliveryTerms(getattr(value, "value", value))
            elif key == "upd_type":
                value = UpdType(getattr(value, "value", value))
            else:
                value = str(value).strip()
            taken[key] = value
        if not taken:
            return self
        if taken.get("terms") == DeliveryTerms.PICKUP:  # стала самовывозом: «—» вместо адреса и старая метка ТК не нужны
            taken.update(dict.fromkeys(PICKUP_HIDES, ""))
        filled = replace(self, **taken, inherited=self.inherited - taken.keys())
        chosen = {} if not records or self.customer_id not in (None, customer_id) else {
            name: records.get(name) for key, field in (("address_id", "shipping_point"), ("contact_id", "contact"))
            if field in taken and records.get(key) for name in (key, MARKS[key])}
        return filled.with_records(kept_records(self, filled, chosen), customer_id if chosen else None)

    def add_pieces(self, goods: Sequence[tuple[FinishedGood, Decimal]], delivery: Mapping[str, object],
                   records: Mapping[str, UUID | None] | None = None, customer_id: UUID | None = None) -> Shipment:
        """«Упаковать в эту отправку» (владелец 03.12.2026, «одним лотом отправляем»): КБ, которой в отправке нет, —
        новой строкой; у имеющейся «Заказано» растёт только на то, что сверх её недобранного. Доставка КБ (`delivery`)
        не должна расходиться с отправкой; её пустые поля берутся из доставки КБ. Упакованная на время набора —
        «Собрана» с прежними номерами PL/DN; набор и упаковку делает вызывающий."""
        if self.status not in {ShipmentStatus.NEW, ShipmentStatus.ASSEMBLED, ShipmentStatus.PACKED}:
            raise ShippingValidationError("Добавить можно только в неотгруженную отправку")
        if not goods:
            raise ShippingValidationError("Не выбрано ни одной позиции с количеством")
        if len({good.id for good, _ in goods}) != len(goods):
            raise ShippingValidationError("Позиция готовой продукции указана дважды")
        clashes = delivery_conflicts(self.delivery(), delivery)
        if clashes:
            raise ShippingValidationError(
                f"У {self.pl_number or self.label} другие данные доставки ({', '.join(clashes)}), чем у выбранных КБ — "
                "упакуйте новой отправкой или исправьте данные отправки")
        lines = list(self.lines)
        for good, quantity in goods:
            amount = _positive(quantity, "Количество")
            own = [at for at, line in enumerate(lines) if line.finished_good_id == good.id]
            if not own:
                lines.append(ShipmentLine.create(good, amount))
                continue
            short = sum((lines[at].shortage for at in own), Decimal("0"))
            if amount > short:
                first = lines[own[0]]
                lines[own[0]] = replace(first, requested=first.requested + amount - short)
        status = ShipmentStatus.ASSEMBLED if self.status == ShipmentStatus.PACKED else self.status
        return replace(self._delivery_filled(delivery, records, customer_id), lines=tuple(lines), status=status, version=self.version + 1)

    def absorb(self, other: Shipment) -> tuple[Shipment, Shipment]:
        """«Объединить» (владелец 03.12.2026): строки, партии ГРН и места `other` переходят сюда, `other` — «Отменена» с
        пометкой «объединена с …». Штуки не возвращаются на склад и не набираются заново: набранное каждой КБ по двум
        отправкам до и после одно и то же. Строка той же КБ складывается с имеющейся, если партии сходятся (тот же ГРН —
        тот же источник), иначе переходит отдельной строкой. Данные доставки и документы не должны расходиться;
        пустое здесь берётся из `other`."""
        active = {ShipmentStatus.NEW, ShipmentStatus.ASSEMBLED, ShipmentStatus.PACKED}
        if self.id == other.id:
            raise ShippingValidationError("Отправку нельзя объединить саму с собой")
        if self.status not in active or other.status not in active:
            raise ShippingValidationError("Объединить можно только неотгруженные отправки")
        # УПД перечисляет состав отправки (решение 03.12.2026): объединять можно, только когда УПД (№, файл, разрешение
        # «без УПД») одинаковы с обеих сторон или нет ни у одной; УПД исходной в итоговую не переносится.
        if upd_identity(self) != upd_identity(other):
            ours, theirs = (self, other) if upd_identity(self) != ("", "", False) else (other, self)
            if upd_identity(theirs) == ("", "", False):
                raise ShippingValidationError(
                    f"У {ours.pl_number or ours.label} есть {upd_text(ours)}, у {theirs.pl_number or theirs.label} нет — "
                    "объединение изменит состав УПД; сначала приведите УПД к одному")
            raise ShippingValidationError(
                f"У {self.pl_number or self.label} {upd_text(self)}, у {other.pl_number or other.label} {upd_text(other)} — "
                "объединение изменит состав УПД; сначала приведите УПД к одному")
        clashes = list(delivery_conflicts(self.delivery(), other.delivery()))
        ours, theirs = _delivery_key(self.track_number), _delivery_key(other.track_number)
        if ours and theirs and ours != theirs:
            clashes.append("трек-номер")
        if clashes:
            raise ShippingValidationError(
                f"{self.pl_number or self.label} и {other.pl_number or other.label}: разные данные ({', '.join(clashes)}) — "
                "объединить нельзя")
        lines = list(self.lines)
        for line in other.lines:
            at = None
            if lots_cover_picked(line):
                for position, held in enumerate(lines):
                    if held.finished_good_id != line.finished_good_id or not lots_cover_picked(held):
                        continue
                    try:
                        merge_lots(held.lots, line.lots)
                    except ShippingValidationError:
                        continue
                    at = position
                    break
            if at is None:
                lines.append(replace(line, id=uuid4()))
                continue
            held = lines[at]
            lots = merge_lots(held.lots, line.lots)
            lines[at] = replace(held, requested=held.requested + line.requested, picked=held.picked + line.picked,
                                lots=lots, grn=(lots[0].grn if lots else held.grn) or None)
        # Упакованное физически лежит в своих местах: места `other` (без раскладки — всё её набранное одним местом)
        # идут после своих.
        ours, theirs = _layout(self), _layout(other)
        boxes = (*ours, *(replace(box, place=len(ours) + number) for number, box in enumerate(theirs, start=1)))
        picked = any(line.picked > 0 for line in lines)
        status = self.status if self.status != ShipmentStatus.NEW or not picked else ShipmentStatus.ASSEMBLED
        documents = {key: getattr(other, key) for key in ("track_number", "tk_note")
                     if not str(getattr(self, key) or "").strip() and str(getattr(other, key) or "").strip()}
        if not self.manager.strip():
            documents.update(manager=other.manager, manager_id=other.manager_id)
        note = self.note
        if other.note.strip():
            note = "\n".join(part for part in (self.note, f"из {other.pl_number or other.label}: {other.note.strip()}") if part)
        merged = replace(self._delivery_filled(other.delivery(), {key: getattr(other, key) for key in RECORD_FIELDS}, other.customer_id), **documents, lines=tuple(lines), boxes=tuple(boxes),
                         status=status, deadline=self.deadline or other.deadline, note=note, version=self.version + 1)
        mark = f"Объединена с {self.pl_number or self.label}"
        emptied = replace(
            other, status=ShipmentStatus.CANCELLED, boxes=(), version=other.version + 1,
            lines=tuple(replace(line, picked=Decimal("0"), grn=None, lots=()) for line in other.lines),
            note="\n".join(part for part in (other.note, mark) if part),
        )
        return merged, emptied


# Пустое в данных отправки: пробелы и прочерки («-», «—», «–», «_», «.») — как незаполненное поле (владелец 06.11.2026).
_PLACEHOLDER = re.compile(r"[\s\-\u2010-\u2015\u2212_.]*")


def filled(value: object, *, dash: bool = True) -> bool:
    """Поле данных отправки заполнено: не пусто и не прочерк. Буквальный «—» — осознанное «данных нет, отправляем без
    них» (владелец 02.12.2026) и считается внесённым; «-», «–», «_», «.» по-прежнему пустое. № УПД — только с `dash=False`:
    «—» вместо номера документа не годится, «без УПД» — это тип УПД."""
    text = str(value or "").strip()
    return (dash and text == "—") or not _PLACEHOLDER.fullmatch(text)


PHONE_PROBLEM = "Телефон: 10 цифр после +7 (иностранный номер — с «+» и 8–15 цифрами)"
PHONE_RUSSIA = "Телефон: для России номер начинается с +7"
PHONE_ONE = "Телефон: один номер в поле"
TRACK_PROBLEM = "Трек-номер: только латинские буквы, цифры и дефис, не длиннее 40 знаков"
_CYRILLIC_LOOKALIKES = str.maketrans("АВЕКМНОРСТХавекмнорстх", "ABEKMHOPCTXabekmhopctx")
_PHONE_EXTENSION = re.compile(r"\s*(?:доб(?:авочный)?\.?|вн(?:утр(?:енний)?)?\.?|ext\.?|#)\s*(\d{1,6})\s*$", re.IGNORECASE)
TRACK_PICKUP = "САМОВЫВОЗ"


def normalize_phone_input(value: object) -> str:
    """Телефон при записи (INT-2, 10.12.2026): одна форма «+7 XXX XXX-XX-XX» (доб. — «+7 XXX XXX-XX-XX доб. 123»).
    Российский — 10 цифр после +7 / 8 / без кода; иностранный — с «+» и 8–15 цифрами, как введён. Пусто и «—» («данных нет»)
    остаются; всё прочее — ShippingValidationError. Вызывается только для изменяемого значения: сохранённое не переписывается."""
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if not text or text == "—":
        return text
    extension = ""
    found = _PHONE_EXTENSION.search(text)
    if found:
        extension, text = found.group(1), text[:found.start()].strip()
    if not text:
        raise ShippingValidationError(PHONE_PROBLEM)
    if text.count("+") > 1 or re.search(r"[,;/]", text) or re.search(r"\d{5,}\D+\d{5,}", re.sub(r"[()\-.]", "", text)):
        raise ShippingValidationError(PHONE_ONE)
    if re.search(r"[^\d\s()+\-.]", text) or ("+" in text and not text.startswith("+")):
        raise ShippingValidationError(PHONE_PROBLEM)
    digits = re.sub(r"\D", "", text)
    suffix = f" доб. {extension}" if extension else ""
    if text.startswith("+") and not digits.startswith("7"):
        if digits.startswith("0") or not 8 <= len(digits) <= 15:
            raise ShippingValidationError(PHONE_PROBLEM)
        if digits.startswith("89"):
            raise ShippingValidationError(PHONE_RUSSIA)
        return text + suffix
    if text.startswith("+"):
        national = digits[1:] if len(digits) == 11 else ""
    elif len(digits) == 11 and digits[0] in "78":
        national = digits[1:]
    else:
        national = digits if len(digits) == 10 else ""
    if len(national) != 10:
        raise ShippingValidationError(PHONE_PROBLEM)
    return f"+7 {national[:3]} {national[3:6]}-{national[6:8]}-{national[8:]}{suffix}"


def normalize_track_input(value: object) -> str:
    """Трек при записи: без пробелов; кириллица, похожая на латиницу (А В Е К М Н О Р С Т Х), заменяется латиницей, латиница —
    заглавными; только латинские буквы, цифры, дефис, не длиннее 40 знаков. Короткий (меньше 6) принимается — экран
    предупреждает, но не блокирует отгрузку. Пусто, «—» и «САМОВЫВОЗ» остаются как есть."""
    text = re.sub(r"\s+", "", str(value or ""))
    if text in {"", "—"} or text.upper() == TRACK_PICKUP:
        return TRACK_PICKUP if text.upper() == TRACK_PICKUP else text
    text = text.translate(_CYRILLIC_LOOKALIKES).upper()
    if not re.fullmatch(r"[0-9A-Z-]{1,40}", text):
        raise ShippingValidationError(TRACK_PROBLEM)
    return text


# Коды пробелов данных отправки (один набор правил для карточки проекта и отправки) и их слова на экранах.
GAP_TERMS = "terms"
GAP_RECEIVER = "receiver"
GAP_PHONE = "phone"
GAP_CARRIER = "carrier"
GAP_ADDRESS = "shipping_point"
GAP_UPD_TYPE = "upd_type"
GAP_NO_UPD_APPROVAL = "no_upd_approval"
GAP_UPD_FILE = "upd_file"
GAP_UPD_NUMBER = "upd_number"
GAP_TRACK = "track_number"
GAP_DN = "dn_number"
NO_UPD_APPROVAL_GAP = "разрешение на отгрузку без УПД"
GAP_LABELS = {
    GAP_TERMS: "условия доставки", GAP_RECEIVER: "организация", GAP_PHONE: "телефон получателя",
    GAP_CARRIER: "перевозчик", GAP_ADDRESS: "адрес доставки", GAP_UPD_TYPE: "тип УПД",
    GAP_NO_UPD_APPROVAL: NO_UPD_APPROVAL_GAP, GAP_UPD_FILE: "файл УПД", GAP_UPD_NUMBER: "№ УПД",
    GAP_TRACK: "трек-номер", GAP_DN: "DN не сформирован",
}
# Самого УПД нет (тип не выбран, «Без УПД», бумажная без файла): «Отгрузить без данных» без PIN не пускает.
UPD_ABSENT_GAPS = frozenset({GAP_UPD_TYPE, GAP_NO_UPD_APPROVAL, GAP_UPD_FILE})
# Всё, что держит отправку из-за УПД. «Без УПД…» по PIN предлагается при любом из них (владелец 20.11.2026: ЭДО ещё
# без № — разрешение «без УПД» даёт сформировать и напечатать DN; раньше, 06.11, такой отправке разрешение не давали).
_UPD_GAPS = UPD_ABSENT_GAPS | {GAP_UPD_NUMBER}


def gap_labels(codes: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(GAP_LABELS[code] for code in codes)


def is_pickup(terms: DeliveryTerms | None, carrier: str) -> bool:
    return terms == DeliveryTerms.PICKUP or str(carrier or "").strip() == "Самовывоз"


def dispatch_gap_codes(
    *, terms: DeliveryTerms | None, receiver: str, phone: str, carrier: str, shipping_point: str,
    upd_type: UpdType | None, upd_number: str, upd_url: str, no_upd_approval: bool,
) -> tuple[str, ...]:
    """Единые правила данных отправки (владелец 28.10 и 06.11.2026) — что вносит менеджер: условия доставки,
    организация, телефон; не самовывозу — адрес, доставке ТК — ещё перевозчик; УПД — тип, у бумажной файл, у ЭДО
    и бумажной №. «Без УПД» — пробел «разрешение», если `no_upd_approval` (отправка; карточке проекта его не дают)."""
    gaps: list[str] = []
    pickup = is_pickup(terms, carrier)
    if terms is None:
        gaps.append(GAP_TERMS)
    if not filled(receiver):
        gaps.append(GAP_RECEIVER)
    if not filled(phone):
        gaps.append(GAP_PHONE)
    if terms == DeliveryTerms.CARRIER and not pickup and not filled(carrier):
        gaps.append(GAP_CARRIER)
    if not pickup and not filled(shipping_point):
        gaps.append(GAP_ADDRESS)
    if upd_type is None:
        gaps.append(GAP_UPD_TYPE)
    elif upd_type == UpdType.NONE:
        if no_upd_approval:
            gaps.append(GAP_NO_UPD_APPROVAL)
    else:
        if not filled(upd_number, dash=False):
            gaps.append(GAP_UPD_NUMBER)
        if upd_type not in UPD_WITHOUT_FILE and not filled(upd_url):
            gaps.append(GAP_UPD_FILE)
    return tuple(gaps)


def shipping_gap_codes(shipment: Shipment, *, with_track: bool = True) -> tuple[str, ...]:
    """Коды пробелов отправки (`GAP_*`): правила карточки проекта плюс разрешение «без УПД» и трек ТК.

    С разрешением «без УПД» (PIN) УПД не нужен вовсе. Трек-номер ТК вписывает кладовщик при отгрузке;
    `with_track=False` — «всё, что вносит менеджер», с этим списком печатается DN."""
    approved = shipment.no_upd_approved_at is not None
    gaps = [code for code in dispatch_gap_codes(
        terms=shipment.terms, receiver=shipment.receiver, phone=shipment.phone, carrier=shipment.carrier,
        shipping_point=shipment.shipping_point, upd_type=shipment.upd_type, upd_number=shipment.upd_number,
        upd_url=shipment.upd_url, no_upd_approval=True,
    ) if not (approved and code in _UPD_GAPS)]
    if shipment.track_required and with_track and not filled(shipment.track_number):
        gaps.append(GAP_TRACK)
    # PL выдан отдельно, а DN ещё нет (владелец 20.11.2026): отправка не уезжает без DN. Список для печати DN
    # (`with_track=False`) этот пробел не держит — сам DN печатается только после «Сформировать».
    if with_track and shipment.pl_number and not shipment.dn_number:
        gaps.append(GAP_DN)
    return tuple(gaps)


def shipping_gaps(shipment: Shipment, *, with_track: bool = True) -> tuple[str, ...]:
    """Чего не хватает отправке, чтобы уехать (владелец 28.10.2026): единый список для «Отгрузить», печати DN и экранов —
    слова кодов `shipping_gap_codes`."""
    return gap_labels(shipping_gap_codes(shipment, with_track=with_track))


def no_upd_offered(shipment: Shipment) -> bool:
    """Предлагать «Без УПД…» по PIN: отправку держит УПД — его нет совсем или нет его № (владелец 20.11.2026: ЭДО без №
    с разрешением печатает DN «без УПД»)."""
    return shipment.no_upd_approved_at is None and bool(_UPD_GAPS & set(shipping_gap_codes(shipment)))


def upd_absent_unapproved(shipment: Shipment) -> bool:
    """Самого УПД нет и разрешения нет: «Отгрузить без данных» требует разрешения (владелец 18.11.2026); ЭДО без № —
    УПД есть, такая отгрузка его не требует."""
    return shipment.no_upd_approved_at is None and bool(UPD_ABSENT_GAPS & set(shipping_gap_codes(shipment)))


def _check_track(shipment: Shipment) -> None:
    """Новый трек — только у «Упакованной» отправки, где всё, что вносит менеджер, уже есть (владелец 29.10.2026:
    трек вносится, когда есть УПД и ТК). Уже записанные треки не трогаются."""
    if shipment.status != ShipmentStatus.PACKED:
        raise ShippingValidationError("Трек-номер вносится, когда отправка упакована")
    gaps = shipping_gaps(shipment, with_track=False)
    if gaps:
        raise ShippingValidationError("Трек-номер — когда есть УПД и данные отправки: не хватает — " + ", ".join(gaps))


def _round2(value: Decimal) -> Decimal:
    return Decimal(value).quantize(Decimal("0.01"))


def _plain(value: Decimal) -> str:
    text = format(Decimal(value).normalize(), "f")
    return text


@dataclass(frozen=True)
class StoredFile:
    """Метаданные файла УПД в хранилище отгрузки: у отправки (`shipment_id`) или у данных отправки проекта (`project`)."""

    id: UUID
    shipment_id: UUID | None
    file_name: str
    content_type: str
    size: int
    uploaded_by: str
    uploaded_at: datetime
    project: str = ""


@dataclass(frozen=True)
class BoxItem:
    item_index: str
    quantity: Decimal


@dataclass(frozen=True)
class ShipmentBox:
    """Одно место отправки (`ОТГРУЗКА.МЕСТА`): вид упаковки, габариты, вес текстом «12,5», пломба, состав."""

    place: int
    kind: str = "Короб"
    dims: str = ""
    net: str = ""
    gross: str = ""
    seal: str = ""
    items: tuple[BoxItem, ...] = ()


@dataclass(frozen=True)
class PackedItem:
    item_index: str
    quantity: Decimal
    article: str
    name: str
    unit: str
    # ГРН актов, из которых набрана КБ (0173), через запятую — «Номер этикетки» PL.
    grn: str


def packed_by_index(lines: tuple[ShipmentLine, ...] | list[ShipmentLine]) -> list[PackedItem]:
    """`shipPackedByIndex_`: набранное по КБ, две строки одной КБ складываются, порядок — как в отправке."""
    order: list[str] = []
    by: dict[str, PackedItem] = {}
    grns: dict[str, list[str]] = {}
    for line in lines:
        if not line.picked > 0:
            continue
        current = by.get(line.item_index)
        known = grns.setdefault(line.item_index, [])
        known.extend(grn for grn in line.grns if grn not in known)
        if current is None:
            order.append(line.item_index)
            by[line.item_index] = PackedItem(line.item_index, _round2(line.picked), line.article, line.name, line.unit or "шт", "")
        else:
            by[line.item_index] = replace(current, quantity=_round2(current.quantity + line.picked))
    return [replace(by[key], grn=", ".join(grns[key])) for key in order]


_WEIGHT = re.compile(r"^\d+(,\d+)?$")


def _box_quantity(raw: object, label: str) -> Decimal:
    """Количество КБ в месте, как прислали: пусто и ноль — «в этом месте её нет», не число и минус — отказ, а не молчаливый ноль."""
    try:
        amount = Decimal(str(raw if raw is not None else "").strip().replace(",", ".") or 0)
    except ArithmeticError:
        amount = Decimal("NaN")
    if not amount.is_finite() or amount < 0:
        raise ShippingValidationError(f"{label}: количество — число не меньше нуля, например 12")
    return amount


class _WholeBoxes:
    """Штуки в месте — только целым числом (владелец 17.12.2026; обход 26.12.2026, INT-03: в PL печаталось «5,5 шт»).

    Записанное до правила не держит сохранение: дробь, которая уже стоит в местах этой отправки, проходит, пока человек её
    не менял. Набрано дробно (старая запись) — разложить без дроби нельзя, она допустима у одного места. То же правило у
    экрана (`boxLayout.ts`), обоих сверяет `boxPieces.json`."""

    def __init__(self, packed: list[PackedItem], stored: Sequence[ShipmentBox]):
        self.units = {item.item_index: item.unit for item in packed}
        self.odd = {item.item_index for item in packed if item.quantity != item.quantity.to_integral_value()}
        self.stored = [(item.item_index, _round2(item.quantity)) for box in stored for item in box.items]

    def check(self, index: str, amount: Decimal, label: str) -> None:
        if amount == amount.to_integral_value() or unit_key(self.units[index]) != "шт":
            return
        if (index, _round2(amount)) in self.stored:
            self.stored.remove((index, _round2(amount)))
        elif index in self.odd:
            self.odd.remove(index)
        else:
            require_whole(self.units[index], amount, label)


def check_boxes(packed: list[PackedItem], boxes: list[dict], stored: Sequence[ShipmentBox] = ()) -> tuple[ShipmentBox, ...]:
    """`shipBoxesCheck_`: каждая КБ разложена ровно на упакованное, пустых коробов нет, вес — число, штуки — целые.
    `stored` — места, которые у отправки уже записаны."""
    need = {item.item_index: _round2(item.quantity) for item in packed}
    got = {key: Decimal("0") for key in need}
    whole = _WholeBoxes(packed, stored)
    if not boxes:
        raise ShippingValidationError("Нет ни одного короба.")
    out: list[ShipmentBox] = []
    for number, raw in enumerate(boxes, start=1):
        items: list[BoxItem] = []
        for entry in raw.get("items") or []:
            index = str(entry.get("item_index") or "").strip()
            amount = _box_quantity(entry.get("quantity"), f"Место {number}, {index}")
            quantity = _round2(amount)
            if not amount > 0:
                continue
            if index not in need:
                raise ShippingValidationError(f"Место {number}: {index} нет в отправке.")
            whole.check(index, amount, f"Место {number}, {index}")
            if not quantity > 0:
                continue
            got[index] = _round2(got[index] + quantity)
            items.append(BoxItem(index, quantity))
        if not items:
            raise ShippingValidationError(f"Место {number} пустой — убери короб или положи в него позиции.")
        net = str(raw.get("net") or "").strip().replace(".", ",", 1)
        gross = str(raw.get("gross") or "").strip().replace(".", ",", 1)
        if net and not _WEIGHT.match(net):
            raise ShippingValidationError(f"Место {number}: вес нетто — число в кг, например 12,5.")
        if gross and not _WEIGHT.match(gross):
            raise ShippingValidationError(f"Место {number}: вес брутто — число в кг, например 13,6.")
        out.append(ShipmentBox(
            place=number, kind=str(raw.get("kind") or "").strip() or "Короб", dims=str(raw.get("dims") or "").strip(),
            net=net, gross=gross, seal=str(raw.get("seal") or "").strip(), items=tuple(items),
        ))
    missing = [key for key in need if got[key] != need[key]]
    if missing:
        raise ShippingValidationError("Разложено не всё упакованное: " + "; ".join(
            f"{key} — {_plain(got[key])} из {_plain(need[key])}" for key in missing) + ".")
    return tuple(out)


def weight_warnings(boxes: Sequence[ShipmentBox]) -> list[str]:
    """Брутто меньше нетто — предупреждение, а не отказ: вес вписывают с весов, и ошибиться можно в любом из двух."""
    def number(text: str) -> Decimal | None:
        return Decimal(text.replace(",", ".")) if _WEIGHT.match(text) else None

    pairs = [(box, number(box.net), number(box.gross)) for box in boxes]
    return [f"Место {box.place}: брутто {box.gross} кг меньше нетто {box.net} кг — проверьте вес"
            for box, net, gross in pairs if net is not None and gross is not None and gross < net]


def default_boxes(packed: list[PackedItem]) -> tuple[ShipmentBox, ...]:
    """Раскладки нет — один короб со всем упакованным (`shipBuildDocs_`)."""
    return (ShipmentBox(place=1, items=tuple(BoxItem(item.item_index, item.quantity) for item in packed)),)


def _layout(shipment: Shipment) -> tuple[ShipmentBox, ...]:
    """Места отправки как на печати: своя раскладка, иначе всё набранное одним местом; ничего не набрано — мест нет."""
    if shipment.boxes:
        return shipment.boxes
    packed = packed_by_index(shipment.lines)
    return default_boxes(packed) if packed else ()


def boxes_with_added(before: Shipment, added: Mapping[str, Decimal]) -> tuple[ShipmentBox, ...]:
    """Упаковка в существующую отправку: добавленные штуки (КБ → штук) — новым местом в конец; прежние места как были
    (раскладки не было — прежнее набранное одним местом). Места потом правятся «Перевыпустить PL/DN»."""
    items = tuple(BoxItem(index, _round2(quantity)) for index, quantity in added.items() if quantity > 0)
    held = _layout(before)
    return (*held, ShipmentBox(place=len(held) + 1, items=items)) if items else held


def total_gross(boxes: tuple[ShipmentBox, ...]) -> str:
    """`shipTotalGross_`: сумма брутто; хоть у одного короба пусто — пусто."""
    if not boxes:
        return ""
    total = Decimal("0")
    for box in boxes:
        if not box.gross.strip():
            return ""
        total += Decimal(box.gross.replace(",", "."))
    return _plain(_round2(total)).replace(".", ",")


def journal_balance(totals: dict[tuple[str, str], Decimal]) -> tuple[Decimal, Decimal, Decimal]:
    """(принято всего, упаковано всего, отгружено всего) по суммам журнала {(из, в): штук}: сверка со счётчиками ГП."""
    def total(source: GoodsState, target: GoodsState) -> Decimal:
        return Decimal(totals.get((source.value, target.value), Decimal("0")))

    accepted = total(GoodsState.PRODUCTION, GoodsState.ACCEPTED) - total(GoodsState.ACCEPTED, GoodsState.PRODUCTION)
    packed = total(GoodsState.ACCEPTED, GoodsState.PACKED) - total(GoodsState.PACKED, GoodsState.ACCEPTED)
    shipped = total(GoodsState.PACKED, GoodsState.SHIPPED) - total(GoodsState.SHIPPED, GoodsState.PACKED)
    return accepted, packed, shipped
