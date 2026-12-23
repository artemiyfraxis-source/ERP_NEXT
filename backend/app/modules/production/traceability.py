"""Pure production-output, box, and consumption rules."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
import re
from typing import Iterable, Sequence
from uuid import UUID, uuid4

from app.shared.clock import as_utc

from .domain import ProductionValidationError
from .instrument_validity import is_expired


BOX_NUMBER = re.compile(r"^(\d{6})-?(\d)$")
# SUPPLYMAP issues 100000 + seq; ERP stays below it so both systems never hand out the same number.
# The same split holds for defect boxes «Б-»: ERP Б-000001…099999, SUPPLYMAP from Б-100001.
ERP_BOX_SEQUENCE_LIMIT = 99_999


def box_check_digit(sequence: int) -> int:
    """Luhn check digit over the six-digit body, as SUPPLYMAP `prodLuhn_`."""
    if sequence < 0 or sequence > 999_999:
        raise ProductionValidationError("Номер коробки вышел за пределы шестизначной серии")
    total = 0
    for offset, char in enumerate(reversed(f"{sequence:06d}")):
        digit = int(char)
        if offset % 2 == 0:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return (10 - total % 10) % 10


def format_box_number(sequence: int) -> str:
    return f"{sequence:06d}-{box_check_digit(sequence)}"


def issue_box_number(sequence: int) -> str:
    if sequence < 1 or sequence > ERP_BOX_SEQUENCE_LIMIT:
        raise ProductionValidationError("Серия номеров коробок ERP 000001–099999 исчерпана")
    return format_box_number(sequence)


def issue_defect_number(sequence: int) -> str:
    if sequence < 1 or sequence > ERP_BOX_SEQUENCE_LIMIT:
        raise ProductionValidationError("Серия номеров брака ERP Б-000001–099999 исчерпана")
    return format_box_number(sequence)


def validate_box_number(number: str) -> str:
    """Accept a hand-typed number (spaces, long dash, no hyphen) and return it as `dddddd-d`."""
    clean = re.sub(r"\s", "", str(number or "")).replace("–", "-").replace("—", "-")
    match = BOX_NUMBER.fullmatch(clean)
    if match is None:
        raise ProductionValidationError(
            f"«{str(number or '').strip()}» — не номер коробки: 6 цифр, дефис, контрольная цифра",
        )
    body, check = match.groups()
    if int(check) != box_check_digit(int(body)):
        raise ProductionValidationError("Номер коробки не прошёл проверку контрольной цифры")
    return f"{body}-{check}"


# Код коробки для подписи маркером (владелец, 13.10.2026): проект·КБ·дата·код сотрудника·номер,
# например «180К.11·КБ1·13.10·Б07·3». Номер — порядковый у этого сотрудника по этой КБ проекта за день.
# Шестизначный номер с контрольной цифрой остаётся ключом учёта; код — то, что пишут на коробке и по чему ищут.
BOX_CODE_SEPARATOR = "·"
BOX_CODE_PROJECT_LIMIT = 20
BOX_CODE_KB_LIMIT = 12
_KB = re.compile(r"(?:КБ|KB)[\s.\-]*(\d+)", re.IGNORECASE)
_CYRILLIC_INITIAL = re.compile(r"[А-ЯЁ]")
# Латиница, похожая на кириллицу: «180K.11» и «180К.11» на коробке пишутся одинаково.
_LOOKALIKE = str.maketrans("ABCEHKMOPTXY", "АВСЕНКМОРТХУ")


def box_code_kb(project: str, item: str) -> str:
    """КБ в коде: «КБ1» из «КБ1», «КБ-1», «591K.3.КБ1»; иное изделие — как есть, без пробелов и разделителя."""
    clean = re.sub(r"\s+", "", str(item or "")).replace(BOX_CODE_SEPARATOR, ".")
    match = _KB.search(clean)
    if match is not None:
        return f"КБ{int(match.group(1))}"
    prefix = re.sub(r"\s+", "", str(project or ""))
    if prefix and clean.casefold().startswith(f"{prefix}.".casefold()):
        clean = clean[len(prefix) + 1:]
    return clean[:BOX_CODE_KB_LIMIT] or "КБ"


FACTORY_NUMBER_LIMIT = 128
DESIGNATION_LIMIT = 64
# «Изделие» в заводском номере (владелец 27.11): «КБ<n>» или своё обозначение — «34.226» (НПК РТС), «120907/AA» (PN
# заказчика 708К.): буквы, цифры, «.», «/», «-», без пробелов и без точки по краям.
_DESIGNATION = re.compile(r"[0-9A-Za-zА-Яа-яЁё](?:[0-9A-Za-zА-Яа-яЁё./\-]*[0-9A-Za-zА-Яа-яЁё/\-])?")


def factory_project(project: str) -> str:
    """Проект в заводском номере: без пробелов и точки в конце («831К.» → «831К»), латинские двойники — кириллицей."""
    return re.sub(r"\s+", "", str(project or "")).upper().translate(_LOOKALIKE).rstrip(".")


def clean_designation(value: object) -> str | None:
    """Своё обозначение изделия технолога в хранимом виде: без пробелов и точек по краям, верхний регистр, латинские
    двойники — кириллицей («120907/aa» ≡ «120907/АА»: один счёт и одна уникальность); не обозначение — None."""
    text = re.sub(r"\s+", "", str(value or "")).strip(".")
    if len(text) > DESIGNATION_LIMIT or not _DESIGNATION.fullmatch(text):
        return None
    return text.upper().translate(_LOOKALIKE)


def default_designation(item: str) -> str | None:
    """«КБ<n>» позиции («КБ1», «КБ-1», «591K.3.КБ1» → «КБ1»); позиция не КБ — None."""
    match = _KB.search(re.sub(r"\s+", "", str(item or "")).replace(BOX_CODE_SEPARATOR, "."))
    return f"КБ{int(match.group(1))}" if match else None


def factory_number(project: str, designation: str, item_serial: int) -> str | None:
    """Заводской номер изделия «FRX.<проект>.<изделие>.<k>» (владелец 27.11): изделие — «КБ<n>» или своё обозначение,
    k без нулей, с 1, счёт по (проект, изделие). None — нет проекта или обозначения: заводской номер не выдаётся."""
    clean, product = factory_project(project), clean_designation(designation)
    if not clean or product is None or item_serial < 1:
        return None
    number = f"FRX.{clean}.{product}.{item_serial}"
    return number if len(number) <= FACTORY_NUMBER_LIMIT else None


_SCANNED_NUMBER = re.compile(r"FRX\..+\.0*([1-9]\d*)$", re.IGNORECASE)


def factory_number_key(text: str) -> tuple[str, int] | None:
    """Ключ сравнения скана с хранимым номером и k: регистр, пробелы, латинские двойники по одной букве («K/К», «A/А»)
    и нули в k не важны; точки и «/» в проекте и обозначении сохраняются; текст до «FRX.» («№ FRX.…») — не номер.
    «КВ1» и «КБ1» — разные ключи. Не заводской номер — None."""
    clean = re.sub(r"\s+", "", str(text or ""))
    match = _SCANNED_NUMBER.search(clean)
    if match is None:
        return None
    body = clean[match.start():match.start(1)].rstrip("0").upper().translate(_LOOKALIKE)
    return f"{body}{int(match.group(1))}", int(match.group(1))


def box_code_prefix(project: str, item: str, day: date, operator_code: str) -> str:
    """Код без порядкового номера: проект·КБ·дд.мм·код сотрудника."""
    clean_project = re.sub(r"\s+", "", str(project or "")).replace(BOX_CODE_SEPARATOR, ".")
    if not clean_project:
        raise ProductionValidationError("У задания нет проекта — код коробки не составить")
    worker = str(operator_code or "").strip()
    if not worker:
        raise ProductionValidationError("Нет кода сотрудника — код коробки не составить")
    return BOX_CODE_SEPARATOR.join((
        clean_project[:BOX_CODE_PROJECT_LIMIT], box_code_kb(project, item), day.strftime("%d.%m"), worker,
    ))


def box_code(prefix: str, sequence: int) -> str:
    if sequence < 1:
        raise ProductionValidationError("Порядковый номер коробки начинается с 1")
    return f"{prefix}{BOX_CODE_SEPARATOR}{sequence}"


def box_code_sequence(code: str, prefix: str) -> int | None:
    """Порядковый номер коробки из её кода, если код начинается этим префиксом; иначе None."""
    head = f"{prefix}{BOX_CODE_SEPARATOR}"
    tail = str(code or "")
    if not tail.startswith(head) or not tail[len(head):].isdigit():
        return None
    return int(tail[len(head):])


def next_box_code(prefix: str, existing: Iterable[str]) -> str:
    """Следующий код с этим префиксом: номер на единицу больше наибольшего уже выданного."""
    taken = [number for number in (box_code_sequence(code, prefix) for code in existing) if number is not None]
    return box_code(prefix, max(taken, default=0) + 1)


def box_code_key(text: str) -> str:
    """Ключ поиска по коду: без регистра, пробелов и разделителей, латиница-двойник — кириллицей.

    «180к.11 кб1 13.10 б07 3», «180К11·КБ1·1310·Б07·3» и сам код дают один ключ."""
    clean = str(text or "").upper().translate(_LOOKALIKE).replace("Ё", "Е")
    clean = re.sub(r"[\s.·•,;:/_\-–—]+", "", clean)
    return re.sub(r"КВ(?=\d)", "КБ", clean)  # «KB1» латиницей


def operator_short_code(name: str, personnel_number: str | None, taken: Iterable[str]) -> str:
    """Короткий код сотрудника для коробки: первая буква фамилии + табельный номер (если он из цифр и свободен),
    иначе + наименьший свободный двузначный номер среди сотрудников: «Б07». Не буква — «С» (сотрудник)."""
    surname = str(name or "").strip().upper().replace("Ё", "Е")
    first = surname[:1]
    initial = first if _CYRILLIC_INITIAL.fullmatch(first) else "С"
    # «О» и «З» от руки читаются как 0 и 3 — к ним вторая буква фамилии: «Орлов» → «ОР07».
    if initial in "ОЗ" and _CYRILLIC_INITIAL.fullmatch(surname[1:2] or "-"):
        initial += surname[1]
    busy = {str(code).upper() for code in taken}
    personnel = re.sub(r"\s+", "", str(personnel_number or ""))
    if personnel.isdigit() and len(personnel) <= 4:
        candidate = f"{initial}{int(personnel):02d}"
        if candidate not in busy:
            return candidate
    number = 1
    while f"{initial}{number:02d}" in busy:
        number += 1
    return f"{initial}{number:02d}"


class BoxStatus(str, Enum):
    OPEN = "Открыта"
    OPERATOR_CLOSED = "Закрыта оператором"
    CONFIRMED = "Подтверждена"
    RETURNED = "Возвращена"
    CONSUMED = "Израсходована"


# Одно подтверждение — ОТК (владелец, 13.10.2026: «ОТК подтверждает и все»). Мастер коробки больше не подтверждает:
# сданная коробка («Закрыта оператором») сразу годится на вход следующей операции. ОТК проверяет только выход
# финальной операции, а его никто не берёт на вход — поэтому «пройти мимо ОТК» через вход нельзя; на склад ГП
# коробка уходит только «Подтверждена» (это ставит приёмка ОТК) и с записью проверки. «Подтверждена» мастером —
# старые коробки до 13.10, они тоже годятся.
TAKEABLE_BOX = frozenset({BoxStatus.OPERATOR_CLOSED, BoxStatus.CONFIRMED})


class WorkStatus(str, Enum):
    ACTIVE = "В работе"
    PAUSED = "Пауза"
    COMPLETED = "Завершена"
    CANCELLED = "Отменена"


class DefectStatus(str, Enum):
    PENDING = "Ожидает решения"
    DECIDED = "Решение принято"


class DefectDisposition(str, Enum):
    REWORK = "Доработка"
    SCRAP = "Списание"
    USE_AS_IS = "Использовать как есть"


class SerialStatus(str, Enum):
    IN_PROGRESS = "В работе"
    QC_ACCEPTED = "Принято ОТК"
    FINISHED_GOODS = "Сдано на ГП"
    DEFECT = "Брак"
    # ОТК по изделиям (0224): «На доработку» или решение «Доработка» по браку — изделие у монтажника до «Сдать после доработки».
    REWORK = "На доработке"


def otk_accepted_status(status: str, in_box: bool) -> bool:
    """Записанный статус изделия говорит «принято ОТК»: «Принято ОТК» — да; «Сдано на ГП» — только если изделие принято
    коробкой ОТК (`current_box_id`): «Сдано на ГП» без коробки и решения ОТК — склад принял сам, паспорта и «принято» нет
    (владелец 18.12.2026). Одно правило для реестра, паспортов, доски и окна изделия."""
    return status == SerialStatus.QC_ACCEPTED.value or (status == SerialStatus.FINISHED_GOODS.value and in_box)


class InstrumentStatus(str, Enum):
    ACTIVE = "Действует"
    INACTIVE = "Не используется"
    UNVERIFIED = "Поверка не подтверждена"


class InstrumentKind(str, Enum):
    MEASURING = "Средство измерений"
    ACCESSORY = "Принадлежность"
    CONTROL = "Средство контроля"  # линейка, рулетка: поверка не требуется, годится только для «Размеры» в ОТК


class InstrumentCategory(str, Enum):
    """Категория записи реестра (03.12.2026, 0240): что подтверждает пригодность и префикс номера новой записи.

    Вид (`InstrumentKind`) — роль в ERP, категория — требование к подтверждению: СИ и ИО — средства измерений по виду
    (номер, дата и срок в полях поверки: у СИ — поверка, у ИО — аттестация), ВО — принадлежность или средство контроля,
    без поверки. Прежние номера не меняются: переходник «СИ.035» — категория ВО."""
    MEASURING = "СИ"
    TEST = "ИО"
    AUXILIARY = "ВО"


# Инв. № записи реестра в тексте: «СИ.035», «ИО.001», «ВО.012» — префикс любой категории (переномерация 04.12.2026).
INSTRUMENT_NUMBER_PATTERN = "(?:" + "|".join(category.value for category in InstrumentCategory) + r")\.\d{1,6}"
_LATIN_LOOKALIKES = str.maketrans("CBO", "СВО")  # «CИ», «BO» с латинской раскладки


def normalize_instrument_number(text: str) -> str | None:
    """«си.35», «CИ.035», «BO.7» → «СИ.035», «ВО.007»; не номер реестра — None."""
    match = re.fullmatch(r"([A-Za-zА-Яа-яЁё]{2})\s*\.\s*(\d{1,6})", text.strip())
    if match is None:
        return None
    prefix = match[1].upper().translate(_LATIN_LOOKALIKES)
    if prefix not in {category.value for category in InstrumentCategory}:
        return None
    return f"{prefix}.{int(match[2]):03d}"


def instrument_number_key(number: str) -> str:
    """Ключ сравнения номеров реестра: «си.35», « СИ.035 », «CИ.035» — один номер; нестандартный («СИ-014») —
    без пробелов и регистра."""
    text = str(number or "")
    return normalize_instrument_number(text) or "".join(text.split()).casefold()


def bare_number_candidates(digits: str) -> tuple[str, ...]:
    """«45» → («СИ.045», «ИО.045», «ВО.045»): у каждой категории своя последовательность, голый номер — любой из них."""
    if not digits.strip().isdigit():
        return ()
    return tuple(f"{category.value}.{int(digits):03d}" for category in InstrumentCategory)


CATEGORY_TITLES = {
    InstrumentCategory.MEASURING: "Средство измерений",
    InstrumentCategory.TEST: "Испытательное оборудование",
    InstrumentCategory.AUXILIARY: "Вспомогательное оборудование",
}


def default_category(kind: InstrumentKind) -> InstrumentCategory:
    return InstrumentCategory.MEASURING if kind == InstrumentKind.MEASURING else InstrumentCategory.AUXILIARY


def category_fits(kind: InstrumentKind, category: InstrumentCategory) -> bool:
    """СИ и ИО — только средство измерений; ВО — только принадлежность или средство контроля (ограничение БД 0240)."""
    return (category == InstrumentCategory.AUXILIARY) == (kind != InstrumentKind.MEASURING)


class InstrumentFileKind(str, Enum):
    PASSPORT = "Паспорт"
    VERIFICATION = "Свидетельство о поверке"
    MANUAL = "Руководство"
    OTHER = "Прочее"


def _quantity(value: Decimal, label: str, *, allow_zero: bool = False) -> Decimal:
    quantity = Decimal(value)
    if not quantity.is_finite() or quantity < 0 or (not allow_zero and quantity == 0):
        raise ProductionValidationError(f"{label} должно быть положительным числом")
    return quantity


def _positions(value: int | Iterable[int]) -> tuple[int, ...]:
    return (value,) if isinstance(value, int) else tuple(sorted(set(value)))


@dataclass(frozen=True)
class ProductionBox:
    id: UUID
    number: str | None
    version: int
    task_id: UUID
    operation_id: UUID
    item: str
    operation_position: int
    operator_id: UUID
    quantity: Decimal
    consumed: Decimal
    reserved: Decimal
    status: BoxStatus
    created_at: datetime
    rejected: Decimal = Decimal("0")
    closed_at: datetime | None = None
    closed_by: str | None = None
    confirmed_at: datetime | None = None
    confirmed_by: str | None = None
    return_reason: str = ""
    code: str | None = None  # код для подписи маркером (0119); у коробок до 0119 — None

    @property
    def available(self) -> Decimal:
        return self.quantity - self.consumed - self.reserved - self.rejected

    @classmethod
    def create(
        cls,
        *,
        task_id: UUID,
        operation_id: UUID,
        item: str,
        operation_position: int,
        operator_id: UUID,
        created_at: datetime,
    ) -> ProductionBox:
        return cls(
            id=uuid4(), number=None, version=1, task_id=task_id,
            operation_id=operation_id, item=str(item).strip(),
            operation_position=operation_position, operator_id=operator_id,
            quantity=Decimal("0"), consumed=Decimal("0"), reserved=Decimal("0"),
            status=BoxStatus.OPEN, created_at=created_at,
        )

    @classmethod
    def submitted(
        cls,
        *,
        task_id: UUID,
        operation_id: UUID,
        item: str,
        operation_position: int,
        operator_id: UUID,
        number: str,
        good: Decimal,
        actor: str,
        now: datetime,
        code: str | None = None,
    ) -> ProductionBox:
        """prodWorkSubmit_: one submission is one box, closed by the operator at once with the good pieces."""
        return cls(
            id=uuid4(), number=validate_box_number(number), code=code, version=1, task_id=task_id,
            operation_id=operation_id, item=str(item).strip(),
            operation_position=operation_position, operator_id=operator_id,
            quantity=_quantity(good, "Количество годных", allow_zero=True),
            consumed=Decimal("0"), reserved=Decimal("0"),
            status=BoxStatus.OPERATOR_CLOSED, created_at=now,
            closed_at=now, closed_by=str(actor).strip(),
        )

    def input_error(self, *, item: str, previous_position: int | Iterable[int], task_id: UUID | None = None) -> str:
        """prodInputError_: why this box cannot be an input of the operation ('' when it can).

        previous_position — номер этапа-входа или номера всех входов операции (сетевой график, ARCH-TRACK-2)."""
        label = self.number or "без номера"
        positions = _positions(previous_position)
        if self.status not in TAKEABLE_BOX:
            return f"Коробка {label} — «{self.status.value}»: брать можно только сданную коробку."
        if task_id is not None and self.task_id != task_id:
            return f"Коробка {label} — из другого производственного задания."
        if self.item.lower() != str(item).strip().lower():
            return f"Коробка {label} — от другого изделия ({self.item})."
        if self.operation_position not in positions:
            need = (
                f"нужен этап {positions[0]}" if len(positions) == 1
                else f"нужны этапы {', '.join(str(position) for position in positions)}"
            )
            return f"Коробка {label} — с этапа {self.operation_position}, а на вход {need}."
        if self.available <= 0:
            return f"Коробка {label} пустая."
        return ""

    def add_output(self, quantity: Decimal) -> ProductionBox:
        if self.status is not BoxStatus.OPEN:
            raise ProductionValidationError("Докладывать продукцию можно только в открытую коробку")
        return replace(
            self,
            quantity=self.quantity + _quantity(quantity, "Количество годных"),
            version=self.version + 1,
        )

    def reserve(self, quantity: Decimal, *, item: str, previous_position: int | Iterable[int]) -> ProductionBox:
        amount = _quantity(quantity, "Количество из коробки")
        if self.status not in TAKEABLE_BOX:
            raise ProductionValidationError("В работу можно брать только сданную коробку")
        if self.item != item:
            raise ProductionValidationError("В коробке другое изделие")
        if self.operation_position not in _positions(previous_position):
            raise ProductionValidationError("Коробка относится не к предыдущему этапу маршрута")
        if amount > self.available:
            raise ProductionValidationError("В коробке недостаточно доступного остатка")
        return replace(self, reserved=self.reserved + amount, version=self.version + 1)

    def release(self, quantity: Decimal) -> ProductionBox:
        amount = _quantity(quantity, "Снимаемый резерв")
        if amount > self.reserved:
            raise ProductionValidationError("Снимаемый резерв больше резерва коробки")
        return replace(self, reserved=self.reserved - amount, version=self.version + 1)

    def consume(self, quantity: Decimal) -> ProductionBox:
        amount = _quantity(quantity, "Расход")
        if amount > self.reserved:
            raise ProductionValidationError("Расход не был зарезервирован при начале работы")
        consumed = self.consumed + amount
        reserved = self.reserved - amount
        status = BoxStatus.CONSUMED if self.quantity - consumed - reserved == 0 else self.status
        return replace(
            self,
            consumed=consumed,
            reserved=reserved,
            status=status,
            version=self.version + 1,
        )

    def handoff(self) -> ProductionBox:
        if self.status is not BoxStatus.CONFIRMED:
            raise ProductionValidationError("На склад ГП можно сдать только подтверждённую коробку")
        if self.reserved != 0 or self.available <= 0:
            raise ProductionValidationError("Коробка зарезервирована или уже израсходована")
        consumed = self.consumed + self.available
        return replace(
            self,
            consumed=consumed,
            status=BoxStatus.CONSUMED if consumed + self.rejected == self.quantity else self.status,
            version=self.version + 1,
        )

    def qc_accept(self, rejected: Decimal, actor: str, now: datetime) -> ProductionBox:
        """Приёмка ОТК — единственное подтверждение коробки: «Закрыта оператором» → «Подтверждена» (брак ОТК
        снимается с остатка; всё в браке — «Израсходована»). Старая коробка, подтверждённая мастером до 13.10,
        принимается так же, её отметка подтверждения остаётся."""
        amount = _quantity(rejected, "Брак ОТК", allow_zero=True)
        if self.status not in TAKEABLE_BOX:
            raise ProductionValidationError(f"ОТК принимает только сданную коробку, а она «{self.status.value}»")
        if self.reserved != 0 or self.consumed != 0:
            raise ProductionValidationError("Из коробки уже брали штуки — ОТК её не принимает")
        if amount > self.available:
            raise ProductionValidationError("Брак ОТК превышает доступное количество коробки")
        total = self.rejected + amount
        legacy = self.status is BoxStatus.CONFIRMED
        return replace(
            self, rejected=total,
            status=BoxStatus.CONSUMED if self.consumed + total == self.quantity else BoxStatus.CONFIRMED,
            confirmed_at=self.confirmed_at if legacy else now,
            confirmed_by=self.confirmed_by if legacy else str(actor).strip(),
            version=self.version + 1,
        )

    def close(self, number: str, actor: str, now: datetime) -> ProductionBox:
        if self.status is not BoxStatus.OPEN:
            raise ProductionValidationError("Закрыть можно только открытую коробку")
        if self.quantity <= 0:
            raise ProductionValidationError("Пустую коробку закрыть нельзя")
        assigned = validate_box_number(number)
        if self.number is not None and self.number != assigned:
            raise ProductionValidationError("Номер возвращённой коробки менять нельзя")
        return replace(
            self, number=assigned, status=BoxStatus.OPERATOR_CLOSED,
            closed_at=now, closed_by=str(actor).strip(), version=self.version + 1,
            return_reason="",
        )

    def confirm(self, actor: str, now: datetime) -> ProductionBox:
        """Подтверждение мастером — до 13.10.2026; маршрута больше нет (подтверждает ОТК, `qc_accept`). Остаётся для
        событий `production.box_confirmed` в журнале и их отката тестовых нажатий."""
        if self.status is not BoxStatus.OPERATOR_CLOSED:
            raise ProductionValidationError("Подтвердить можно только закрытую оператором коробку")
        return replace(
            self, status=BoxStatus.CONFIRMED, confirmed_at=now,
            confirmed_by=str(actor).strip(), version=self.version + 1,
        )

    def return_to_operator(self, reason: str) -> ProductionBox:
        clean = str(reason or "").strip()
        if self.status is not BoxStatus.OPERATOR_CLOSED:
            raise ProductionValidationError("Вернуть можно только закрытую оператором коробку")
        if self.reserved != 0 or self.consumed != 0:
            raise ProductionValidationError("Из коробки уже брали штуки — вернуть её нельзя")
        if not clean:
            raise ProductionValidationError("Причина возврата обязательна")
        return replace(self, status=BoxStatus.RETURNED, return_reason=clean, version=self.version + 1)

    def correct(
        self, *, replaced_good: Decimal, good: Decimal, operator_id: UUID, actor: str, now: datetime,
    ) -> ProductionBox:
        """Replace one output's good quantity in a returned box and hand it back to ОТК (`prodWorkFix_`)."""
        label = self.number or "без номера"
        if self.status is not BoxStatus.RETURNED:
            raise ProductionValidationError(f"Коробка {label} не возвращена — исправлять нечего")
        if self.operator_id != operator_id:
            raise ProductionValidationError(f"Коробку {label} сдавал другой оператор")
        quantity = (
            self.quantity
            - _quantity(replaced_good, "Исправляемое количество годных", allow_zero=True)
            + _quantity(good, "Количество годных", allow_zero=True)
        )
        if quantity < 0:
            raise ProductionValidationError("Исправление уводит количество коробки ниже нуля")
        return replace(
            self, quantity=quantity, status=BoxStatus.OPERATOR_CLOSED,
            closed_at=now, closed_by=str(actor).strip(), return_reason="",
            version=self.version + 1,
        )

    def give_back(self, quantity: Decimal) -> ProductionBox:
        """Return pieces a corrected output no longer takes; an emptied box becomes usable again."""
        amount = _quantity(quantity, "Возврат во входную коробку")
        if self.status not in (*TAKEABLE_BOX, BoxStatus.CONSUMED):
            raise ProductionValidationError("Вернуть можно только в сданную или израсходованную коробку")
        if amount > self.consumed:
            raise ProductionValidationError("Возврат больше расхода коробки")
        # Израсходованная снова годится: «Подтверждена», если её подтверждали, иначе — как сдал монтажник.
        status = self.status
        if status is BoxStatus.CONSUMED:
            status = BoxStatus.CONFIRMED if self.confirmed_at is not None else BoxStatus.OPERATOR_CLOSED
        return replace(self, consumed=self.consumed - amount, status=status, version=self.version + 1)


