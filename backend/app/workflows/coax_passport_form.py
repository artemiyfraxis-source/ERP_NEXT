"""«Паспорт качества» кабельной сборки (форма Василия Касаточкина, владелец 01.12.2026) — без чертежа заказчика.

Сборку делают по технологической документации изготовителя (ЭТК), поэтому в паспорте нет «Чертёж заказчика №»,
«ТХ / спецификация №» и столбца «Пункт чертежа / ТХ». Значения — только из данных ERP: ЭТК задания (`build_config.coax`,
норма КСВН), карточка кабеля «Коаксиальные кабели» (слои конструкции и параметры) и его строка БД.ПРОВ (цвет,
температура, волновое сопротивление, когда карточки нет). Значения нет — строки нет: паспорт не печатает догадку.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.modules.references.cable_structure import CoaxCard
from app.modules.references.coax_vswr import attenuation_curve
from app.modules.references.domain import cable_key

LAYER_ROWS = (
    # (слой карточки, «материал», «диаметр»)
    ("core", "Центральный проводник (материал)", "Центральный проводник (диаметр), мм"),
    ("dielectric", "Изоляция (материал)", "Изоляция (диаметр), мм"),
    ("shield", "Экран", "Диаметр экрана, мм"),
    ("jacket", "Внешняя оболочка (материал)", "Внешняя оболочка (диаметр), мм"),
)


def ru_number(value: Any, digits: int = 3) -> str:
    """12.700 → «12,7»; −55 → «−55»; не число — ''."""
    try:
        number = Decimal(str(value).replace(",", ".").strip())
    except (InvalidOperation, ValueError):
        return ""
    if not number.is_finite():
        return ""
    number = round(number, digits).normalize()
    text = format(number, "f").replace(".", ",")
    return text.replace("-", "−") if text.startswith("-") else text


def _row(label: str, value: str) -> dict[str, str] | None:
    value = " ".join(str(value or "").split())
    return {"label": label, "value": value} if value else None


def cable_row(wire_rows: Iterable[Mapping[str, Any]], card: CoaxCard | None, name: str) -> Mapping[str, Any]:
    """Строка кабеля в БД.ПРОВ (по марке или по марке его карточки); нет — пустая."""
    keys = {cable_key(name)} | ({card.name_key} if card is not None else set())
    keys.discard("")
    return next((row for row in wire_rows if cable_key(row.get("Марка")) in keys), {})


def _connector(end: Mapping[str, Any] | None, article: str) -> str:
    name = str((end or {}).get("connName") or "").strip()
    article = str(article or "").strip()
    if name and article and cable_key(name) != cable_key(article):
        return f"{name} ({article})"
    return name or article


def parameter_rows(
    coax: Mapping[str, Any] | None, ends: list[Mapping[str, Any]], length_m: Any, cable_name: str, standard: str,
    card: CoaxCard | None, wire: Mapping[str, Any],
) -> list[dict[str, str]]:
    """Раздел «Параметры»: разъёмы сторон, длина, марка кабеля, конструкция по слоям карточки, цвет."""
    coax = coax or {}
    by_side = {str(end.get("side") or ""): str(end.get("article") or "") for end in ends}
    rows = [
        _row("Разъём (сторона 1)", _connector(coax.get("sideA"), by_side.get("A", ""))),
        _row("Разъём (сторона 2)", _connector(coax.get("sideB"), by_side.get("B", ""))),
        _row("Длина, м", ru_number(length_m)),
        _row("Марка кабеля", f"{cable_name} ({standard})" if cable_name and standard else cable_name),
    ]
    layers = {layer.layer: layer for layer in card.layers} if card is not None else {}
    for key, material_label, diameter_label in LAYER_ROWS:
        layer = layers.get(key)
        if layer is None:
            continue
        rows.append(_row(material_label, layer.material))
        rows.append(_row(diameter_label, ru_number(layer.diameter_mm)))
    rows.append(_row("Цвет", str(wire.get("Цвета") or "")))
    return [row for row in rows if row]


def _param(card: CoaxCard | None, key: str) -> Decimal | None:
    return card.params.get(key) if card is not None else None


def mechanical_rows(card: CoaxCard | None) -> list[dict[str, str]]:
    """«Механические»: минимальный радиус изгиба кабеля (однократный / многократный). Числа сочленений разъёмов в
    справочниках нет — строки нет."""
    static, dynamic = _param(card, "bend_static_mm"), _param(card, "bend_dynamic_mm")
    parts = [f"{ru_number(static)} (однократный изгиб)" if static is not None else "",
             f"{ru_number(dynamic)} (многократный изгиб)" if dynamic is not None else ""]
    row = _row("Мин. радиус изгиба кабеля, мм", "; ".join(part for part in parts if part))
    return [row] if row else []


def climatic_rows(card: CoaxCard | None, wire: Mapping[str, Any]) -> list[dict[str, str]]:
    """«Климатические»: диапазон рабочей температуры кабеля — из карточки, иначе из БД.ПРОВ."""
    low, high = _param(card, "temp_min_c"), _param(card, "temp_max_c")
    if low is None or high is None:
        low, high = wire.get("Темп. от, °C"), wire.get("Темп. до, °C")
    low_text, high_text = ru_number(low), ru_number(high)
    if not low_text or not high_text:
        return []
    high_text = high_text if high_text.startswith("−") else f"+{high_text}"
    return [{"label": "Диапазон рабочей температуры кабеля, °C", "value": f"{low_text} … {high_text}"}]


CABLE_LOSS_LABEL = "Затухание кабеля, дБ/м"


def _frequency(mhz: float) -> str:
    return f"{ru_number(mhz / 1000)} ГГц" if mhz >= 1000 else f"{ru_number(mhz)} МГц"


def maker_attenuation_text(card: CoaxCard | None, band_to_mhz: Any) -> str:
    """Затухание кабеля по данным изготовителя (владелец 01.12.2026: «криво» — «0,81 на 2 ГГц; 1,14 на 3 ГГц»):
    две верхние точки таблицы изготовителя в полосе нормы, лучше на круглых ГГц, — «0,81 (2 ГГц); 1,14 (3 ГГц)».
    Только опубликованные числа: выше последней точки таблицы ничего не досчитывается. Нет точек — ''."""
    if card is None:
        return ""
    curve = attenuation_curve(card.attenuation)
    try:
        top = float(band_to_mhz) if band_to_mhz not in (None, "") else None
    except (TypeError, ValueError):
        top = None
    inside = [(freq, loss) for freq, loss in curve if top is None or freq <= top + 1e-6]
    if not inside:
        return ""
    round_ghz = [(freq, loss) for freq, loss in inside if freq >= 1000 and abs(freq / 1000 - round(freq / 1000)) < 1e-6]
    chosen = (round_ghz or inside)[-2:]
    return "; ".join(f"{ru_number(loss, 2) if loss >= 0.1 else ru_number(loss, 3)} ({_frequency(freq)})"
                     for freq, loss in chosen)


def electrical_rows(card: CoaxCard | None, wire: Mapping[str, Any], band_to_mhz: Any) -> list[dict[str, str]]:
    """Справочные электрические параметры кабеля (КСВН, затухание сборки и диапазон частот печатает клиент из нормы и
    замера): волновое сопротивление, затухание кабеля по таблице изготовителя, погонная ёмкость, экранное затухание."""
    notes = card.param_notes if card is not None else {}
    impedance = _param(card, "impedance_ohm")
    impedance_text = str(notes.get("impedance_ohm") or "").strip() or ru_number(impedance)         or ru_number(wire.get("Волновое сопротивление, Ом"))
    rows = [
        _row("Волновое сопротивление, Ом", impedance_text),
        _row(CABLE_LOSS_LABEL, maker_attenuation_text(card, band_to_mhz)),
        _row("Погонная ёмкость, пФ/м", ru_number(_param(card, "capacitance_pf_m"))),
        _row("Экранное затухание кабеля, дБ", ru_number(_param(card, "shielding_db"))),
    ]
    return [row for row in rows if row]


def made_on(task, measured_at: datetime | None) -> tuple[date | None, str | None]:
    """Дата изготовления: задание выполнено — последняя сдача по долям его операций; иначе дата замера КСВН."""
    finished = [share.finished_at for operation in task.operations for share in operation.shares
                if share.finished_at is not None]
    if getattr(task.status, "name", "") == "DONE" and finished:
        return max(finished).date(), "task"
    if measured_at is not None:
        return measured_at.date(), "measurement"
    return None, None
