"""Слова шагов ЭТК (владелец 12.12.2026: «лист не показывает внутренних слов»): the operation templates speak the shop's
shorthand — «по ДИ контакта», «из входа „Полуфабрикат 2“», the dead tolerance «2РМ — ГОСТ 23590-79, п. 31, 32» (there
is no 2РМ connector anywhere), «провода (кабель, жгут)». The builder fills every template card through these rules, so
a new or refreshed card reads as a technologist writes it; the templates themselves stay as they are.

Pure and idempotent (applying twice = once). The rules never touch standards references (ГОСТ/IPC/СТО/ОСТ numbers and
their «п. N»), numbers or units — except the 2РМ clause, which is dropped whole. «по КД» stays (a later lane puts the
card's own value there). Hand-edited operations are not passed here: the rebuild keeps their stored card."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from decimal import Decimal, InvalidOperation
import re
from typing import Any

MAKER_DOCS = "документации изготовителя"
# «ДИ» as a word: not part of a longer word, a code («ДИ-1») or a number.
_DI = r"(?<![\w-])ДИ(?![\w-])"
# What a «по ДИ <чего>» of a machine is: its operating manual, not a datasheet.
_MANUAL_OBJECTS = r"станка|маркиратора|принтера"

# Every rule is a pattern and its replacement; the order matters (specific phrases before the plain word).
_Rule = tuple[re.Pattern[str], str | Callable[[re.Match[str]], str]]


def _absent(match: re.Match[str]) -> str:
    """«…, при отсутствии в ДИ — …»: the documentation was just named → «если в ней значения нет»."""
    before = match.string[: match.start()]
    sentence = re.split(r"[.!?]\s", before)[-1]
    named = re.search(_DI + r"|" + MAKER_DOCS + r"|руководству изготовителя", sentence)
    phrase = "если в ней значения нет" if named else f"если в {MAKER_DOCS} значения нет"
    if not before.strip() or before.rstrip().endswith((".", "!", "?")):
        return match.group("lead").replace(",", "") + phrase[0].upper() + phrase[1:]
    if before.rstrip().endswith((":", ";", "(")):
        return match.group("lead").replace(",", "") + phrase
    return ", " + phrase


def _start(match: re.Match[str]) -> str:
    """«ДИ материала» as a whole tolerance part → «по документации изготовителя материала»."""
    return f"{match.group(1)}по {MAKER_DOCS}"


_RULES: tuple[_Rule, ...] = (
    # The defects footer of every card.
    (re.compile(r"приоритет у КД и " + _DI + r" изготовителя"), f"приоритет у данных карты и {MAKER_DOCS}"),
    # «по документации изготовителя (ДИ) трубки», «… изготовителя трубки (ДИ)» — the abbreviation in brackets goes.
    (re.compile(r"(документаци[а-яё]*\s+изготовителя(?:\s+[а-яё]+)?)\s*\(\s*" + _DI + r"\s*\)"), r"\1"),
    # «при отсутствии в КД/ДИ — по ГОСТ…», «при отсутствии в КД — по ДИ контакта»: the card holds the КД values.
    (re.compile(r"при отсутствии в КД\s*/\s*" + _DI), "если значения нет в карте"),
    (re.compile(r"при отсутствии в КД(?=\s*—\s*по " + _DI + r")"), "если значения нет в карте"),
    # «по ДИ, при отсутствии в ДИ — по ГОСТ X» → «по документации изготовителя, если в ней значения нет — по ГОСТ X».
    (re.compile(r"(?P<lead>,?\s*)[Пп]ри отсутствии в " + _DI), _absent),
    # The documentation as the subject: «если ДИ разъёма не требует иного».
    (re.compile(r"([Ее]сли) " + _DI + r"(?: изготовителя)?"), r"\1 документация изготовителя"),
    (re.compile(r"(?<![\w-])([Сс]) " + _DI + r"(?: изготовителя)?"), r"\1 документацией изготовителя"),
    (re.compile(r"(?<![\w-])сверх " + _DI), f"сверх допустимого по {MAKER_DOCS}"),
    (re.compile(r"(?<![\w-])вне " + _DI), f"вне допуска по {MAKER_DOCS}"),
    (re.compile(r"(?<![\w-])диапазоне " + _DI), f"диапазоне по {MAKER_DOCS}"),
    (re.compile(r"(?<![\w-])наладке " + _DI), f"наладке из {MAKER_DOCS}"),
    # «по КД / ДИ разъёма», «по КД, ДИ контакта» — one or the other, both.
    (re.compile(r"КД\s*/\s*(?=" + _DI + r")"), "КД или "),
    (re.compile(r"КД,\s*(?=" + _DI + r")"), "КД и "),
    # A maker named by its brand: «по ДИ Weipu» → «по документации Weipu».
    (re.compile(_DI + r"(?= [A-Z])"), "документации"),
    # A machine's settings come from its manual.
    (re.compile(r"([Пп]о) " + _DI + r" (" + _MANUAL_OBJECTS + r")(?![\w-])"), r"\1 руководству изготовителя \2"),
    # «ДИ материала» opening a tolerance part.
    (re.compile(r"(^|;\s*|\n)" + _DI + r"(?: изготовителя)?"), _start),
    # Everything else: «по ДИ контакта», «в ДИ», «не по ДИ» — the genitive / dative / prepositional form.
    (re.compile(_DI + r"(?: изготовителя)?"), MAKER_DOCS),
)

# «из входа «Полуфабрикат 2»» — the input slot of the old sheet, not a thing the operator can find.
_FROM_INPUT = re.compile(r"\s*из входа\s*[«\"]\s*Полуфабрикат\s*\d*\s*[»\"]")
KIT_TUBES = "из комплекта операции"
_WIRES_ENUM = re.compile(r"(?<![\w-])провода \(кабель, жгут\)")
_BRAID_ENUM = re.compile(r"(?<![\w-])оплётки \(ленты\)")
# The dead tolerance clause: one «; »-part beginning with «2РМ».
_TWO_RM = re.compile(r"\s*;?\s*(?<![\w-])2РМ(?![\w-])[^;\n]*")


def maker_docs(text: str) -> str:
    """«ДИ» spelled out as the documentation (or the manual) of the maker it names."""
    if not text or "ДИ" not in text:
        return text
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    return text


def step_text(text: str, *, noun: str = "провода", tubes: str = "") -> str:
    """A step of the card: «ДИ», the input slot and the enumerations of what the tubes go on. `noun` — what the
    operation puts the tubes on («провода», «кабель», «жгут»), `tubes` — the tubes it receives, when known."""
    text = maker_docs(str(text or ""))
    if _FROM_INPUT.search(text):
        text = _FROM_INPUT.sub(" " + KIT_TUBES + (f" ({tubes})" if tubes else ""), text)
    text = _WIRES_ENUM.sub(noun, text)
    return _BRAID_ENUM.sub("оплётки или ленты", text)


def tolerance_text(text: str) -> str:
    """A step's tolerance: «ДИ» spelled out, the dead 2РМ clause dropped (any other reference of the part stays)."""
    text = maker_docs(str(text or ""))
    if "2РМ" in text:
        text = _TWO_RM.sub("", text)
        text = re.sub(r"^\s*;\s*", "", text).strip()
    return text