def _count(value: Decimal) -> str:
    return format(Decimal(value).normalize(), "f")


def pick_inputs(sources: Sequence[ProductionBox], quantity: Decimal) -> tuple[WorkInput, ...]:
    """Take `quantity` from handed-in boxes in the given order, as SUPPLYMAP `prodPick_`."""
    usable = [box for box in sources if box.status in TAKEABLE_BOX and box.available > 0]
    left = Decimal(quantity)
    taken: list[WorkInput] = []
    for box in usable:
        if left <= 0:
            break
        amount = min(box.available, left)
        taken.append(WorkInput(box.id, amount))
        left -= amount
    if left > 0:
        have = sum((box.available for box in usable), Decimal("0"))
        raise ProductionValidationError(
            f"Добрать {_count(quantity)} шт не из чего: во входных коробках {_count(have)} шт",
        )
    return tuple(taken)


def give_back_inputs(taken: Sequence[WorkInput], quantity: Decimal) -> tuple[WorkInput, ...]:
    """Return `quantity` to the boxes it was taken from, latest first, as SUPPLYMAP `prodGiveBack_`."""
    left = Decimal(quantity)
    returned: list[WorkInput] = []
    for item in reversed(taken):
        if left <= 0:
            break
        amount = min(item.quantity, left)
        if amount > 0:
            returned.append(WorkInput(item.box_id, amount))
            left -= amount
    if left > 0:
        raise ProductionValidationError(
            f"Вернуть {_count(quantity)} шт некуда: из входных коробок взято меньше",
        )
    return tuple(returned)


