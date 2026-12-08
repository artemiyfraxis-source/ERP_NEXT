"""КСВН-норма коаксиальной сборки по её комплектующим (владелец 22.10.2026: норма приёмки — из разъёмов и кабеля,
никогда не общая «≤1,3»; формула — вариант (б), владелец 02.12.2026).

Сборка меряется со стороны А (S11), сторона Б нагружена согласованной нагрузкой 50 Ом. Худший случай — отражения
разъёмов и кабеля складываются в фазе, на каждой частоте f полосы:

    Γ = (КСВ − 1) / (КСВ + 1)                                  по каждому разъёму
    Кабель с возвратными потерями RL в карточке — вариант (б):
    Γкаб = 10^(−RL/20)
    Γ(f) = Γ_A(f) + Γкаб + Γ_B(f) · 10^(−2 · A(f) · L / 20)     КСВ разъёма — ступень «КСВН по полосам» на f;
                                                               отражение Б доходит до порта через кабель дважды
    КСВmax = min (1 + Γ(f)) / (1 − Γ(f)) по полосе
    Кабель без RL — как раньше:
    Γmax = Γ_A + Γ_B · 10^(−2 · A(1 МГц) · L / 20)               КСВ разъёма — на верхней частоте полосы
    КСВmax = (1 + Γmax) / (1 − Γmax)
    КСВmax — до ближайших 0,05, половина вверх (владелец 01.12.2026: 1,44 → 1,45)

A(f) — затухание кабеля, дБ/м (карточка кабеля «Коаксиальные кабели», точки затухания, лог-лог интерполяция), L — длина,
м. Полоса — от 1 МГц до меньшей из «Частота до, ГГц» разъёмов и кабеля (у кабеля — его ячейка «Частота до, ГГц» в
«Коаксиальных кабелях», пустая — рабочая частота карточки, а без неё верх рабочего диапазона карточки; то же значение
показывает таблица, владелец 25.10.2026). Карточка семейства («RG-58» для «RG58C/U») границу полосы тоже даёт (владелец
01.12.2026: выше рабочего диапазона кабель не нормирован — у 831К. на 12 ГГц резонанс кабеля), но не затухание и не RL.
В ЭТК — одно число; S21 = A(f_max) · L — справочно. Нет КСВ у любого
разъёма — норма не определена, с причиной, без подстановки значения."""

from __future__ import annotations

import json
from decimal import Decimal
import math
import re
from copy import deepcopy
from typing import Any, Iterable, Mapping, Sequence

from .cable_structure import CoaxAttenuation, CoaxCard, card_for, chosen_card, type_card
from .domain import CABLE_MAX_GHZ_FIELD, cable_key

VSWR_COLUMN = "КСВ"
MAX_GHZ_COLUMN = "Частота до, ГГц"
BAND_FROM_MHZ = 1.0
STATUS_OK, STATUS_UNDEFINED = "ok", "undefined"

_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")


def parse_number(value: object) -> float | None:
    """The first number of a free-text cell: «≤1,43» → 1.43, «<2 (до 6 ГГц)» → 2, «1.35» → 1.35; none — None."""
    found = _NUMBER.search(str(value or ""))
    return float(found.group().replace(",", ".")) if found else None


# A number in a КСВ cell with what stands before and after it: «f» / «при» / «частоте» before, optionally with «=», «:»,
# a comparison, «до» or «от» («при f ≤ 2», «при 2», «f>2,4», «при f до 2», «при частоте 2») — the frequency of a
# condition, even without its unit; «≤» / «<» / «не более» before — a limit; a unit after (ГГц, G, дБ, мм, м, °C, Ом,
# шт…) — a frequency, a loss, a size, a temperature or a count, never a VSWR («КСВН ≤1,25 при f ≤ 6 ГГц»).
_VSWR_TOKEN = re.compile(
    r"((?<![^\W\d_])(?:f|при(?:\s+f)?|частот[а-яё]*)\s*(?:[=:]|[<>≤≥]=?|до|от)?\s*)?"
    r"((?:[≤<]|не\s+более)\s*)?(\d+(?:[.,]\d+)?)(?!\d|[.,]\d)"
    r"(\s*(?:ГГц|МГц|кГц|Гц|GHz|MHz|kHz|Hz|G(?![a-z])|дБ|dB|%|мм|mm|см|cm|м(?![а-яё])|m(?![a-z])|шт|pcs"
    r"|°\s*[CС]|Ом|Ω|Вт|W(?![a-z])))?",
    re.IGNORECASE)
VSWR_CEILING = 3.0  # a connector VSWR is never ≥ 3; such a number in the cell is a frequency or a count


def _in_brackets(text: str) -> list[bool]:
    """Per character: inside round brackets — a remark («(2 шт)», «(кабель ≤ 2 м)»), not the cell's value."""
    depth, inside = 0, []
    for char in text:
        depth += char == "("
        inside.append(depth > 0)
        depth = max(depth - (char == ")"), 0)
    return inside


