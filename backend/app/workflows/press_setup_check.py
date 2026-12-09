"""A press setup by task, checked by the server against the task's ETK operation (review 09.12, PRESS-2).

The press card compares «Настроено» with the ETK on the screen, but a client that sends no «как есть» (an old tab during
a release) must not record a crimp height outside the ETK tolerance as if it were fine. The server reads what the ETK
operation requires (`fields.crimpEnds`: terminal, applicator, crimp height) and compares the RECORDED values as they
came (comma decimals, no rounding):

- out of the ETK's own tolerance («2,50 ± 0,05», «2,45–2,55») or another terminal / applicator than the ETK names —
  a deviation that needs «как есть» with a reason (`needs_as_is`);
- a single number without a tolerance («2,50») and a different recorded value — journaled as a plain difference from
  the nominal, never refused and never «в допуске» (`nominal_only`).

Pure: the caller loads the ETK document. Labels follow the setup model (its parameter labels), as the card shows them."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal

from app.modules.equipment_setup.setup_model import decimal_of

CONTACT, APPLICATOR, HEIGHT = "contact", "applicator", "crimp_height_mm"
DEFAULT_LABELS = {CONTACT: "Клемма", APPLICATOR: "Аппликатор", HEIGHT: "Высота обжима жилы"}
_NUMBER = r"(\d+(?:[.,]\d+)?)"
# The same margin the press card uses (`Ob099Setup.tsx` EPS): a value the screen shows as «в допуске» is never refused
# here, else the setter would be stuck between a ✓ and a 422 (review 09.12: «2,5504» against 2,45–2,55).
MARGIN = Decimal("0.0005")
# An ETK applicator is a list of БД.ТЕР codes («S5/M5/A2», «A1, A2»); Cyrillic «А» is the Latin «A» (the builder allows both).
_CODES = re.compile(r"[/,;]")
_LATIN = str.maketrans({"А": "A", "а": "A"})


@dataclass(frozen=True)
class Required:
    """What the ETK operation requires; empty text — the ETK does not say it (or says it per section: not comparable)."""
    terminals: tuple[str, ...] = ()
    applicator: str = ""
    crimp_height: str = ""


@dataclass
class Check:
    needs_as_is: list[dict] = field(default_factory=list)
    unreadable: list[str] = field(default_factory=list)  # a recorded number that does not parse — a 422, never skipped
    nominal_only: list[dict] = field(default_factory=list)
    checked: set[str] = field(default_factory=set)  # labels the server compared (casefolded)


def _text(value: object) -> str:
    return " ".join(str(value if value is not None else "").split())


def _operation(document: Mapping, position: int) -> Mapping:
    operations = document.get("operations") if isinstance(document, Mapping) else None
    if not isinstance(operations, list):
        return {}
    for item in operations:
        if isinstance(item, Mapping) and item.get("position") == position:
            return item
    index = position - 1
    item = operations[index] if 0 <= index < len(operations) else {}
    return item if isinstance(item, Mapping) else {}


def required(document: Mapping | None, position: int) -> Required:
    """`fields.crimpEnds` of the ETK operation at `position`; a value that differs per end/section is not compared."""
    fields = _operation(document or {}, position).get("fields")
    ends = fields.get("crimpEnds") if isinstance(fields, Mapping) else None
    ends = [item for item in ends if isinstance(item, Mapping)] if isinstance(ends, list) else []

    def one(key: str) -> str:
        values = {_text(item.get(key)) for item in ends} - {""}
        return values.pop() if len(values) == 1 else ""
    terminals = tuple(dict.fromkeys(_text(item.get("art")) for item in ends if _text(item.get("art"))))
    return Required(terminals=terminals, applicator=one("applicator"), crimp_height=one("crimpHeight"))


def _decimal(text: str) -> Decimal | None:
    """One parser with the save path (`setup_values` → `decimal_of`): spaces dropped, NaN / Infinity → None."""
    return decimal_of(text)


def _comma(value: Decimal) -> str:
    return format(value, "f").replace(".", ",")


def bounds(text: str) -> tuple[Decimal, Decimal] | None:
    """The ETK's own tolerance: «1,10–1,20» / «1,15 ± 0,05» → (low, high); a single number or anything else → None."""
    value = re.sub(r"\s*мм\s*$", "", text).strip()
    match = re.fullmatch(rf"{_NUMBER}\s*[–—-]\s*{_NUMBER}", value)
    if match:
        return _decimal(match[1]), _decimal(match[2])
    match = re.fullmatch(rf"{_NUMBER}\s*±\s*{_NUMBER}", value)
    if match:
        middle, spread = _decimal(match[1]), _decimal(match[2])
        return middle - spread, middle + spread
    return None