@dataclass(frozen=True)
class InputStage:
    """Вход операции при исполнении (сетевой график, ARCH-TRACK-2): этап задания, чьи коробки операция берёт,
    и сколько его штук идёт на одну её штуку (per_unit ребра).

    Коробка относится к входу по номеру этапа: в задании номер этапа однозначен (это и есть операция-вход), а
    коробка другого задания того же изделия идёт по номеру этапа, как в SUPPLYMAP `prodInputError_`."""
    operation_id: UUID
    position: int
    name: str = ""
    per_unit: Decimal = Decimal(1)

    @property
    def label(self) -> str:
        return f"{self.position} «{self.name}»" if self.name else str(self.position)


def stages_text(stages: Sequence[InputStage], *, named: bool = False) -> str:
    """«этапа 2» / «этапов 1, 2» — для сообщений оператору."""
    parts = [stage.label if named else str(stage.position) for stage in stages]
    return f"этапа {parts[0]}" if len(parts) == 1 else f"этапов {', '.join(parts)}"


def missing_stages(stages: Sequence[InputStage], boxes: Sequence[ProductionBox]) -> tuple[InputStage, ...]:
    """Входы операции, из которых не взято ни одной коробки: сборка начинается только со всеми входами."""
    have = {box.operation_position for box in boxes}
    return tuple(stage for stage in stages if stage.position not in have)


