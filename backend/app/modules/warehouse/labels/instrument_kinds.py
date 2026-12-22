"""The labels of the VNA, its calibration module and the kits of measures (owner 22.12.2026: «нужны этикетки на меры, на
векторник, на АКМ — свои явно»): what stands on each and where. Every other instrument keeps the shared «instrument»
template of `defaults.py` / the designer.

Each form has ONE size, a roll the shop already loads. The forms are built in: the designer edits only the shared label
(its table keeps the three template kinds), so a saved «instrument» template never reaches these labels.

One big state line per label: plain capitals when the item may be used, white on black when it may not. The caller
(`workflows/instrument_label_kinds.py`) derives the line from the card; this module only draws. There is no ОТК stamp here —
these are record labels, not a verifier's mark.
"""

from __future__ import annotations

from dataclasses import dataclass

from .defaults import _code, _line, _row
from .template import FORMATS, Element, LabelContent, LabelTemplate

VNA, ACM, KIT, LID = "instrument_vna", "instrument_acm", "instrument_kit", "instrument_kit_lid"
# The form's own label size (a key of FORMATS).
FORM_FORMATS: dict[str, str] = {VNA: "58x40", ACM: "58x30", KIT: "58x40", LID: "100x50"}
FORM_TITLES: dict[str, str] = {VNA: "Векторный анализатор", ACM: "Калибровочный модуль", KIT: "На кейс", LID: "В крышку кейса"}
LEFT = 2.0  # clear of the printer's unprintable left edge
LID_ROWS = 9  # the biggest kit: 6650F27, three measures of each gender and three thrus


@dataclass(frozen=True)
class LidRow:
    """One measure of the composition sheet; `number` "" — an empty ruled cell to fill by pen."""

    measure: str
    connector: str
    band: str
    number: str = ""


def form_content(form: str, inventory_number: str, state: str, *, fit_for_use: bool, code: str = "", type_line: str = "",
                 model: str = "", serial: str = "", details: tuple[str, ...] = (), notes: tuple[str, ...] = (),
                 rows: tuple[LidRow, ...] = ()) -> LabelContent:
    """`details` — up to two lines beside the QR, `notes` — up to three full-width lines under it."""
    if len(rows) > LID_ROWS:
        raise ValueError(f"На лист состава помещается {LID_ROWS} мер, а в наборе {len(rows)}")
    values = {"inventory_number": inventory_number.strip(), "state_fit": state if fit_for_use else "",
              "state_unfit": "" if fit_for_use else state, "type_line": type_line, "model": model, "serial": serial,
              **{f"detail_{n}": text for n, text in enumerate(details, start=1)},
              **{f"note_{n}": text for n, text in enumerate(notes, start=1)}}
    for n, row in enumerate(rows, start=1):
        values.update({f"measure_{n}": row.measure, f"connector_{n}": row.connector, f"band_{n}": row.band,
                       f"number_{n}": row.number, f"row_{n}": "1", f"blank_{n}": "" if row.number else "1"})
    return LabelContent(form, code or values["inventory_number"], values)


def _head(width: float, number_mm: float, state_mm: float, y: float = 0.3) -> tuple[list[dict], float]:
    """The number and the wordmark on one line, the state across the label under them; the bottom of the state."""
    right = width - 1.0
    logo_w = 12.6
    number = _line("inventory_number", LEFT, y, right - logo_w - 1.0 - LEFT, number_mm, "inventory_number", fit="shrink")
    elements = [number, {"id": "logo", "kind": "logo", "x_mm": round(right - logo_w, 2), "y_mm": round(y + 0.9, 2),
                         "w_mm": logo_w, "h_mm": 3.6, "align": "right"}]
    y = round(y + number["h_mm"], 2)
    fit = _line("state_fit", LEFT, y, right - LEFT, state_mm, "state_fit", fit="shrink")
    unfit = _line("state_unfit", LEFT, y, right - LEFT, state_mm, "state_unfit", fit="shrink") | {"invert": True}
    return [*elements, fit, unfit], round(y + fit["h_mm"], 2)


