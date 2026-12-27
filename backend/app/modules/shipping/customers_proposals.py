"""ПРЕДЛОЖЕНИЕ о накопленном значении: что с ним, скорее всего, сделает человек — добавить, отнести к записи, убрать — и почему.
Только подсказка карточке: ничего не пишет, решение принимает сохранение разбора (`customers_application.sort_values`). Считается на
сервере, один расчёт на экран и на подсчёт.

«ТО ЖЕ, ЧТО» ПРЕДЛАГАЕТСЯ ТОЛЬКО ДЛЯ ТОГО ЖЕ ТЕКСТА (`equal_text`): адрес — тот же, получатель — то же имя, а телефон тот же или записан
лишь у одного из двух; у одного имени два телефона — уже решает человек (`_twin`). Всё, что лишь похоже, решает человек: похожая запись названа, и одно
нажатие её выбирает. Лишняя подсказка ничего не стоит, а неверное решение записало бы ссылку. Сравнение ниже только подсказывает — решать
по нему нельзя, каким бы точным оно ни казалось."""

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
    far: int = 0  # насколько похоже: 0 — ближе всего, 2 — только место или имя; называют ближайшую
    label: str = ""  # похожая запись словами


@dataclass(frozen=True)
class _Known:
    """С чем сравнивают: запись справочника или значение, которое предложено добавить."""

    text: str
    phone: str = ""
    record_id: str | None = None
    value_id: str | None = None

    @property
    def label(self) -> str:
        return ", ".join(filter(None, (self.text, self.phone)))

    def hint(self, why: str, far: int) -> Proposal:
        return Proposal(None, why, self.record_id, self.value_id, far, self.label)


# ------------------------------------------------------------------ тот же текст

_QUOTES = re.compile(r"[«»„“”\"'`]")
_MARK = re.compile(r"\s*([^\w\s])\s*")


def equal_text(one: str, other: str) -> bool:
    """Один и тот же текст: разница только в регистре, ё и е, пробелах, кавычках и знаках по краям; «;» — то же, что «,». Прочие знаки должны
    совпасть: «д. 5, г. Тула» и «д. 5 г, Тула» отличаются одной запятой, а это разные дома."""
    return _folded(one) == _folded(other)


def same_record(kind: str, one, other) -> bool:
    """Одна запись справочника из двух: тот же адрес или тот же человек с тем же телефоном. Похожее — не то же."""
    if kind == "address":
        return equal_text(one.text, other.text)
    return equal_text(one.person, other.person) and equal_text(one.phone, other.phone)


@lru_cache(maxsize=4096)  # каждое значение сравнивают со всеми прежними
def _folded(text: str) -> str:
    text = _QUOTES.sub(" ", text.casefold().replace("ё", "е").replace(";", ","))
    return " ".join(_MARK.sub(r" \1 ", text).split()).strip(" .,")


# ------------------------------------------------------------------ похожий адрес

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
    one, other = _place(mine), _place(theirs)
    if not one or not other:
        return None
    extra, missing = one - other, other - one
    if extra and missing and not (extra.total() == missing.total() and all(any(_near(word, item) is not None for item in missing) for word in extra)):
        return None  # другой город или улица
    return known.hint("похожий адрес уже есть", 0 if mine == theirs else 1 if _numbers(mine) == _numbers(theirs) else 2)


# ------------------------------------------------------------------ похожий получатель

def _name_words(person: str) -> list[str]:
    return re.findall(r"[^\W\d_]+", person.casefold().replace("ё", "е"))


def _alike(one: Sequence[str], other: Sequence[str]) -> bool:
    """У каждого слова короткого имени есть пара в другом: та же, с начала («О.» — «Олег», «Остап») или с одной-двумя буквами разницы."""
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


def _like_contact(person: str, phone: str, known: _Known) -> Proposal | None:
    mine, theirs = _name_words(person), _name_words(known.text)
    number, other = phone_key(phone), phone_key(known.phone)
    alike = _alike(mine, theirs)
    if number and number == other:
        return known.hint("похожее имя, телефон тот же", 0) if alike else known.hint("телефон тот же, имя другое", 1)
    if not alike:
        return None
    return known.hint("похожее имя, телефон другой", 1 if mine == theirs else 2) if number and other else known.hint("похожее имя", 0 if mine == theirs else 1)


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