OVER_INPUTS_HINT = "Сдать больше, чем в коробках, можно только с подтверждением в окне."


class OverInputsRefused(ProductionValidationError):
    """Сдача (или исправление вверх) больше, чем во входных коробках, без подтверждения `over_inputs`. API отдаёт её
    разобранной (`code: "over_inputs"`, `available`, `requested` — штуки выхода; `message`): окна сдачи и исправления
    узнают отказ по коду, а не по тексту, и просят подтвердить с тем, что в коробках сейчас."""

    code = "over_inputs"

    def __init__(self, message: str, *, available: Decimal, requested: Decimal):
        super().__init__(message)
        self.available = available
        self.requested = requested


def take_inputs(stages: Sequence[InputStage], sources: Sequence[ProductionBox], quantity: Decimal, *,
                over_inputs: bool = False) -> tuple[WorkInput, ...]:
    """prodPick_ по каждому входу операции: на `quantity` штук выхода с этапа-входа берётся quantity × per_unit
    его штук из его коробок по порядку ввода.

    Один вход и в его коробках меньше нужного (владелец, пока цех пробует; обход 17.12 MYOPS-05: в коробке 37, сдают
    40): без подтверждения (`over_inputs`) — отказ с тем, что лежит в коробках СЕЙЧАС (напарник мог взять часть, пока
    окно было открыто); с подтверждением — берётся всё, что лежит в коробках, сверх них выход записывается без входной
    коробки (`unbacked_inputs`; рёбра расхода 37 из 40 — недостача видна в прослеживаемости). Отказ всегда: во входных
    коробках ничего (их забрал напарник) и у сборки, где не хватает одного из входов. Предел задания проверяет
    `execution.record_work_output`."""
    taken: list[WorkInput] = []
    for stage in stages:
        own = [box for box in sources if box.operation_position == stage.position]
        need = Decimal(quantity) * stage.per_unit
        have = sum((box.available for box in own), Decimal("0"))
        if have < need:
            if len(stages) > 1:
                raise ProductionValidationError(
                    f"С этапа {stage.label} во входных коробках {_count(have)} шт, а на {_count(quantity)} шт "
                    f"нужно {_count(need)} ({_count(stage.per_unit)} на одну).",
                )
            if have <= 0:
                raise ProductionValidationError(
                    f"Во входных коробках этапа {stage.label} ничего не осталось — начните работу с другой коробкой.",
                )
            if not over_inputs:
                raise _over_inputs(stage, have, need, quantity, "сдаёте")
            need = have
        taken.extend(pick_inputs(own, need))
    return tuple(taken)


