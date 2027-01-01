"""«Ждёт поставки» доски: чего не хватает набираемым КБ — одним списком по всем проектам (владелец 29.12.2026).

Не хватает строке = её остаток минус то, что ей даст склад. Склад — тот же, что у «найдено» и «Взять» (`pick_found`,
`pick_items`): точная выдаваемая партия в единице строки, из неё — ДОСТУПНО, «Со склада» проекта и резерв техкарты своей
КБ. «Похожее», другой цвет и другая единица строку не закрывают. Позиция, которую просто ещё не набрали, но она лежит,
в список не попадает.

Разница с окном проекта одна: там каждый проект считается так, будто он на складе один, а здесь склад раздаётся ОДИН раз
на все проекты — по сроку заявки (просроченные первыми; срок один — раньше созданная). Иначе 200 шт на складе «хватало» бы
двум проектам, которым нужно по 200, и список промолчал бы.

Раздача (`serve`): строка получает своё («Со склада», резерв техкарты) и общее свободное так, чтобы ранним по сроку досталось
всё, что возможно, а всего не хватало как можно меньше. Заявка не занимает общее, пока рядом лежит её собственный резерв, и
не держит партию, которую может заменить другой, если без неё не обойтись следующей. Чужой резерв не достаётся никому.

Строка с отметкой «нет на складе» ждёт весь остаток, что бы ни говорил остаток в ERP: кладовщик смотрел на полку. Так же её
считает карточка («Не хватает»). «Есть, не заведено» — не нехватка.

Только чтение: заявки, партии и резервы — по одному чтению на всё, ничего не хранится."""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from app.modules.procurement.domain import project_key
from app.modules.warehouse.domain import StockLot
from app.shared.article_match import compact, fold
from app.shared.colours import colour_text, is_colour, text_colours
from app.shared.project_identity import ProjectIdentityConflict, project_aliases
from app.shared.units import unit_key

from .application import UnitOfWork, kit_lot_refusal
from .domain import FulfillmentLine, FulfillmentRequest, FulfillmentStatus, item_index_key, kb_of, project_of
from .pick_found import _Holders, _Matches
from .pick_items import _exact_lots
from .pick_relation import _spelling

ZERO = Decimal("0")


@dataclass(frozen=True)
class Lacking:
    """Чего и сколько ждёт одна строка заявки."""

    request_id: UUID
    line_id: UUID
    item: str  # ключ строки общего списка: у одной детали он один во всех заявках (`item_of`)
    article: str
    name: str
    colour: str  # цвет, который называет строка: у проводов всех цветов один артикул
    unit: str
    quantity: Decimal


def being_picked(request: FulfillmentRequest) -> bool:
    """Заявке есть чего ждать: она стоит в «Набирается» или «Ждёт поставки» — или выдана частично, а строки ещё открыты
    («Ещё не набрано» на карточке в «К выдаче»). Правило доски (`columnOf`, `waitsAfterPortions` в
    `fulfillmentBoardModel.ts`), случаи обеих сторон — `frontend/src/fulfillmentColumn.cases.json`. «Не начата» — нет: к ней
    ещё не подходили, и ждать поставку ей рано."""
    opened = request.open_lines()
    if request.status is FulfillmentStatus.PARTLY_ISSUED:
        return bool(opened)
    if request.status is FulfillmentStatus.UNDERFILLED:
        return True
    if request.status is not FulfillmentStatus.NEW:
        return False
    return any(line.lot is not None or line.off_book for line in request.lines) or bool(opened) and all(
        line.absent for line in opened)


_SQUARE = re.compile(r"(?<![a-zа-я])mm(?:\s?\^\s?2|\s?²|2(?!\d))")  # «мм2», «мм²», «мм^2» после `fold`
_SIZE = re.compile(r"(?<=\d)\s?[x×]\s?(?=\d)")
_ZEROS = re.compile(r"(\d+)\.(\d*?)0+(?!\d)")
_DASH = re.compile("[\u2010-\u2015\u2212]")
_UNIT_OF_ARTICLE = re.compile(r"\0 (?:mm²|mm|m|шt)(?!\S)")  # единица сразу за артикулом: «ПВАМ 0,5 мм²»


