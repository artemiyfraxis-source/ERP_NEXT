"""«Исправить позицию: не то изделие» — чистые правила (0272).

Склад принял готовую продукцию не на ту КБ проекта (владелец 22.12.2026: 58 шт КБ5 приняли, упаковали и отгрузили как
КБ7). N штук одного акта приёмки переходят с КБ-источника на КБ-получателя того же проекта, и исправление идёт за ними
туда, где они уже лежат: на складе, в открытой отправке, в отгруженной или закрытой. Здесь — что именно меняется:

* где лежат штуки акта и какие из них исправляются (`holdings`, `allocate`): строки отправок знают акт (`LineLot`), а
  короба — только КБ и количество, поэтому короба предлагаются с последнего к первому, а человек может назвать свои;
* строки, партии ГРН и состав коробов отправки (`corrected_shipment`); статус, номера PL/DN и адрес не меняются;
* счётчики обеих КБ (`corrected_goods`) и ходы журнала ГП (`correction_moves`, вид «Исправление позиции»);
* лимиты упаковки (`moved_limits`): уезжают вместе со штуками, свободный остаток разрешения у обеих КБ прежний.

Команда, отмена, сверка и запись — `app/workflows/goods_item_correction.py`."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid5

from app.shared.project_number import normalize_project_number
from app.shared.units import same_unit_key

from .domain import (
    AcceptanceAct, BoxItem, FinishedGood, GoodMove, GoodsState, LineLot, MoveKind, Shipment, ShipmentBox, ShipmentLine,
    ShipmentStatus, ShippingValidationError, require_whole,
)

ZERO = Decimal("0")
CENT = Decimal("0.01")
# Уехало с завода: штуки считаются отгруженными (`FinishedGood.sent`).
GONE = frozenset({ShipmentStatus.SHIPPED, ShipmentStatus.CLOSED})


class CorrectionRefused(ShippingValidationError):
    """Исправить позицию точно нельзя — причина словами (HTTP 422); ничего не записано."""


def plain(value: Decimal) -> str:
    return format(Decimal(value).normalize(), "f")


def shipment_title(shipment: Shipment) -> str:
    """Отправка в сообщениях: № PL, а пока его нет — её имя (`Shipment.label`)."""
    return shipment.pl_number or shipment.label


# ── Что исправляют ──────────────────────────────────────────────────────────────────────────────────────────────


def check_pair(source: FinishedGood, target: FinishedGood) -> None:
    """КБ-получатель — другая КБ того же проекта в той же единице."""
    if source.id == target.id:
        raise CorrectionRefused(f"{source.item_index}: выберите другую КБ — штуки уже записаны на неё")
    if normalize_project_number(source.project) != normalize_project_number(target.project):
        raise CorrectionRefused(
            f"{source.item_index} — проект {source.project}, а {target.item_index} — {target.project}: исправить позицию "
            "можно только внутри одного проекта")
    if not same_unit_key(source.unit, target.unit):
        raise CorrectionRefused(
            f"{source.item_index} учитывается в «{source.unit}», {target.item_index} — в «{target.unit}»: количество не "
            "переносится")


def check_quantity(source: FinishedGood, act: AcceptanceAct, quantity: Decimal) -> Decimal:
    amount = Decimal(quantity)
    if not amount.is_finite() or amount <= 0:
        raise CorrectionRefused("Количество должно быть больше нуля")
    if amount.as_tuple().exponent < -6:
        raise CorrectionRefused("Количество: не более 6 знаков после запятой")
    if act.net <= 0:
        raise CorrectionRefused(f"По акту {act.grn} штук не осталось: он уже откачен или исправлен целиком")
    if amount > act.net:
        raise CorrectionRefused(f"По акту {act.grn} — {plain(act.net)} {source.unit}, а исправить просят {plain(amount)}")
    return require_whole(source.unit, amount, source.item_index, closing=(act.net,))


# ── Где лежат штуки акта ────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Holding:
    """Штуки акта в одной отправке: Σ партий её строк из этого акта."""

    shipment: Shipment
    quantity: Decimal

    @property
    def gone(self) -> bool:
        return self.shipment.status in GONE


def lots_of_act(line: ShipmentLine, act_id: UUID) -> Decimal:
    return sum((lot.quantity for lot in line.lots if lot.act_id == act_id), ZERO)


def holdings(shipments: Iterable[Shipment], source_id: UUID, act_id: UUID) -> tuple[Holding, ...]:
    """Отправки со штуками акта: сначала неотгруженные, потом отгруженные; новые первыми."""
    found = []
    for shipment in shipments:
        quantity = sum((lots_of_act(line, act_id) for line in shipment.lines if line.finished_good_id == source_id), ZERO)
        if quantity > 0:
            found.append(Holding(shipment, quantity))
    found.sort(key=lambda item: (item.shipment.created_at, str(item.shipment.id)), reverse=True)
    return tuple(sorted(found, key=lambda item: item.gone))


def in_boxes(boxes: Iterable[ShipmentBox], item_index: str) -> dict[int, Decimal]:
    """Место → сколько в нём штук КБ (только места, где она есть)."""
    found: dict[int, Decimal] = {}
    for box in boxes:
        quantity = sum((item.quantity for item in box.items if item.item_index == item_index), ZERO)
        if quantity > 0:
            found[box.place] = quantity
    return found


@dataclass(frozen=True)
class Share:
    """Сколько штук исправляют в одном месте: на складе (`shipment_id` пуст), в отправке без раскладки по коробам
    (`place` пуст) или в коробе `place`."""

    quantity: Decimal
    shipment_id: UUID | None = None
    place: int | None = None


@dataclass(frozen=True)
class ShipmentShare:
    shipment_id: UUID
    quantity: Decimal
    gone: bool
    # Короба отправки: (место, штук); пусто — раскладки у отправки нет.
    boxes: tuple[tuple[int, Decimal], ...] = ()


@dataclass(frozen=True)
class Allocation:
    """Исправляемые штуки по местам: на складе и в каждой отправке."""

    shelf: Decimal
    shipments: tuple[ShipmentShare, ...] = ()

    @property
    def packed(self) -> Decimal:
        """В отправках (набрано или уехало) — счётчик «упаковано»."""
        return sum((share.quantity for share in self.shipments), ZERO)

    @property
    def gone(self) -> Decimal:
        return sum((share.quantity for share in self.shipments if share.gone), ZERO)

    @property
    def total(self) -> Decimal:
        return self.shelf + self.packed

    def shares(self) -> tuple[Share, ...]:
        found = [Share(self.shelf)] if self.shelf > 0 else []
        for share in self.shipments:
            if share.boxes:
                found.extend(Share(quantity, share.shipment_id, place) for place, quantity in share.boxes)
            else:
                found.append(Share(share.quantity, share.shipment_id))
        return tuple(found)


def _boxed(holding: Holding, item_index: str, quantity: Decimal, unit: str) -> tuple[tuple[int, Decimal], ...]:
    """Короба по умолчанию: с последнего к первому — ошибочная приёмка обычно упакована позже. Нет раскладки — пусто."""
    if not holding.shipment.boxes:
        return ()
    title = shipment_title(holding.shipment)
    _whole_cents(title, quantity)
    left, taken = quantity, []
    for place, inside in sorted(in_boxes(holding.shipment.boxes, item_index).items(), reverse=True):
        part = min(left, inside)
        if part > 0:
            taken.append((place, part))
            left -= part
        if left <= 0:
            break
    if left > 0:
        raise CorrectionRefused(
            f"{title}: в коробах {item_index} — {plain(quantity - left)} {unit}, а исправить нужно {plain(quantity)} — "
            "раскладка по коробам не сходится с отправкой")
    return tuple(sorted(taken))


def _whole_cents(title: str, quantity: Decimal) -> None:
    if quantity != quantity.quantize(CENT):
        raise CorrectionRefused(f"{title}: в коробах количество хранится до сотых — исправить {plain(quantity)} нельзя")


def allocate(
    *, item_index: str, unit: str, shelf: Decimal, held: Sequence[Holding], quantity: Decimal,
    chosen: Sequence[Share] | None = None, first: UUID | None = None,
) -> Allocation:
    """Какие штуки акта исправляются: названные человеком (`chosen`) или по умолчанию. `first` — отправка, из которой
    открыли исправление: сначала её штуки, остальное — как обычно.

    По умолчанию: количество совпало с одним местом целиком (склад или одна отправка) — оно и есть; иначе сначала то, что
    на складе, затем неотгруженные отправки, затем отгруженные (новые первыми). `shelf` — штук акта на складе, не
    набрано."""
    if chosen is not None:
        return _chosen(item_index, unit, shelf, held, quantity, chosen)
    located = shelf + sum((holding.quantity for holding in held), ZERO)
    if quantity > located:
        raise CorrectionRefused(
            f"{item_index}: по складу и отправкам найдено {plain(located)} {unit} этого акта, а исправить просят "
            f"{plain(quantity)} — остальные ушли без ссылки на акт")
    here = next((holding for holding in held if holding.shipment.id == first), None)
    if here is not None:
        part = min(quantity, here.quantity)
        mine = ShipmentShare(here.shipment.id, part, here.gone, _boxed(here, item_index, part, unit))
        if part == quantity:
            return Allocation(ZERO, (mine,))
        rest = allocate(item_index=item_index, unit=unit, shelf=shelf, held=[item for item in held if item is not here], quantity=quantity - part)
        return Allocation(rest.shelf, (mine, *rest.shipments))
    exact = [holding for holding in held if holding.quantity == quantity]
    if shelf == quantity:
        return Allocation(shelf)
    pool = exact[:1] if len(exact) == 1 else list(held)
    left = quantity
    from_shelf = ZERO if len(exact) == 1 else min(shelf, left)
    left -= from_shelf
    shares = []
    for holding in pool:
        part = min(left, holding.quantity)
        if part <= 0:
            break
        shares.append(ShipmentShare(holding.shipment.id, part, holding.gone, _boxed(holding, item_index, part, unit)))
        left -= part
    return Allocation(from_shelf, tuple(shares))


def _chosen(
    item_index: str, unit: str, shelf: Decimal, held: Sequence[Holding], quantity: Decimal, chosen: Sequence[Share],
) -> Allocation:
    by_id = {holding.shipment.id: holding for holding in held}
    on_shelf, asked, seen = ZERO, {}, set()
    for share in chosen:
        amount = Decimal(share.quantity)
        if not amount.is_finite() or amount < 0:
            raise CorrectionRefused("Количество по месту не может быть меньше нуля")
        if (share.shipment_id, share.place) in seen:
            raise CorrectionRefused("Место указано дважды")
        seen.add((share.shipment_id, share.place))
        if amount == 0:
            continue
        if share.shipment_id is None:
            on_shelf += amount
        elif share.shipment_id not in by_id:
            raise CorrectionRefused("В выбранной отправке нет штук этого акта — обновите окно")
        else:
            asked.setdefault(share.shipment_id, []).append((share.place, amount))
    if on_shelf > shelf:
        raise CorrectionRefused(f"На складе по этому акту {plain(shelf)} {unit}, а выбрано {plain(on_shelf)}")
    shares = []
    for shipment_id, entries in asked.items():
        holding = by_id[shipment_id]
        title = shipment_title(holding.shipment)
        total = sum((amount for _, amount in entries), ZERO)
        if total > holding.quantity:
            raise CorrectionRefused(
                f"{title}: по этому акту в отправке {plain(holding.quantity)} {unit}, а выбрано {plain(total)}")
        boxes: tuple[tuple[int, Decimal], ...] = ()
        if holding.shipment.boxes:
            inside = in_boxes(holding.shipment.boxes, item_index)
            for place, amount in entries:
                if place is None:
                    raise CorrectionRefused(f"{title}: отправка разложена по коробам — укажите, в каких коробах исправить")
                _whole_cents(title, amount)
                if amount > inside.get(place, ZERO):
                    raise CorrectionRefused(
                        f"{title}, короб {place}: {item_index} — {plain(inside.get(place, ZERO))} {unit}, исправить "
                        f"{plain(amount)} нельзя")
            boxes = tuple(sorted((place, amount) for place, amount in entries if place is not None))
        elif any(place is not None for place, _ in entries):
            raise CorrectionRefused(f"{title}: отправка не разложена по коробам")
        shares.append(ShipmentShare(shipment_id, total, holding.gone, boxes))
    order = {holding.shipment.id: position for position, holding in enumerate(held)}
    allocation = Allocation(on_shelf, tuple(sorted(shares, key=lambda share: order[share.shipment_id])))
    if allocation.total != quantity:
        raise CorrectionRefused(
            f"По местам выбрано {plain(allocation.total)} {unit}, а исправляется {plain(quantity)} — количества должны "
            "совпасть")
    return allocation


# ── Отправка ────────────────────────────────────────────────────────────────────────────────────────────────────


def check_shipment(shipment: Shipment, source: FinishedGood, target: FinishedGood) -> None:
    """Короба хранят только «КБ и количество»: КБ с тем же номером из другого проекта в них не отличить."""
    if not shipment.boxes:
        return
    names = {source.item_index, target.item_index}
    other = next((line for line in shipment.lines
                  if line.item_index in names and line.finished_good_id not in (source.id, target.id)), None)
    if other is not None:
        raise CorrectionRefused(
            f"{shipment_title(shipment)}: в отправке есть {other.item_index} проекта {other.project} — в коробах её не "
            "отличить, исправить позицию нельзя")


def corrected_boxes(
    boxes: Sequence[ShipmentBox], taken: Mapping[int, Decimal], source_index: str, target_index: str,
) -> tuple[ShipmentBox, ...]:
    """Состав коробов: в выбранных местах `taken` штук КБ-источника становятся КБ-получателем — на том же месте списка,
    а если получатель в коробе уже есть — прибавляются к нему. Остальные короба не меняются."""
    result = []
    for box in boxes:
        amount = Decimal(taken.get(box.place, ZERO))
        if amount <= 0:
            result.append(box)
            continue
        items, left, at = list(box.items), amount, 0
        for index, item in enumerate(items):
            if item.item_index != source_index or left <= 0:
                continue
            part = min(left, item.quantity)
            items[index] = replace(item, quantity=(item.quantity - part).quantize(CENT))
            left -= part
            at = index
        if left > 0:
            raise CorrectionRefused(f"Короб {box.place}: {source_index} меньше, чем исправляется")
        own = next((index for index, item in enumerate(items) if item.item_index == target_index), None)
        if own is None:
            items.insert(at + 1, BoxItem(target_index, amount.quantize(CENT)))
        else:
            items[own] = replace(items[own], quantity=(items[own].quantity + amount).quantize(CENT))
        result.append(replace(box, items=tuple(item for item in items if item.quantity > 0)))
    return tuple(result)


def corrected_shipment(
    shipment: Shipment, share: ShipmentShare, *, source: FinishedGood, target: FinishedGood, act_id: UUID,
    lot: LineLot, line_id: UUID,
) -> Shipment:
    """Отправка после исправления: `share.quantity` штук акта `act_id` — в строке КБ-получателя под новым ГРН (`lot`).

    У строки источника «Заказано» и «Набрано» меньше на эти штуки; строка, где не осталось ни того, ни другого, уходит.
    Штуки сначала закрывают недобор строки получателя, «Заказано» растёт только сверх него (как `Shipment.add_pieces`);
    строки нет — появляется (`line_id`) на месте ушедшей или последней. Статус, номера и адрес прежние."""
    lines = list(shipment.lines)
    left = share.quantity
    emptied: int | None = None
    for index in reversed(range(len(lines))):
        line = lines[index]
        if line.finished_good_id != source.id or left <= 0:
            continue
        taking = min(left, lots_of_act(line, act_id))
        if taking <= 0:
            continue
        left -= taking
        lots, rest = [], taking
        for held in line.lots:
            part = min(rest, held.quantity) if held.act_id == act_id else ZERO
            rest -= part
            if held.quantity > part:
                lots.append(replace(held, quantity=held.quantity - part))
        lines[index] = replace(line, requested=line.requested - taking, picked=line.picked - taking, lots=tuple(lots),
                               grn=(lots[0].grn if lots else "") or None)
        if lines[index].requested <= 0 and lines[index].picked <= 0:
            emptied = index
    if left > 0:
        raise CorrectionRefused(f"{shipment_title(shipment)}: штук этого акта меньше, чем исправляется")
    own = next((index for index, line in enumerate(lines) if line.finished_good_id == target.id), None)
    if own is None:
        added = ShipmentLine(
            id=line_id, finished_good_id=target.id, project=target.project, item_index=target.item_index,
            article=target.article, name=target.name, requested=share.quantity, picked=share.quantity, unit=target.unit,
            grn=lot.grn, lots=(lot,),
        )
        lines.insert(emptied + 1 if emptied is not None else len(lines), added)
    else:
        held = lines[own]
        lines[own] = replace(
            held, requested=held.requested + max(share.quantity - held.shortage, ZERO), picked=held.picked + share.quantity,
            lots=(*held.lots, lot), grn=held.grn or lot.grn)
    kept = tuple(line for line in lines
                 if line.finished_good_id != source.id or line.requested > 0 or line.picked > 0)
    return replace(
        shipment, lines=kept, version=shipment.version + 1,
        boxes=corrected_boxes(shipment.boxes, dict(share.boxes), source.item_index, target.item_index))


# ── Счётчики и журнал ───────────────────────────────────────────────────────────────────────────────────────────


def moved_counters(good: FinishedGood, allocation: Allocation, sign: int) -> FinishedGood:
    """Счётчики КБ со штуками исправления (`sign` = 1 — пришли, −1 — ушли); версия новая. Порядок «принято ≥ упаковано ≥
    отгружено ≥ до ERP» держит и CHECK базы — здесь отказ словами."""
    moved = replace(
        good, accepted=good.accepted + sign * allocation.total, shipped=good.shipped + sign * allocation.packed,
        sent=good.sent + sign * allocation.gone, version=good.version + 1)
    if not (moved.accepted >= moved.shipped >= moved.sent >= moved.before_erp >= 0
            and moved.accepted >= moved.before_erp + moved.transferred):
        raise CorrectionRefused(
            f"{good.project} {good.item_index}: принято {plain(good.accepted)}, упаковано {plain(good.shipped)}, отгружено "
            f"{plain(good.sent)} — столько штук отсюда убрать нельзя, учёт перестал бы сходиться")
    return moved


def correction_moves(
    correction_id: UUID, *, source: FinishedGood, target: FinishedGood, project_key: str, allocation: Allocation,
    actor: str, actor_id: UUID, now: datetime, reason: str, undo: bool = False,
) -> tuple[GoodMove, ...]:
    """Ходы журнала ГП: у КБ, которая теряет штуки, — назад по состояниям до «в производстве», у КБ, которая получает, —
    вперёд до того же состояния; по отправкам — отдельными ходами с её id. Отмена (`undo`) — то же в обратную сторону.
    Прежние ходы не переписываются. Id выводятся из id исправления: второй раз те же ходы база не примет."""
    losing, gaining = (target, source) if undo else (source, target)
    stage = "undo" if undo else "apply"
    produced, accepted, packed, shipped = (
        GoodsState.PRODUCTION, GoodsState.ACCEPTED, GoodsState.PACKED, GoodsState.SHIPPED)

    def move(good: FinishedGood, before: GoodsState, after: GoodsState, quantity: Decimal, shipment_id: UUID | None) -> GoodMove:
        return GoodMove(
            id=uuid5(correction_id, f"{stage}:{good.id}:{before.value}:{after.value}:{shipment_id or '-'}"),
            finished_good_id=good.id, project_key=project_key, item_index=good.item_index, kind=MoveKind.REASSIGN,
            quantity=quantity, from_state=before, to_state=after, actor=actor, occurred_at=now, shipment_id=shipment_id,
            actor_id=actor_id, reason=reason)

    moves = []
    for share in allocation.shipments:
        if share.gone:
            moves.append(move(losing, shipped, packed, share.quantity, share.shipment_id))
        moves.append(move(losing, packed, accepted, share.quantity, share.shipment_id))
    moves.append(move(losing, accepted, produced, allocation.total, None))
    moves.append(move(gaining, produced, accepted, allocation.total, None))
    for share in allocation.shipments:
        moves.append(move(gaining, accepted, packed, share.quantity, share.shipment_id))
        if share.gone:
            moves.append(move(gaining, packed, shipped, share.quantity, share.shipment_id))
    return tuple(moves)


def moved_limits(
    *, source: Decimal | None, target: Decimal | None, moved: Decimal, source_consumed: Decimal, target_consumed: Decimal,
) -> tuple[Decimal | None, Decimal | None]:
    """Лимиты упаковки КБ (0169, считают и отгруженное) после перехода `moved` упакованных штук: у источника меньше, у
    получателя больше на столько же — сколько ещё можно упаковать, у обеих прежнее. `*_consumed` — упаковано после
    исправления: ниже него лимит не опускается. Строки лимита нет (None) — не заводится: без неё лимит и есть
    упакованное."""
    after_source = None if source is None else min(source, max(source - moved, source_consumed))
    after_target = None if target is None else max(target + moved, target_consumed)
    return after_source, after_target


# ── Как это видно в окне отправки ───────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class CorrectionNote:
    """Запись «исправлено: КБ7 → КБ5, 58 шт, причина» — у отправки и у актов: кто, когда, почему и отменено ли."""

    id: UUID
    version: int
    from_item: str
    to_item: str
    from_grn: str
    to_grn: str
    # Штук в этой отправке и всего по исправлению.
    quantity: Decimal
    total: Decimal
    unit: str
    reason: str
    actor: str
    created_at: datetime
    undone_at: datetime | None = None
    undone_by: str = ""
    undo_reason: str = ""

    @property
    def text(self) -> str:
        return f"{self.from_item} → {self.to_item}, {plain(self.quantity)} {self.unit}"