def _over_inputs(stage: InputStage, have: Decimal, need: Decimal, quantity: Decimal, verb: str) -> OverInputsRefused:
    """«Во входных коробках сейчас 7 шт, а вы сдаёте 37 (годные + брак). …» — с тем, что лежит в коробках сейчас;
    `available` / `requested` — в штуках выхода (в коробках ÷ per_unit и сдаваемое)."""
    per_unit = stage.per_unit if stage.per_unit > 0 else Decimal(1)
    if stage.per_unit == 1:
        message = f"Во входных коробках сейчас {_count(have)} шт, а вы {verb} {_count(quantity)} (годные + брак). {OVER_INPUTS_HINT}"
    else:
        message = (f"С этапа {stage.label} во входных коробках сейчас {_count(have)} шт, а на {_count(quantity)} шт нужно "
                   f"{_count(need)} ({_count(stage.per_unit)} на одну). {OVER_INPUTS_HINT}")
    return OverInputsRefused(message, available=have / per_unit, requested=Decimal(quantity))


def unbacked_inputs(stages: Sequence[InputStage], taken: Sequence[WorkInput], boxes: dict[UUID, ProductionBox],
                    pieces: Decimal) -> Decimal:
    """Сколько штук выхода записано без входной коробки: у единственного входа — pieces − взятое нетто ÷ per_unit
    (сдача сверх коробок с подтверждением). У сборки сдача сверх коробок не проходит — 0. `taken` — нетто по коробкам."""
    if len(stages) != 1:
        return Decimal(0)
    per_unit = stages[0].per_unit if stages[0].per_unit > 0 else Decimal(1)
    backed = sum((item.quantity for item in taken), Decimal(0))
    return max(Decimal(0), Decimal(pieces) - backed / per_unit)