def _written(text: object) -> str:
    """Одно написание: регистр, ё и двойники букв, пробелы и тире, запятая — точка, «0,50» — «0.5», «мм2» — «мм²», «×» и
    русская «х» — «x». «м» и «мм», «4x4» и «4» остаются разными."""
    folded = re.sub(r"(?<=\d)(?=mm)", " ", _DASH.sub("-", fold(text)).replace("мм", "mm"))
    folded = _ZEROS.sub(lambda found: f"{found[1]}.{found[2]}" if found[2] else found[1], _SIZE.sub("x", _SQUARE.sub("mm²", folded)))
    return " ".join(re.sub(r"[.;](?!\d)", " ", folded).split())


def _without_colour(text: object, colours: frozenset[str]) -> str:
    """Без слов, которые называют только цвет строки: он и так часть ключа. Цветов несколько — слова остаются: какой из них
    где, ключ не помнит. «сер.» — ещё и «серия», остаётся."""
    return re.sub(r"[^\s,;]+", lambda word: "" if len(colours) == 1 and is_colour(word[0]) and text_colours(word[0]) == colours
                  and fold(word[0]).strip(".") != fold("сер") else word[0], str(text or ""))


def _article_in_name(article: str) -> re.Pattern[str] | None:
    """Весь артикул отдельным словом; пробелы и дефисы внутри него — как угодно («НВ-4 0,5» = «НВ4 0.5»)."""
    parts = re.findall(r"[a-zа-я]+|\d+(?:\.\d+)?|[^\s\-]", article)
    if not compact(article):
        return None
    pattern = re.escape(parts[0])
    for before, part in zip(parts, parts[1:]):
        pattern += (r"[\s\-]+" if before[-1].isdigit() and part[0].isdigit() else r"[\s\-]*") + re.escape(part)
    return re.compile(rf"(?<!\S){pattern}(?!\S)")


def rest_of_name(line: FulfillmentLine) -> str:
    """Что наименование говорит сверх артикула и цвета: «ПВАМ 0,50 / Провод ПВАМ 0,5 мм² красный» → «провод», «DIN912 / Винт
    M3x10» → «винт m3x10». Единица уходит только вместе с артикулом, за которым стоит: «5 м» и «5 мм» — разное."""
    colours = text_colours(line.article, line.name)
    name = _written(_without_colour(line.name, colours))
    article = _article_in_name(_written(_without_colour(line.article, colours)))
    if article is not None:
        name = _UNIT_OF_ARTICLE.sub("\0", article.sub("\0", name)).replace("\0", " ")
    return " ".join(name.split())


def item_of(line: FulfillmentLine) -> str:
    """Одна деталь — одна строка списка, правило одно на всё: равны артикул, единица, цвет и остаток наименования
    (`rest_of_name`). Лишняя строка в списке заметна, а сложенные разные детали — нет, поэтому догадок здесь нет: разные
    слова — разные строки («XHP-4 / Корпус XHP-4» и «XHP-4 / Корпус JST» — две)."""
    code = _spelling(_written(line.article)) if compact(line.article) else ""
    return "|".join((code, rest_of_name(line), unit_key(line.unit), colour_text(text_colours(line.article, line.name))))


def _by_deadline(request: FulfillmentRequest) -> tuple:
    return request.deadline is None, request.deadline or date.max, request.created_at, request.number


def shortage(uow: UnitOfWork, on_date: date) -> list[Lacking]:
    """Недостающее каждой строки набираемых заявок, заявки по сроку."""
    requests = sorted((request for request in uow.fulfillment.open_requests() if being_picked(request)), key=_by_deadline)
    if not requests:
        return []
    lots = list(uow.warehouse.filtered(include_zero=False))
    # Чьё давальческое, решает история имён проектов: одно чтение на все пары «партия × проект».
    aliases, unclear = None, False
    if any(lot.grn_category == "CSM" for lot in lots):
        try:
            aliases = project_aliases(uow.session)
        except ProjectIdentityConflict:
            unclear = True

    def issuable(lot: StockLot, project: str) -> bool:
        if unclear and lot.grn_category == "CSM":
            return False
        return kit_lot_refusal(lot, project, uow, on_date, aliases) is None

    return lacking(requests, lots, _Holders(uow, lots), issuable)


