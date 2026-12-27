"""Справочник заказчиков отгрузки: ключи сравнения и правила записи (заказчик, адрес, получатель). Заказчик — по ИНН, а пока ИНН неизвестен — по названию без регистра,
кавычек и лишних пробелов (форма собственности ООО/АО остаётся: «ООО МЕГАТРОН» и «АО МЕГАТРОН» — разные)."""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Hashable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime

from app.shared.inn import OWN_INNS, inn_valid

from .domain import OWN_COURIER, PICKUP_REFUSAL, DeliveryTerms, ShippingValidationError, normalize_phone_input, normalized_name
from .normalize_rules import _PICKUP, fix_quotes, normalize_address, normalize_carrier

_INN = re.compile(r"(?i)\bинн[\s:№#.=]*([0-9]{10}(?:[0-9]{2})?)(?!\d)")
_INN_FRAGMENT = re.compile(r"(?i)[,;(]?\s*\bинн[\s:№#.=]*\d{10}(?:\d{2})?(?!\d)\)?")


def valid_inn(value: object) -> str | None:
    digits = str(value or "").strip()
    return digits if re.fullmatch(r"[0-9]{10}|[0-9]{12}", digits) else None


def extract_inn(*texts: object) -> str | None:
    """ИНН, который кто-то вписал в текст («ООО Рога, ИНН 7701234567»); иначе None."""
    for text in texts:
        found = _INN.search(str(text or ""))
        if found:
            return found.group(1)
    return None


def matching_inn(name: object, inn: object = None) -> str | None:
    """ИНН, по которому узнают заказчика: переданный или вписанный в название. Не проходящий проверку контрольных цифр (и наш
    собственный) — как будто его нет: по опечатке заказчика не ищут и ни к кому её не приписывают."""
    for number in (valid_inn(inn), extract_inn(name)):
        if number and inn_valid(number) and number not in OWN_INNS:
            return number
    return None


def clean_name(text: object) -> str:
    """Отображаемое название: без «ИНН …», кавычки приведены к «ёлочкам»; несбалансированные остаются как были."""
    value = re.sub(r"\s+", " ", _INN_FRAGMENT.sub("", str(text or ""))).strip(" ,;")
    quoted = fix_quotes(value)
    return value if quoted.manual else quoted.text


_LEGAL_OOO = re.compile(r"^(?:ооо|общество с ограниченной ответственностью)(?:\s+|$)")


def _fold_name(name: object) -> str:
    """Название без ИНН, регистра, кавычек, знаков препинания и лишних пробелов (ё = е)."""
    def fold(text: str) -> str:
        return re.sub(r"\s+", " ", re.sub(r"[\W_]+", " ", text.casefold().replace("ё", "е"))).strip()
    # Вместо названия написан один ИНН — он и есть написание.
    return fold(_INN_FRAGMENT.sub("", str(name or ""))) or fold(str(name or ""))


def customer_key(name: object) -> str:
    """Ключ заказчика: ООО «Х», "Х", Х, «ЯНДЕКС.ИСПЫТАНИЯ» и «ЯНДЕКС ИСПЫТАНИЯ» — один заказчик. Приставка ООО отбрасывается,
    другие формы (АО, ИП …) остаются: «АО МЕГАТРОН» и «МЕГАТРОН» — разные."""
    folded = _fold_name(name)
    return bounded_key(_LEGAL_OOO.sub("", folded) or folded)


def spelling(name: object) -> tuple[str, str]:
    """Одно и то же название: ключ и ИНН, вписанный в текст (с ошибкой — не в счёт)."""
    return customer_key(name), matching_inn(name) or ""


KEY_LIMIT = 400  # колонки ключей — String(512): длинное значение (адрес из 2000 знаков) ключуется хэшем, а не обрезкой


def bounded_key(key: str) -> str:
    """Ключ не длиннее колонки: короткие как есть, длинные — префикс и sha256 всего значения (разные адреса не сливаются)."""
    if len(key) <= KEY_LIMIT:
        return key
    return key[:200] + "#" + hashlib.sha256(key.encode("utf-8")).hexdigest()


_GENERIC = re.compile(r"(?i)^(?:ип\b.*|частное лицо|физ(?:ическое)?\.? ?лицо|физлицо|частник|самовывоз|без названия|не указан\w*)$")