def correction_moves(
    stages: Sequence[InputStage],
    taken: Sequence[WorkInput],
    boxes: dict[UUID, ProductionBox],
    delta: Decimal,
    *,
    before: Decimal = Decimal(0),
    over_inputs: bool = False,
) -> tuple[WorkInput, ...]:
    """prodWorkFix_ по каждому входу: разница в штуках выхода × per_unit добирается из тех же коробок этого
    входа (delta > 0) или возвращается в них, последние — первыми (delta < 0). `taken` — нетто по коробкам,
    `boxes` — те из них, что есть в учёте, `before` — штук в исправляемой записи. Один вход — все взятые коробки его,
    как до сетевого графика.

    Сдача сверх коробок (обход 17.12): при уменьшении сначала снимаются штуки, записанные без входной коробки (`before`
    × per_unit − взятое), и только остаток возвращается в коробки — иначе в коробку вернулись бы штуки, которых в ней
    не было. При увеличении у единственного входа и нехватке в коробках — как при сдаче: без подтверждения отказ с
    тем, что в коробках сейчас; с подтверждением берётся всё, что есть, остальное — без входной коробки."""
    moves: list[WorkInput] = []
    for stage in stages:
        own = [item for item in taken if len(stages) == 1 or (
            item.box_id in boxes and boxes[item.box_id].operation_position == stage.position
        )]
        amount = abs(Decimal(delta)) * stage.per_unit
        if delta > 0:
            sources = [boxes[item.box_id] for item in own if item.box_id in boxes]
            have = sum((box.available for box in sources if box.status in TAKEABLE_BOX), Decimal(0))
            if len(stages) == 1 and have < amount:
                # Как при сдаче: во входных коробках ничего — отказ и с подтверждением (ревью #1466).
                if have <= 0:
                    raise ProductionValidationError(
                        f"Во входных коробках этапа {stage.label} ничего не осталось — исправить на большее число нельзя.",
                    )
                if not over_inputs:
                    raise _over_inputs(stage, have, amount, Decimal(delta), "добавляете")
                amount = have
            if amount > 0:
                moves.extend(pick_inputs(sources, amount))
        elif delta < 0:
            backed = sum((item.quantity for item in own), Decimal(0))
            unbacked = max(Decimal(0), Decimal(before) * stage.per_unit - backed)
            amount -= min(unbacked, amount)
            if amount > 0:
                moves.extend(give_back_inputs(own, amount))
    return tuple(moves)