def _card(label_format: str, *, qr_mm: float, number_mm: float, state_mm: float, beside: tuple[tuple[str, float], ...],
          below: tuple[tuple[str, float], ...]) -> list[dict]:
    """Head, the QR with its lines on the right, then the full-width lines; the spare height is spread as air.

    `qr_mm` — a passport link (41 modules and the light field) at 2 dots a module, 203 dpi, needs 12.5 mm."""
    width, height = FORMATS[label_format]
    right = width - 1.0
    elements, y = _head(width, number_mm, state_mm)
    column = sum(_row(size) for _, size in beside)
    spare = height - 0.5 - y - max(column, qr_mm) - sum(_row(size) for _, size in below)
    gap = max(0.0, spare / 3)
    y = round(y + gap, 2)
    block = max(column, qr_mm)
    elements.append(_code("qr", "qr", 1.0, round(y + (block - qr_mm) / 2, 2), qr_mm, qr_mm))
    x, line_y = 1.0 + qr_mm + 0.6, y + (block - column) / 2
    for field, size in beside:
        elements.append(_line(field, x, line_y, right - x, size, field, fit="shrink"))
        line_y += _row(size)
    y = y + block + gap
    for field, size in below:
        elements.append(_line(field, LEFT, y, right - LEFT, size, field, fit="shrink"))
        y += _row(size)
    return elements


def _lid() -> list[dict]:
    width, _ = FORMATS[FORM_FORMATS[LID]]
    right = width - 2.0
    number = _line("inventory_number", LEFT, 0.6, 30, 3.4, "inventory_number", fit="shrink")
    elements = [number, _line("model", 33, 1.7, right - 33, 2.2, "model", align="right", fit="shrink")]
    y = 0.6 + number["h_mm"]
    for field in ("state_fit", "state_unfit"):
        elements.append(_line(field, LEFT, y, 54, 2.0, field, fit="shrink") | ({"invert": True} if field == "state_unfit" else {}))
    elements.append(_line("serial", 57, y + 0.4, right - 57, 1.7, "serial", align="right", fit="shrink"))
    y += _row(2.0) + 0.4
    columns = ((LEFT, 41.0), (43.5, 23.0), (67.0, 17.0), (84.5, right - 84.5))
    for (x, w), (key, text) in zip(columns, (("measure", "Мера"), ("connector", "Разъём"), ("band", "Полоса"), ("number", "№ меры"))):
        elements.append({"id": f"head_{key}", "kind": "text", "text": text, "x_mm": x, "y_mm": round(y, 2), "w_mm": round(w, 2),
                         "h_mm": _row(1.4), "font_mm": 1.4, "bold": False, "max_lines": 1})
    y += _row(1.4)
    pitch = 3.5
    for n in range(1, LID_ROWS + 1):
        elements.append({"id": f"rule_{n}", "kind": "line", "field": f"row_{n}", "x_mm": LEFT, "y_mm": round(y, 2),
                         "w_mm": round(right - LEFT, 2), "h_mm": 0.15})
        for (x, w), key in zip(columns, ("measure", "connector", "band", "number")):
            elements.append(_line(f"{key}_{n}", x, y + 0.2, w, 1.6, f"{key}_{n}", fit="shrink"))
        y += pitch
    elements.append(_line("note_1", LEFT, y + 0.1, right - LEFT, 1.4, "note_1", fit="shrink"))
    return elements


_BUILD = {
    VNA: lambda: _card("58x40", qr_mm=16.8, number_mm=3.8, state_mm=3.0, beside=(("type_line", 1.7), ("model", 2.8), ("serial", 2.0), ("detail_1", 1.6)),
                       below=(("note_1", 1.6), ("note_2", 1.6))),
    ACM: lambda: _card("58x30", qr_mm=14.0, number_mm=3.0, state_mm=2.2, beside=(("model", 2.2), ("serial", 1.8), ("detail_1", 1.6), ("detail_2", 1.6)),
                       below=(("note_1", 1.5), ("note_2", 1.5))),
    KIT: lambda: _card("58x40", qr_mm=16.8, number_mm=3.8, state_mm=2.8, beside=(("model", 2.2), ("serial", 1.9), ("detail_1", 1.8), ("detail_2", 1.8)),
                       below=(("note_1", 1.6), ("note_2", 1.6))),
    LID: _lid,
}


def form_template(form: str) -> LabelTemplate:
    # `model_construct`: the sheet of a nine-measure kit has more elements than the designer's screen allows
    # (ELEMENTS_MAX); every element is still validated.
    return LabelTemplate.model_construct(elements=[Element.model_validate(element) for element in _BUILD[form]()])