def is_generic_name(name: object) -> bool:
    """«ИП …», «Частное лицо», одно короткое слово без формы собственности: по такому названию разные заказчики
    сливались бы в одного, поэтому без ИНН подсказок между проектами нет."""
    key = _fold_name(name)  # с формой собственности: «ООО Мега» — уже не одно слово
    words = key.split()
    return not key or bool(_GENERIC.match(key)) or (len(words) == 1 and len(key) <= 12)


# ------------------------------------------------------------------ похожие названия

# Формы собственности и слова, которые есть у многих: общим у двух организаций они не считаются.
_FORMS = frozenset((
    "ооо оао зао пао нао ао ип нпо нпп нпф фгуп фгбу мтк общество ограниченной ответственностью акционерное публичное закрытое открытое "
    "индивидуальный предприниматель").split())
_COMMON = frozenset((
    "завод заводы группа компания фирма предприятие производство производственная производственный научно научный научная технический техническая "
    "технологии технология системы система приборы прибор центр институт бюро электроника инженерный инжиниринг торговый торговая холдинг сервис").split())
SIMILAR_LIMIT = 5


def _name_words(name: object) -> list[str]:
    words = _fold_name(name).replace("э", "е").split()
    return [word for word in words if word not in _FORMS and word != "с"] or words


def _allowed(length: int) -> int:
    """Сколько букв могут разойтись: «Вега» и «Мега» — разные, «Ромашка» и «Ромашко» похожи, у длинного названия — две."""
    return 0 if length < 5 else 1 if length < 9 else 2


def _edits(one: str, other: str) -> int:
    """Правок до совпадения: вставить, убрать, заменить букву, переставить соседние."""
    before: list[int] = []
    row = list(range(len(other) + 1))
    for i, a in enumerate(one, 1):
        before, last, row = row, before, [i]
        for j, b in enumerate(other, 1):
            row.append(min(before[j] + 1, row[j - 1] + 1, before[j - 1] + (a != b)))
            if i > 1 and j > 1 and a == other[j - 2] and one[i - 2] == b:
                row[j] = min(row[j], last[j - 2] + 1)
    return row[-1]


def _near(one: str, other: str) -> int | None:
    """Правок между написаниями, если их не больше дозволенного. Разные цифры — разные организации («Цех 12» и «Цех 13»)."""
    limit = _allowed(min(len(one), len(other)))
    if one == other:
        return 0
    if abs(len(one) - len(other)) > limit or re.sub(r"\D", "", one) != re.sub(r"\D", "", other):
        return None
    edits = _edits(one, other)
    return edits if edits <= limit else None


class Likeness:
    """ЕДИНСТВЕННЫЙ расчёт похожих названий — для списка «Названия без заказчика», окна выбора и формы «Завести заказчика»: то же
    название с опечаткой в одну-две буквы (э = е) или с общим словом. Слово, которое есть у пяти и больше заказчиков, общим не
    считается. Это подсказка человеку: ничего сама не сливает и ничему не отказывает."""

    def __init__(self, known: Mapping[Hashable, Iterable[str]]):
        self._known = {who: [_name_words(name) for name in names] for who, names in known.items()}
        used = Counter(word for spellings in self._known.values() for word in {word for words in spellings for word in words})
        self._common = _COMMON | {word for word, times in used.items() if times > 4}

    def _own(self, words: list[str]) -> set[str]:
        return {word for word in words if len(word) >= 4 and not word.isdigit() and word not in self._common}

    def _distance(self, one: list[str], other: list[str]) -> int | None:
        # «Завод «Мак»» и «Завод «Рак»»: слово, которое есть у многих, длины названию не прибавляет.
        both = set(one) & set(other) & self._common
        whole = _near(*("".join(word for word in words if word not in both) or "".join(words) for words in (one, other)))
        if whole is not None:
            return whole
        mine, theirs = self._own(one), self._own(other)
        if mine & theirs:
            return 3
        return 4 if any(_near(a, b) is not None for a in mine for b in theirs) else None

    def to(self, name: object) -> list:
        """На кого похоже, ближайшие первыми."""
        words = _name_words(name)
        if not words:
            return []
        found = {who: min((distance for spelled in spellings if (distance := self._distance(words, spelled)) is not None), default=None)
                 for who, spellings in self._known.items()}
        return sorted((who for who, distance in found.items() if distance is not None), key=lambda who: found[who])[:SIMILAR_LIMIT]


def phone_key(phone: object) -> str:
    digits = re.sub(r"\D", "", str(phone or ""))
    if len(digits) == 11 and digits[0] == "8":
        return "7" + digits[1:]
    return "7" + digits if len(digits) == 10 else digits  # 10 цифр без кода страны — тот же номер, что с +7