@dataclass(frozen=True)
class WorkSession:
    id: UUID
    task_id: UUID
    operation_id: UUID
    operator_id: UUID
    started_at: datetime
    status: WorkStatus
    pause_started_at: datetime | None = None
    pause_seconds: int = 0

    @classmethod
    def start(cls, task_id: UUID, operation_id: UUID, operator_id: UUID, now: datetime) -> WorkSession:
        return cls(uuid4(), task_id, operation_id, operator_id, now, WorkStatus.ACTIVE)

    def pause(self, now: datetime) -> WorkSession:
        if self.status is not WorkStatus.ACTIVE:
            raise ProductionValidationError("Поставить на паузу можно только активную работу")
        return replace(self, status=WorkStatus.PAUSED, pause_started_at=now)

    def resume(self, now: datetime) -> WorkSession:
        if self.status is not WorkStatus.PAUSED or self.pause_started_at is None:
            raise ProductionValidationError("Продолжить можно только работу на паузе")
        pause_started_at = self.pause_started_at
        if pause_started_at.tzinfo is None and now.tzinfo is not None:
            pause_started_at = pause_started_at.replace(tzinfo=now.tzinfo)
        elif pause_started_at.tzinfo is not None and now.tzinfo is None:
            pause_started_at = pause_started_at.replace(tzinfo=None)
        elapsed = max(0, int((as_utc(now) - as_utc(pause_started_at)).total_seconds()))  # по UTC: не по часам стены
        return replace(
            self, status=WorkStatus.ACTIVE, pause_started_at=None,
            pause_seconds=self.pause_seconds + elapsed,
        )

    def running_seconds(self, now: datetime) -> int:
        """Фактическое время работы: от начала до now за вычетом пауз (идущая пауза — до now тоже не считается)."""
        session = self.resume(now) if self.status is WorkStatus.PAUSED else self
        started_at = session.started_at
        if started_at.tzinfo is None and now.tzinfo is not None:
            started_at = started_at.replace(tzinfo=now.tzinfo)
        elif started_at.tzinfo is not None and now.tzinfo is None:
            started_at = started_at.replace(tzinfo=None)
        return max(0, int((as_utc(now) - as_utc(started_at)).total_seconds()) - session.pause_seconds)

    def complete(self, now: datetime) -> WorkSession:
        session = self.resume(now) if self.status is WorkStatus.PAUSED else self
        if session.status is not WorkStatus.ACTIVE:
            raise ProductionValidationError("Завершить можно только текущую работу")
        return replace(session, status=WorkStatus.COMPLETED)

    def cancel(self) -> WorkSession:
        if self.status not in (WorkStatus.ACTIVE, WorkStatus.PAUSED):
            raise ProductionValidationError("Отменить можно только текущую работу")
        return replace(self, status=WorkStatus.CANCELLED, pause_started_at=None)


@dataclass(frozen=True)
class WorkInput:
    box_id: UUID
    quantity: Decimal


@dataclass(frozen=True)
class MaterialInput:
    fulfillment_line_id: UUID
    quantity: Decimal


@dataclass(frozen=True)
class MaterialSource:
    fulfillment_line_id: UUID
    article: str
    name: str
    unit: str
    grn: str
    package: str
    issued: Decimal
    consumed: Decimal
    reserved: Decimal

    @property
    def available(self) -> Decimal:
        return self.issued - self.consumed - self.reserved


@dataclass(frozen=True)
class ProductionOutput:
    id: UUID
    session_id: UUID | None
    task_id: UUID
    operation_id: UUID
    operator_id: UUID
    started_at: datetime
    finished_at: datetime
    pause_seconds: int
    good_quantity: Decimal
    defect_quantity: Decimal
    output_box_id: UUID
    correction_of_id: UUID | None = None
    # Сдача после доработки (0263): годные по записи брака с решением «Доработка» — без входов и без брака.
    rework_of_defect_id: UUID | None = None


@dataclass(frozen=True)
class ConsumptionEdge:
    id: UUID
    source_box_id: UUID
    target_box_id: UUID
    quantity: Decimal
    output_id: UUID


@dataclass(frozen=True)
class MaterialConsumption:
    id: UUID
    fulfillment_line_id: UUID
    target_box_id: UUID
    quantity: Decimal
    output_id: UUID
    grn: str
    package: str


@dataclass(frozen=True)
class FinishedGoodsReceipt:
    id: UUID
    source_box_id: UUID
    finished_good_id: UUID
    grn: str
    quantity: Decimal
    received_at: datetime


@dataclass(frozen=True)
class DefectRecord:
    id: UUID
    number: str
    version: int
    created_at: datetime
    output_id: UUID
    source_box_id: UUID
    task_id: UUID
    operation_id: UUID
    operator_id: UUID
    quantity: Decimal
    character: str
    description: str
    status: DefectStatus = DefectStatus.PENDING
    replaced_by_output_id: UUID | None = None

    @classmethod
    def create(
        cls, *, number: str, output_id: UUID, source_box_id: UUID,
        task_id: UUID, operation_id: UUID, operator_id: UUID,
        quantity: Decimal, character: str, description: str, created_at: datetime,
    ) -> DefectRecord:
        clean_character = str(character or "").strip()
        clean_description = str(description or "").strip()
        # Описание по желанию (10.12): типовой брак из ЭТК выбирают плиткой; для «Другое…» его требует окно сдачи.
        if not clean_character:
            raise ProductionValidationError("Для брака обязателен характер")
        return cls(
            id=uuid4(), number=f"Б-{validate_box_number(number)}", version=1,
            created_at=created_at, output_id=output_id, source_box_id=source_box_id,
            task_id=task_id, operation_id=operation_id, operator_id=operator_id,
            quantity=_quantity(quantity, "Количество брака"),
            character=clean_character, description=clean_description,
        )

    def decide(self) -> DefectRecord:
        if self.replaced_by_output_id is not None:
            raise ProductionValidationError(
                f"Запись брака {self.number} заменена исправлением — решение по новой записи",
            )
        if self.status is not DefectStatus.PENDING:
            raise ProductionValidationError("Решение по браку уже принято")
        return replace(self, status=DefectStatus.DECIDED, version=self.version + 1)

    def rework_handed(self, disposition: DefectDisposition | None, reworked: Decimal, quantity: Decimal) -> DefectRecord:
        """«Сдать после доработки» N шт по этой записи: решение «Доработка», запись не заменена исправлением, N — целое
        больше нуля (целое — проверяет исполнение по единице выхода операции) и не больше «брак − уже доработано».
        Версия +1: две сдачи по одной загрузке формы не пройдут."""
        if self.replaced_by_output_id is not None:
            raise ProductionValidationError(f"Запись брака {self.number} заменена исправлением — сдавайте по новой записи")
        if self.status is not DefectStatus.DECIDED or disposition is not DefectDisposition.REWORK:
            raise ProductionValidationError(f"По браку {self.number} нет решения «Доработка» — сдавать после доработки нечего")
        amount = Decimal(quantity)
        if not amount.is_finite() or amount <= 0:
            raise ProductionValidationError("Сдать после доработки — больше нуля")
        left = self.quantity - Decimal(reworked)
        if amount > left:
            raise ProductionValidationError(
                f"По браку {self.number} доработать можно ещё {_count(max(left, Decimal(0)))} шт из {_count(self.quantity)}"
                f" — {_count(amount)} шт больше",
            )
        return replace(self, version=self.version + 1)

    def rest_scrapped(self, disposition: DefectDisposition | None, reworked: Decimal) -> tuple[DefectRecord, Decimal]:
        """«Списать остаток доработки» (PB-2a-B2 п. 3): остаток «Доработки», который оказался браком, — «Списание».
        Только у действующей записи с решением «Доработка» и остатком больше нуля; версия +1 (форма устарела).
        Возвращает запись и списанный остаток."""
        if self.replaced_by_output_id is not None:
            raise ProductionValidationError(f"Запись брака {self.number} заменена исправлением — решение по новой записи")
        if self.status is not DefectStatus.DECIDED or disposition is not DefectDisposition.REWORK:
            raise ProductionValidationError(f"По браку {self.number} нет решения «Доработка» — списывать остаток нечего")
        left = self.quantity - Decimal(reworked)
        if left <= 0:
            raise ProductionValidationError(f"По браку {self.number} доработано всё — списывать нечего")
        return replace(self, version=self.version + 1), left

    def rework_cancelled(self, disposition: DefectDisposition | None) -> DefectRecord:
        """«Отменить сдачу после доработки» (PB-2a-B2 п. 1): штуки сдачи снова «осталось доработать» — только пока
        решение по записи «Доработка» (списанный остаток назад в доработку не возвращается). Версия +1."""
        if disposition is not DefectDisposition.REWORK:
            raise ProductionValidationError(
                f"По браку {self.number} решение уже «{disposition.value if disposition else 'нет'}» — "
                "сдачу после доработки не отменить")
        return replace(self, version=self.version + 1)

    def mark_replaced(self, output_id: UUID) -> DefectRecord:
        """Quantity, status and decision stay as recorded; only the replacement is noted."""
        if self.replaced_by_output_id is not None:
            raise ProductionValidationError(f"Запись брака {self.number} уже заменена")
        return replace(self, replaced_by_output_id=output_id, version=self.version + 1)