def parse_vswr(value: object) -> float | None:
    """КСВ of a connector from the БД.КОАКС cell, or None. Numbers followed by a unit (ГГц, дБ, мм, м, °C, шт…), numbers
    of a condition («≤1,25 при f ≤ 2», «при 2», «при f до 2» — review #1124) and numbers outside 1 ≤ КСВ < 3 are not a
    VSWR. Of the rest, the first non-empty group wins, the worst (max) number of it: limits outside brackets, by band
    («≤1,07 (0–1 ГГц); ≤1,09 (0–3 ГГц); ≤1,22 (0–6 ГГц)» → 1,22, never the first band — audit 01.12.2026: 708К. got 1,07
    instead of 1,22); plain numbers outside brackets («1,07 (0–1 ГГц); 1,22 (0–6 ГГц)» → 1,22; «0–6 ГГц: 1,25» → 1,25);
    limits inside brackets («(≤1,25)»). A remark in brackets never beats the value outside it («1,25 (2 шт)», «1,3 (≤2)»
    → the outside value; review #1135) — a wrong pick only ever weakens the norm, so the rule leans to the outside value."""
    text = str(value or "")
    inside = _in_brackets(text)
    limits, plain, remarks = [], [], []
    for found in _VSWR_TOKEN.finditer(text):
        condition, prefix, number, unit = found.groups()
        if (unit or "").strip() or condition:
            continue
        number = float(number.replace(",", "."))
        if inside[found.start(3)]:
            if prefix:
                remarks.append(number)
        else:
            (limits if prefix else plain).append(number)
    for numbers in (limits, plain, remarks):
        numbers = [number for number in numbers if 1 <= number < VSWR_CEILING]
        if numbers:
            return max(numbers)
    return None


def parse_max_ghz(value: object) -> float | None:
    number = parse_number(value)
    return number if number is not None and number > 0 else None


def reflection(vswr: float) -> float:
    return (vswr - 1) / (vswr + 1)


def vswr_of(gamma: float) -> float:
    return (1 + gamma) / (1 - gamma)


NORM_STEP = 0.05


def norm_step(vswr: float) -> float:
    """A computed КСВН norm rounded to the NEAREST 0,05, a half step up (owner 01.12.2026: never «1,44» — 1,45; 1,42 →
    1,40; 1,96 → 1,95; 1,425 → 1,45). A customer / КД norm is never rounded."""
    steps = math.floor(round(vswr / NORM_STEP, 6) + 0.5)
    return round(steps * NORM_STEP, 2)


def attenuation_curve(points: Iterable[CoaxAttenuation], *, worst: bool = False) -> tuple[tuple[float, float], ...]:
    """(МГц, дБ/м) by frequency; several points of one frequency (nominal / typical / max, two sources) — the smallest:
    less loss gives the stricter VSWR norm. `worst` — the largest (the maker's maximum): the loss norm of the assembly
    is a limit, not a typical value. A card with both tables (nominal / typical and «max», e.g. a type card with the
    MIL-DTL-17 maximum) gives each norm its own table: the VSWR norm the nominal / typical one, the loss norm the
    maximum one — never a curve zig-zagging between the two; a card with one kind only uses it for both."""
    points = tuple(points)
    kinds = {getattr(point, "kind", "nominal") for point in points}
    if "max" in kinds and len(kinds) > 1:
        points = tuple(point for point in points if (getattr(point, "kind", "nominal") == "max") == worst)
    curve: dict[float, float] = {}
    pick = max if worst else min
    for point in points:
        freq, loss = float(point.freq_mhz), float(point.loss_db_m)
        if freq > 0 and loss > 0:
            curve[freq] = pick(loss, curve.get(freq, loss))
    return tuple(sorted(curve.items()))


def above_table(curve: Sequence[tuple[float, float]], freq_mhz: float) -> float:
    """Cable loss above the maker's table, dB/m: A(f) = a·√f + b·f — conductor (skin effect) and dielectric loss —
    through the two highest points (owner 01.12.2026: BS1889's table stops at 3 GHz, the band is 6 GHz). A fit with a
    negative term (the points rise slower than √f or faster than f) — the single physical term through the top point."""
    (f1, a1), (f2, a2) = curve[-2], curve[-1]
    root1, root2 = math.sqrt(f1), math.sqrt(f2)
    det = root1 * f2 - root2 * f1
    conductor = (a1 * f2 - a2 * f1) / det
    dielectric = (root1 * a2 - root2 * a1) / det
    if dielectric < 0:
        return a2 * math.sqrt(freq_mhz / f2)
    if conductor < 0:
        return a2 * freq_mhz / f2
    return conductor * math.sqrt(freq_mhz) + dielectric * freq_mhz


def loss_db_m(curve: Sequence[tuple[float, float]], freq_mhz: float) -> float | None:
    """Cable loss at a frequency, dB/m: log-log between the two neighbouring points; below the first — the slope of the
    first pair; above the last — `above_table` (a·√f + b·f through the two highest); one point — √f. No points —
    None."""
    if not curve or freq_mhz <= 0:
        return None
    if len(curve) == 1:
        freq, loss = curve[0]
        return loss * math.sqrt(freq_mhz / freq)
    if freq_mhz > curve[-1][0]:
        return above_table(curve, freq_mhz)
    for (f1, a1), (f2, a2) in zip(curve, curve[1:]):
        if freq_mhz <= f2:
            break  # below the first point — the first pair, above the last — the last pair
    slope = math.log(a2 / a1) / math.log(f2 / f1)
    return a1 * (freq_mhz / f1) ** slope


# How far above the maker's attenuation table a norm may read the cable (review #1124): up to twice its highest
# frequency (RTK 031: Caleb publishes to 3 ГГц — a 6 ГГц FAKRA band is fine, a 15 ГГц HFM band is not). Beyond it the
# data does not support the band: the norm is «не определена», never a number derived from a far extrapolation.
EXTRAPOLATION_LIMIT = 2.0


def table_covers(curve: Sequence[tuple[float, float]], freq_mhz: float | None) -> bool:
    """The cable's attenuation table supports a frequency: no table (nothing extrapolated) or at most
    `EXTRAPOLATION_LIMIT` × its highest frequency."""
    return not curve or freq_mhz is None or freq_mhz <= EXTRAPOLATION_LIMIT * curve[-1][0] + 1e-9