def address_key(address: object) -> str:
    fixed = normalize_address(address).text
    return bounded_key(re.sub(r"[^\w]+", " ", fixed.casefold().replace("ё", "е")).strip())


def contact_key(contact: object, phone: object) -> str:
    return bounded_key(re.sub(r"\s+", " ", str(contact or "").casefold().replace("ё", "е")).strip() + "|" + phone_key(phone))


# ------------------------------------------------------------------ правила записи (справочник ведёт человек, 0279)

# ТК — фиксированный список (carriers.tsx, владелец 22.10.2026). Самовывоз — способ доставки (`terms`), не ТК и не адрес.
CARRIERS: tuple[str, ...] = ("СДЭК", "Деловые линии", "Почта России", OWN_COURIER, "Яндекс Доставка")
LIMITS = {"name": 512, "text": 5000, "consignee": 512, "person": 255, "phone": 128, "comment": 5000}
LABELS = {"name": "Название", "text": "Адрес", "consignee": "Грузополучатель", "person": "Получатель", "phone": "Телефон",
          "comment": "Комментарий"}


def _line(field_name: str, value: object) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if len(text) > LIMITS[field_name]:
        raise ShippingValidationError(f"{LABELS[field_name]}: не длиннее {LIMITS[field_name]} знаков")
    return text


def comment_text(value: object) -> str:
    text = str(value or "").strip()
    if len(text) > LIMITS["comment"]:
        raise ShippingValidationError(f"Комментарий: не длиннее {LIMITS['comment']} знаков")
    return text


def is_pickup(text: object) -> bool:
    return bool(_PICKUP.search(str(text or "")))


def master_name(value: object) -> str:
    text = _line("name", value)
    if extract_inn(text):
        raise ShippingValidationError("ИНН укажите в своём поле, а не в названии")
    text = clean_name(text)
    if not text or not customer_key(text):
        raise ShippingValidationError("Укажите название заказчика")
    if is_pickup(text):
        raise ShippingValidationError(PICKUP_REFUSAL.format(what="заказчика"))
    return text


def master_inn(value: object) -> str | None:
    """ИНН, который вводит человек: 10 или 12 цифр с верными контрольными, не наш. Пусто — «без ИНН»."""
    text = re.sub(r"\s+", "", str(value or ""))
    if not text:
        return None
    if valid_inn(text) is None:
        raise ShippingValidationError("ИНН — 10 цифр у организации или 12 у предпринимателя")
    if not inn_valid(text):
        raise ShippingValidationError(f"ИНН {text} с ошибкой: не сходятся контрольные цифры")
    if text in OWN_INNS:
        raise ShippingValidationError("Это наш собственный ИНН, а не заказчика")
    return text


def master_kpp(value: object, inn: str | None) -> str | None:
    """КПП: 4 цифры, 2 цифры или латинские заглавные, 3 цифры; только у организации — с ИНН из 10 цифр."""
    text = re.sub(r"\s+", "", str(value or "")).upper()
    if not text:
        return None
    if not re.fullmatch(r"[0-9]{4}[0-9A-Z]{2}[0-9]{3}", text):
        raise ShippingValidationError("КПП — 9 знаков, например 770101001")
    if inn is None or len(inn) != 10:
        raise ShippingValidationError("КПП бывает только у организации: сначала укажите ИНН из 10 цифр")
    return text


def master_carrier(value: object) -> str:
    text = normalize_carrier(value).text
    if is_pickup(text):
        raise ShippingValidationError(PICKUP_REFUSAL.format(what="ТК"))
    if text and text not in CARRIERS:
        raise ShippingValidationError(f"ТК «{text}» нет в списке: {', '.join(CARRIERS)}")
    return text


def check_defaults(terms: str | None, carrier: str) -> None:
    if carrier and terms == DeliveryTerms.PICKUP.value:
        raise ShippingValidationError("При самовывозе ТК не указывают: уберите ТК или смените условия доставки")


def address_fields(values: dict) -> dict:
    """Присланные поля адреса (`text`, `consignee`, `comment`) в виде для записи; `key` — ключ сравнения текста."""
    result = {}
    if "text" in values:
        text = _line("text", values["text"])
        if is_pickup(text):
            raise ShippingValidationError(PICKUP_REFUSAL.format(what="адрес"))
        fix = normalize_address(text)
        result["text"] = text if fix.manual else fix.text
        result["key"] = address_key(result["text"])
        if not result["key"]:
            raise ShippingValidationError("Укажите адрес")
    if "consignee" in values:
        result["consignee"] = normalized_name("receiver", _line("consignee", values["consignee"]))
    if "comment" in values:
        result["comment"] = comment_text(values["comment"])
    return result