@dataclass(frozen=True)
class DefectDecision:
    id: UUID
    defect_id: UUID
    disposition: DefectDisposition
    decided_by: str
    decided_at: datetime
    act_reference: str


@dataclass(frozen=True)
class MeasurementInstrument:
    id: UUID
    version: int
    inventory_number: str
    name: str
    instrument_type: str
    verification_number: str | None
    verified_at: datetime | None
    verification_due: datetime | None
    status: InstrumentStatus
    kind: InstrumentKind = InstrumentKind.MEASURING
    parent_id: UUID | None = None
    serial_number: str = ""
    manufacturer: str = ""
    doc_designation: str = ""
    quantity: int = 1
    storage_location: str = ""
    warehouse_grn: str = ""
    warehouse_writeoff_id: UUID | None = None
    vna_app: str = ""
    article: str = ""
    notes: str = ""
    measurement_category: str = ""
    custom_fields: dict = field(default_factory=dict)
    category: InstrumentCategory | None = None  # не задана — по виду (`default_category`)

    def __post_init__(self) -> None:
        if self.category is None:
            object.__setattr__(self, "category", default_category(self.kind))

    def validate_for(self, moment: datetime, *, allow_control: bool = False) -> None:
        """`allow_control` — проверка «Размеры» в ОТК: средство контроля без поверки годится, пока оно в работе."""
        if self.kind is InstrumentKind.CONTROL:
            if not allow_control:
                raise ProductionValidationError(
                    f"{self.inventory_number} — средство контроля без поверки: годится только для проверки «Размеры»")
            if self.status is not InstrumentStatus.ACTIVE:
                raise ProductionValidationError(f"СИ {self.inventory_number} не используется")
            return
        if self.kind is InstrumentKind.ACCESSORY:
            raise ProductionValidationError(f"{self.inventory_number} — принадлежность, не средство измерений")
        evidence, label = ("Аттестация", "ИО") if self.category == InstrumentCategory.TEST else ("Поверка", "СИ")
        if self.status is InstrumentStatus.UNVERIFIED:
            raise ProductionValidationError(f"{evidence} {label} {self.inventory_number} не подтверждена")
        if self.status is not InstrumentStatus.ACTIVE:
            raise ProductionValidationError(f"{label} {self.inventory_number} не используется")
        if not self.verification_number or not self.verification_number.strip() or self.verified_at is None or self.verification_due is None:
            raise ProductionValidationError(f"{evidence} {label} {self.inventory_number} не подтверждена")
        if is_expired(self.verification_due, moment):  # включительно по дате цеха: instrument_validity
            raise ProductionValidationError(f"{evidence} {label} {self.inventory_number} истекла")


@dataclass(frozen=True)
class InstrumentFile:
    id: UUID
    instrument_id: UUID
    kind: InstrumentFileKind
    file_name: str
    size: int
    uploaded_at: datetime
    uploaded_by: UUID
    uploaded_by_name: str
    content: bytes | None = None
    is_reference: bool = False
    # Файл замера .s2p (0271): когда замерено и когда калиброван ВАЦ — стенные часы цеха, как их печатает паспорт СИ.
    measured_local: datetime | None = None
    calibrated_local: datetime | None = None


@dataclass(frozen=True)
class QcInspection:
    id: UUID
    box_id: UUID
    inspector_id: UUID
    inspected_at: datetime
    accepted: int
    rejected: int
    defect_number: str | None
    defect_character: str
    defect_description: str
    instrument_ids: tuple[UUID, ...]


@dataclass(frozen=True)
class QcDecision:
    id: UUID
    inspection_id: UUID
    disposition: DefectDisposition
    decided_by: str
    decided_at: datetime
    act_reference: str


@dataclass(frozen=True)
class SerialUnit:
    id: UUID
    serial_number: str
    task_id: UUID
    position: int
    status: SerialStatus
    current_box_id: UUID | None = None
    finished_goods_grn: str | None = None
    # Заводской номер изделия (владелец 27.11): k — «№ изделия» {№} напечатанной этикетки, изделие — «КБ<n>» или своё
    # обозначение, номер — FRX.<проект>.<изделие>.<k>. Выдаётся при печати этикетки, хранится и не переиспользуется;
    # у старых изделий и до печати — None.
    item_serial: int | None = None
    product_designation: str | None = None
    factory_number: str | None = None
