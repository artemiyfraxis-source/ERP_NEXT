"""Partner component type → our kitset kind («Тип» of a kitset row).

Our kinds are the calc «Тип» words the kitset, the generator and ETK already read: «Соед», «Терминал», «Провод»,
«Кабель», «Шлейф», «ТУТ», «ТТК», «Оплётка», «Лента», «Маркировка», «Др». The unit follows the kind
(`unit_for_type`: wire, cable, tube, braid, tape in metres; the rest in pieces), so a type we do not know is never
guessed: the row keeps the partner's word and the type goes into the report — not silently «шт».
"""

from __future__ import annotations

from dataclasses import dataclass
import re


# Our kinds — the words the kitset rows carry (calc «Тип», see `ZPK_UNIT_BY_TYPE` and the generator's type tests).
OUR_KINDS = (
    "Соед", "Терминал", "Провод", "Кабель", "Шлейф", "ТУТ", "ТТК", "Оплётка", "Лента", "Маркировка", "Др",
)

# The partner's word → our kind. Keys are compared folded (`_fold`): case, «ё» and spaces do not matter; singular and
# plural are both listed. From the live feed (04.12.2026, 22 words): «Оболочка», «Корпус», «Расходник», «ЭКБ» and
# «Компонент» mix things of different units (a shrink tube in metres beside a cable gland in pieces) — they stay
# unknown: the row keeps the word, the report names it, and the unit is read from the row's own name.
PARTNER_TYPES = {
    "Соединитель": "Соед",
    "Соединители": "Соед",
    "Разъём": "Соед",
    "Разъёмы": "Соед",
    "Терминал": "Терминал",
    "Терминалы": "Терминал",
    "Контакт": "Терминал",
    "Контакты": "Терминал",
    "Провод": "Провод",
    "Провода": "Провод",
    "Монтажный провод": "Провод",
    "Монтажные провода": "Провод",
    "Кабель": "Кабель",
    "Кабели": "Кабель",
    "Коаксиальный кабель": "Кабель",
    "Коаксиальные кабели": "Кабель",
    "Шлейф": "Шлейф",
    "Термоусадочная трубка": "ТУТ",
    "Трубка термоусадочная": "ТУТ",
    "ТТК": "ТТК",
    "Трубка термоусадочная клеевая": "ТТК",
    "Оплётка": "Оплётка",
    "Лента": "Лента",
    "Маркировка": "Маркировка",
    "Прочее": "Др",
}


def _fold(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold().replace("ё", "е")


_BY_FOLD = {_fold(kind): kind for kind in OUR_KINDS} | {_fold(word): kind for word, kind in PARTNER_TYPES.items()}


@dataclass(frozen=True)
class MappedType:
    """`kind` — what the kitset row stores: our kind, or the partner's word as is when `known` is False."""

    partner: str
    kind: str
    known: bool


def map_partner_type(value: object) -> MappedType:
    """Our kind for the partner's type word; an unknown (or empty) word is kept verbatim and marked unknown."""
    partner = re.sub(r"\s+", " ", str(value or "")).strip()
    kind = _BY_FOLD.get(_fold(partner))
    return MappedType(partner=partner, kind=kind or partner, known=kind is not None)