def beyond_table_reason(name: str, curve: Sequence[tuple[float, float]], freq_mhz: float) -> str:
    def shown(value: float) -> str:
        return f"{value:g}".replace(".", ",")
    return (f"затухание кабеля {name} опубликовано до {shown(curve[-1][0])} МГц, полоса до {shown(freq_mhz)} МГц — "
            f"дальше чем в {shown(EXTRAPOLATION_LIMIT)} раза за таблицей изготовителя норма не определена")


def _folded(value: object) -> str:
    return " ".join(str(value or "").casefold().split())


def connector_cells(rows: Iterable[Mapping[str, Any]], article: str) -> tuple[str, float | None, float | None]:
    """(КСВ text, КСВ, max GHz) of a connector from its БД.КОАКС rows (every row of the article: КСВ and frequency are
    the connector's, not of the pair). Rows that disagree — the worst: the highest КСВ, the lowest frequency."""
    key = _folded(article)
    mine = [fields for fields in rows if key and _folded(fields.get("coaxArticle") or fields.get("Артикул")) == key]
    texts = [str(fields.get(VSWR_COLUMN) or "").strip() for fields in mine]
    readable = [(parse_vswr(text), text) for text in texts if parse_vswr(text) is not None]
    if readable:
        vswr, text = max(readable, key=lambda item: item[0])
    else:
        vswr, text = None, next((text for text in texts if text), "")
    freqs = [value for value in (parse_max_ghz(fields.get(MAX_GHZ_COLUMN)) for fields in mine) if value is not None]
    return text, vswr, min(freqs) if freqs else None


# «КСВН по полосам» of a connector (owner 01.12.2026, rule А): a step list [{to_ghz, vswr}] — КСВН ≤ vswr up to to_ghz.
# The connector card stores it (the field comes with the connector-card change); the norm takes each connector's КСВН at
# the top of the norm band. A connector without steps keeps its single «КСВ».
VSWR_BANDS_FIELDS = ("КСВН по полосам", "vswrBands", "vswr_bands")


def vswr_bands(value: object) -> tuple[tuple[float, float], ...]:
    """(to GHz, КСВН) steps by frequency from a list of {to_ghz, vswr} (or its JSON text); an unreadable step is skipped,
    two steps of one frequency — the higher КСВН. Nothing readable — ()."""
    if isinstance(value, str):
        try:
            value = json.loads(value) if value.strip() else []
        except ValueError:
            return ()
    steps: dict[float, float] = {}
    for item in value if isinstance(value, (list, tuple)) else ():
        if not isinstance(item, Mapping):
            continue
        top = parse_max_ghz(item.get("to_ghz", item.get("toGhz")))
        vswr = parse_vswr(item.get("vswr"))
        if top is not None and vswr is not None:
            steps[top] = max(vswr, steps.get(top, vswr))
    return tuple(sorted(steps.items()))


def connector_bands(rows: Iterable[Mapping[str, Any]], article: str) -> tuple[tuple[float, float], ...]:
    """The «КСВН по полосам» steps of a connector from its БД.КОАКС rows; rows that disagree — the worse КСВН at a step."""
    key = _folded(article)
    steps: dict[float, float] = {}
    for fields in rows:
        if not key or _folded(fields.get("coaxArticle") or fields.get("Артикул")) != key:
            continue
        raw = next((fields.get(name) for name in VSWR_BANDS_FIELDS if fields.get(name) not in (None, "", [])), None)
        for top, vswr in vswr_bands(raw):
            steps[top] = max(vswr, steps.get(top, vswr))
    return tuple(sorted(steps.items()))


def vswr_at(steps: Sequence[tuple[float, float]], top_ghz: float | None) -> tuple[float, float] | None:
    """(to GHz, КСВН) for a band up to `top_ghz`: the first step reaching it, with the worst КСВН of the steps up to it
    (a step list that is not rising never makes the band look better than its worst part); no band top — all steps.
    A band top above every step — None (the step list does not rate the connector there)."""
    if not steps:
        return None
    index = len(steps) - 1 if top_ghz is None else next(
        (number for number, (top, _vswr) in enumerate(steps) if top >= top_ghz - 1e-9), None)
    if index is None:
        return None
    return steps[index][0], max(vswr for _top, vswr in steps[:index + 1])


def vswr_on(steps: Sequence[tuple[float, float]], freq_ghz: float) -> float | None:
    """КСВН of a connector at one frequency: the step whose band holds it (the first step reaching it); above every
    step — None."""
    return next((vswr for top, vswr in steps if top >= freq_ghz - 1e-9), None)


def cable_reflection(card: CoaxCard | None) -> tuple[float | None, float]:
    """(RL, дБ; Γкаб) of the cable's own card: Γкаб = 10^(−RL/20) from the maker's return loss («≥ 20 дБ» → 0,1);
    no card or no RL — (None, 0): the norm keeps the rule as before (owner 02.12.2026: variant (б) only with RL)."""
    value = card.params.get("return_loss_db") if card is not None else None
    return_loss = float(value) if value is not None and float(value) > 0 else None
    return return_loss, (10 ** (-return_loss / 20) if return_loss is not None else 0.0)


NORM_GRID_POINTS = 200


def norm_grid_mhz(band_to: float | None, edges_ghz: Iterable[float] = ()) -> tuple[float, ...]:
    """Frequencies the norm is evaluated at, МГц: a log grid from 1 МГц to the band top plus the connectors' step edges
    inside the band (N(f) jumps there); no band top — 1 МГц and the step edges."""
    if band_to is None:
        return tuple(sorted({BAND_FROM_MHZ} | {edge * 1000 for edge in edges_ghz if edge * 1000 > BAND_FROM_MHZ}))
    if band_to <= BAND_FROM_MHZ:
        return (float(band_to),)
    ratio = math.log(band_to / BAND_FROM_MHZ)
    points = {BAND_FROM_MHZ * math.exp(ratio * index / NORM_GRID_POINTS) for index in range(NORM_GRID_POINTS)}
    points |= {edge * 1000 for edge in edges_ghz if BAND_FROM_MHZ < edge * 1000 < band_to}
    points.add(float(band_to))
    return tuple(sorted(points))


