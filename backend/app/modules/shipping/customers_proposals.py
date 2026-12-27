"""ПРЕДЛОЖЕНИЕ о накопленном значении: что с ним, скорее всего, сделает человек — добавить, отнести к записи, убрать — и почему.
Только подсказка карточке: ничего не пишет, решение принимает сохранение разбора (`customers_application.sort_values`). Где очевидного
нет, решения нет — есть слова, что проверить, и, если похоже, на какую запись. Считается на сервере, один расчёт на экран и на
подсчёт."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache

from .customers import CustomerSummary, OldValue, _near, address_fields, address_key, contact_fields, contact_key, is_pickup, master_carrier, phone_key
from .domain import DeliveryTerms, ShippingValidationError
from .normalize_rules import normalize_address


@dataclass(frozen=True)
class Proposal:
    """`decision` нет — решает человек. `record_id` — запись справочника, `value_id` — значение, которое добавят этим же разбором."""

    decision: str | None
    why: str = ""
    record_id: str | None = None
    value_id: str | None = None


@dataclass(frozen=True)
class _Known:
    """С чем сравнивают: запись справочника или значение, которое предложено добавить."""

    text: str
    phone: str = ""
    record_id: str | None = None
    value_id: str | None = None

    def same(self, why: str) -> Proposal:
        return Proposal("same", why, self.record_id, self.value_id)

    def ask(self, why: str) -> Proposal:
        return Proposal(None, why, self.record_id, self.value_id)


# ------------------------------------------------------------------ адреса

_REGION = re.compile(r"\b[^\W\d_]+\s+(?:обл(?:асть)?|край|р-?н|район)\b|\b(?:обл(?:асть)?|край|республика)\s+[^\W\d_]+\b")
_STREETS = ((re.compile(r"\b(?:пр-?к?т|просп)\b"), "проспект"), (re.compile(r"\b(?:пр-?д)\b"), "проезд"), (re.compile(r"\bпер\b"), "переулок"),
            (re.compile(r"\b(?:б-?р|бул)\b"), "бульвар"), (re.compile(r"\bнаб\b"), "набережная"), (re.compile(r"\bпл\b"), "площадь"),
            (re.compile(r"\bш\b"), "шоссе"), (re.compile(r"\b(?:стр|строение)\b"), "стр"), (re.compile(r"\b(?:корпус|корп|к)(?=\W*\d)"), "корп"),
            (re.compile(r"\b(?:офис|оф)\b"), "офис"), (re.compile(r"\b(?:квартира|кв)\b"), "кв"))
# Слова, без которых адрес тот же. Вид улицы («проспект») сюда не входит: ул. Мира и проспект Мира — разные места.
_FILLER = frozenset("г город гор ул улица д дом россия рф".split())


@lru_cache(maxsize=4096)  # каждое значение сравнивают со всеми прежними
def _address_words(text: str) -> Counter[str]:
    folded = normalize_address(text).text.casefold().replace("ё", "е")
    folded = _REGION.sub(" ", folded)
    for pattern, word in _STREETS:
        folded = pattern.sub(word, folded)
    words = re.findall(r"\d+[^\W\d_]?(?![^\W_])|\d+|[^\W\d_]+", folded)
    return Counter(word for word in words if word not in _FILLER and not re.fullmatch(r"\d{6}", word))  # шесть цифр — почтовый индекс


def _numbers(words: Counter[str]) -> Counter[str]:
    return Counter({word: times for word, times in words.items() if word[0].isdigit()})


def _like_address(value: str, known: _Known) -> Proposal | None:
    mine, theirs = _address_words(value), _address_words(known.text)
    if mine == theirs:
        return known.same("тот же адрес, записан иначе")
    if not mine or _numbers(mine) != _numbers(theirs):  # другой дом или склад — другое место
        return None
    extra, missing = mine - theirs, theirs - mine
    if not extra or not missing:
        return known.ask("похожий адрес уже есть")
    if extra.total() == missing.total() and all(any(_near(one, other) is not None for other in missing) for one in extra):
        return known.ask("похожий адрес уже есть: буквы разные")
    return None


# ------------------------------------------------------------------ получатели

def _name_words(person: str) -> list[str]:
    return re.findall(r"[^\W\d_]+", person.casefold().replace("ё", "е"))


def _shared_name(one: str, other: str) -> tuple[int, bool] | None:
    """(общих слов, всё ли совпало): «О. Берёзкин» и «Берёзкин Олег» — один человек, «Берёзкин Пётр» — уже нет."""
    mine, theirs = Counter(_name_words(one)), Counter(_name_words(other))
    shared = sum(times for word, times in (mine & theirs).items() if len(word) > 2)
    left, right = sorted((list((mine - theirs).elements()), list((theirs - mine).elements())), key=len)
    for word in left:  # инициал или опечатка: у каждого лишнего слова есть пара в другом имени
        pair = next((item for item in right if item.startswith(word) or word.startswith(item) or _near(word, item) is not None), None)
        if pair is None:
            return None
        shared += len(word) > 2
        right.remove(pair)
    return (shared, not left and not right) if shared else None


def _like_contact(value: OldValue, known: _Known) -> Proposal | None:
    person, phone, theirs = value.usage.value, phone_key(value.usage.extra), phone_key(known.phone)
    name = _shared_name(person, known.text)
    if phone and phone == theirs:
        return known.same("тот же телефон") if name else known.ask("телефон тот же, имя другое")
    if name is None:
        return None
    if phone and theirs:
        return known.ask("имя то же, телефон другой")
    if name[1] or name[0] > 1:
        return known.same("то же имя") if theirs or not phone else known.ask("имя то же, у записи нет телефона")
    return known.ask("похожее имя уже есть")


# ------------------------------------------------------------------ всё вместе

def _latest(value: OldValue) -> float:
    at = value.usage.last_used_at or datetime.min
    return (at.replace(tzinfo=None) - datetime(1970, 1, 1)).total_seconds()


def _refusal(check, *values) -> str:
    try:
        check(*values)
    except ShippingValidationError as error:
        return str(error)
    return ""


def _nearest(found: Sequence[Proposal | None]) -> Proposal | None:
    """Точное совпадение важнее похожего; среди равных — запись справочника (они первыми)."""
    return next((item for item in found if item and item.decision), None) or next((item for item in found if item), None)


def _records(customer: CustomerSummary, kind: str, archived: bool) -> list[_Known]:
    if kind == "address":
        return [_Known(item.text, record_id=item.id) for item in customer.address_records if (item.archived_at is not None) == archived]
    return [_Known(item.person, item.phone, record_id=item.id) for item in customer.contact_records if (item.archived_at is not None) == archived]


def _key(kind: str, known: _Known) -> str:
    return address_key(known.text) if kind == "address" else contact_key(known.text, known.phone)


def _of_kind(customer: CustomerSummary, kind: str, values: Sequence[OldValue]) -> dict[str, Proposal]:
    known, gone = _records(customer, kind, False), {_key(kind, item) for item in _records(customer, kind, True)}
    found: dict[str, Proposal] = {}
    # Сначала то, чем пользуются чаще: оно и станет записью. У людей — сперва кто с телефоном, у равных — кто записан полнее.
    for value in sorted(values, key=lambda item: (kind == "contact" and not item.usage.extra, -item.usage.uses, -len(item.usage.value), -_latest(item), item.id)):
        text, phone = value.usage.value, value.usage.extra
        if is_pickup(text):
            found[value.id] = Proposal("hidden", "это способ доставки")
            continue
        refusal = _refusal(address_fields, {"text": text}) if kind == "address" else _refusal(contact_fields, {"person": text, "phone": phone})
        like = _nearest([_like_address(text, item) if kind == "address" else _like_contact(value, item) for item in known])
        if like is not None and like.decision:
            found[value.id] = like
        elif refusal:
            found[value.id] = Proposal(None, refusal, like.record_id if like else None, like.value_id if like else None)
        elif _key(kind, _Known(text, phone)) in gone:
            found[value.id] = Proposal(None, "такая запись убрана в архив")
        elif like is not None:
            found[value.id] = like
        elif kind == "address" and not _numbers(_address_words(text)):
            found[value.id] = Proposal(None, "в адресе нет номера дома")
        else:
            found[value.id] = Proposal("added")
            known.append(_Known(text, phone, value_id=value.id))
    return found


def _of_carriers(customer: CustomerSummary, values: Sequence[OldValue]) -> dict[str, Proposal]:
    found: dict[str, Proposal] = {}
    named: dict[str, list[OldValue]] = {}
    for value in values:
        refusal = _refusal(master_carrier, value.usage.value)
        if is_pickup(value.usage.value):
            found[value.id] = Proposal("hidden", "это способ доставки")
        elif customer.default_terms == DeliveryTerms.PICKUP.value:
            found[value.id] = Proposal("hidden", "заказчик забирает сам")
        elif refusal:
            found[value.id] = Proposal("hidden", "такой ТК нет в списке")
        else:
            named.setdefault(master_carrier(value.usage.value), []).append(value)
    chosen = customer.default_carrier
    if not chosen and named:
        weight = {name: (sum(item.usage.uses for item in items), max(map(_latest, items))) for name, items in named.items()}
        best = max(weight.values())
        leaders = [name for name in named if weight[name] == best]
        if len(leaders) > 1:
            return found | {item.id: Proposal(None, "возили поровну: выберите одну") for items in named.values() for item in items}
        chosen = leaders[0]
    for name, items in named.items():
        for item in items:
            found[item.id] = Proposal("added") if name == chosen else Proposal("hidden", f"ТК по умолчанию — {chosen}")
    return found


def proposals(customer: CustomerSummary) -> dict[str, Proposal]:
    """Номер неразобранного значения → предложение."""
    waiting = [item for item in customer.values if item.decision is None]
    by_kind = {kind: [item for item in waiting if item.kind == kind] for kind in ("address", "contact", "carrier")}
    return {**_of_kind(customer, "address", by_kind["address"]), **_of_kind(customer, "contact", by_kind["contact"]),
            **_of_carriers(customer, by_kind["carrier"])}