def defects_text(text: str) -> str:
    """The defects block and its footer «приоритет у КД и ДИ изготовителя»."""
    return maker_docs(str(text or ""))


def _count(value: object) -> Decimal | None:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number > 0 else None


def _plain(number: Decimal) -> str:
    return format(number.normalize(), "f").replace(".", ",")


def put_on_context(op: Mapping[str, Any] | None) -> tuple[str, str]:
    """(noun, tubes) of a tube put-on operation from its own data: a harness op puts them on the harness, a coax op on
    the cable, any other on the wires; the tubes — the materials it receives and how many per item."""
    if not isinstance(op, Mapping):
        return "провода", ""
    kind = str(op.get("type") or "")
    noun = "кабель" if kind.startswith("coax") else "жгут" if op.get("harness") else "провода"
    names: list[str] = []
    for item in op.get("shrinkMaterials") or []:
        if isinstance(item, Mapping):
            name = str(item.get("name") or item.get("art") or "").strip()
            if name and name not in names:
                names.append(name)
    if not names and str(op.get("tutName") or op.get("tutArt") or "").strip():
        names.append(str(op.get("tutName") or op.get("tutArt")).strip())
    if not names:
        return noun, ""
    count = _count(op.get("tutCount")) if kind in {"insTut", "coaxInsTut"} else None
    tubes = "; ".join(names)
    if count is not None:
        tubes += f" — {'всего ' if len(names) > 1 else ''}{_plain(count)} шт. на изделие"
    return noun, tubes


def apply_card(card: dict[str, Any] | None, op: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
    """The card filled from a template, its words fixed in place (steps, tolerances, defects, safety, tooling)."""
    if not isinstance(card, dict):
        return card
    noun, tubes = put_on_context(op)
    for step in card.get("steps") or []:
        if isinstance(step, dict):
            step["text"] = step_text(step.get("text") or "", noun=noun, tubes=tubes)
            step["tolerance"] = tolerance_text(step.get("tolerance") or "")
    for key in ("defects", "safety"):
        if isinstance(card.get(key), str):
            card[key] = defects_text(card[key])
    for tool in card.get("tooling") or []:
        if isinstance(tool, dict):
            for key in ("name", "parameters", "norm"):
                if isinstance(tool.get(key), str):
                    tool[key] = maker_docs(tool[key])
    return card