def _end_reflection(steps: Sequence[tuple[float, float]], single: float) -> Any:
    """Γ(f МГц) of one connector end: its step at f when its steps rate the whole band, else its single КСВН."""
    def gamma(freq_mhz: float) -> float:
        return reflection((vswr_on(steps, freq_mhz / 1000) if steps else None) or single)
    return gamma


def assembly_reflection(
    gammas_at: Sequence[Any], gamma_cable: float, curve: Sequence[tuple[float, float]], length_m: float | None,
    freq_mhz: float,
) -> float:
    """Γ(f) = Γ_A(f) + Γкаб + (Γ_B(f) + …) · 10^(−2·A(f)·L/20): the in-phase worst case at one frequency; `gammas_at` —
    a Γ(f МГц) function per connector end, А first."""
    loss = loss_db_m(curve, freq_mhz) if length_m else None
    through = 10 ** (-2 * loss * length_m / 20) if loss is not None and length_m else 1.0
    gammas = [gamma(freq_mhz) for gamma in gammas_at]
    return gammas[0] + gamma_cable + sum(gammas[1:]) * through


def cable_card(cards: Iterable[CoaxCard], name: str) -> CoaxCard | None:
    """The card of the assembly's cable: by its name or one of its aliases; a family card («RG-58» for «RG-58 A/U») is
    only a suggestion — its loss would loosen the norm, so none."""
    card, exact = card_for(cable_key(name), {card.name_key: card for card in cards})
    return card if exact else None


def cable_type_name(cards: Iterable[CoaxCard], name: str) -> str:
    """The cable type a name falls under — its type card («RG58», «RG-58 C/U» → «RG-58»); no type card — the name."""
    cards = tuple(cards)
    card, _ = card_for(cable_key(name), {card.name_key: card for card in cards})
    if card is not None:
        return type_card(card, cards).name
    return " ".join(str(name or "").split())


def cable_types(cards: Iterable[CoaxCard], names: Iterable[str] = ()) -> list[dict[str, Any]]:
    """«Своя сборка» on the ВАЦ bench (owner 02.12.2026): cables by type. A type card is the type's «общий стандарт» —
    the maker unknown, its band and loss by the type's standard; the maker cards of the type follow it. A cable name
    with no card (from БД.КОАКС «Провод») is a type of its own, picked by its name (`generic` — None)."""
    cards = tuple(cards)
    groups: dict[str, dict[str, Any]] = {}
    for card in cards:
        kind = type_card(card, cards)
        group = groups.setdefault(kind.name, {"type": kind.name, "generic": None, "cards": []})
        if card.is_maker_card and kind is not card:
            group["cards"].append({"name": card.name, "maker": card.maker, "article": card.article})
        elif not card.is_maker_card:
            group["generic"] = card.name
        else:   # a maker card whose type card is missing: its own type, picked as itself
            group["cards"].append({"name": card.name, "maker": card.maker, "article": card.article})
    for name in names:
        kind = cable_type_name(cards, name)
        if kind and kind not in groups:
            groups[kind] = {"type": kind, "generic": None, "cards": []}
    for group in groups.values():
        group["cards"].sort(key=lambda item: (item["maker"].casefold(), item["article"].casefold()))
    return sorted(groups.values(), key=lambda group: group["type"].casefold())


# The maker of a series' generic card (`coax-connectors-generic.json`): «изготовитель неизвестен — общий стандарт».
GENERIC_MAKER = "общий стандарт"

_CONNECTOR_TYPE = re.compile(r"^\s*(.+?)[-\s]+(male|female|plug|jack)\b(.*)$", re.IGNORECASE)


def connector_kind(type_text: str) -> dict[str, str]:
    """БД.КОАКС «Тип/Серия» in the bench picker's words: «SMA-male R/A» → series SMA, вилка, угловой, на кабель;
    «N-female flange» → розетка, на панель (фланец); «QMA» → series only."""
    text = " ".join(str(type_text or "").split())
    found = _CONNECTOR_TYPE.match(text)
    series, gender, rest = (found.group(1), found.group(2).lower(), found.group(3)) if found else (text, "", "")
    rest = rest.casefold()
    return {
        "series": series.strip(),
        "gender": "вилка" if gender in ("male", "plug") else "розетка" if gender in ("female", "jack") else "",
        "angle": "угловой" if "r/a" in rest or "угл" in rest else "прямой",
        "mount": ("на панель (фланец)" if "flange" in rest else "на панель (проходной)" if "bulkhead" in rest
                  else "на кабель"),
    }


def assembly_cable_card(cards: Iterable[CoaxCard], coax: Mapping[str, Any]) -> CoaxCard | None:
    """The cable card of a coax assembly (owner 01.12.2026: «надо учесть, чтобы выбирать какой провод»): the card the
    technologist picked in the generator (`coax.cableCard` — a maker's card «… Baltic Signal BS1889» or a type card);
    not picked, or the base no longer has it — the card of the BOM's cable by its name or one of its names
    (`cable_card`: `cableArt`, else `cableName`; a type card when the name is the type's)."""
    cards = tuple(cards)
    chosen = chosen_card(cards, coax.get("cableCard"))
    if chosen is not None:
        return chosen
    name = str(coax.get("cableArt") or coax.get("cableName") or "").strip()
    return cable_card(cards, name) if name else None


