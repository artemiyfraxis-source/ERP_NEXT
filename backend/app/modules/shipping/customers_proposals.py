"""ПРЕДЛОЖЕНИЕ о накопленном значении: что с ним, скорее всего, сделает человек — добавить, отнести к записи, убрать — и почему.
Только подсказка карточке: ничего не пишет, решение принимает сохранение разбора (`customers_application.sort_values`). Где очевидного
нет, решения нет — есть слова, что проверить, и, если похоже, на какую запись. Считается на сервере, один расчёт на экран и на
подсчёт."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from functools import lru_cache

from .customers import CustomerSummary, OldValue, _edits, _near, address_fields, address_key, contact_fields, contact_key, is_pickup, master_carrier, phone_key
from .domain import DeliveryTerms, ShippingValidationError
from .normalize_rules import normalize_address


@dataclass(frozen=True)
class Proposal:
    """`decision` нет — решает человек. `record_id` — запись справочника, `value_id` — значение, которое добавят этим же разбором."""

    decision: str | None
    why: str = ""
    record_id: str | None = None
    value_id: str | None = None
    far: int = 0  # насколько похоже: из нескольких похожих называют ближайшую


@dataclass(frozen=True)
class _Known:
    """С чем сравнивают: запись справочника или значение, которое предложено добавить."""

    text: str
    phone: str = ""
    record_id: str | None = None
    value_id: str | None = None

    def same(self, why: str) -> Proposal:
        return Proposal("same", why, self.record_id, self.value_id)

    def ask(self, why: str, far: int = 1) -> Proposal:
        return Proposal(None, why, self.record_id, self.value_id, far)


# ------------------------------------------------------------------ адреса

# «То же, что» само встаёт только у адреса, где различается ОДНО написание: слова и номера по порядку те же. Остальное — человеку.
_HYPHENS = ((re.compile(r"\bпр-?к?т\b"), "проспект"), (re.compile(r"\bпр-д\b"), "проезд"), (re.compile(r"\bб-р\b"), "бульвар"), (re.compile(r"\bр-н\b"), "район"))
_FULL = {"просп": "проспект", "пер": "переулок", "бул": "бульвар", "наб": "набережная", "пл": "площадь", "ш": "шоссе", "обл": "область",
         "респ": "республика", "строение": "стр", "корпус": "корп", "квартира": "кв", "оф": "офис", "помещение": "пом", "литера": "лит", "пос": "поселок"}
_DEFAULT = frozenset("город гор ул улица".split())  # что у адреса и так подразумевают: «Тула, Примерная» — «г. Тула, ул. Примерная»
_BEFORE_NUMBER = frozenset("дом корп стр кв офис пом склад этаж подъезд лит".split())
_REGIONS = frozenset("область край республика район".split())


@lru_cache(maxsize=4096)  # каждое значение сравнивают со всеми прежними
def _address_words(text: str) -> tuple[str, ...]:
    """Слова и номера адреса по порядку; номер — вместе с тем, что стоит перед ним: («дом 5», «корп 2»). Первый голый номер — дом, а у
    следующего голого так и сказано, что он голый."""
    folded = normalize_address(text).text.casefold().replace("ё", "е")
    for pattern, word in _HYPHENS:
        folded = pattern.sub(word, folded)
    raw = re.findall(r"[/-](?=\d)|\d+[^\W\d_]?(?![^\W_])|\d+|[^\W\d_]+", folded)
    found: list[str] = []
    house = False
    for place, word in enumerate(raw):
        before = raw[place - 1] if place else ""
        after_number = before[:1].isdigit() and not _is_index(before)
        if word in "/-":
            continue
        if word[0].isdigit():
            if _is_index(word):
                found.append(f"индекс {word}")
                continue
            if found and found[-1] in _BEFORE_NUMBER:
                word = f"{found.pop()} {word}"
            elif before in ("/", "-") and house:
                word = f"{before} {word}"
            else:
                word = f"{'? ' if house else 'дом '}{word}"
            house = True
            found.append(word)
            continue
        next_number = place + 1 < len(raw) and raw[place + 1][0].isdigit()
        if word == "г" and after_number or word in ("д", "к") and not next_number and after_number:
            found.append(word)  # буква дома через пробел: «5 г» — не город
        elif word == "г" or word in _DEFAULT:
            continue
        elif word == "д":
            found.append("дом" if next_number else "деревня")
        elif word == "к" and next_number:
            found.append("корп")
        else:
            found.append(_FULL.get(word, word))
    return tuple(found)


def _is_index(word: str) -> bool:
    return re.fullmatch(r"\d{6}", word) is not None


def _numbers(words: Sequence[str]) -> list[str]:
    return [word for word in words if word[-1].isdigit() or " " in word]


def _place(words: Sequence[str]) -> Counter[str]:
    """Город, улица и прочие слова без номеров и области: по ним адреса похожи."""
    beside = {place + step for place, word in enumerate(words) if word in _REGIONS for step in ((0, 1) if word == "республика" else (-1, 0))}
    return Counter(word for place, word in enumerate(words) if place not in beside and word not in ("россия", "рф") and word not in _numbers(words))


def _like_address(value: str, known: _Known) -> Proposal | None:
    mine, theirs = _address_words(value), _address_words(known.text)
    if mine == theirs:
        return known.same("тот же адрес, записан иначе")
    one, other = _place(mine), _place(theirs)
    if not one or not other:
        return None
    extra, missing = one - other, other - one
    if extra and missing and not (extra.total() == missing.total() and all(any(_near(word, item) is not None for item in missing) for word in extra)):
        return None  # другой город или улица
    if _numbers(mine) != _numbers(theirs):
        return known.ask("похожий адрес, номера другие", 2)
    return known.ask("похожий адрес, " + ("буквы разные" if extra and missing else "слова не все те же" if extra or missing else "область или порядок слов другие"))


# ------------------------------------------------------------------ получатели

# Сокращённое имя узнают только при фамилии: «Берёзкин О.» — он, «Олег Б.» — кто угодно. Чего здесь не узнали, решает человек.
_SURNAME = re.compile(r"(?:[оеи]в|[иы]н|ск(?:ий|ой)|цкий|[оеи]ва|[иы]на|ская|цкая|енко|ко|ук|юк|ян|[иы]х|ич)$")
_GIVEN = frozenset((  # имена с таким же окончанием
    "константин валентин мартин августин севастьян лев яков ян юлиан демьян марьян касьян лукьян герасим марина ирина екатерина валентина полина алина карина "
    "кристина нина галина регина ангелина антонина арина дина инна жанна зина злата ева владислава станислава мирослава ярослава ростислава вячеслава марьяна").split())


def _name_words(person: str) -> list[str]:
    return re.findall(r"[^\W\d_]+", person.casefold().replace("ё", "е"))


def _initials_of(short: Sequence[str], full: Sequence[str]) -> bool:
    """«Берёзкин О. И.» (или «О. Берёзкин») — это «Берёзкин Олег Иванович»: фамилия та же, инициалы — первые буквы имени и отчества."""
    surname = [word for word in short if len(word) > 1]
    initials = [word for word in short if len(word) == 1]
    if len(surname) != 1 or not initials or any(len(word) < 2 for word in full) or not 2 <= len(full) <= 3 \
            or not _SURNAME.search(surname[0]) or surname[0] in _GIVEN:
        return False
    given = full[1:] if full[0] == surname[0] else full[:-1] if full[-1] == surname[0] else []
    return len(initials) <= len(given) and all(name[0] == letter for letter, name in zip(initials, given))


def _alike(one: Sequence[str], other: Sequence[str]) -> bool:
    """Похоже на одного человека — повод спросить: у каждого слова короткого имени есть пара, та же, с начала или с одной-двумя буквами разницы."""
    left, right = sorted((list(one), list(other)), key=len)
    whole = False
    for word in left:
        pair = next((item for item in right if item == word), None) or next(
            (item for item in right if item.startswith(word) or word.startswith(item) or min(len(item), len(word)) > 3 and _edits(item, word) <= 2), None)
        if pair is None:
            return False
        whole = whole or min(len(pair), len(word)) > 2
        right.remove(pair)
    return whole


def _like_contact(value: OldValue, known: _Known) -> Proposal | None:
    mine, theirs = _name_words(value.usage.value), _name_words(known.text)
    phone, other = phone_key(value.usage.extra), phone_key(known.phone)
    he = mine == theirs or _initials_of(mine, theirs) or _initials_of(theirs, mine)
    if phone and phone == other:
        return known.same("тот же телефон и имя") if he else known.ask("телефон тот же, имя другое")
    if he and not phone:
        return known.same("то же имя")
    if he:
        return known.ask("имя то же, телефон другой" if other else "имя то же, у записи нет телефона")
    return known.ask("похожее имя уже есть", 2) if _alike(mine, theirs) else None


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
    """Точное совпадение важнее похожего; среди равных — запись справочника (они первыми). Точно подходят двое — выбирает человек."""
    same = [item for item in found if item and item.decision]
    if len(same) > 1:
        return replace(same[0], decision=None, why="подходит нескольким записям", far=1)
    return min((item for item in found if item), key=lambda item: item.far, default=None)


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