def nominal(text: str) -> Decimal | None:
    value = re.sub(r"\s*мм\s*$", "", text).strip()
    return _decimal(value) if re.fullmatch(_NUMBER, value) else None


def _key(text: str) -> str:
    return re.sub(r"[\s_\-–.]", "", text.translate(_LATIN).upper())


def _codes(text: str) -> set[str]:
    """«S5/M5/A2» → {S5, M5, A2}: the recorded applicator is fine when it is ANY code of the ETK list (a series contact
    has all A-applicators of the series — owner's rule)."""
    return {_key(item) for item in _CODES.split(text) if _key(item)}


def check(need: Required, values: Mapping[str, str], contact: str, labels: Mapping[str, str] | None = None) -> Check:
    """Compare the recorded values with the ETK; deviations as the journal keeps them (`on_machine` — filled later)."""
    labels = {**DEFAULT_LABELS, **(labels or {})}
    result = Check()

    def deviation(key: str, need_text: str, recorded: str) -> dict:
        return {"parameter": labels[key], "required": need_text, "on_machine": "", "recorded": recorded}
    recorded_contact = _text(contact)
    if need.terminals and recorded_contact:
        result.checked.add(labels[CONTACT].casefold())
        if _key(recorded_contact) not in {_key(item) for item in need.terminals}:
            result.needs_as_is.append(deviation(CONTACT, f"{', '.join(need.terminals)} (из ЭТК)", recorded_contact))
    applicator = _text(values.get(APPLICATOR))
    if need.applicator and applicator:
        result.checked.add(labels[APPLICATOR].casefold())
        if _key(applicator) not in _codes(need.applicator):
            result.needs_as_is.append(deviation(APPLICATOR, f"{need.applicator} (из ЭТК)", applicator))
    height_text = _text(values.get(HEIGHT))
    height = _decimal(height_text) if height_text else None
    if height_text and height is None:
        result.unreadable.append(f"{labels[HEIGHT]}: «{height_text}» — не число")
    if need.crimp_height and height is not None:
        limits, middle = bounds(need.crimp_height), nominal(need.crimp_height)
        if limits:
            result.checked.add(labels[HEIGHT].casefold())
            if not limits[0] - MARGIN <= height <= limits[1] + MARGIN:
                words = "" if "–" in need.crimp_height or "-" in need.crimp_height else \
                    f" · допуск {_comma(limits[0])}–{_comma(limits[1])}"
                result.needs_as_is.append(deviation(HEIGHT, f"{need.crimp_height} мм (из ЭТК{words})", height_text))
        elif middle is not None:
            result.checked.add(labels[HEIGHT].casefold())
            if abs(height - middle) >= MARGIN:
                result.nominal_only.append(deviation(
                    HEIGHT, f"{need.crimp_height} мм (из ЭТК · допуск не задан, отличие {'+' if height > middle else '−'}"
                            f"{_comma(abs(height - middle))} мм)", height_text))
    return result


def refusal(found: list[dict]) -> str:
    """The 422 an old client gets: what is outside the ETK, and what to do."""
    words = "; ".join(f"{item['parameter']} {item['recorded']} — нужно {item['required']}" for item in found)
    head = "Вне допуска ЭТК" if all(item["parameter"] == DEFAULT_LABELS[HEIGHT] or "допуск" in item["required"]
                                    for item in found) else "Не как в ЭТК"
    return f"{head}: {words} — поправьте на прессе или подтвердите «как есть» с причиной"