def cable_family_card(cards: Iterable[CoaxCard], name: str) -> CoaxCard | None:
    """The family card of a cable that has no card of its own («RG-58» for «RG58C/U»): its working band bounds the norm
    band (owner 01.12.2026), its loss does not. The cable's own card or no card — None."""
    card, exact = card_for(cable_key(name), {card.name_key: card for card in cards})
    return None if exact else card


def _card_band_ghz(card: CoaxCard) -> float | None:
    """The top of a card's working band: the rated maximum operating frequency, else the top of its «Диапазон частот»
    (the VNA span of the card — RG-58: rating not published, datasheet loss to 1 GHz, span 10 МГц – 1 ГГц). Never the
    cut-off."""
    for value in (card.max_operating_ghz, card.span_to_ghz):
        if value is not None and value > 0:
            return float(value)
    return None


def cable_max_ghz(
    wire_rows: Iterable[Mapping[str, Any]], card: CoaxCard | None, name: str, family: CoaxCard | None = None,
) -> float | None:
    """«Частота до, ГГц» of the cable as «Коаксиальные кабели» shows it (owner 25.10.2026: one frequency field, as at the
    connectors): the БД.ПРОВ cell of the cable's row (by its name or its card's); else the top of the working band of
    its exact card — the rated frequency, else the top of the card's range; else, with no card of its own, the same of
    its `family` card (owner 01.12.2026: the assembly is never rated above the cable's band). Never the cut-off."""
    own, by_card = cable_key(name), card.name_key if card is not None else ""
    cells: dict[str, float] = {}
    for row in wire_rows:
        key = cable_key(row.get("Марка"))
        value = parse_max_ghz(row.get(CABLE_MAX_GHZ_FIELD))
        if key and key in (own, by_card) and value is not None and key not in cells:
            cells[key] = value
    for key in (own, by_card):
        if key in cells:
            return cells[key]
    source = card if card is not None else family
    return _card_band_ghz(source) if source is not None else None


def cable_standard(wire_rows: Iterable[Mapping[str, Any]], name: str) -> str:
    """«Стандарт» of the cable's БД.ПРОВ row (owner 25.10.2026: the passport prints «RG-316 (MIL-DTL-17/113)»); '' — no
    row or the cell is empty (the passport prints «—», never a guess)."""
    key = cable_key(name)
    if not key:
        return ""
    return next((str(row.get("Стандарт") or "").strip() for row in wire_rows
                 if cable_key(row.get("Марка")) == key and str(row.get("Стандарт") or "").strip()), "")