def _hint(found: Sequence[Proposal | None]) -> Proposal | None:
    """Ближайшая из похожих; первыми идут записи справочника. Одинаково близких несколько — названы они, а выбирает человек из списка."""
    best = min((item for item in found if item), key=lambda item: item.far, default=None)
    if best is None or best.far > 1:
        return best
    alike = list({item.label: item for item in found if item and item.far == best.far}.values())
    if len(alike) == 1:
        return best
    rest = f" и ещё {len(alike) - 2}" if len(alike) > 2 else ""
    return Proposal(None, f"{best.why} — {alike[0].label}; {alike[1].label}{rest}", far=best.far)


def _records(customer: CustomerSummary, kind: str, archived: bool) -> list[_Known]:
    if kind == "address":
        return [_Known(item.text, record_id=item.id) for item in customer.address_records if (item.archived_at is not None) == archived]
    return [_Known(item.person, item.phone, record_id=item.id) for item in customer.contact_records if (item.archived_at is not None) == archived]


def _key(kind: str, known: _Known) -> str:
    return address_key(known.text) if kind == "address" else contact_key(known.text, known.phone)


def _twin(value: OldValue, known: Sequence[_Known], everyone: Sequence[_Known]) -> _Known | None:
    """Та же запись — единственное, что предлагается без человека. `everyone` — и строки, которые ещё не решены: второй телефон у того же
    имени бывает и ниже."""
    same = [item for item in known if equal_text(value.usage.value, item.text)]
    exact = next((item for item in same if equal_text(value.usage.extra, item.phone)), None)
    if exact is not None or not same:
        return exact
    phones = {_folded(phone) for phone in (value.usage.extra, *(item.phone for item in everyone if equal_text(value.usage.value, item.text)))} - {""}
    return same[0] if len(phones) < 2 else None


def _of_kind(customer: CustomerSummary, kind: str, values: Sequence[OldValue]) -> dict[str, Proposal]:
    def like(value: OldValue, item: _Known) -> Proposal | None:
        return _like_address(value.usage.value, item) if kind == "address" else _like_contact(value.usage.value, value.usage.extra, item)

    records, gone = _records(customer, kind, False), {_key(kind, item) for item in _records(customer, kind, True)}
    others = {value.id: _Known(value.usage.value, value.usage.extra, value_id=value.id) for value in values if not is_pickup(value.usage.value)}
    known = list(records)  # записи и то, что уже предложено добавить
    found: dict[str, Proposal] = {}
    asked: list[tuple[OldValue, str]] = []  # решает человек: (значение, отказ записи); подсказка — когда ясно, что добавят
    # Сначала то, чем пользуются чаще: оно и станет записью. У людей — сперва кто с телефоном, у равных — кто записан полнее.
    for value in sorted(values, key=lambda item: (kind == "contact" and not item.usage.extra, -item.usage.uses, -len(item.usage.value), -_latest(item), item.id)):
        text, phone = value.usage.value, value.usage.extra
        if is_pickup(text):
            found[value.id] = Proposal("hidden", "это способ доставки")
            continue
        twin = _twin(value, known, [*records, *(item for key, item in others.items() if key != value.id)])
        if twin is not None:
            found[value.id] = Proposal("same", "тот же адрес" if kind == "address" else "то же имя", twin.record_id, twin.value_id)
            continue
        refusal = _refusal(address_fields, {"text": text}) if kind == "address" else _refusal(contact_fields, {"person": text, "phone": phone})
        if refusal:
            asked.append((value, refusal))
        elif _key(kind, _Known(text, phone)) in gone:
            found[value.id] = Proposal(None, "такая запись убрана в архив")
        elif any(like(value, item) for item in known):
            asked.append((value, ""))
        elif kind == "address" and not _numbers(_address_words(text)):
            found[value.id] = Proposal(None, "в адресе нет номера дома")
        else:
            found[value.id] = Proposal("added")
            known.append(others[value.id])
    for value, refusal in asked:
        # Называют то, что можно выбрать, — записи и строки, которые добавят, где бы они ни стояли, — и то же имя с другим телефоном: их двое.
        namesakes = [item for item in others.values() if kind == "contact" and item.value_id != value.id and item not in known and equal_text(value.usage.value, item.text)]
        hint = _hint([like(value, item) for item in (*known, *namesakes)])
        found[value.id] = replace(hint, why=refusal) if hint and refusal else hint or Proposal(None, refusal)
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
