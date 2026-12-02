"""Справочник заказчиков отгрузки: ключи сравнения. Заказчик — по ИНН, а пока ИНН неизвестен — по названию без регистра,
кавычек и лишних пробелов (форма собственности ООО/АО остаётся: «ООО МЕГАТРОН» и «АО МЕГАТРОН» — разные)."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime

from .normalize_rules import _ANY_QUOTE, fix_quotes, normalize_address

_INN = re.compile(r"(?i)\bинн[\s:№#.=]*(\d{10}(?:\d{2})?)(?!\d)")
_INN_FRAGMENT = re.compile(r"(?i)[,;(]?\s*\bинн[\s:№#.=]*\d{10}(?:\d{2})?(?!\d)\)?")


def valid_inn(value: object) -> str | None:
    digits = str(value or "").strip()
    return digits if re.fullmatch(r"\d{10}|\d{12}", digits) else None


def extract_inn(*texts: object) -> str | None:
    """ИНН, который кто-то вписал в текст («ООО Рога, ИНН 7701234567»); иначе None."""
    for text in texts:
        found = _INN.search(str(text or ""))
        if found:
            return found.group(1)
    return None


def clean_name(text: object) -> str:
    """Отображаемое название: без «ИНН …», кавычки приведены к «ёлочкам»; несбалансированные остаются как были."""
    value = re.sub(r"\s+", " ", _INN_FRAGMENT.sub("", str(text or ""))).strip(" ,;")
    quoted = fix_quotes(value)
    return value if quoted.manual else quoted.text


_LEGAL_OOO = re.compile(r"^(?:ооо|общество с ограниченной ответственностью)(?:\s+|$)")


def _fold_name(name: object) -> str:
    """Название без ИНН, регистра, кавычек, знаков препинания и лишних пробелов (ё = е)."""
    raw = _INN_FRAGMENT.sub("", str(name or "")).casefold().replace("ё", "е")
    return re.sub(r"\s+", " ", re.sub(r"[\W_]+", " ", raw)).strip()


def customer_key(name: object) -> str:
    """Ключ заказчика: ООО «Х», "Х", Х, «ЯНДЕКС.ИСПЫТАНИЯ» и «ЯНДЕКС ИСПЫТАНИЯ» — один заказчик. Приставка ООО отбрасывается,
    другие формы (АО, ИП …) остаются: «АО МЕГАТРОН» и «МЕГАТРОН» — разные."""
    folded = _fold_name(name)
    return bounded_key(_LEGAL_OOO.sub("", folded) or folded)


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


@dataclass(frozen=True)
class Usage:
    value: str
    extra: str
    uses: int
    last_used_at: datetime | None
    last_project: str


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