def vswr_norm(
    ends: Sequence[tuple[str, str]], rows: Iterable[Mapping[str, Any]], card: CoaxCard | None, cable_name: str,
    length_mm: object, wire_rows: Iterable[Mapping[str, Any]] = (), family: CoaxCard | None = None,
) -> dict[str, Any]:
    """The norm of an assembly with connectors `ends` [("A", article), ("B", article)] on the cable `card` (None —
    no card of its own: no loss) of `length_mm`. Returns the ETK contract `coaxVswrNorm`:
    {status, reason, vswrMax, normAtMhz?, bandMhz: [from, to|None], s21Db, lengthM, cable: {name, lossDbM,
    returnLossDb?, article?}, ends: [{side, article, vswrText, vswr, maxGhz, vswrBand?, insertionLoss?}]} —
    `vswrBand` {toGhz, vswr}: the step of the connector's «КСВН по полосам» at the band top that gave `vswr` (none — the
    single «КСВ»); `insertionLoss` — its maker's «Вносимые потери» (`insertion_loss_spec`); `normAtMhz` —
    the frequency of the smallest N(f) (variant (б) only); `returnLossDb` — the cable card's RL (none — the rule as
    before).
    `wire_rows` — БД.ПРОВ rows: the cable's «Частота до, ГГц» (`cable_max_ghz`); `family` —
    the family card of a cable without its own: only the top of its band bounds the band."""
    rows = list(rows)
    found = []
    for side, article in ends:
        text, vswr, max_ghz = connector_cells(rows, article)
        found.append({"side": side, "article": article, "vswrText": text, "vswr": vswr, "maxGhz": max_ghz})
        loss_spec = connector_loss_spec(rows, article)
        if loss_spec is not None:
            # The maker's «Вносимые потери» of the connector: the loss norm (`assembly_loss_norm`) reads it.
            found[-1]["insertionLoss"] = loss_spec
    curve = attenuation_curve(card.attenuation) if card is not None else ()
    limits = [end["maxGhz"] for end in found if end["maxGhz"] is not None]
    cable_ghz = cable_max_ghz(wire_rows, card, cable_name, None if card is not None else family)
    if cable_ghz is not None:
        limits.append(cable_ghz)
    band_to = min(limits) * 1000 if limits else None
    steps_of = {end["article"]: connector_bands(rows, end["article"]) for end in found}
    for end in found:
        # Rule А (owner 01.12.2026): the connector's КСВН at the top of the norm band, from its step list.
        steps = steps_of[end["article"]]
        step = vswr_at(steps, band_to / 1000 if band_to is not None else None)
        if step is not None:
            end["vswr"] = step[1]
            end["vswrBand"] = {"toGhz": step[0], "vswr": step[1]}
        elif steps:
            # The band reaches above the connector's last step («Частота до» raised by its own page above the steps of
            # an analog, N-111L: steps to 8 ГГц, frequency 11): the worse of its steps and its single «КСВ», never
            # the looser single value alone (review #1124).
            worst = max(vswr for _top, vswr in steps)
            end["vswr"] = max(worst, end["vswr"]) if end["vswr"] is not None else worst
    length = parse_number(length_mm)
    length_m = round(length / 1000, 4) if length else None
    covered = table_covers(curve, band_to)
    loss_top = loss_db_m(curve, band_to) if band_to is not None and covered else None
    s21 = round(loss_top * length_m, 2) if loss_top is not None and length_m else None
    return_loss, gamma_cable = cable_reflection(card)
    norm: dict[str, Any] = {
        "status": STATUS_UNDEFINED, "reason": "", "vswrMax": None, "bandMhz": [BAND_FROM_MHZ, band_to],
        "s21Db": s21, "lengthM": length_m,
        "cable": {"name": card.name if card is not None else cable_name,
                  "lossDbM": round(loss_top, 4) if loss_top is not None else None,
                  # The maker's return loss (variant (б)): the cable's own reflection term of the norm.
                  **({"returnLossDb": return_loss} if return_loss is not None else {}),
                  **({"article": card.article} if return_loss is not None and card is not None and card.article else {}),
                  # The maker's MAXIMUM loss by frequency — the assembly's loss norm reads it at the top of the band
                  # actually measured (`assembly_loss_norm`).
                  **({"attenuationMax": [[freq, round(loss, 4)] for freq, loss in attenuation_curve(card.attenuation, worst=True)]}
                     if card is not None and card.attenuation else {})},
        "ends": found,
    }
    missing = [end for end in found if end["vswr"] is None]
    if missing:
        without = [end["article"] for end in missing if not end["vswrText"]]
        unreadable = [f"{end['article']} («{end['vswrText']}»)" for end in missing if end["vswrText"]]
        reasons = ([f"у {', '.join(without)} нет КСВ в БД.КОАКС"] if without else []) + (
            [f"КСВ не читается: {', '.join(unreadable)}"] if unreadable else [])
        norm["reason"] = "; ".join(reasons)
        return norm
    if not covered:
        norm["reason"] = beyond_table_reason(norm["cable"]["name"], curve, band_to)
        return norm
    if return_loss is None:
        # No cable return loss — the rule as before (owner 02.12.2026: variant (б) only «на эти сборки»): each connector's
        # КСВН at the band top, the cable loss at 1 МГц, no cable term.
        loss_low = loss_db_m(curve, BAND_FROM_MHZ) if length_m else None
        through = 10 ** (-2 * loss_low * length_m / 20) if loss_low is not None and length_m else 1.0
        gammas = [reflection(end["vswr"]) for end in found]
        gamma = gammas[0] + sum(gammas[1:]) * through
        if gamma >= 1:
            norm["reason"] = "отражения разъёмов в сумме ≥ 1 — норма по комплектующим не определена"
            return norm
        norm.update(status=STATUS_OK, vswrMax=norm_step(vswr_of(gamma)))
        if band_to is None:
            norm["reason"] = "верхняя граница полосы не определена — нет «Частота до» у разъёмов и кабеля"
        return norm
    # Variant (б) (owner 02.12.2026), a cable card with its return loss: N(f) at every frequency of the band — each
    # connector's step at f (steps that do not reach the band top do not rate it: the single «КСВ» everywhere), the
    # cable's reflection from its return loss, the cable loss at f; the ETK prints the smallest N(f).
    gammas_at, edges = [], []
    for end in found:
        steps = steps_of[end["article"]] if end.get("vswrBand") else ()
        edges += [top for top, _vswr in steps]
        gammas_at.append(_end_reflection(steps, end["vswr"]))
    worst_case = [(assembly_reflection(gammas_at, gamma_cable, curve, length_m, freq), freq)
                  for freq in norm_grid_mhz(band_to, edges)]
    gamma, at_mhz = min(worst_case)
    if gamma >= 1:
        norm["reason"] = "отражения разъёмов и кабеля в сумме ≥ 1 — норма по комплектующим не определена"
        return norm
    norm.update(status=STATUS_OK, vswrMax=norm_step(vswr_of(gamma)), normAtMhz=round(at_mhz, 3))
    if band_to is None:
        norm["reason"] = "верхняя граница полосы не определена — нет «Частота до» у разъёмов и кабеля"
    return norm


# --- Норма заказчика (владелец 23.10.2026: «норма заказчика — на этапе ТК; я главный на производстве по технологии») ----
#
# Технолог задаёт в генераторе (КОАКС, под «Контроль КСВН») норму из КД заказчика: КСВН ≤ x в полосе от … до МГц и
# основание (ТУ / КД / заказ) — `build_config.coax.vswrCustomer` {vswrMax, fromMhz, toMhz, basis}. Задана — она и есть
# норма приёмки (`source: "customer"`), вердикт ОТК — по точкам её полосы; норма по комплектующим остаётся справочно
# (`components`). Не задана — норма по комплектующим, как раньше.

SOURCE_CUSTOMER = "customer"
COMPONENT_KEYS = ("status", "reason", "vswrMax", "bandMhz", "s21Db", "ends")


class CustomerNormError(ValueError):
    """The technologist's customer norm cannot be read; the message is for the screen."""


def _strict_number(value: object) -> float | None:
    text = str(value if value is not None else "").strip().replace(",", ".")
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        raise CustomerNormError(f"Норма заказчика: «{value}» — не число") from None
    if not math.isfinite(number):
        raise CustomerNormError(f"Норма заказчика: «{value}» — не число")
    return number