def contact_fields(values: dict, person: str = "", phone: str = "") -> dict:
    """Присланные поля получателя (`person`, `phone`); `person`/`phone` — сохранённые, их ключ складывается из обоих."""
    result = {}
    if "person" in values:
        result["person"] = normalized_name("contact", _line("person", values["person"]))
        if not re.search(r"\w", result["person"]):
            raise ShippingValidationError("Укажите получателя — кого спросить при доставке")
        if is_pickup(result["person"]):
            raise ShippingValidationError(PICKUP_REFUSAL.format(what="получателя"))
    if "phone" in values:
        result["phone"] = normalize_phone_input(_line("phone", values["phone"])).strip("—")
    if result:
        result["key"] = contact_key(result.get("person", person), result.get("phone", phone))
    return result


@dataclass(frozen=True)
class Usage:
    value: str
    extra: str
    uses: int
    last_used_at: datetime | None
    last_project: str


@dataclass(frozen=True)
class AddressRecord:
    id: str
    text: str
    consignee: str
    comment: str
    is_main: bool
    archived_at: datetime | None
    version: int


@dataclass(frozen=True)
class ContactRecord:
    id: str
    person: str
    phone: str
    address_id: str | None
    is_main: bool
    archived_at: datetime | None
    version: int


@dataclass(frozen=True)
class OldValue:
    """Накопленное значение (`shipping_customer_uses`) и что с ним решил человек: `decision` None — «не разобрано»."""

    id: str
    kind: str
    usage: Usage
    decision: str | None
    record_id: str | None
    decided_at: datetime | None
    decided_by: str
    version: int


@dataclass(frozen=True)
class CustomerShipment:
    id: str
    number: str
    status: str
    shipped_at: date | None
    created_at: datetime


@dataclass(frozen=True)
class LentProjects:
    """Проекты, которые видны у действующего заказчика, пока тот, за кем они записаны, в архиве. `source` — что на них написано:
    этим текстом их отдают («это тот же, что …»)."""

    customer_id: str
    name: str
    source: str
    projects: tuple[str, ...]


@dataclass(frozen=True)
class FormerName:
    """Как заказчика называют или называли, кроме нынешнего названия, и его проекты, где написано именно так."""

    name: str
    projects: tuple[str, ...]


@dataclass(frozen=True)
class NameUndo:
    """Чем отменить «это тот же, что …»: снять название целиком (`projects` нет) или вернуть только эти проекты."""

    source: str
    projects: tuple[str, ...] | None


@dataclass(frozen=True)
class CustomerSummary:
    id: str
    name: str
    inn: str | None
    last_project: str
    upd_type: str | None
    updated_at: datetime | None
    projects: tuple[str, ...] = ()
    addresses: tuple[Usage, ...] = field(default_factory=tuple)
    contacts: tuple[Usage, ...] = field(default_factory=tuple)
    carriers: tuple[Usage, ...] = field(default_factory=tuple)
    # Запись, которую ведёт человек (0279). Поля выше — прежний ответ окна «Заказчики».
    kpp: str | None = None
    comment: str = ""
    default_terms: str | None = None
    default_carrier: str = ""
    verified_at: datetime | None = None
    verified_by: str = ""
    archived_at: datetime | None = None
    version: int = 1
    names: tuple[str, ...] = ()
    former_names: tuple[FormerName, ...] = ()
    address_records: tuple[AddressRecord, ...] = ()
    contact_records: tuple[ContactRecord, ...] = ()
    values: tuple[OldValue, ...] = ()  # накопленные значения: разобранные и нет
    # Отправки заказчика без отменённых (`_shipment_owners`): число и последний день отгрузки — у всех, сам список — у карточки.
    shipments_count: int = 0
    last_shipped_at: date | None = None
    shipments: tuple[CustomerShipment, ...] | None = None
    lent: tuple[LentProjects, ...] = ()
    merged_into: tuple[str, str] | None = None  # (номер, название) карточки, с которой эту объединили
    notice: str = ""  # что стоит проверить человеку после команды; отказом не является
    undo: NameUndo | None = None  # только в ответе «это тот же, что …»