Pool = tuple  # ("kit", партия, проект, КБ) · ("cover", партия, проект) · ("free", партия)


def lacking(requests: Iterable[FulfillmentRequest], lots: list[StockLot], holders: _Holders, issuable) -> list[Lacking]:
    """Чего не хватает строкам `requests` (в их порядке) после раздачи склада. `issuable(lot, project)` — партия выдаётся
    этому проекту."""
    matches = _Matches([lot for lot in lots if lot.balance > 0])
    left: dict[Pool, Decimal] = {("free", lot.id): max(lot.available, ZERO) for lot in lots}
    left |= {("cover", *key): amount for key, amount in holders.covers.items()}
    left |= {("kit", *key): amount for key, amount in holders.kit.items()}
    allowed: dict[tuple[UUID, str], bool] = {}
    opened: list[tuple[FulfillmentRequest, FulfillmentLine, Decimal]] = []
    wants: list[tuple[Decimal, list[Pool]]] = []
    for request in requests:
        project = project_of(request.purpose)
        key, kb = project_key(project), kb_of(request.purpose)
        kb_key = item_index_key(kb) if kb else ""

        def given(lot: StockLot) -> bool:
            if (lot.id, key) not in allowed:
                allowed[lot.id, key] = issuable(lot, project)
            return allowed[lot.id, key]

        for line in request.open_lines():
            need = line.requirement - line.reserved
            ids = [lot.id for lot in _exact_lots(matches, line, given)] if line.waiting and not line.absent else []
            opened.append((request, line, need))
            wants.append((need, [pool for pool in (
                *(("kit", lot_id, key, kb_key) for lot_id in ids if kb_key), *(("cover", lot_id, key) for lot_id in ids),
                *(("free", lot_id) for lot_id in ids)) if left.get(pool, ZERO) > 0]))
    return [Lacking(
        request_id=request.id, line_id=line.id, item=item_of(line), article=line.article, name=line.name,
        colour=colour_text(text_colours(line.article, line.name)), unit=line.unit, quantity=need - got,
    ) for (request, line, need), got in zip(opened, serve(wants, left)) if need > got]


def serve(wants: Sequence[tuple[Decimal, Sequence[Pool]]], capacity: Mapping[Pool, Decimal]) -> list[Decimal]:
    """Сколько получит каждый из `wants` (сколько нужно, откуда можно взять). Идут по порядку: каждый берёт всё, что можно, не
    отнимая у прежних ни штуки, — они разве что переходят на другую партию, если могут. Так ранним достаётся наибольшее, а
    всего роздано столько, сколько вообще возможно."""
    left = dict(capacity)
    taken: dict[Pool, dict[int, Decimal]] = {}
    result = []
    for index, (need, _pools) in enumerate(wants):
        got = ZERO
        while got < need and (found := _way(index, wants, left, taken)) is not None:
            end, via, came = found
            steps = []  # (откуда берёт, кто, что за это отдаёт — None у самого `index`)
            pool: Pool = end
            while True:
                who = via[pool]
                steps.append((pool, who, came.get(who)))
                if who == index:
                    break
                pool = came[who]
            amount = min(need - got, left[end], *(taken[back][who] for _pool, who, back in steps if back is not None))
            left[end] -= amount
            for pool, who, back in steps:
                taken.setdefault(pool, {})[who] = taken.get(pool, {}).get(who, ZERO) + amount
                if back is not None:
                    taken[back][who] -= amount
            got += amount
        result.append(got)
    return result


def _way(index: int, wants, left, taken) -> tuple[Pool, dict[Pool, int], dict[int, Pool]] | None:
    """Ближайшее свободное для `index`: своё — или занятое тем, кто может взять в другом месте (и так далее). → (где
    свободно, кто дошёл до каждого места, с какого места уйдёт каждый). None — больше взять неоткуда."""
    via: dict[Pool, int] = {}
    came: dict[int, Pool] = {}
    queue = deque([index])
    while queue:
        who = queue.popleft()
        for pool in wants[who][1]:
            if pool in via:
                continue
            via[pool] = who
            if left[pool] > 0:
                return pool, via, came
            for other, amount in taken.get(pool, {}).items():
                if amount > 0 and other != index and other not in came:
                    came[other] = pool
                    queue.append(other)
    return None