def customer_norm(raw: object) -> dict[str, Any] | None:
    """`build_config.coax.vswrCustomer` read and checked: {vswrMax, fromMhz, toMhz, basis[, lossMaxDb]} — затухание
    заказчика, дБ, необязательно и перекрывает норму затухания по комплектующим. Not set or no КСВН — None
    (the norm by components). КСВН < 1, no band or «от» ≥ «до», no basis — CustomerNormError with the Russian reason."""
    if not isinstance(raw, Mapping):
        return None
    vswr_max = _strict_number(raw.get("vswrMax"))
    if vswr_max is None:
        return None
    if vswr_max < 1:
        raise CustomerNormError("Норма заказчика: КСВН не может быть меньше 1")
    low, high = _strict_number(raw.get("fromMhz")), _strict_number(raw.get("toMhz"))
    if low is None or high is None:
        raise CustomerNormError("Норма заказчика: укажите полосу — от и до, МГц")
    if low <= 0 or low >= high:
        raise CustomerNormError("Норма заказчика: начало полосы должно быть больше 0 и меньше конца")
    basis = " ".join(str(raw.get("basis") or "").split())
    if not basis:
        raise CustomerNormError("Норма заказчика: укажите основание — ТУ, КД или заказ")
    loss = _strict_number(raw.get("lossMaxDb"))
    if loss is not None and loss <= 0:
        raise CustomerNormError("Норма заказчика: затухание — больше 0 дБ")
    return {"vswrMax": round(vswr_max, 3), "fromMhz": round(low, 3), "toMhz": round(high, 3), "basis": basis[:300],
            **({"lossMaxDb": round(loss, 2)} if loss is not None else {})}


def components_of(norm: Mapping[str, Any]) -> dict[str, Any]:
    """The norm by components inside a norm: `components` of a customer norm, else the norm itself."""
    if norm.get("source") == SOURCE_CUSTOMER and isinstance(norm.get("components"), Mapping):
        return dict(norm["components"])
    return {key: norm.get(key) for key in COMPONENT_KEYS if key in norm}


