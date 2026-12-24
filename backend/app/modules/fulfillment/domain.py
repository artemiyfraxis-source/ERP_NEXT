"""Pure rules for reserving and issuing a complete production kit."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from enum import Enum
import re
from typing import Iterable, Mapping, Sequence
from uuid import UUID, uuid4

from app.shared.units import unit_key


class FulfillmentValidationError(ValueError):
    """A fulfillment transition would break stock traceability."""


class DuplicateKitRequest(FulfillmentValidationError):
    """A КБ of a project already has a live kit request (any status but «Отменена»), or two of them would get the same
    lots: a second one would hold the same goods twice (prod 180К.11, 10.10.2026). The API answers 409."""


class FulfillmentStatus(str, Enum):
    NEW = "Новая"
    UNDERFILLED = "Недоукомплектован"
    COMPLETE = "Укомплектован"
    READY = "Готов к выдаче"
    # «Выдать на N шт» (owner 07.12.2026): part of the КБ's pieces went to the shop, the rest stays reserved/picked.
    PARTLY_ISSUED = "Выдана частично"
    ISSUED = "КБ Выдана"
    RETURNED = "КБ Возвращена"
    DONE = "Готово"
    CANCELLED = "Отменена"

    @property
    def word(self) -> str:
        """The one word a person sees for the state — the board's column, the window's chip, the archive and every
        message (warehouse walk 09.12.2026: «Закрыто» / «Готово» / «КБ Выдана» were one state). The stored value stays."""
        return _STATUS_WORDS[self]


_STATUS_WORDS = {
    FulfillmentStatus.NEW: "Не начата",
    FulfillmentStatus.UNDERFILLED: "Набирается",
    FulfillmentStatus.COMPLETE: "К выдаче",
    FulfillmentStatus.READY: "К выдаче",
    FulfillmentStatus.PARTLY_ISSUED: "К выдаче",
    FulfillmentStatus.ISSUED: "Закрыто",
    FulfillmentStatus.RETURNED: "Закрыто",
    FulfillmentStatus.DONE: "Закрыто",
    FulfillmentStatus.CANCELLED: "Отменена",
}


class FulfillmentKind(str, Enum):
    """The main kit request of a КБ (one live per project + КБ) or a «Довыдача» on top of an issued kit: the kit is
    issued exactly to the need, a shortage is handed out later as an extra request (owner, 10.10.2026)."""

    MAIN = "main"
    EXTRA = "extra"


# Statuses of a main kit after which «Довыдать» is offered: the kit (or a portion of it) went to the shop.
EXTRA_AFTER = frozenset({
    FulfillmentStatus.PARTLY_ISSUED, FulfillmentStatus.ISSUED, FulfillmentStatus.RETURNED, FulfillmentStatus.DONE,
})


class _KeepKb:
    def __repr__(self) -> str:
        return "KEEP_KB"


# `resized(kb_quantity=KEEP_KB)`: the КБ quantity stays as it is (a caller that does not know the run).
KEEP_KB = _KeepKb()

# «Вернуть на склад» (owner 08.12.2026: «мы выдали и всё» — a return is a rare action, not a stage) is taken from a kit
# closed by its issue and a partly issued one; the status never changes. A legacy «КБ Выдана» row keeps its old
# «Принять возврат» → «Завершить возврат» path: allowing both would return the same pieces twice.
RETURN_TO_STOCK_FROM = frozenset({FulfillmentStatus.DONE, FulfillmentStatus.PARTLY_ISSUED})

# Statuses a portion «выдать на N шт» is issued from (owner 07.12.2026): picked or still being picked, or partly out.
PORTION_FROM = frozenset({
    FulfillmentStatus.NEW, FulfillmentStatus.UNDERFILLED, FulfillmentStatus.COMPLETE, FulfillmentStatus.READY,
    FulfillmentStatus.PARTLY_ISSUED,
})

# Statuses of a main kit «Выдать набранное» takes (owner 17.11.2026): still being picked, part of it waits for stock.
PARTIAL_ISSUE_FROM = frozenset({FulfillmentStatus.NEW, FulfillmentStatus.UNDERFILLED})


# Statuses a main kit follows a new run of its КБ in (`resized`): still being picked, nothing handed out.
RESIZE_FROM = frozenset({FulfillmentStatus.NEW, FulfillmentStatus.UNDERFILLED, FulfillmentStatus.COMPLETE})


# Statuses «Маркировка» lines leave a kit in (`without_waiting`): nothing is handed out yet.
DROP_WAITING_FROM = RESIZE_FROM | {FulfillmentStatus.READY}


def item_line_key(article: str, name: str) -> tuple[str, str]:
    """A position of a kit request: article + name, trimmed, case-insensitive (the screen's «article|name» key)."""
    return str(article or "").strip().casefold(), str(name or "").strip().casefold()


@dataclass(frozen=True)
class ItemNeed:
    """What the kitset wants of one position of a КБ now: `need` in the composition's `unit`."""

    article: str
    name: str
    unit: str
    need: Decimal


@dataclass(frozen=True)
class PositionName:
    """One row of a КБ's composition around a person's edit: its КД article and the name before and after («Наименование»,
    else the article — as a kit request writes it). Every row of the КБ is given, also the ones a request never lists (no
    need, customer material, marker consumables): a name any row still has did not vanish."""

    article: str
    before: str
    after: str


def _names_by_article(positions: Iterable[tuple[str, str]]) -> dict[str, list[tuple[str, str]]]:
    found: dict[str, list[tuple[str, str]]] = {}
    for article, name in positions:
        key = item_line_key(article, name)
        if key not in found.setdefault(key[0], []):
            found[key[0]].append(key)
    return found


def renamed_positions(
    lines: Sequence[FulfillmentLine], composition: Iterable[tuple[str, str]],
) -> tuple[dict[tuple[str, str], tuple[str, str]], tuple[tuple[str, str], ...]]:
    """Positions of a request the composition knows under another name: ({the request's key: the composition's key},
    keys that cannot be told apart). `composition` — article and name of EVERY row of the КБ, whatever its need.

    A position is renamed only when exactly one name of its КД article vanished from the composition and exactly one
    appeared. More candidates on either side are never paired, by order or otherwise: a lot of the red wire must not end
    up under the name of the blue one. A name that vanished with nothing in its place is a removed row, not a rename."""
    rows = _names_by_article(composition)
    pairs: dict[tuple[str, str], tuple[str, str]] = {}
    unclear: list[tuple[str, str]] = []
    for article, have in _names_by_article((line.article, line.name) for line in lines).items():
        want = rows.get(article, [])
        lost = [key for key in have if key not in want]
        fresh = [key for key in want if key not in have]
        if not article or not lost or not fresh:
            continue
        if len(lost) == len(fresh) == 1:
            pairs[lost[0]] = fresh[0]
        else:
            unclear += lost
    return pairs, tuple(unclear)


@dataclass(frozen=True)
class RenamePlan:
    """What a composition rename does to one request: line id → its new name, and the positions (their names in the
    request) it cannot tell apart."""

    names: dict[UUID, str]
    unclear: tuple[str, ...] = ()


def _shown(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01")).normalize(), "f")


# «Отправить на выдачу» offers this place when the kit's site has none used before (owner, G1-T3 05.10.2026): the rack
# layout has no named handout zone, so it is a text place, editable on the screen.
DEFAULT_HANDOUT_PLACE = "Зона выдачи"


# What «Выдать набранное» appends to the main kit's НАЗНАЧЕНИЕ for its «Довыдача» (`remainder_of`).
EXTRA_SUFFIX = " · Довыдача:"


def project_of(purpose: str) -> str:
    """SUPPLYMAP issueProjectOf_: the project is the first part of НАЗНАЧЕНИЕ «728К.2 · КБ1 · …»; a manual request
    without « · » has no project → ''. A «Довыдача» has its main kit's project: the « · Довыдача: …» suffix is not a
    part (walkthrough 12.12: the top-up of the manual «708К.2 / КБ1» read as project «708К.2 / КБ1» and its window
    never opened). A project never holds «/» — it is a path segment of the kit window — so such a first part is no
    project either."""
    text = str(purpose or "")
    cut = text.find(EXTRA_SUFFIX)
    parts = (text if cut < 0 else text[:cut]).split(" · ")
    project = parts[0].strip() if len(parts) > 1 else ""
    return "" if "/" in project else project


_TITLE = re.compile(r"^(.+?)\s*(?:/|·|,)?\s*(КБ\s*-?\s*\d+)\b", re.IGNORECASE)


def kit_title(purpose: str, number: str) -> str:
    """How the board names a kit (`purposeTitle` in fulfillmentBoardModel.ts): «708К.2 · КБ1» from «708К.2 / КБ1» or
    «713К.4 · КБ1 · Жгут»; a bare «КБ1» — with the request number; anything else — НАЗНАЧЕНИЕ or the number."""
    text = str(purpose or "").strip()
    cut = text.find(EXTRA_SUFFIX)
    text = text if cut < 0 else text[:cut].strip()
    match = _TITLE.match(text)
    if match and match.group(1).strip():
        return f"{match.group(1).strip()} · {re.sub(r'[\s-]', '', match.group(2)).upper()}"
    if re.fullmatch(r"КБ\s*-?\s*\d+", text, re.IGNORECASE):
        return f"{number} · {re.sub(r'[\s-]', '', text).upper()}"
    return text or number


def plural(count: int, one: str, few: str, many: str) -> str:
    """«1 строка», «2 строки», «5 строк»."""
    tail, tens = abs(count) % 10, abs(count) % 100
    word = one if tail == 1 and tens != 11 else few if 2 <= tail <= 4 and not 12 <= tens <= 14 else many
    return f"{count} {word}"


_KB = re.compile(r"КБ\s*-?\s*(\d+)", re.IGNORECASE)


def kb_number(purpose: str) -> int | None:
    """The КБ of a kit from НАЗНАЧЕНИЕ «728К.2 · КБ1 · …» (also «… / КБ-1»): 1; no КБ in the text → None."""
    match = _KB.search(str(purpose or ""))
    return int(match.group(1)) if match else None


def kb_of(purpose: str) -> str:
    """«КБ1» — the item index a kit's reserves are keyed by; '' when НАЗНАЧЕНИЕ names no КБ."""
    number = kb_number(purpose)
    return f"КБ{number}" if number is not None else ""


def item_index_key(value: str | None) -> str:
    """«кб 1», «КБ-1», «КБ1» → «КБ1»: how two item indexes compare."""
    number = kb_number(str(value or ""))
    return f"КБ{number}" if number is not None else re.sub(r"[\s\-]+", "", str(value or "")).upper()


def kb_quantity_of(run: object) -> int | None:
    """The КБ quantity a kit is portioned by: the kitset run when it is a whole number ≥ 1, else None (no portions)."""
    try:
        value = Decimal(str(run if run is not None else ""))
    except InvalidOperation:
        return None
    if not value.is_finite() or value < 1 or value != value.to_integral_value():
        return None
    return int(value)


# Counting units of a portion (mirrors techcards PIECE_UNITS — no cross-module import): no half pieces.
_PIECE_UNITS = frozenset({"шт"})


def _unit_key(unit: str | None) -> str:
    """The shared spelling key (`app.shared.units`): «шт» ≡ «Шт.», «м» ≡ «m» ≡ «пог. м», «уп» ≡ «упак»."""
    return unit_key(unit)


# НЕДОБОР / the run-change answer when a position's unit differs from the kitset's (review of #1297).
MANUAL_UNIT_NOTE = "отличается от спецификации"


def unit_differs_note(name: str, line_units: str, spec_unit: str) -> str:
    """«Компаунд: единица позиции (кг, шт) отличается от спецификации (шт) — пересчитайте количество сами»."""
    return f"{name}: единица позиции ({line_units}) {MANUAL_UNIT_NOTE} ({spec_unit}) — пересчитайте количество сами"
UNIT_FIX_HINT = ("единица заявки неверна → «Исправить единицу позиции»; "
                 "единица партии неверна → карточка партии на Складе")



def _note_without(note: str | None, names: set[str]) -> str | None:
    """A written НЕДОБОР without the parts about `names` («<имя>: …», «<имя> (ГРН): …»); the other parts stay as written.
    None — nothing is left of it: НЕДОБОР is read from the lines again. `UNIT_FIX_HINT` holds a «; » of its own."""
    if note is None:
        return None
    parts = [part.replace("\0", UNIT_FIX_HINT) for part in note.replace(UNIT_FIX_HINT, "\0").split("; ")]
    kept = [part for part in parts if not any(part.startswith((f"{name}:", f"{name} (")) for name in names)]
    return note if len(kept) == len(parts) else "; ".join(kept) or None

def _note_renamed(note: str | None, names: Mapping[str, str]) -> str | None:
    """A written НЕДОБОР with the parts about a renamed position («<имя>: …», «<имя> (ГРН): …») under its new name."""
    if note is None or not names:
        return note
    parts = []
    for part in note.replace(UNIT_FIX_HINT, "\0").split("; "):
        old = next((name for name in sorted(names, key=len, reverse=True)
                    if part.startswith((f"{name}:", f"{name} ("))), None)
        parts.append((part if old is None else names[old] + part[len(old):]).replace("\0", UNIT_FIX_HINT))
    return "; ".join(parts)


def unit_mismatch(lot_unit: str | None, need_unit: str | None) -> str:
    """Why a lot cannot cover a need: both have a unit and they differ (spellings folded) → the refusal text, else "".
    A lot never changes the unit of a need (owner's walk 09.12: wire in «шт» turned a «24 м» need into «24 шт»); the text
    names both ways out (review of #1297) — which side is wrong only the storekeeper knows."""
    lot_key, need_key = _unit_key(lot_unit), _unit_key(need_unit)
    if lot_key and need_key and lot_key != need_key:
        return f"Партия в {str(lot_unit).strip()}, потребность в {str(need_unit).strip()}: {UNIT_FIX_HINT}"
    return ""


def portion_group_key(line: FulfillmentLine) -> tuple[str, str, str]:
    """A position of a portion: article + name + unit, folded. The lot splits of one position are one group, so the
    per-piece norm is the position's, never a lot line's (per-line rounding would over-issue)."""
    return (*item_line_key(line.article, line.name), _unit_key(line.unit))


def _portion_step(unit_key: str, total: Decimal) -> Decimal:
    """шт → 1, anything else 0.01; the finer precision of the position's total when it has more decimals."""
    base = Decimal("1") if unit_key in _PIECE_UNITS else Decimal("0.01")
    exponent = total.normalize().as_tuple().exponent
    if isinstance(exponent, int) and exponent < base.as_tuple().exponent:
        return Decimal("1").scaleb(exponent)
    return base


def portion_target(total: Decimal, pieces: int, kb_quantity: int, step: Decimal) -> Decimal:
    """How much of a position `pieces` of `kb_quantity` take: total × pieces ÷ КБ, rounded UP to `step` and never above
    the total (cumulative, so the last portion takes exactly the remainder). Integer arithmetic — no float drift."""
    units = int((total / step).to_integral_value())
    wanted = -((-units * pieces) // kb_quantity)
    return step * min(units, max(wanted, 0))


def over_report_pieces(delivered: int, pieces_issued: int, pieces_waived: int) -> int:
    """«Сдано больше, чем выдано» still to confirm: pieces the shop handed in beyond those issued AND those already
    confirmed (`pieces_waived`) — the one definition the list, the API and the confirmation share. Never negative."""
    return max(int(delivered) - int(pieces_issued) - int(pieces_waived), 0)


def _natural(value: str) -> tuple:
    """«FRX.26.0000010» after «FRX.26.0000009» (the order lots are taken in, as `application._natural_key`)."""
    return tuple(
        (0, int(part), "") if part.isdigit() else (1, 0, part.casefold())
        for part in re.split(r"(\d+)", str(value or "")) if part
    )


def _lot_order(line: FulfillmentLine) -> tuple:
    return (_natural(line.lot.grn), _natural(line.lot.package)) if line.lot else ((), ())


def _positive(value: Decimal, label: str) -> Decimal:
    normalized = Decimal(value)
    if not normalized.is_finite() or normalized <= 0:
        raise FulfillmentValidationError(f"{label} должно быть положительным числом")
    return normalized


def _nonnegative(value: Decimal, label: str) -> Decimal:
    normalized = Decimal(value)
    if not normalized.is_finite() or normalized < 0:
        raise FulfillmentValidationError(f"{label} не может быть отрицательным")
    return normalized


@dataclass(frozen=True)
class LotSnapshot:
    lot_id: UUID
    warehouse: str
    grn: str
    package: str
    storage_location: str

    def __post_init__(self) -> None:
        if not str(self.warehouse).strip() or not str(self.grn).strip():
            raise FulfillmentValidationError("Для резерва обязательны склад и ГРН")


@dataclass(frozen=True)
class FulfillmentLine:
    id: UUID
    requirement_id: UUID
    article: str
    name: str
    unit: str
    requirement: Decimal
    reserved: Decimal = Decimal("0")
    issued: Decimal = Decimal("0")
    lot: LotSnapshot | None = None
    returned_good: Decimal = Decimal("0")
    defective_returned: Decimal = Decimal("0")
    defective_missing: Decimal = Decimal("0")
    # «есть, но не заведено» (owner 05.10.2026): the goods are on the shelf but on no lot — the position passes
    # without a lot, no reserve, no stock movement and no СПИСАНИЕ row at issue.
    off_book: bool = False
    # «нет на складе» (owner 12.10.2026): the storekeeper confirmed the part is physically absent — the line is a
    # shortage, it keeps waiting for a delivery and the project's «Снабжение» stops counting book stock for it. Who and
    # when; never together with «есть, но не заведено», a lot, a reserve or an issue (CHECK in migration 0106).
    absent_at: datetime | None = None
    absent_by: str = ""

    @classmethod
    def create(
        cls,
        *,
        article: str,
        name: str,
        unit: str,
        requirement: Decimal,
    ) -> FulfillmentLine:
        line_id = uuid4()
        if not str(name).strip() or not str(unit).strip():
            raise FulfillmentValidationError("Наименование и единица позиции обязательны")
        return cls(
            id=line_id,
            requirement_id=line_id,
            article=str(article or "").strip(),
            name=str(name).strip(),
            unit=str(unit).strip(),
            requirement=_positive(requirement, "Потребность"),
        )

    @property
    def covered(self) -> bool:
        if self.issued != 0:
            return False
        if self.off_book:
            return self.lot is None and self.reserved == 0
        return bool(self.lot and self.reserved == self.requirement)

    @property
    def waiting(self) -> bool:
        """No lot, no «есть, но не заведено», nothing issued: the position still waits for stock (a line marked «нет
        на складе» waits too — an arrival or a bulk ГРН binds it like any waiting line)."""
        return self.lot is None and not self.off_book and self.reserved == 0 and self.issued == 0

    @property
    def absent(self) -> bool:
        """«нет на складе»: the storekeeper confirmed the part is not on the shelf."""
        return self.absent_at is not None

    def bind(
        self,
        lot: LotSnapshot,
        quantity: Decimal,
        unit: str | None = None,
    ) -> tuple[FulfillmentLine, FulfillmentLine | None]:
        if self.issued > 0:
            raise FulfillmentValidationError("Выданную позицию нельзя перепривязать")
        if self.off_book:
            raise FulfillmentValidationError(
                "Позиция отмечена «есть, но не заведено» — сначала сними отметку"
            )
        if self.lot is not None or self.reserved > 0:
            raise FulfillmentValidationError("Сначала снимите прежнюю привязку партии")
        amount = _positive(quantity, "Резерв")
        if amount > self.requirement:
            raise FulfillmentValidationError("Резерв не может превышать потребность")
        # The need keeps its own unit: a lot in another unit is refused (owner's walk 09.12 — SUPPLYMAP issueAttachLot_
        # copied the lot's ЕД.ИЗМ onto the line and turned «24 м» into «24 шт»). A lot found for a line marked «нет на
        # складе» (a delivery came): the bound part loses the mark, the rest keeps it.
        refused = unit_mismatch(unit, self.unit)
        if refused:
            raise FulfillmentValidationError(f"«{self.name or self.article}»: {refused}")
        # A need without a unit takes the lot's (filling, not rewriting — review of #1297).
        bound = replace(self, requirement=amount, reserved=amount, lot=lot, absent_at=None, absent_by="",
                        unit=self.unit if self.unit.strip() else str(unit or "").strip())
        remainder = None
        if amount < self.requirement:
            remainder = replace(
                self,
                id=uuid4(),
                requirement=self.requirement - amount,
                reserved=Decimal("0"),
                lot=None,
            )
        return bound, remainder

    def clear_binding(self) -> FulfillmentLine:
        if self.issued > 0:
            raise FulfillmentValidationError("Выданную позицию нельзя перепривязать")
        return replace(self, reserved=Decimal("0"), lot=None)

    def mark_off_book(self) -> FulfillmentLine:
        if self.issued > 0:
            raise FulfillmentValidationError("Выданную позицию нельзя менять")
        if self.off_book:
            raise FulfillmentValidationError("Позиция уже отмечена «есть, но не заведено»")
        if self.lot is not None or self.reserved > 0:
            raise FulfillmentValidationError("У позиции выбрана партия — сначала сними её")
        return replace(self, off_book=True, absent_at=None, absent_by="")  # the part is there after all

    def mark_off_book_part(self, quantity: Decimal) -> tuple[FulfillmentLine, FulfillmentLine | None]:
        """«есть, но не заведено» on only `quantity` of the line (owner 14.10.2026: «вводить кол-во, сколько есть»).
        Splits like a short lot (`bind`): the marked part is off_book, the remainder keeps waiting (a shortage — it
        keeps «нет на складе» if the line had it). → (marked, remainder or None)."""
        marked = self.mark_off_book()
        amount = _positive(quantity, "Количество «есть, не заведено»")
        if amount > self.requirement:
            raise FulfillmentValidationError("Количество «есть, не заведено» больше потребности позиции")
        if amount == self.requirement:
            return marked, None
        return replace(marked, requirement=amount), replace(self, id=uuid4(), requirement=self.requirement - amount)

    def clear_off_book(self) -> FulfillmentLine:
        if self.issued > 0:
            raise FulfillmentValidationError("Выданную позицию нельзя менять")
        if not self.off_book:
            raise FulfillmentValidationError("Позиция не отмечена «есть, но не заведено»")
        return replace(self, off_book=False)

    def mark_absent(self, by: str, at: datetime) -> FulfillmentLine:
        """«нет на складе» on a line without a lot; it replaces «есть, но не заведено» (one of the two, never both)."""
        if self.issued > 0:
            raise FulfillmentValidationError("Выданную позицию нельзя менять")
        if self.absent:
            raise FulfillmentValidationError("Позиция уже отмечена «нет на складе»")
        if self.lot is not None or self.reserved > 0:
            raise FulfillmentValidationError("У позиции выбрана партия — сначала сними её")
        who = str(by or "").strip()
        if not who:
            raise FulfillmentValidationError("Не указано, кто отметил «нет на складе»")
        return replace(self, off_book=False, absent_at=at, absent_by=who)

    def clear_absent(self) -> FulfillmentLine:
        if self.issued > 0:
            raise FulfillmentValidationError("Выданную позицию нельзя менять")
        if not self.absent:
            raise FulfillmentValidationError("Позиция не отмечена «нет на складе»")
        return replace(self, absent_at=None, absent_by="")

    def mark_issued(self) -> FulfillmentLine:
        if not self.covered:
            raise FulfillmentValidationError("Нельзя выдать неполностью зарезервированную позицию")
        if self.off_book:  # handed over from the shelf as it is: the whole need, nothing reserved
            return replace(self, issued=self.requirement, reserved=Decimal("0"))
        return replace(self, issued=self.reserved, reserved=Decimal("0"))

    def issue_part(self, quantity: Decimal) -> tuple[FulfillmentLine, FulfillmentLine | None]:
        """A portion takes `quantity` of a covered line: the issued part becomes its own line (a new id, the same lot,
        nothing reserved), the rest keeps the line's id with its reserve less that much — reserved and issued never
        share a line. The whole line → the line itself is issued (keeps its id). → (issued, remainder or None)."""
        if not self.covered:
            raise FulfillmentValidationError(f"«{self.name}»: выдать можно только набранную позицию")
        amount = _positive(quantity, "Количество выдачи")
        if amount > self.requirement:
            raise FulfillmentValidationError(f"«{self.name}»: выдача больше набранного")
        if amount == self.requirement:
            return self.mark_issued(), None
        issued = replace(self, id=uuid4(), requirement=amount, reserved=Decimal("0"), issued=amount)
        rest = replace(
            self, requirement=self.requirement - amount,
            reserved=Decimal("0") if self.off_book else self.reserved - amount,
        )
        return issued, rest

    def settle_return(
        self,
        returned_good: Decimal,
        defective_returned: Decimal,
        defective_missing: Decimal,
    ) -> FulfillmentLine:
        if self.issued <= 0:
            raise FulfillmentValidationError("Невыданную позицию нельзя принимать обратно")
        if self.off_book and Decimal(returned_good) > 0:
            raise FulfillmentValidationError(
                f"«{self.name}» выдана как «есть, не заведено» — без партии годное на склад не вернуть; "
                "заведи приход отдельно"
            )
        good = _nonnegative(returned_good, "Возвращённое количество")
        defect_back = _nonnegative(defective_returned, "Возвращённый брак")
        defect_missing = _nonnegative(defective_missing, "Невозвращённый брак")
        if good + defect_back + defect_missing > self.issued:
            raise FulfillmentValidationError(
                "Возврат и брак не могут превышать выданное количество"
            )
        return replace(
            self,
            returned_good=good,
            defective_returned=defect_back,
            defective_missing=defect_missing,
        )

    def add_return(
        self,
        returned_good: Decimal,
        defective_returned: Decimal,
        defective_missing: Decimal,
    ) -> FulfillmentLine:
        """«Вернуть на склад» of this issued line: the entered quantities ADD to the ones recorded before (one step per
        return, several returns add up); good + defect back + defect missing never exceed the issued quantity
        (CHECK ck_fulfillment_lines_settled). All zero → the line as it is."""
        if self.issued <= 0:
            raise FulfillmentValidationError(f"«{self.name}» не выдавалась — возвращать нечего")
        good = _nonnegative(returned_good, "Возвращённое количество")
        defect_back = _nonnegative(defective_returned, "Возвращённый брак")
        defect_missing = _nonnegative(defective_missing, "Невозвращённый брак")
        if self.off_book and good > 0:
            raise FulfillmentValidationError(
                f"«{self.name}» выдана как «есть, не заведено» — без партии годное на склад не вернуть; "
                "заведи приход отдельно"
            )
        if good + defect_back + defect_missing == 0:
            return self
        settled = self.returned_good + self.defective_returned + self.defective_missing
        if settled + good + defect_back + defect_missing > self.issued:
            raise FulfillmentValidationError(
                f"«{self.name}»: выдано {_shown(self.issued)}, уже возвращено и списано в брак {_shown(settled)} — "
                f"вернуть ещё {_shown(good + defect_back + defect_missing)} нельзя"
            )
        return replace(
            self,
            returned_good=self.returned_good + good,
            defective_returned=self.defective_returned + defect_back,
            defective_missing=self.defective_missing + defect_missing,
        )

    @property
    def consumed(self) -> Decimal:
        return self.issued - self.returned_good - self.defective_returned - self.defective_missing


@dataclass(frozen=True)
class PortionTake:
    """What one portion takes from one covered line: `line` as it was, `quantity` of it. `issued_line_id` — the line
    that holds the issued part afterwards (set by `issue_portion`; a preview leaves it None)."""

    line: FulfillmentLine
    quantity: Decimal
    issued_line_id: UUID | None = None


@dataclass(frozen=True)
class ReleasedReserve:
    """Over-report confirmation cut `quantity` off a reserved lot line: the lot's РЕЗЕРВ goes down by that much."""

    line: FulfillmentLine
    quantity: Decimal


@dataclass(frozen=True)
class OverReportCut:
    """What confirming an over-report took off the kit: lot reserves released (newest ГРН first), the waiting need and
    the «есть, но не заведено» need dropped (no stock moves for those two)."""

    released: tuple[ReleasedReserve, ...]
    waiting: Decimal
    off_book: Decimal


class HandoutKind(str, Enum):
    """How a handout went (migration 0249): the whole main kit, «Выдать набранное», a portion «выдать на N шт», or a
    «Довыдача» handed out."""

    WHOLE = "whole"
    PICKED = "picked"
    PORTION = "portion"
    EXTRA = "extra"


RECEIVER_NAME_MAX = 255


@dataclass(frozen=True)
class Receiver:
    """«Получил» (owner 08.12.2026): who took the handout — the name always, the staff id when picked from the staff
    list (no FK: identity is another module)."""

    name: str
    staff_id: UUID | None = None

    @classmethod
    def of(cls, name: str | None, staff_id: UUID | None = None) -> Receiver:
        cleaned = re.sub(r"\s+", " ", str(name or "")).strip()
        if not cleaned:
            raise FulfillmentValidationError("Укажи, кто получил комплект")
        if len(cleaned) > RECEIVER_NAME_MAX:
            raise FulfillmentValidationError(f"Имя получателя — не длиннее {RECEIVER_NAME_MAX} символов")
        return cls(name=cleaned, staff_id=staff_id)


@dataclass(frozen=True)
class Handout:
    """One handout of a request (migration 0249): its number within the request, kind, pieces of a portion, when and by
    whom it was issued and who received it. Append-only: written once with the issue, never changed."""

    id: UUID
    seq: int
    kind: HandoutKind
    pieces: int | None
    issued_at: datetime
    issued_by: str
    receiver: Receiver

    def __post_init__(self) -> None:
        if self.seq < 1:
            raise FulfillmentValidationError("Номер выдачи — от 1")
        portion = HandoutKind(self.kind) is HandoutKind.PORTION
        if portion != (self.pieces is not None) or (portion and self.pieces < 1):
            raise FulfillmentValidationError("Количество штук указывают только у выдачи частью, и оно от 1")
        if not str(self.receiver.name).strip():
            raise FulfillmentValidationError("Укажи, кто получил комплект")


@dataclass(frozen=True)
class _PortionGroup:
    key: tuple[str, str, str]
    lines: tuple[FulfillmentLine, ...]
    total: Decimal
    issued: Decimal
    covered: Decimal
    step: Decimal


@dataclass(frozen=True)
class RemainderClosed:
    """«Закрыть остаток»: the КБ was `kb_quantity` pieces before; `by` closed it at `at` for `reason`."""

    kb_quantity: int
    by: str
    at: datetime
    reason: str


REMAINDER_REASON_LIMIT = 500


@dataclass(frozen=True)
class FulfillmentRequest:
    id: UUID
    number: str
    source_idempotency_key: str
    source_fingerprint: str
    version: int
    created_at: datetime
    requester: str
    purpose: str
    deadline: date | None
    status: FulfillmentStatus
    lines: tuple[FulfillmentLine, ...]
    handout_location: str | None = None
    return_location: str | None = None
    # НЕДОБОР written when the request is created (issueCreateTasks_ `shortfall`: shortNote of the form plus what the
    # picked lots did not give). None — nothing was written: the header shows issueShortText_ of the lines. The first
    # lot bound or removed rewrites it from the lines (issueHeadSync_), so both operations reset it to None.
    shortfall_note: str | None = None
    # ЗАЯВИТЕЛЬ as a user: «готова к получению» goes to this id; None = the name matched nobody.
    requester_id: UUID | None = None
    # FF-4 (SUPPLYMAP ISSUE_SHEET В РАБОТУ / НАБРАНА / ВЫДАНА / ВОЗВРАЩЕНА / ЗАКРЫТА): the first time the request
    # reached the stage; set once by `stamped`, never moved back (issueStatusSweep_ writes only an empty cell).
    at_work: datetime | None = None
    at_picked: datetime | None = None
    at_issued: datetime | None = None
    at_returned: datetime | None = None
    at_closed: datetime | None = None
    kind: FulfillmentKind = FulfillmentKind.MAIN
    # Portions (owner 07.12.2026): how many pieces the КБ is (its kitset run; None — a manual request, a «Довыдача» or a
    # kit past picking: issued whole only), how many pieces went to the shop, how many an over-report confirmation took
    # off the КБ (`kb_quantity` already counts that cut).
    kb_quantity: int | None = None
    pieces_issued: int = 0
    pieces_waived: int = 0
    # Every handout with its receiver (migration 0249), in `seq` order; requests issued before it have none.
    handouts: tuple[Handout, ...] = ()
    # «Закрыть остаток» (owner's walk 09.12): the КБ quantity before the close and who / when / why closed it. The kit is
    # «Готово» with `kb_quantity` = the pieces issued, but the original need stays visible and the kit is not «набрана».
    remainder_closed: RemainderClosed | None = None

    def handed_out(
        self,
        kind: HandoutKind,
        receiver: Receiver,
        at: datetime,
        by: str,
        pieces: int | None = None,
    ) -> FulfillmentRequest:
        """The request with one more handout record, numbered after the last one. Called by the use case that issued
        it, in the same transaction; the version is not bumped again (the issue itself did). Portions never add up to
        more pieces than the request has out."""
        kind = HandoutKind(kind)
        if kind is HandoutKind.PORTION:
            portions = sum(handout.pieces or 0 for handout in self.handouts if handout.kind is HandoutKind.PORTION)
            if pieces is None or portions + pieces > self.pieces_issued:
                raise FulfillmentValidationError("Сумма выдач частями больше выданных штук КБ")
        handout = Handout(
            id=uuid4(),
            seq=max((handout.seq for handout in self.handouts), default=0) + 1,
            kind=kind,
            pieces=pieces,
            issued_at=at,
            issued_by=str(by or "").strip(),
            receiver=receiver,
        )
        if not handout.issued_by:
            raise FulfillmentValidationError("Не указано, кто выдал")
        return replace(self, handouts=(*self.handouts, handout))

    @classmethod
    def create(
        cls,
        *,
        number: str,
        source_idempotency_key: str,
        source_fingerprint: str,
        requester: str,
        purpose: str,
        deadline: date | None,
        lines: tuple[FulfillmentLine, ...],
        created_at: datetime,
        requester_id: UUID | None = None,
        kind: FulfillmentKind = FulfillmentKind.MAIN,
        kb_quantity: int | None = None,
    ) -> FulfillmentRequest:
        # FF-1: Issue.gs:121, 919 — a request without a deadline is refused.
        if deadline is None or not str(deadline).strip():
            raise FulfillmentValidationError("Укажи дедлайн.")
        if not lines:
            raise FulfillmentValidationError("Для сборки без состава заявка не создаётся")
        if len({line.id for line in lines}) != len(lines):
            raise FulfillmentValidationError("Идентификаторы позиций заявки должны быть уникальны")
        if len({line.requirement_id for line in lines}) != len(lines):
            raise FulfillmentValidationError("Идентификаторы потребностей заявки должны быть уникальны")
        if any(
            line.id != line.requirement_id
            or line.lot is not None
            or line.reserved != 0
            or line.issued != 0
            for line in lines
        ):
            raise FulfillmentValidationError("Новая заявка принимает только незарезервированные позиции")
        if (
            not str(number).strip()
            or not str(source_idempotency_key).strip()
            or not str(source_fingerprint).strip()
            or not str(requester).strip()
            or not str(purpose).strip()
        ):
            raise FulfillmentValidationError("Номер, заявитель и назначение обязательны")
        if kb_quantity is not None:
            if FulfillmentKind(kind) is not FulfillmentKind.MAIN:
                raise FulfillmentValidationError("Количество КБ указывают только у основной заявки КБ")
            if isinstance(kb_quantity, bool) or not isinstance(kb_quantity, int) or kb_quantity < 1:
                raise FulfillmentValidationError("Количество КБ — целое число от 1")
        return cls(
            id=uuid4(),
            number=str(number).strip(),
            source_idempotency_key=str(source_idempotency_key).strip(),
            source_fingerprint=str(source_fingerprint).strip(),
            version=1,
            created_at=created_at,
            requester=str(requester).strip(),
            purpose=str(purpose).strip(),
            deadline=deadline,
            status=FulfillmentStatus.NEW,
            lines=lines,
            requester_id=requester_id,
            kind=FulfillmentKind(kind),
            kb_quantity=kb_quantity,
        )

    @property
    def fully_reserved(self) -> bool:
        """Every line not yet handed out is covered (a lot holding its need, or «есть, но не заведено»); lines a
        portion issued don't count. A kit with nothing left to hand out is not «reserved»."""
        pending = [line for line in self.lines if line.issued == 0]
        return bool(pending) and all(line.covered for line in pending)

    def correct_line_unit(self, line_id: UUID, unit: str, quantity: Decimal) -> tuple[FulfillmentRequest, FulfillmentLine]:
        """«Исправить единицу позиции» (review of #1297): the need was written in the wrong unit («Компаунд 1 шт», the
        lot is in кг). Only a line with no lot, no reserve, nothing issued and no «есть, но не заведено» mark; the new
        unit AND the new quantity are given together (100 шт are not 170 м — the number is never carried over). Other
        parts of the same position must already be in the new unit, so a position never mixes units. The project's
        specification is not changed. → (request, the line before)."""
        self._require_editable()
        line = next((item for item in self.lines if item.id == line_id), None)
        if line is None:
            raise FulfillmentValidationError("Позиция заявки не найдена")
        if line.lot is not None or line.reserved > 0 or line.issued > 0 or line.off_book:
            raise FulfillmentValidationError(
                f"«{line.name or line.article}»: единицу исправляют только у позиции без партии, резерва и выдачи — "
                "сначала снимите партию или отметку"
            )
        new_unit = " ".join(str(unit or "").split())
        if not new_unit:
            raise FulfillmentValidationError("Укажите новую единицу")
        if len(new_unit) > 32:
            raise FulfillmentValidationError("Единица — не длиннее 32 знаков")
        if quantity is None:
            raise FulfillmentValidationError("Укажите количество в новой единице: единицу без количества не меняют")
        amount = _positive(quantity, "Количество")
        if _unit_key(new_unit) == _unit_key(line.unit):
            raise FulfillmentValidationError(f"Позиция уже в «{line.unit}» — исправлять нечего")
        # Every other part of the position must already be in the new unit: a position never mixes units. A part in the
        # old unit is named with the step that folds it into this one (unbind / clear a mark merge free parts, FF-6).
        other = next((item for item in self.lines if item.requirement_id == line.requirement_id and item.id != line.id
                      and _unit_key(item.unit) != _unit_key(new_unit)), None)
        if other is not None:
            name = line.name or line.article
            if other.issued > 0:
                raise FulfillmentValidationError(
                    f"«{name}»: часть позиции уже выдана в «{other.unit}» — единицу позиции не исправить, "
                    "недостающее оформите «Довыдачей»"
                )
            step = ("снимите партию с другой части" if other.lot is not None or other.reserved > 0
                    else "снимите отметку «есть, но не заведено» с другой части" if other.off_book
                    else "снимите отметку «нет на складе» с другой части" if other.absent
                    else "снимите отметку с этой части")
            raise FulfillmentValidationError(
                f"«{name}»: другая часть позиции в «{other.unit}» — {step}, части сольются, затем исправьте единицу"
            )
        corrected = replace(line, unit=new_unit, requirement=amount)
        lines = tuple(corrected if item.id == line_id else item for item in self.lines)
        return replace(self, lines=lines, shortfall_note=None, version=self.version + 1), line

    def noted_unit_skip(self, line_id: UUID, grn: str, lot_unit: str) -> FulfillmentRequest:
        """An automatic binding passed a lot over because of its unit: the reason goes into НЕДОБОР («есть партия … в м —
        единица заявки шт»), never silence (review of #1297). The next pick rewrites НЕДОБОР from the lines."""
        line = next((item for item in self.lines if item.id == line_id), None)
        if line is None:
            return self
        return self._with_notes([f"{line.name or line.article}: есть партия {grn} в {str(lot_unit).strip()} — единица заявки {line.unit}"])

    def bind_line(
        self,
        line_id: UUID,
        lot: LotSnapshot,
        quantity: Decimal,
        unit: str | None = None,
        *,
        touch: bool = True,
    ) -> FulfillmentRequest:
        """touch=False — the reserve made while the request is created (issueCreateTasks_): it stays «Новая»."""
        self._require_editable()
        updated: list[FulfillmentLine] = []
        found = False
        for line in self.lines:
            if line.id != line_id:
                updated.append(line)
                continue
            found = True
            bound, remainder = line.bind(lot, quantity, unit)
            updated.append(bound)
            if remainder is not None:
                updated.append(remainder)
        if not found:
            raise FulfillmentValidationError("Позиция заявки не найдена")
        lines = tuple(updated)
        return replace(
            self, lines=lines, status=self._picked_status(lines, touch), version=self.version + 1,
            shortfall_note=None if touch else self.shortfall_note,
        )

    def _picked_status(self, lines: tuple[FulfillmentLine, ...], touch: bool) -> FulfillmentStatus:
        """FF-3 after the picker binds a lot or marks «есть, но не заведено» (owner, G1-T3 05.10.2026: fewer clicks
        to hand a kit out): the pick that closes the last open line makes the kit «Укомплектован» by itself; while a
        line still waits, the first pick moves «Новая» → «Недоукомплектован» (issueHeadSync_). touch=False — the
        reserve made while the request is created — leaves «Новая» as it is (issueCreateTasks_), even when every line
        got its lot there: that kit is completed by hand (`mark_complete`)."""
        if not touch:
            return self.status
        if self.status in {FulfillmentStatus.NEW, FulfillmentStatus.UNDERFILLED} and lines and all(
            line.covered for line in lines
        ):
            return FulfillmentStatus.COMPLETE
        return FulfillmentStatus.UNDERFILLED if self.status is FulfillmentStatus.NEW else self.status

    @property
    def shortfall(self) -> str:
        """НЕДОБОР of the header: the text written at creation, or issueShortText_ of the lines — what a lot does not
        close yet is what we wait for."""
        if self.shortfall_note is not None:
            return self.shortfall_note

        def number(value: Decimal) -> str:
            return format(value.quantize(Decimal("0.01")).normalize(), "f")

        parts = []
        for line in self.lines:
            if line.off_book:
                continue
            picked = line.issued if line.issued > 0 else line.reserved
            if picked >= line.requirement:
                continue
            where = f" ({line.lot.grn})" if line.lot else " (нет на складе)" if line.absent else " (ГРН не выбран)"
            parts.append(f"{line.name}{where}: −{number(line.requirement - picked)}")
        return "; ".join(parts)

    @property
    def state_word(self) -> str:
        """The word the board, the window and every message show for this request (warehouse walk 09.12): the status
        word, and for a kit still being picked — the board's column: «Не начата» (nothing picked), «Ждёт поставки»
        (everything left is marked «нет на складе»), otherwise «Набирается» (`fulfillmentBoardModel.columnOf`)."""
        if self.status in (FulfillmentStatus.NEW, FulfillmentStatus.UNDERFILLED):
            open_lines = self.open_lines()
            if open_lines and all(line.absent for line in open_lines):
                return "Ждёт поставки"
            touched = any(line.lot is not None or line.off_book for line in self.lines)
            return "Не начата" if self.status is FulfillmentStatus.NEW and not touched else "Набирается"
        return self.status.word

    def open_lines(self) -> tuple[FulfillmentLine, ...]:
        """Lines a lot does not close yet (issueStatusSweep_: КОЛ-ВО < ПОТРЕБНОСТЬ); issued lines are not open."""
        return tuple(line for line in self.lines if not line.covered and line.issued == 0)

    def mark_complete(self) -> FulfillmentRequest:
        """«Укомплектован» by hand (ISS_MODES_.pick.next: from «Новая» and «Недоукомплектован»). Picking the last open
        line completes the kit by itself (`_picked_status`); the button stays for a kit that is whole without a pick:
        every line got its lot when the request was created (it stays «Новая»), or a request left
        «Недоукомплектован» with every line closed before the automatic step existed. The gate is issueStatusSweep_'s:
        while a line is not closed by a lot the status would roll back — refuse instead. A kit the last pick already
        completed is left as it is (a screen or a script that still presses the button changes nothing)."""
        if self.status is FulfillmentStatus.COMPLETE:
            return self
        if self.status not in {FulfillmentStatus.NEW, FulfillmentStatus.UNDERFILLED}:
            raise FulfillmentValidationError(f"Заявку «{self.state_word}» к выдаче не переводят")
        waiting = self.open_lines()
        if waiting:
            names = ", ".join(line.name for line in waiting[:3])
            raise FulfillmentValidationError(
                f"Комплект не собран: не закрыто позиций — {len(waiting)} ({names})"
            )
        return replace(self, status=FulfillmentStatus.COMPLETE, version=self.version + 1)

    def close_issued(self) -> FulfillmentRequest:
        """«Готово» straight from «КБ Выдана» (ISS_MODES_.give.next): the kit is used up, nothing comes back.
        Issue.gs sweep only stamps ЗАКРЫТА; every issued quantity stays consumed."""
        if self.status is not FulfillmentStatus.ISSUED:
            raise FulfillmentValidationError("Закрыть без возврата можно только выданный комплект")
        return replace(self, status=FulfillmentStatus.DONE, version=self.version + 1)

    def stamped(self, now: datetime) -> FulfillmentRequest:
        """FF-4: stage dates by the first hit (issueStatusSweep_ 431-493, issueHeadSync_): В РАБОТУ at
        «Недоукомплектован»/«Укомплектован» (and at «Готов к выдаче» if still empty), НАБРАНА at «Готов к выдаче»,
        ВЫДАНА, ВОЗВРАЩЕНА, ЗАКРЫТА at «Готово»/«Отменена». A filled date is never overwritten."""
        status = self.status
        changes: dict[str, datetime] = {}
        if status in {FulfillmentStatus.UNDERFILLED, FulfillmentStatus.COMPLETE, FulfillmentStatus.READY}:
            if self.at_work is None:
                changes["at_work"] = now
        if status is FulfillmentStatus.READY and self.at_picked is None:
            changes["at_picked"] = now
        # ВЫДАНА at the first portion too: the shop got the kit's first pieces then. A full issue closes the kit
        # (owner 08.12.2026): «Готово» with issued lines gets ВЫДАНА and ЗАКРЫТА at the same instant.
        issued_now = status in {FulfillmentStatus.ISSUED, FulfillmentStatus.PARTLY_ISSUED} or (
            status is FulfillmentStatus.DONE and any(line.issued > 0 for line in self.lines)
        )
        if issued_now and self.at_issued is None:
            changes["at_issued"] = now
        if status is FulfillmentStatus.RETURNED and self.at_returned is None:
            changes["at_returned"] = now
        if status in {FulfillmentStatus.DONE, FulfillmentStatus.CANCELLED} and self.at_closed is None:
            changes["at_closed"] = now
        return replace(self, **changes) if changes else self

    def unbind_line(self, line_id: UUID) -> FulfillmentRequest:
        """The lot removed: the line waits again, so the kit rolls back to «Недоукомплектован» — also from the
        «Укомплектован» the last pick set by itself — and the handout place is forgotten."""
        self._require_editable()
        released = False
        updated: list[FulfillmentLine] = []
        for line in self.lines:
            if line.id == line_id:
                updated.append(line.clear_binding())
                released = True
            else:
                updated.append(line)
        if not released:
            raise FulfillmentValidationError("Позиция заявки не найдена")
        return replace(
            self,
            lines=_merged_free(updated),
            status=self._short_status(),
            handout_location=None,
            version=self.version + 1,
            shortfall_note=None,
        )

    def mark_off_book(
        self, line_id: UUID, quantity: Decimal | None = None, *, touch: bool = True,
    ) -> FulfillmentRequest:
        """«есть, но не заведено»: the waiting position counts as covered without a lot. Like a bound lot it moves the
        status (`_picked_status`: the last open line → «Укомплектован») and rewrites НЕДОБОР from the lines
        (issueHeadSync_). `quantity` below the need splits the line: the rest stays a waiting line right after it."""
        self._require_editable()
        if not any(line.id == line_id for line in self.lines):
            raise FulfillmentValidationError("Позиция заявки не найдена")
        updated: list[FulfillmentLine] = []
        for line in self.lines:
            if line.id != line_id:
                updated.append(line)
            elif quantity is None:
                updated.append(line.mark_off_book())
            else:
                marked, remainder = line.mark_off_book_part(quantity)
                updated.append(marked)
                if remainder is not None:
                    updated.append(remainder)
        lines = tuple(updated)
        return replace(
            self, lines=lines, status=self._picked_status(lines, touch), version=self.version + 1, shortfall_note=None,
        )

    def clear_off_book(self, line_id: UUID) -> FulfillmentRequest:
        """The mark removed: the position waits again, exactly as after a lot is removed (FF-6 fold included)."""
        self._require_editable()
        if not any(line.id == line_id for line in self.lines):
            raise FulfillmentValidationError("Позиция заявки не найдена")
        lines = [line.clear_off_book() if line.id == line_id else line for line in self.lines]
        return replace(
            self,
            lines=_merged_free(lines),
            status=self._short_status(),
            handout_location=None,
            version=self.version + 1,
            shortfall_note=None,
        )

    def mark_absent(self, line_id: UUID, by: str, at: datetime) -> FulfillmentRequest:
        """«нет на складе»: the line stays open — a shortage, never «есть». The kit is in work and short: «Новая» and
        «Укомплектован» (the line was «есть, но не заведено») → «Недоукомплектован»; the handout place is forgotten
        like after a lot is removed; НЕДОБОР is rewritten from the lines."""
        self._require_editable()
        if not any(line.id == line_id for line in self.lines):
            raise FulfillmentValidationError("Позиция заявки не найдена")
        lines = tuple(line.mark_absent(by, at) if line.id == line_id else line for line in self.lines)
        return replace(
            self, lines=lines, status=self._short_status(), handout_location=None,
            version=self.version + 1, shortfall_note=None,
        )

    def clear_absent(self, line_id: UUID) -> FulfillmentRequest:
        """The mark removed: the line waits again without it (folds with free rows of the same item, FF-6); the kit
        stays «Недоукомплектован» — the line is still open."""
        self._require_editable()
        if not any(line.id == line_id for line in self.lines):
            raise FulfillmentValidationError("Позиция заявки не найдена")
        lines = [line.clear_absent() if line.id == line_id else line for line in self.lines]
        return replace(
            self, lines=_merged_free(lines), status=self._short_status(), version=self.version + 1,
            shortfall_note=None,
        )

    def _short_status(self) -> FulfillmentStatus:
        """A line waits again (lot or mark removed): «Недоукомплектован» — but a kit already partly handed out stays
        «Выдана частично» (its issued pieces don't roll back; the rest is picked on in that status)."""
        if self.status is FulfillmentStatus.PARTLY_ISSUED:
            return self.status
        return FulfillmentStatus.UNDERFILLED

    def mark_ready(self, handout_location: str) -> FulfillmentRequest:
        if self.status is not FulfillmentStatus.COMPLETE or not self.fully_reserved:
            raise FulfillmentValidationError("Комплект ещё не укомплектован целиком")
        location = str(handout_location or "").strip()
        if not location:
            raise FulfillmentValidationError("Укажите место выдачи комплекта")
        return replace(
            self,
            status=FulfillmentStatus.READY,
            handout_location=location,
            version=self.version + 1,
        )

    def return_to_kitting(self) -> FulfillmentRequest:
        """«Вернуть в комплектацию» (owner, 10.10.2026): a kit sent to the handout point comes back to the picker —
        «Укомплектован» (or «Недоукомплектован» if a line lost its cover). The reserves stay on their lots; the
        handout place and «Отправлена на выдачу» are cleared, the next sending stamps them anew. Only from
        «Готов к выдаче»: cancelling a kit lying at the handout point goes through this step first."""
        if self.status is not FulfillmentStatus.READY:
            raise FulfillmentValidationError(
                f"Вернуть в комплектацию можно только комплект на полке выдачи, а не «{self.state_word}»"
            )
        status = FulfillmentStatus.UNDERFILLED if self.open_lines() else FulfillmentStatus.COMPLETE
        return replace(self, status=status, handout_location=None, at_picked=None, version=self.version + 1)

    def mark_issued(self) -> FulfillmentRequest:
        """The whole kit goes to the shop and the request is done (owner 08.12.2026: «мы выдали и всё»): «Готово»
        straight away; a later return is «Вернуть на склад» (`return_to_stock`), not a stage."""
        if self.status is not FulfillmentStatus.READY or not self.fully_reserved:
            raise FulfillmentValidationError("К выдаче допускается только полный готовый комплект")
        return replace(
            self,
            status=FulfillmentStatus.DONE,
            lines=tuple(line.mark_issued() for line in self.lines),
            handout_location=None,
            # the whole kit is every piece of the КБ («Выдать набранное» refuses a КБ with a quantity: `split_picked`)
            pieces_issued=self.kb_quantity if self.kb_quantity is not None else self.pieces_issued,
            version=self.version + 1,
        )

    @property
    def partly_issuable(self) -> bool:
        """«Выдать набранное» would go through: a main kit being picked, something covered and something open."""
        return (
            self.kind is FulfillmentKind.MAIN and self.status in PARTIAL_ISSUE_FROM and self.kb_quantity is None
            and not any(line.issued > 0 for line in self.lines)
            and any(line.covered for line in self.lines) and not self.fully_reserved
        )

    def split_picked(self) -> tuple[FulfillmentRequest, tuple[FulfillmentLine, ...]]:
        """«Выдать набранное» (owner 17.11.2026: «добрать остатки и выдать набранное нельзя»): a main kit still being
        picked keeps only its covered lines (a lot holding the whole need, or «есть, но не заведено») and becomes
        «Укомплектован», ready for the normal send-and-issue; every other line — waiting, «нет на складе», a lot holding
        less than the need — is returned unchanged for the «Довыдача» that takes it over (`remainder_of`). A kit with
        nothing picked, or with nothing left to wait for, is refused: the normal flow applies.

        A КБ with a quantity is refused too (walkthrough 12.12, owner 07.12 «выдаём 1 к 1»): it is handed out in
        portions of N pieces (`issue_portion`); whole lines would be written off as if every piece were out, the kit
        closed «выдано 20 из 20» and the rest gone to a «Довыдача» without a КБ quantity, where no portion is
        possible."""
        if self.kind is not FulfillmentKind.MAIN:
            raise FulfillmentValidationError("«Выдать набранное» — только для основной заявки КБ; довыдачу выдают целиком")
        if self.status not in PARTIAL_ISSUE_FROM:
            raise FulfillmentValidationError(
                f"«Выдать набранное» — у комплекта «Не начата» или «Набирается», а заявка {self.number} — "
                f"«{self.state_word}»"
            )
        if self.kb_quantity is not None:
            raise FulfillmentValidationError(
                f"КБ с количеством ({self.kb_quantity} шт) выдают по штукам — «Выдать на N шт…». Не хватает позиций — "
                "отметьте «Есть, не заведено…» или дождитесь поставки. Ничего не выдано."
            )
        if any(line.issued > 0 for line in self.lines):
            raise FulfillmentValidationError("В заявке уже есть выданные позиции")
        covered = tuple(line for line in self.lines if line.covered)
        rest = tuple(line for line in self.lines if not line.covered)
        if not covered:
            raise FulfillmentValidationError(
                "Нечего выдавать: ни одна позиция не набрана — привяжи партию или отметь «есть, но не заведено»"
            )
        if not rest:
            raise FulfillmentValidationError(
                "Комплект набран целиком — передайте его к выдаче и выдайте обычной выдачей"
            )
        kept = replace(
            self, lines=covered, status=FulfillmentStatus.COMPLETE, handout_location=None, shortfall_note=None,
            version=self.version + 1,
        )
        return kept, rest

    @classmethod
    def remainder_of(
        cls,
        main: FulfillmentRequest,
        lines: tuple[FulfillmentLine, ...],
        *,
        number: str,
        source_idempotency_key: str,
        source_fingerprint: str,
        created_at: datetime,
    ) -> FulfillmentRequest:
        """The «Довыдача» of «Выдать набранное»: the open lines of `main` move into it exactly as they are — the same
        line ids, need, unit, «нет на складе» mark and any lot/reserve (no stock moves) — for the same project and КБ,
        the kit's deadline and requester. «Недоукомплектован»: the kit is in work and short; an arrival binds these
        lines like any open request's."""
        if main.kind is not FulfillmentKind.MAIN:
            raise FulfillmentValidationError("Довыдача — только к основной заявке КБ")
        if not lines:
            raise FulfillmentValidationError("В довыдачу нечего переносить")
        if len({line.id for line in lines}) != len(lines):
            raise FulfillmentValidationError("Идентификаторы позиций заявки должны быть уникальны")
        known = {line.id for line in main.lines}
        if any(line.id not in known for line in lines):
            raise FulfillmentValidationError("Позиция заявки не найдена")
        if any(line.covered or line.issued > 0 for line in lines):
            raise FulfillmentValidationError("В довыдачу переносят только ненабранные позиции")
        if not str(number).strip() or not str(source_idempotency_key).strip() or not str(source_fingerprint).strip():
            raise FulfillmentValidationError("Номер довыдачи обязателен")
        return cls(
            id=uuid4(),
            number=str(number).strip(),
            source_idempotency_key=str(source_idempotency_key).strip(),
            source_fingerprint=str(source_fingerprint).strip(),
            version=1,
            created_at=created_at,
            requester=main.requester,
            requester_id=main.requester_id,
            purpose=f"{main.purpose} · Довыдача: недобор {main.number}"[:512],
            deadline=main.deadline or created_at.date(),
            status=FulfillmentStatus.UNDERFILLED,
            lines=tuple(lines),
            kind=FulfillmentKind.EXTRA,
        )

    def _refuse_legacy_return_after_return_to_stock(self) -> None:
        """The legacy return settles every line from scratch (`settle_return` sets, not adds): a line that already has a
        return from «Вернуть на склад» would go back to stock twice."""
        if any(line.returned_good + line.defective_returned + line.defective_missing > 0 for line in self.lines):
            raise FulfillmentValidationError(
                f"По заявке {self.number} уже оформлен возврат на склад — дальше только «Вернуть на склад»"
            )

    def mark_returned(self, return_location: str) -> FulfillmentRequest:
        if self.status is not FulfillmentStatus.ISSUED:
            raise FulfillmentValidationError("Вернуть можно только выданный комплект")
        self._refuse_legacy_return_after_return_to_stock()
        location = str(return_location or "").strip()
        if not location:
            raise FulfillmentValidationError("Укажите место возврата комплекта")
        return replace(
            self,
            status=FulfillmentStatus.RETURNED,
            return_location=location,
            version=self.version + 1,
        )

    def complete_return(
        self,
        dispositions: dict[UUID, tuple[Decimal, Decimal, Decimal]],
    ) -> FulfillmentRequest:
        if self.status is not FulfillmentStatus.RETURNED:
            raise FulfillmentValidationError("Возврат ещё не принят на склад")
        self._refuse_legacy_return_after_return_to_stock()
        expected = {line.id for line in self.lines}
        if set(dispositions) != expected:
            raise FulfillmentValidationError("Укажите результат возврата по каждой позиции")
        return replace(
            self,
            status=FulfillmentStatus.DONE,
            lines=tuple(line.settle_return(*dispositions[line.id]) for line in self.lines),
            version=self.version + 1,
        )

    def return_to_stock(
        self,
        dispositions: dict[UUID, tuple[Decimal, Decimal, Decimal]],
    ) -> FulfillmentRequest:
        """«Вернуть на склад» (owner 08.12.2026): a rare action — a defect, a cancellation, a wrong issue — on a kit
        closed by its issue («Готово») or a partly issued one (`RETURN_TO_STOCK_FROM`). `dispositions` — line id → (good,
        defect back, defect missing) entered now; they ADD to earlier returns (`FulfillmentLine.add_return`); only the
        lines sent change. The status stays; the reserve of what a partial issue has not handed out stays too (only
        issued lines are returned). Nothing entered → refused."""
        if self.status not in RETURN_TO_STOCK_FROM:
            raise FulfillmentValidationError(
                f"Вернуть на склад можно только выданное, а заявка {self.number} — «{self.state_word}»"
            )
        if not dispositions:
            raise FulfillmentValidationError("Укажи, что возвращается на склад")
        known = {line.id for line in self.lines}
        if any(line_id not in known for line_id in dispositions):
            raise FulfillmentValidationError("Позиция заявки не найдена")
        lines = tuple(
            line.add_return(*dispositions[line.id]) if line.id in dispositions else line for line in self.lines
        )
        if lines == self.lines:
            raise FulfillmentValidationError("Укажи количество возврата хотя бы по одной позиции")
        return replace(self, lines=lines, version=self.version + 1)

    def cancel(self) -> FulfillmentRequest:
        if any(line.issued > 0 for line in self.lines):
            raise FulfillmentValidationError("Выданную заявку нельзя отменить — оформите возврат")
        if self.status in {FulfillmentStatus.CANCELLED, FulfillmentStatus.DONE}:
            return self
        if self.status is FulfillmentStatus.READY:
            # Prod 719К.2 (05.10.2026): a kit at the handout point was cancelled and its КБ vanished from the order.
            raise FulfillmentValidationError(
                "Комплект лежит в зоне выдачи — сначала «Вернуть в комплектацию», потом отменять"
            )
        return replace(
            self,
            status=FulfillmentStatus.CANCELLED,
            lines=tuple(line.clear_binding() for line in self.lines),
            handout_location=None,
            version=self.version + 1,
        )

    def reopen(self, bindings: dict[UUID, tuple[LotSnapshot, Decimal]]) -> FulfillmentRequest:
        """Back from «Отменена» (owner 17.11.2026: kits a manual stage move cancelled are needed again). `bindings` —
        line id → the lot and quantity the line held right before the cancel, for the lines whose lot still has that
        much free; the caller moves the lot's РЕЗЕРВ. A bound line holds its whole need (a bind made it so), never
        part of it; every other line waits. «Недоукомплектован» if the kit was ever in work, else «Новая» — the picker
        still presses «Укомплектован»; ЗАКРЫТА is cleared, the other stage dates stay, НЕДОБОР is read from the
        lines again."""
        if self.status is not FulfillmentStatus.CANCELLED:
            raise FulfillmentValidationError(f"Вернуть можно только отменённую заявку, а не «{self.state_word}»")
        if any(line.issued > 0 for line in self.lines):
            raise FulfillmentValidationError("В заявке есть выданные позиции — её не возвращают")
        known = {line.id for line in self.lines}
        unknown = set(bindings) - known
        if unknown:
            raise FulfillmentValidationError("Позиция заявки не найдена")
        lines: list[FulfillmentLine] = []
        for line in self.lines:
            binding = bindings.get(line.id)
            if binding is None:
                lines.append(line)
                continue
            lot, quantity = binding
            if line.off_book or line.lot is not None or line.reserved != 0:
                raise FulfillmentValidationError(f"«{line.name}»: у позиции уже есть отметка или партия")
            if Decimal(quantity) != line.requirement:
                raise FulfillmentValidationError(
                    f"«{line.name}»: резерв {quantity} не равен потребности позиции {line.requirement}"
                )
            lines.append(replace(line, lot=lot, reserved=line.requirement, absent_at=None, absent_by=""))
        status = FulfillmentStatus.UNDERFILLED if self.at_work is not None else FulfillmentStatus.NEW
        return replace(
            self, status=status, lines=tuple(lines), handout_location=None, at_closed=None, shortfall_note=None,
            version=self.version + 1,
        )

    def rename_plan(self, rows: Sequence[PositionName]) -> RenamePlan:
        """Which lines take a new name after a composition edit (owner 24.12.2026: «Наименование» is what the picker
        looks for). Every line of a renamed position follows — waiting, on a lot, «есть, но не заведено» or issued.

        Per КД article: exactly one name left the composition and exactly one came, and it is the only name of the request
        the composition no longer has. The request may still show a name older than the edited one: then the new name must
        also be the only one the request lacks (`renamed_positions`). Anything else — two rows renamed at once, swapped,
        made the same or told apart — is `unclear`: the names stay, the person is told."""
        have = _names_by_article((line.article, line.name) for line in self.lines)
        by_article: dict[str, list[PositionName]] = {}
        for row in rows:
            by_article.setdefault(item_line_key(row.article, "")[0], []).append(row)
        renames: dict[tuple[str, str], str] = {}
        unclear: list[tuple[str, str]] = []
        for article, same in by_article.items():
            changed = [row for row in same if row.before != row.after]
            mine = have.get(article, [])
            if not changed or not mine:
                continue
            before = {item_line_key(row.article, row.before) for row in same}
            after = {item_line_key(row.article, row.after): row.after for row in same}
            if all(item_line_key(row.article, row.before) == item_line_key(row.article, row.after) for row in changed):
                for row in changed:  # the same name in another case: the same position, its text follows
                    key = item_line_key(row.article, row.after)
                    if {item.after for item in same if item_line_key(item.article, item.after) == key} == {row.after}:
                        renames[key] = row.after
                continue
            gone, came = before - set(after), set(after) - before
            lost = [key for key in mine if key not in after]
            fresh = [key for key in after if key not in mine]
            if len(gone) == len(came) == len(lost) == 1 and came <= set(fresh) and (
                set(lost) == gone or (article and set(fresh) == came)
            ):
                renames[lost[0]] = after[next(iter(came))]
                continue
            if lost or not came or not came <= set(mine):  # otherwise the request already has the new names
                edited = {item_line_key(row.article, row.before) for row in changed}
                unclear += [key for key in mine if key in lost or key in edited]
        shown = {item_line_key(line.article, line.name): line.name for line in reversed(self.lines)}
        return RenamePlan(
            names={line.id: name for line in self.lines
                   if (name := renames.get(item_line_key(line.article, line.name), line.name)) != line.name},
            unclear=tuple(shown[key] for key in dict.fromkeys(unclear)),
        )

    def _with_names(self, names: Mapping[UUID, str]) -> FulfillmentRequest:
        """The lines under their new names and НЕДОБОР with them; the version is the caller's."""
        if not names:
            return self
        kept = {line.name for line in self.lines if line.id not in names}
        targets: dict[str, set[str]] = {}
        for line in self.lines:
            if line.id in names:
                targets.setdefault(line.name, set()).add(names[line.id])
        note = {old: min(new) for old, new in targets.items() if len(new) == 1 and old not in kept}
        return replace(
            self, lines=tuple(replace(line, name=names[line.id]) if line.id in names else line for line in self.lines),
            shortfall_note=_note_renamed(self.shortfall_note, note),
        )

    def renamed(self, names: Mapping[UUID, str]) -> FulfillmentRequest:
        """The named lines under their new names (`rename_plan`): no quantity, lot, mark, date or status changes. Only
        while the request may still be changed (`RESIZE_FROM`)."""
        if not names:
            return self
        if self.status not in RESIZE_FROM:
            raise FulfillmentValidationError(f"Заявку {self.number} «{self.state_word}» не меняют.")
        if any(not str(name).strip() for name in names.values()):
            raise FulfillmentValidationError("Наименование позиции не может быть пустым")
        return replace(self._with_names(names), version=self.version + 1)

    def resized(
        self, needs: Sequence[ItemNeed], kb_quantity: int | None | object = KEEP_KB,
        composition: Sequence[tuple[str, str]] = (),
    ) -> FulfillmentRequest:
        """The КБ's run changed (owner 02.12.2026, 115К.5: «заявка на комплектацию там же тоже не бьётся»): each
        position's need becomes the kitset's new one. `needs` — every position of the КБ by article + name (as
        `item_line_key`); a position of the request the kitset no longer lists needs 0. `composition` — article and
        name of every row of the КБ: a position it has under another name (`renamed_positions`) takes the name, then its
        need is compared; names that cannot be paired one to one are left to the rules below, as any other position.

        Growth adds to a waiting line of the position (the first one not marked «нет на складе») or appends a waiting
        line under the position's `requirement_id`; a position new to the request gets its own waiting line. A cut
        takes from waiting lines only — from the last one, a line reaching 0 is dropped; a cut into a reserved lot,
        «есть, но не заведено» or an issued quantity is refused, the person frees it first. «Укомплектован» with a
        waiting line again → «Недоукомплектован»; «Новая» stays «Новая». Nothing to change → the request itself.
        `kb_quantity` — the КБ's new piece count (the run, `kb_quantity_of`) for a main kit; `KEEP_KB` leaves it."""
        if self.status is FulfillmentStatus.PARTLY_ISSUED:
            raise FulfillmentValidationError(
                f"Комплект по заявке {self.number} уже выдан частично ({self.pieces_issued} из {self.kb_quantity} шт): "
                "тираж не меняют — недостающее оформите «Довыдачей»."
            )
        if self.status is FulfillmentStatus.READY:
            raise FulfillmentValidationError(
                f"Заявка {self.number} на полке выдачи: сначала верните комплект в комплектацию."
            )
        if self.status in EXTRA_AFTER:
            raise FulfillmentValidationError(
                f"Комплект по заявке {self.number} уже выдан («{self.state_word}»): недостающее оформите «Довыдачей»."
            )
        if self.status not in RESIZE_FROM:
            raise FulfillmentValidationError(f"Заявку {self.number} «{self.state_word}» не меняют.")
        wanted: dict[tuple[str, str], ItemNeed] = {}
        for item in needs:
            key = item_line_key(item.article, item.name)
            known = wanted.get(key)
            wanted[key] = item if known is None else replace(known, need=known.need + item.need)
        order = list(wanted)
        listed = set(order)
        renamed, _unclear = renamed_positions(self.lines, composition)
        shown = {item_line_key(article, name): name for article, name in reversed(composition)}
        start = self._with_names({
            line.id: shown[renamed[key]] for line in self.lines
            if (key := item_line_key(line.article, line.name)) in renamed
        })
        for line in start.lines:
            key = item_line_key(line.article, line.name)
            if key not in wanted:
                wanted[key] = ItemNeed(article=line.article, name=line.name, unit=line.unit, need=Decimal("0"))
                order.append(key)
        lines = list(start.lines)
        changed = False
        manual: list[str] = []
        for key in order:
            item = wanted[key]
            own = [line for line in lines if item_line_key(line.article, line.name) == key]
            # A position with ANY part in another unit than the kitset (corrected by hand, or a legacy line that took its
            # lot's unit — REQ.26.0000146 «Компаунд» 1 кг + 1 шт) is never compared with the kitset's need: шт, м and кг
            # are not added — the person recounts it (review of #1297).
            unit = _unit_key(item.unit)
            if key in listed and unit and own and any(_unit_key(line.unit) != unit for line in own):
                units = ", ".join(dict.fromkeys(line.unit.strip() for line in own))
                manual.append(unit_differs_note(item.name or item.article, units, item.unit.strip()))
                continue
            have = sum((line.requirement for line in own), Decimal("0"))
            delta = item.need - have
            if delta > 0:
                spare = next((line for line in own if line.waiting and not line.absent), None)
                if spare is not None:
                    lines[lines.index(spare)] = replace(spare, requirement=spare.requirement + delta)
                elif own:
                    # The position's own unit, not the composition's: a bound line carries its lot's unit (prod
                    # 115К.5, 03.12: «Кабель витой» 10 шт by the lot + 80 м by the kitset never folded into one line).
                    added = FulfillmentLine.create(article=own[0].article, name=own[0].name, unit=own[0].unit, requirement=delta)
                    lines.append(replace(added, requirement_id=own[0].requirement_id))
                else:
                    lines.append(FulfillmentLine.create(
                        article=item.article, name=item.name, unit=item.unit, requirement=delta,
                    ))
                changed = True
            elif delta < 0:
                cut = -delta
                for line in reversed([line for line in own if line.waiting]):
                    if cut <= 0:
                        break
                    take = min(cut, line.requirement)
                    cut -= take
                    if take == line.requirement:
                        lines.remove(line)
                    else:
                        lines[lines.index(line)] = replace(line, requirement=line.requirement - take)
                if cut > 0:
                    raise FulfillmentValidationError(
                        f"«{item.name}»: в заявке {self.number} нужно убрать ещё {_shown(cut)}, а это уже под ГРН, "
                        "отмечено «есть, но не заведено» или выдано — сначала снимите ГРН или отметку с лишнего."
                    )
                changed = True
        kb = self.kb_quantity
        if kb_quantity is not KEEP_KB and self.kind is FulfillmentKind.MAIN and kb_quantity != self.kb_quantity:
            if self.pieces_waived > 0:
                raise FulfillmentValidationError(
                    f"По заявке {self.number} уже подтверждён перевыпуск ({self.pieces_waived} шт): тираж не меняют — "
                    "недостающее оформите «Довыдачей»."
                )
            kb = kb_quantity if isinstance(kb_quantity, int) and not isinstance(kb_quantity, bool) and kb_quantity >= 1 else None
        if not changed:
            noted = start._with_notes(manual)
            if kb == self.kb_quantity and noted is self:
                return self
            return replace(noted, kb_quantity=kb, version=self.version + 1)
        if not lines:
            raise FulfillmentValidationError(f"В заявке {self.number} не осталось позиций — отмените её.")
        resized = tuple(lines)
        status = self.status
        if status is FulfillmentStatus.COMPLETE and any(not line.covered for line in resized):
            status = FulfillmentStatus.UNDERFILLED
        updated = replace(start, lines=resized, status=status, shortfall_note=None, kb_quantity=kb, version=self.version + 1)
        return updated._with_notes(manual)

    def without_waiting(self, line_ids: Sequence[UUID]) -> FulfillmentRequest:
        """The named WAITING lines leave the kit (a printer's consumable that should never have been asked for). A line
        with a lot, a reserve, «есть, но не заведено» or an issued quantity is refused, and so is the last line. The
        status stays as it is, even when every line left is picked: the storekeeper closes the kit."""
        wanted = set(line_ids)
        if not wanted:
            return self
        if self.status not in DROP_WAITING_FROM:
            raise FulfillmentValidationError(f"Заявку {self.number} «{self.state_word}» не меняют.")
        if wanted - {line.id for line in self.lines if line.waiting}:
            raise FulfillmentValidationError(f"В заявке {self.number} убирают только ждущие позиции.")
        rest = tuple(line for line in self.lines if line.id not in wanted)
        if not rest:
            raise FulfillmentValidationError(f"В заявке {self.number} не осталось позиций — отмените её.")
        gone = {line.name or line.article for line in self.lines if line.id in wanted}
        return replace(
            self, lines=rest, shortfall_note=_note_without(self.shortfall_note, gone), version=self.version + 1,
        )

    def with_waiting(self, lines: Sequence[tuple[int, FulfillmentLine]], *, note: str | None) -> FulfillmentRequest:
        """The undo of `without_waiting`: the same waiting lines at their places and НЕДОБОР as it was written. The caller
        checks that nothing else has changed in the kit since the removal (its version)."""
        if self.status not in DROP_WAITING_FROM:
            raise FulfillmentValidationError(f"Заявку {self.number} «{self.state_word}» не меняют.")
        if any(not line.waiting for _place, line in lines) or {line.id for _place, line in lines} & {
            line.id for line in self.lines
        }:
            raise FulfillmentValidationError(f"Позиции заявки {self.number} уже на месте или не ждущие.")
        merged = list(self.lines)
        for place, line in sorted(lines, key=lambda item: item[0]):
            merged.insert(place, line)
        return replace(self, lines=tuple(merged), shortfall_note=note, version=self.version + 1)

    def _with_notes(self, notes: Sequence[str]) -> FulfillmentRequest:
        """НЕДОБОР with `notes` added (each once); the request itself when every note is already there."""
        current = self.shortfall
        fresh = [note for note in notes if note not in current]
        if not fresh:
            return self
        return replace(self, shortfall_note="; ".join(part for part in (current, *fresh) if part))

    # ── Portions: «выдать на N шт» (owner 07.12.2026) ──────────────────────────────────────────────────────────────

    def _portion_groups(self) -> tuple[_PortionGroup, ...]:
        """The kit's positions (`portion_group_key`) in line order, with total need, issued and covered amounts:
        covered = issued + the need of covered lines not issued yet (a lot holding its need, or «есть, не заведено»)."""
        grouped: dict[tuple[str, str, str], list[FulfillmentLine]] = {}
        for line in self.lines:
            grouped.setdefault(portion_group_key(line), []).append(line)
        groups = []
        for key, lines in grouped.items():
            total = sum((line.requirement for line in lines), Decimal("0"))
            issued = sum((line.issued for line in lines), Decimal("0"))
            covered = issued + sum((line.requirement for line in lines if line.covered), Decimal("0"))
            groups.append(_PortionGroup(
                key=key, lines=tuple(lines), total=total, issued=issued, covered=covered,
                step=_portion_step(key[2], total),
            ))
        return tuple(groups)

    @property
    def pieces_left(self) -> int | None:
        """Pieces of the КБ not handed out yet; None — the kit is not portioned (no КБ quantity)."""
        return None if self.kb_quantity is None else self.kb_quantity - self.pieces_issued

    @property
    def pieces_covered(self) -> int | None:
        """«Набрано на»: the most pieces k (counting those issued) whose share of every position is picked —
        portion_target(k) ≤ covered for each. The exact max under round-up, so a portion never over-issues; it equals
        min ⌊covered ÷ norm⌋ except where rounding bites. None — the kit is not portioned."""
        if self.kb_quantity is None:
            return None
        groups = self._portion_groups()

        def fits(pieces: int) -> bool:
            return all(portion_target(g.total, pieces, self.kb_quantity, g.step) <= g.covered for g in groups)

        low, high = self.pieces_issued, self.kb_quantity
        if fits(high):
            return high
        while high - low > 1:  # fits is monotone (targets only grow with k); not fits(high)
            middle = (low + high) // 2
            if fits(middle):
                low = middle
            else:
                high = middle
        return low

    def line_norms(self) -> dict[UUID, Decimal]:
        """Per-piece norm of each line's position: the position's total need ÷ the КБ quantity ({} without one)."""
        if self.kb_quantity is None:
            return {}
        norms: dict[UUID, Decimal] = {}
        for group in self._portion_groups():
            norm = group.total / Decimal(self.kb_quantity)
            for line in group.lines:
                norms[line.id] = norm
        return norms

    def _require_portioned(self, action: str) -> int:
        if self.kind is not FulfillmentKind.MAIN:
            raise FulfillmentValidationError(f"{action} — только для основной заявки КБ; довыдачу выдают целиком")
        if self.kb_quantity is None:
            raise FulfillmentValidationError(
                f"У заявки {self.number} не указано количество КБ — по штукам не выдают; выдай комплект целиком"
            )
        return self.kb_quantity

    def portion_plan(self, pieces: int) -> tuple[PortionTake, ...]:
        """What «выдать на `pieces` шт» takes, line by line, without changing anything (the screen's preview reads
        exactly this). Each position gets portion_target(issued pieces + N) less what it got before, taken from its
        covered lines FIFO by ГРН (then package), «есть, но не заведено» last. Refused: no КБ quantity, a «Довыдача»,
        a closed status, N < 1, N above the pieces left or above «набрано на»."""
        kb = self._require_portioned("Выдача по штукам")
        if self.status not in PORTION_FROM:
            raise FulfillmentValidationError(
                f"Заявку {self.number} «{self.state_word}» по штукам не выдают"
            )
        if isinstance(pieces, bool) or not isinstance(pieces, int) or pieces < 1:
            raise FulfillmentValidationError("Укажи, на сколько штук выдать — целое число от 1")
        left = kb - self.pieces_issued
        if pieces > left:
            raise FulfillmentValidationError(
                f"Осталось выдать {left} шт из {kb} — на {pieces} шт выдать нельзя"
            )
        covered = self.pieces_covered or 0
        if self.pieces_issued + pieces > covered:
            ready = max(covered - self.pieces_issued, 0)
            raise FulfillmentValidationError(
                f"Набрано на {ready} шт — на {pieces} шт выдать нельзя: доберите позиции или выдайте меньше"
            )
        target = self.pieces_issued + pieces
        takes: list[PortionTake] = []
        for group in self._portion_groups():
            due = portion_target(group.total, target, kb, group.step) - group.issued
            if due <= 0:
                continue
            ready_lines = [line for line in group.lines if line.covered]
            ordered = sorted(
                (line for line in ready_lines if not line.off_book), key=_lot_order,
            ) + [line for line in ready_lines if line.off_book]
            for line in ordered:
                if due <= 0:
                    break
                take = min(due, line.requirement)
                takes.append(PortionTake(line=line, quantity=take))
                due -= take
            if due > 0:  # «набрано на» guarantees cover; a miss here is a bug, never a silent short issue
                raise FulfillmentValidationError(f"«{group.lines[0].name}»: не хватает набранного на эту выдачу")
        return tuple(takes)

    def issue_portion(self, pieces: int) -> tuple[FulfillmentRequest, tuple[PortionTake, ...]]:
        """«Выдать на N шт»: the takes of `portion_plan` become issued lines (`FulfillmentLine.issue_part`), the rest of
        each line stays reserved under its id; waiting lines are untouched and picking goes on. «Выдана частично», or
        «Готово» when the last pieces went (then every line is issued). The handout place stays while pieces are
        left — the remainder of a kit sent to the handout still lies there — and is forgotten once the КБ is out.
        → (request, takes with the issued line ids)."""
        takes = self.portion_plan(pieces)
        by_line = {take.line.id: take for take in takes}
        lines: list[FulfillmentLine] = []
        done: list[PortionTake] = []
        for line in self.lines:
            take = by_line.get(line.id)
            if take is None:
                lines.append(line)
                continue
            issued, rest = line.issue_part(take.quantity)
            lines.append(issued)
            if rest is not None:
                lines.append(rest)
            done.append(replace(take, issued_line_id=issued.id))
        issued_pieces = self.pieces_issued + pieces
        whole = issued_pieces == self.kb_quantity
        if whole and any(line.issued == 0 for line in lines):
            raise FulfillmentValidationError("Последняя выдача должна забрать все позиции комплекта")
        return replace(
            self,
            lines=tuple(lines),
            status=FulfillmentStatus.DONE if whole else FulfillmentStatus.PARTLY_ISSUED,
            pieces_issued=issued_pieces,
            handout_location=None if whole else self.handout_location,
            shortfall_note=None,
            version=self.version + 1,
        ), tuple(done)

    def confirm_over_report(self, pieces: int, delivered: int) -> tuple[FulfillmentRequest, OverReportCut]:
        """The shop handed in more pieces than were issued (`delivered` − issued) and the handout confirms `pieces` of
        that (owner 07.12.2026): the КБ shrinks by `pieces`. Each position's need becomes portion_target(КБ − pieces)
        on the current basis (never below what was issued); the cut is taken from waiting lines first (no stock moves),
        then from reserved lot lines newest ГРН first (their reserve is released — the caller moves the lots), then
        from «есть, но не заведено»; a line cut to 0 is dropped. Issued lines and their write-offs stay as they are.
        КБ quantity −= pieces, pieces_waived += pieces; nothing left to hand out → «Готово»."""
        kb = self._require_portioned("Подтверждение перевыпуска")
        if self.status not in PORTION_FROM:
            raise FulfillmentValidationError(
                f"Заявка {self.number} — «{self.state_word}»: сокращать в ней нечего"
            )
        if isinstance(pieces, bool) or not isinstance(pieces, int) or pieces < 1:
            raise FulfillmentValidationError("Укажи, сколько штук подтвердить — целое число от 1")
        over = self.over_reported(delivered)
        if over == 0:
            raise FulfillmentValidationError(
                f"Сдано {int(delivered)} шт, выдано {self.pieces_issued} шт"
                + (f", уже подтверждено {self.pieces_waived} шт" if self.pieces_waived else "")
                + " — подтверждать нечего"
            )
        if pieces > over:
            raise FulfillmentValidationError(
                f"Сдано сверх выданного {over} шт — подтвердить {pieces} шт нельзя"
            )
        left = kb - self.pieces_issued
        if pieces > left:
            raise FulfillmentValidationError(f"Осталось выдать {left} шт — сократить на {pieces} шт нельзя")
        reduced = kb - pieces
        if reduced < 1:
            raise FulfillmentValidationError(
                f"По заявке {self.number} ничего не выдано — сокращать КБ до нуля нельзя, отмените заявку"
            )
        lines = list(self.lines)
        released: list[ReleasedReserve] = []
        cut_waiting = cut_off_book = Decimal("0")

        def shrink(line: FulfillmentLine, amount: Decimal) -> None:
            index = next(position for position, item in enumerate(lines) if item.id == line.id)
            if amount == line.requirement:
                del lines[index]
            else:
                lines[index] = replace(
                    line, requirement=line.requirement - amount,
                    reserved=line.reserved - amount if line.lot is not None else line.reserved,
                )

        for group in self._portion_groups():
            if reduced == self.pieces_issued:
                keep = group.issued
            else:
                keep = max(portion_target(group.total, reduced, kb, group.step), group.issued)
            cut = group.total - keep
            if cut <= 0:
                continue
            waiting = [line for line in reversed(group.lines) if line.waiting]
            reserved = sorted(
                (line for line in group.lines if line.issued == 0 and line.lot is not None),
                key=_lot_order, reverse=True,
            )
            off_book = [line for line in reversed(group.lines) if line.issued == 0 and line.off_book]
            for kind, candidates in (("waiting", waiting), ("lot", reserved), ("off_book", off_book)):
                for line in candidates:
                    if cut <= 0:
                        break
                    take = min(cut, line.requirement)
                    shrink(line, take)
                    cut -= take
                    if kind == "waiting":
                        cut_waiting += take
                    elif kind == "lot":
                        released.append(ReleasedReserve(line=line, quantity=take))
                    else:
                        cut_off_book += take
            if cut > 0:
                raise FulfillmentValidationError(f"«{group.lines[0].name}»: сократить потребность не удалось")
        if not lines:
            raise FulfillmentValidationError(f"В заявке {self.number} не осталось позиций — отмените её")
        whole = reduced == self.pieces_issued
        kept = tuple(lines)
        if whole:
            status = FulfillmentStatus.DONE
        elif all(line.covered for line in kept):
            # the cut took the last waiting need: a kit still being picked is complete now (as after the last pick)
            status = self._picked_status(kept, touch=True)
        else:
            status = self.status
        return replace(
            self,
            lines=kept,
            kb_quantity=reduced,
            pieces_waived=self.pieces_waived + pieces,
            status=status,
            handout_location=None if whole else self.handout_location,
            shortfall_note=None,
            version=self.version + 1,
        ), OverReportCut(released=tuple(released), waiting=cut_waiting, off_book=cut_off_book)

    def over_reported(self, delivered: int) -> int:
        """Pieces handed in by the shop that are neither issued nor confirmed yet (`over_report_pieces`)."""
        return over_report_pieces(delivered, self.pieces_issued, self.pieces_waived)

    def close_remainder(self, reason: str, by: str, at: datetime) -> tuple[FulfillmentRequest, OverReportCut]:
        """«Закрыть остаток» (owner 07.12.2026): production of a partly issued КБ stopped — what is not handed out is
        not needed. Every line not issued goes: a lot line's reserve is released (the caller moves the lots, newest
        ГРН first like the over-report cut), waiting / «нет на складе» and «есть, но не заведено» need is dropped.
        The КБ becomes the pieces issued (pieces_waived unchanged) and the kit «Готово» — everything it has is out; a
        return is «Вернуть на склад». Issued lines and their write-offs stay as they are. Only from «Выдана частично».
        The КБ quantity before the close, who closed it, when and why stay on the request (`remainder_closed`): a close
        without a reason is refused (owner's walk 09.12: the kit shrank 20 → 5 without a trace)."""
        if self.status is not FulfillmentStatus.PARTLY_ISSUED:
            raise FulfillmentValidationError(
                f"Закрыть остаток можно только у КБ, выданной частью (по штукам), "
                f"а заявка {self.number} — «{self.state_word}»"
            )
        why = " ".join(str(reason or "").split())
        if not why:
            raise FulfillmentValidationError("Укажите причину: почему остаток КБ больше не выдают")
        if len(why) > REMAINDER_REASON_LIMIT:
            raise FulfillmentValidationError(f"Причина — не длиннее {REMAINDER_REASON_LIMIT} знаков")
        if self.kb_quantity is None:
            raise FulfillmentValidationError(f"У заявки {self.number} нет количества КБ — закрывать остаток нечего")
        kept = tuple(line for line in self.lines if line.issued > 0)
        if not kept:  # PARTLY always has issued lines; a miss is a broken row, never a silent empty kit
            raise FulfillmentValidationError(f"В заявке {self.number} нет выданных позиций — закрывать нечего")
        dropped = [line for line in self.lines if line.issued == 0]
        released = tuple(
            ReleasedReserve(line=line, quantity=line.reserved)
            for line in sorted((line for line in dropped if line.lot is not None and line.reserved > 0),
                               key=_lot_order, reverse=True)
        )
        cut_waiting = sum((line.requirement for line in dropped if line.waiting), Decimal("0"))
        cut_off_book = sum((line.requirement for line in dropped if line.off_book), Decimal("0"))
        return replace(
            self,
            lines=kept,
            kb_quantity=self.pieces_issued,
            status=FulfillmentStatus.DONE,
            handout_location=None,
            shortfall_note=None,
            version=self.version + 1,
            remainder_closed=RemainderClosed(kb_quantity=self.kb_quantity, by=str(by or "").strip(), at=at, reason=why),
        ), OverReportCut(released=released, waiting=cut_waiting, off_book=cut_off_book)

    def _require_editable(self) -> None:
        if self.status in {
            FulfillmentStatus.READY,
            FulfillmentStatus.ISSUED,
            FulfillmentStatus.RETURNED,
            FulfillmentStatus.DONE,
            FulfillmentStatus.CANCELLED,
        }:
            raise FulfillmentValidationError("Заявка закрыта для изменения партий")


def _merged_free(lines) -> tuple[FulfillmentLine, ...]:
    """FF-6, Issue.gs issueMergeFreePlan_: after a lot is removed, every FREE row (no lot, no reserve, no issue, not
    «есть, но не заведено») of one article + name + unit folds into the first such row — also rows that came from
    different positions of the composition; the need is summed. Any other row keeps its own quantity. A row marked
    «нет на складе» folds only with another marked row: a need nobody confirmed absent never takes the mark."""

    def free_key(line: FulfillmentLine) -> tuple[str, ...]:
        return (
            *(str(value or "").strip().casefold() for value in (line.article, line.name, line.unit)),
            "absent" if line.absent else "",
        )

    merged: list[FulfillmentLine] = []
    for line in lines:
        if not line.waiting:
            merged.append(line)
            continue
        existing_index = next(
            (
                index
                for index, candidate in enumerate(merged)
                if candidate.waiting and free_key(candidate) == free_key(line)
            ),
            None,
        )
        if existing_index is None:
            merged.append(line)
        else:
            existing = merged[existing_index]
            merged[existing_index] = replace(existing, requirement=existing.requirement + line.requirement)
    return tuple(merged)


@dataclass(frozen=True)
class KitReserve:
    """A techcard reserve: one КБ of a project holds part of one warehouse lot before its kit request exists.

    It sits in the lot's РЕЗЕРВ like a procurement «Со склада» cover. The kit request of the same project and КБ takes
    it over first after the project's covers (`consume`): the reserve moves to the kit line without leaving the lot,
    `consumed`/`consumed_by` keep the trace."""

    id: UUID
    project: str
    item_index: str
    article: str
    lot_id: UUID
    warehouse: str
    grn: str
    package: str
    unit: str
    quantity: Decimal
    created_at: datetime
    created_by: str
    consumed: Decimal = Decimal("0")
    consumed_by: str = ""
    released_at: datetime | None = None
    version: int = 1

    @property
    def active(self) -> bool:
        return self.quantity > 0

    @property
    def label(self) -> str:
        """«728К.2 · КБ1» — who holds the reserve, as the lot shows it."""
        return f"{self.project} · {self.item_index}" if self.item_index else self.project

    def release(self, now: datetime) -> KitReserve:
        if not self.active:
            raise FulfillmentValidationError("Резерв техкарты уже снят")
        return replace(self, quantity=Decimal("0"), released_at=now, version=self.version + 1)

    def consume(self, quantity: Decimal, request_number: str) -> KitReserve:
        amount = _positive(quantity, "Количество из резерва техкарты")
        if amount > self.quantity:
            raise FulfillmentValidationError("Комплектация берёт больше, чем держит резерв техкарты")
        numbers = [item for item in self.consumed_by.split(", ") if item]
        if request_number and request_number not in numbers:
            numbers.append(request_number)
        return replace(
            self,
            quantity=self.quantity - amount,
            consumed=self.consumed + amount,
            consumed_by=", ".join(numbers),
            version=self.version + 1,
        )

    def give_back(self, quantity: Decimal, request_number: str) -> KitReserve:
        """The kit line that took `quantity` over (`consume`) lets it go — «отменить скан»: the techcard holds it
        again. Only what that request consumed comes back, and never onto a released reserve."""
        amount = _positive(quantity, "Возврат в резерв техкарты")
        if self.released_at is not None:
            raise FulfillmentValidationError("Резерв техкарты уже снят — вернуть в него нельзя")
        if amount > self.consumed or request_number not in self.consumed_by.split(", "):
            raise FulfillmentValidationError("Заявка не брала столько из резерва техкарты")
        consumed = self.consumed - amount
        return replace(
            self,
            quantity=self.quantity + amount,
            consumed=consumed,
            consumed_by=self.consumed_by if consumed > 0 else "",
            version=self.version + 1,
        )