def customer_of(norm: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The customer requirement a norm carries ({vswrMax, fromMhz, toMhz, basis}); a norm by components — None."""
    if not isinstance(norm, Mapping) or norm.get("source") != SOURCE_CUSTOMER:
        return None
    customer = norm.get("customer")
    return dict(customer) if isinstance(customer, Mapping) else None


def with_customer_norm(components: Mapping[str, Any], customer: Mapping[str, Any]) -> dict[str, Any]:
    """The acceptance norm when the technologist set the customer's: status "ok", КСВН and band — the customer's,
    `basis` — its text, `components` — the norm by components for reference (also when it is not defined); the
    assembly facts (cable, length, ends) stay where the passport reads them."""
    base = components_of(components)
    norm = {key: deepcopy(value) for key, value in components.items() if key not in ("source", "basis", "customer", "components")}
    norm.update(
        status=STATUS_OK, reason="", vswrMax=customer["vswrMax"], bandMhz=[customer["fromMhz"], customer["toMhz"]],
        source=SOURCE_CUSTOMER, basis=customer["basis"], customer=dict(customer), components=deepcopy(base),
    )
    return norm


# --- Норма вносимых потерь (владелец 01.12.2026: «так же по затуханию») ---------------------------------------------

# Разъём без своей нормы потерь в БД.КОАКС (пустые «Вносимые потери» или частота выше нормированной): 0,1·√f (ГГц) дБ
# на разъём — типовая обжимная SMA на RG-58 (владелец 02.12.2026; до этого — предел MIL-PRF-39012 для SMA 0,06·√f, его оставляют переходам SMA,
# `rf-norms.json`, MIL-PRF-55339).
CONNECTOR_LOSS_K = 0.1
CONNECTOR_LOSS_SOURCE = "типовая обжимная SMA на RG-58: 0,1·√f дБ на разъём"
LOSS_NORM_STEP = 0.1


# «Вносимые потери» of a БД.КОАКС connector from its maker's document (03.12.2026): JSON — a formula
# {"sqrt_k": 0.1, "to_ghz": 6} (≤ k·√f(ГГц) дБ up to to_ghz; Rosenberger, Amphenol SMA series) or steps
# {"steps": [{"to_ghz": 1, "db": 0.1}]} (≤ db up to to_ghz). Outside what the maker rates — the default above.
INSERTION_LOSS_COLUMN = "Вносимые потери"
INSERTION_LOSS_SOURCE_COLUMN = "Вносимые потери, источник"


def insertion_loss_spec(value: object) -> dict[str, Any] | None:
    """The connector's insertion-loss spec from its cell (dict or JSON text), checked: {"sqrt_k", "to_ghz"} or
    {"steps": [{"to_ghz", "db"}, …] ascending} — the form the ETK norm carries; anything else — None."""
    if isinstance(value, str):
        try:
            value = json.loads(value) if value.strip() else None
        except ValueError:
            return None
    if not isinstance(value, Mapping):
        return None
    top = parse_max_ghz(value.get("to_ghz"))
    k = parse_number(value.get("sqrt_k"))
    if k is not None and k > 0 and top is not None:
        return {"sqrt_k": k, "to_ghz": top}
    steps: dict[float, float] = {}
    for item in value.get("steps") or ():
        if isinstance(item, Mapping):
            step_top, loss = parse_max_ghz(item.get("to_ghz")), parse_number(item.get("db"))
            if step_top is not None and loss is not None and loss > 0:
                steps[step_top] = max(loss, steps.get(step_top, loss))
    return {"steps": [{"to_ghz": top, "db": loss} for top, loss in sorted(steps.items())]} if steps else None


def connector_loss_spec(rows: Iterable[Mapping[str, Any]], article: str) -> dict[str, Any] | None:
    """The insertion-loss spec of a connector from its БД.КОАКС rows (the cell of the first row of the article that
    has a readable one)."""
    key = _folded(article)
    for fields in rows:
        if key and _folded(fields.get("coaxArticle") or fields.get("Артикул")) == key:
            spec = insertion_loss_spec(fields.get(INSERTION_LOSS_COLUMN))
            if spec is not None:
                return spec
    return None


def connector_loss_db(spec: Mapping[str, Any] | None, freq_ghz: float) -> float | None:
    """The connector's loss, dB, at a frequency by its maker's spec; not rated there (or no spec) — None."""
    if not spec or freq_ghz <= 0:
        return None
    if "sqrt_k" in spec:
        return float(spec["sqrt_k"]) * math.sqrt(freq_ghz) if freq_ghz <= float(spec["to_ghz"]) + 1e-9 else None
    return next((float(step["db"]) for step in spec.get("steps") or () if float(step["to_ghz"]) >= freq_ghz - 1e-9), None)


def insertion_loss_norm(
    cable_db_m: float | None, length_m: float | None, top_mhz: float | None, connectors: int = 2, *,
    connector_k: float = CONNECTOR_LOSS_K, customer_db: float | None = None,
    connector_specs: Sequence[Mapping[str, Any] | None] = (),
) -> dict[str, Any]:
    """Insertion-loss norm of an assembly «по комплектующим», like its VSWR norm: the maker's cable attenuation at the top
    of the band × length + each connector's loss at that frequency — its maker's «Вносимые потери» (`connector_specs`,
    one per end) where it rates that frequency, else k·√f(GHz) — rounded UP to 0,1 dB (a good assembly is never above
    the written norm). A customer / КД norm (`customer_db`) overrides. Returns {status, reason, lossMaxDb, cableDb,
    connectorDb, topMhz, source}; no cable loss, length or band top — "undefined" with the reason."""
    result: dict[str, Any] = {"status": STATUS_UNDEFINED, "reason": "", "lossMaxDb": None, "cableDb": None,
                              "connectorDb": None, "topMhz": top_mhz, "source": "components"}
    if customer_db is not None and customer_db > 0:
        result.update(status=STATUS_OK, lossMaxDb=round(float(customer_db), 2), source=SOURCE_CUSTOMER)
        return result
    missing = [text for text, value in (("затухание кабеля", cable_db_m), ("длина сборки", length_m),
                                        ("верхняя частота полосы", top_mhz)) if value is None or value <= 0]
    if missing:
        result["reason"] = "нет данных: " + ", ".join(missing)
        return result
    cable = float(cable_db_m) * float(length_m)
    top_ghz = float(top_mhz) / 1000
    specs = list(connector_specs)[:connectors] + [None] * max(0, connectors - len(connector_specs))
    connector = sum(next((loss for loss in (connector_loss_db(spec, top_ghz),) if loss is not None),
                         connector_k * math.sqrt(top_ghz)) for spec in specs)
    total = math.ceil((cable + connector) / LOSS_NORM_STEP - 1e-9) * LOSS_NORM_STEP
    result.update(status=STATUS_OK, lossMaxDb=round(total, 1), cableDb=round(cable, 3), connectorDb=round(connector, 3))
    return result


def _band_top(band: object) -> float | None:
    if isinstance(band, Mapping):
        band = [band.get("from"), band.get("to")]
    if isinstance(band, (list, tuple)) and len(band) > 1:
        return parse_number(band[1])
    return None


def assembly_loss_norm(norm: Mapping[str, Any], top_mhz: float | None = None) -> dict[str, Any]:
    """`insertion_loss_norm` of an assembly from its КСВН norm (the ETK contract or the measurement's snapshot of it) at
    the top of the band actually measured — `top_mhz`, else the acceptance band of the norm (the customer's when set):
    the maker's MAXIMUM cable loss there (`cable.attenuationMax`; an older norm without it — `cable.lossDbM` at the top
    of the components' band), `lengthM`, one connector per end; the customer's `lossMaxDb` overrides. A top more than
    `EXTRAPOLATION_LIMIT` × above the maker's table — "undefined" with the reason (review #1124). One source for the
    bench verdict and the passport."""
    cable = norm.get("cable") if isinstance(norm.get("cable"), Mapping) else {}
    ends = [end for end in norm.get("ends") or () if isinstance(end, Mapping)]
    customer = customer_of(norm) or {}
    top = top_mhz if top_mhz is not None else _band_top(norm.get("bandMhz"))
    curve = tuple(sorted((float(freq), float(loss)) for freq, loss in cable.get("attenuationMax") or ()
                         if parse_number(freq) and parse_number(loss)))
    if curve and top:
        if not table_covers(curve, top):
            result = insertion_loss_norm(None, parse_number(norm.get("lengthM")), top, len(ends) or 2,
                                         customer_db=parse_number(customer.get("lossMaxDb")))
            if result["status"] != STATUS_OK:
                result["reason"] = beyond_table_reason(str(cable.get("name") or ""), curve, top)
            return result
        cable_loss = loss_db_m(curve, top)
    else:
        cable_loss = parse_number(cable.get("lossDbM"))
        top = _band_top(components_of(norm).get("bandMhz")) or top
    return insertion_loss_norm(cable_loss, parse_number(norm.get("lengthM")), top, len(ends) or 2,
                               customer_db=parse_number(customer.get("lossMaxDb")),
                               connector_specs=[insertion_loss_spec(end.get("insertionLoss")) for end in ends])


def measured_loss_norm(norm: Mapping[str, Any], band_to_mhz: object = None, *, top_mhz: float | None = None) -> Decimal | None:
    """Норма затухания для записи замера: `assembly_loss_norm` на верхней частоте полосы замера — полосы нормы, а без
    её верха — полосы, указанной при замере (`band_to_mhz`); `top_mhz` — предел стенда (03.12.2026: полоса нормы выше
    18 ГГц меряется до него, и затухание судится по норме на этой частоте, как в паспорте); нормы нет — None."""
    top = top_mhz or _band_top(norm.get("bandMhz")) or parse_number(band_to_mhz)
    found = assembly_loss_norm(norm, top)
    return Decimal(str(found["lossMaxDb"])) if found["status"] == STATUS_OK and found["lossMaxDb"] is not None else None
