"""«Паспорт качества» кабельной сборки — PDF на сервере в фирменном виде Fraxis (владелец 01.12.2026: «нужен как
электронный паспорт, так и печатный документ в нашем дизайне», «дизайн как на PL / DN»).

Содержание — форма Василия Касаточкина без чертежа заказчика (`coax_passport_form.py`, #1069), разложенная по листу PL / DN
(`app/shared/fraxis_document.py`): шапка с логотипом, реквизитами, крупным заводским номером и QR-кодом электронного
паспорта; «Изделие» сеткой; разделы параметров таблицами; электрические — норма против измеренного и маленький график
КСВН с линией нормы; приёмка ОТК со средством измерений и сроком поверки; подписи с местом под штамп ОТК.
Рисует только то, что дал `serial_passport` (JSON паспорта): значения без данных — пустая клетка для руки.
Один и тот же паспорт — те же байты: дата выдачи — дата решения ОТК, дата создания PDF — она же.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from io import BytesIO
import math
import re
from typing import Any

from app.shared.clock import MOSCOW
from app.shared.fraxis_document import COMPANY, FONT, INK, MUTED, RULE, SOFT, FraxisPdf, png_qr

DASH = "—"
BLANK = "____________"
NORM_COLOR = (200, 30, 30)

# Раздел 3 — по форме ГОСТ Р 2.610-2019 (7.11, рис. 2), сжато: сроки по договору — пустые клетки для руки, ERP не
# придумывает их; условия хранения и транспортирования и порядок рекламаций — из формы Василия Касаточкина.
RESOURCES = ("Срок службы ______ лет, в том числе срок хранения ______ лет в упаковке изготовителя. Гарантийный срок — "
             "по договору поставки, со дня приёмки ОТК, при соблюдении условий эксплуатации, транспортирования (закрытый "
             "транспорт) и хранения (упаковка изготовителя, защищающая от влаги и механических повреждений). Рекламации — "
             "с указанием заводского номера и номера заказа, в порядке, установленном договором.")
# Раздел 6 — ГОСТ Р 2.610-2019, 7.23: меры безопасности и способ утилизации.
DISPOSAL = ("Специальных мер безопасности не требуется. Изделие утилизируют как лом цветных металлов и полимерных "
            "материалов в порядке, установленном у потребителя.")


# --- значения ------------------------------------------------------------------------------------------------------


def number(value: Any, digits: int = 2) -> str:
    """1.3 → «1,30» (КСВН — два знака); None — «—»."""
    if value is None:
        return DASH
    text = f"{float(value):.{digits}f}".replace(".", ",")
    return text.replace("-", "−")


def ghz(mhz: Any) -> str:
    if mhz is None:
        return ""
    text = f"{float(mhz) / 1000:.3f}".rstrip("0").rstrip(".")
    return text.replace(".", ",")


def day(value: Any) -> str:
    """ISO-дата или дата-время → «22.09.2026»; нет — пусто."""
    if not value:
        return ""
    text = str(value)
    try:
        parsed = datetime.fromisoformat(text) if "T" in text else datetime.combine(date.fromisoformat(text[:10]), time())
    except ValueError:
        return ""
    return f"{parsed:%d.%m.%Y}"


def band_text(band: Sequence[Any] | None) -> str:
    """[10, 1000] → «10 МГц – 1 ГГц»."""
    if not band or len(band) < 2 or band[0] is None or band[1] is None:
        return ""
    return f"{frequency_text(band[0])} – {frequency_text(band[1])}"


def vswr_check(passport: Mapping[str, Any]) -> Mapping[str, Any] | None:
    return next((check for check in passport.get("checks") or () if check.get("kind") == "vswr"), None)


def norm_text(norm: Mapping[str, Any]) -> str:
    if norm.get("status") != "ok":
        return f"не определена — {norm.get('reason') or 'причина не указана'}"
    customer = " (норма заказчика)" if norm.get("source") == "customer" else ""
    return f"не более {number(norm.get('vswr_max'))}{customer}"


def measured_text(passport: Mapping[str, Any]) -> str:
    check = vswr_check(passport)
    measurement = (check or {}).get("measurement") or {}
    if measurement.get("max_vswr") is not None:
        at = measurement.get("max_vswr_mhz")
        return number(measurement["max_vswr"], 3) + (f" (наибольший, на {frequency_text(at)})" if at is not None else "")
    sample = passport.get("vswr_sample")
    if sample:
        return f"выборочный контроль 1 из {sample['every']}"
    return DASH


def instrument_text(instrument: Mapping[str, Any] | None, *, inventory: bool = True) -> str:
    if not instrument:
        return "СИ не указано"
    name = ", ".join(part for part in (instrument.get("name"), instrument.get("instrument_type")) if part)
    if inventory and instrument.get("inventory_number"):
        name += f", инв. № {instrument['inventory_number']}"
    if instrument.get("verification_number") and instrument.get("verified_at") and instrument.get("verification_due"):
        return (f"{name}; свидетельство о поверке № {instrument['verification_number']} от {day(instrument['verified_at'])}, "
                f"действительно до {day(instrument['verification_due'])}")
    if instrument.get("verification_due"):
        return f"{name}; поверка действительна до {day(instrument['verification_due'])}"
    return f"{name}; поверка не подтверждена"


def decision_date(passport: Mapping[str, Any]) -> str:
    """Дата выдачи паспорта — дата решения ОТК по изделию (последний замер); без своего замера — из `certificate`."""
    return day(passport.get("inspected_at")) or day((passport.get("certificate") or {}).get("issued_on"))


def vswr_series(check: Mapping[str, Any] | None) -> list[tuple[str, list[tuple[float, float]]]]:
    """Кривые КСВН замера: по концам сборки (`traces` с величиной vswr), иначе общая `trace`. Точки — (МГц, КСВН)."""
    measurement = (check or {}).get("measurement") or {}
    series = []
    for trace in measurement.get("traces") or ():
        if trace.get("quantity") != "vswr" or not trace.get("trace"):
            continue
        label = str(trace.get("name") or "")
        points = [(float(point["mhz"]), float(point["value"])) for point in trace["trace"]
                  if point.get("mhz") is not None and point.get("value") is not None]
        if points:
            series.append((label, points))
    if not series and measurement.get("trace"):
        points = [(float(point["mhz"]), float(point["vswr"])) for point in measurement["trace"]
                  if point.get("mhz") is not None and point.get("vswr") is not None]
        if points:
            series.append(("КСВН", points))
    return series


@dataclass(frozen=True)
class VswrScale:
    """Шкала КСВН по данным (владелец 01.12: «деления явно неверные, график нечитаемый»): от 1,00 (или ниже минимума)
    до наибольшего с запасом, круглые деления; норма на шкале, только если она не дальше ~1,5 размаха шкалы."""
    minimum: float
    maximum: float
    step: float
    norm_shown: bool

    @property
    def ticks(self) -> list[float]:
        return [self.minimum + index * self.step for index in range(round((self.maximum - self.minimum) / self.step) + 1)]


def vswr_scale(series, norm_max: float | None) -> VswrScale:
    values = [value for _label, points in series for _mhz, value in points]
    low, high = min(values), min(max(values), 5.0)
    span = max(high - 1.0, 0.02)
    step = next((step for step in (0.01, 0.02, 0.05, 0.1, 0.2, 0.5) if (span * 1.25) / step <= 5), 1.0)
    minimum = max(1.0, math.floor(low / step + 1e-9) * step)
    maximum = math.ceil((high + 0.25 * span) / step - 1e-9) * step
    shown = norm_max is not None and norm_max - minimum <= 1.5 * (maximum - minimum)
    if shown and norm_max is not None and norm_max + step / 2 > maximum:
        maximum = math.ceil((norm_max + step / 2) / step - 1e-9) * step
    return VswrScale(round(minimum, 4), round(maximum, 4), step, shown)


@dataclass(frozen=True)
class FrequencyAxis:
    """Ось частоты по всей полосе с круглыми концами: 10–1000 МГц → 0, 100 … 1000 МГц; от 3 ГГц — в ГГц."""
    minimum: float     # МГц
    maximum: float
    step: float
    unit: str
    divisor: float

    @property
    def ticks(self) -> list[float]:
        return [self.minimum + index * self.step for index in range(round((self.maximum - self.minimum) / self.step) + 1)]

    @property
    def minor(self) -> list[float]:
        return [self.minimum + self.step / 2 + index * self.step for index in range(round((self.maximum - self.minimum) / self.step))]

    def label(self, mhz: float) -> str:
        return f"{mhz / self.divisor:.3f}".rstrip("0").rstrip(".").replace(".", ",")


def frequency_axis(low_mhz: float, high_mhz: float) -> FrequencyAxis:
    unit, divisor = ("МГц", 1.0) if high_mhz < 3000 else ("ГГц", 1000.0)
    span = (high_mhz - low_mhz) / divisor
    nice = (0.1, 0.2, 0.25, 0.5, 1, 2, 2.5, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000)
    step = next((step for step in nice if span / step <= 10), 2000) * divisor
    minimum = math.floor(low_mhz / step + 1e-9) * step
    maximum = math.ceil(high_mhz / step - 1e-9) * step
    return FrequencyAxis(minimum, maximum, step, unit, divisor)


def frequency_text(mhz: Any) -> str:
    """898,3 → «898 МГц»; 2400 → «2,4 ГГц»."""
    if mhz is None:
        return ""
    value = float(mhz)
    if value < 1000:
        return f"{value:.0f} МГц" if value >= 10 else f"{value:.1f} МГц".replace(".", ",")
    return f"{value / 1000:.3f}".rstrip("0").rstrip(".").replace(".", ",") + " ГГц"


# --- лист ----------------------------------------------------------------------------------------------------------


CHART_HEIGHT = 62.0
CHART_MIN_HEIGHT = 40.0
LEGAL_HEIGHT = 92.0   # разделы 4–7 при одной редакции, мм
S11_COLOR, S22_COLOR = (25, 80, 190), (17, 17, 17)
# Линии кривых: S11 — синяя сплошная, S22 — чёрная штриховая (различимы и на чёрно-белой печати).
TRACE_STYLES = ((S11_COLOR, 0.6, None), (S22_COLOR, 0.45, (1.4, 0.8)), ((120, 120, 120), 0.45, None))


def _acceptance_height(passport: Mapping[str, Any]) -> float:
    """Высота после графика на первой странице (мм): подписи приёмки."""
    return 26.0


def _chart(pdf: FraxisPdf, passport: Mapping[str, Any]) -> None:
    check = vswr_check(passport)
    series = vswr_series(check)
    if not series:
        return
    norm = passport.get("norm") or {}
    norm_max = float(norm["vswr_max"]) if norm.get("status") == "ok" and norm.get("vswr_max") is not None else None
    frequencies = [mhz for _label, points in series for mhz, _value in points]
    band = ((check or {}).get("measurement") or {}).get("band_mhz") or ()
    low = float(band[0]) if len(band) > 1 and band[0] is not None else min(frequencies)
    high = float(band[1]) if len(band) > 1 and band[1] is not None else max(frequencies)
    if high <= low:
        return
    axis, scale = frequency_axis(low, high), vswr_scale(series, norm_max)
    # Высота — сколько остаётся на первой странице до решения ОТК (оно на той же странице), от 42 до 62 мм.
    available = pdf.h - pdf.b_margin - pdf.get_y() - 25 - _acceptance_height(passport)
    height = max(CHART_MIN_HEIGHT, min(CHART_HEIGHT, available))
    if pdf.get_y() + height + 20 > pdf.h - pdf.b_margin:
        pdf.add_page()
    left, top = pdf.l_margin + 11, pdf.get_y() + 8
    width = pdf.w - pdf.r_margin - left - 1

    def x_of(mhz: float) -> float:
        return left + (mhz - axis.minimum) / (axis.maximum - axis.minimum) * width

    def y_of(value: float) -> float:
        return top + (scale.maximum - min(scale.maximum, max(scale.minimum, value))) / (scale.maximum - scale.minimum) * height

    # Сетка: мелкая — между делениями, основная — на делениях с подписями.
    pdf.set_line_width(0.1)
    pdf.set_draw_color(238, 238, 238)
    for mhz in axis.minor:
        pdf.line(x_of(mhz), top, x_of(mhz), top + height)
    for value in scale.ticks[:-1]:
        pdf.line(left, y_of(value + scale.step / 2), left + width, y_of(value + scale.step / 2))
    pdf.set_draw_color(210, 210, 210)
    pdf.set_font(FONT, size=7.4)
    pdf.set_text_color(*SOFT)
    digits = 3 if scale.step < 0.01 else 2
    for value in scale.ticks:
        pdf.line(left, y_of(value), left + width, y_of(value))
        label = number(value, digits)
        pdf.text(left - 1.5 - pdf.get_string_width(label), y_of(value) + 1.1, label)
    for mhz in axis.ticks:
        pdf.line(x_of(mhz), top, x_of(mhz), top + height)
        label = axis.label(mhz)
        pdf.text(x_of(mhz) - pdf.get_string_width(label) / 2, top + height + 3.8, label)
    pdf.set_draw_color(*RULE)
    pdf.set_line_width(0.25)
    pdf.rect(left, top, width, height)
    pdf.set_text_color(*INK)
    caption = f"Частота, {axis.unit}"
    pdf.text(left + width / 2 - pdf.get_string_width(caption) / 2, top + height + 7.6, caption)
    pdf.text(pdf.l_margin, top - 3.4, "КСВН")
    norm_label = f"норма ≤ {number(norm_max)}" if norm_max is not None else ""
    if norm_max is not None and scale.norm_shown:
        pdf.set_draw_color(*NORM_COLOR)
        pdf.set_line_width(0.4)
        pdf.set_dash_pattern(dash=1.6, gap=1.0)
        pdf.line(left, y_of(norm_max), left + width, y_of(norm_max))
        pdf.set_dash_pattern()
        pdf.set_text_color(*NORM_COLOR)
        pdf.text(left + width - pdf.get_string_width(norm_label) - 1, y_of(norm_max) - 1.2, norm_label)
    elif norm_label:
        # Норма далеко над данными: её линия сплющила бы кривые в полоску внизу — подпись у верхнего края шкалы.
        pdf.set_text_color(*NORM_COLOR)
        text = f"{norm_label} — выше шкалы"
        pdf.text(left + width - pdf.get_string_width(text) - 1.5, top + 3.6, text)
    for (_label, points), (color, line, dash) in zip(series[:3], TRACE_STYLES):
        pdf.set_draw_color(*color)
        pdf.set_line_width(line)
        if dash:
            pdf.set_dash_pattern(dash=dash[0], gap=dash[1])
        pdf.polyline([(x_of(mhz), y_of(value)) for mhz, value in sorted(points)])
        pdf.set_dash_pattern()
    # Наибольший КСВН в полосе — точкой и подписью: на него смотрят при приёмке.
    worst_mhz, worst = max(((mhz, value) for _label, points in series for mhz, value in points), key=lambda point: point[1])
    pdf.set_fill_color(*NORM_COLOR)
    pdf.ellipse(x_of(worst_mhz) - 1.1, y_of(worst) - 1.1, 2.2, 2.2, style="F")
    pdf.set_fill_color(255, 255, 255)   # таблицы ниже берут текущую заливку
    pdf.set_font(FONT, "B", 7.4)
    pdf.set_text_color(*INK)
    note = f"макс. {number(worst, 3)} на {frequency_text(worst_mhz)}"
    note_width = pdf.get_string_width(note)
    fits_right = x_of(worst_mhz) + 2 + note_width < left + width - 1
    pdf.text(x_of(worst_mhz) + 2 if fits_right else x_of(worst_mhz) - 2 - note_width, max(top + 8, y_of(worst) - 2.2), note)
    # Легенда строкой под осью частоты.
    pdf.set_font(FONT, size=7.4)
    x, y = left, top + height + 11.5
    entries = [(series_name(label), *style) for (label, _points), style in zip(series[:3], TRACE_STYLES)]
    if norm_label:
        entries.append((norm_label + ("" if scale.norm_shown else " (выше шкалы)"), NORM_COLOR, 0.4, (1.6, 1.0)))
    for text, color, line, dash in entries:
        pdf.set_draw_color(*color)
        pdf.set_line_width(line)
        if dash:
            pdf.set_dash_pattern(dash=dash[0], gap=dash[1])
        pdf.line(x, y - 1, x + 7, y - 1)
        pdf.set_dash_pattern()
        pdf.set_text_color(*INK)
        pdf.text(x + 8.5, y, text)
        x += 8.5 + pdf.get_string_width(text) + 8
    pdf.set_y(y + 2.5)


def series_name(label: str) -> str:
    """«S11» → «сторона 1 (S11)», «A:S11» → «конец A (S11)»; общая кривая — «КСВН»."""
    if ":" in label:
        end, parameter = label.split(":", 1)
        return f"конец {end} ({parameter})"
    return {"S11": "сторона 1 (S11)", "S22": "сторона 2 (S22)"}.get(label, label)


def _parameter_rows(passport: Mapping[str, Any]) -> list[Mapping[str, str]]:
    certificate = passport.get("certificate")
    if certificate:
        return list(certificate.get("parameters") or ())
    product = passport.get("product") or {}
    ends = {end.get("side"): end.get("article") for end in product.get("ends") or ()}
    cable = product.get("cable") or {}
    name = cable.get("name") or ""
    rows = [("Разъём (сторона 1)", ends.get("A") or ""), ("Разъём (сторона 2)", ends.get("B") or ""),
            ("Длина, м", number(product["length_m"], 3) if product.get("length_m") is not None else ""),
            ("Марка кабеля", f"{name} ({cable['standard']})" if name and cable.get("standard") else name)]
    return [{"label": label, "value": value} for label, value in rows if value]


def document_designation(factory_number: str) -> str:
    """Обозначение паспорта по ГОСТ Р 2.601-2019, прил. Д, п. Д.4: обозначение изделия + код вида документа «ПС».
    Изделие — заводской номер без порядкового номера: «FRX.831К.КБ2.1» → «FRX.831К.КБ2 ПС» (паспорт — документ на
    исполнение изделия; экземпляр называет заводской номер в разделе 1)."""
    product = re.sub(r"\.\d+$", "", factory_number.strip())
    return f"{product} ПС" if product else "ПС"


def product_designation(factory_number: str) -> str:
    return re.sub(r"\.\d+$", "", factory_number.strip())


NORM_BY_COMPONENTS = "по комплектующим, СТО ФРАК-002-2026 п. 13.2"


def norm_line(norm: Mapping[str, Any]) -> str:
    """Одна строка нормы: значение, полоса (единственное место полосы на листе) и откуда норма."""
    if norm.get("status") != "ok":
        return f"не определена — {norm.get('reason') or 'причина не указана'}"
    band = band_text(norm.get("band_mhz"))
    if norm.get("source") == "customer":
        basis = str(norm.get("basis") or "")
        document = basis.split("; ", 1)[1] if "; " in basis else basis
        source = f"по документу заказчика{': ' + document if document else ''}"
    else:
        source = NORM_BY_COMPONENTS
    return f"не более {number(norm.get('vswr_max'))}" + (f" в полосе {band}" if band else "") + f" ({source})"


_JOINED = (("Центральный проводник (материал)", "Центральный проводник (диаметр), мм", "Центральный проводник"),
           ("Изоляция (материал)", "Изоляция (диаметр), мм", "Изоляция"),
           ("Экран", "Диаметр экрана, мм", "Экран"),
           ("Внешняя оболочка (материал)", "Внешняя оболочка (диаметр), мм", "Оболочка"))


def technical_rows(passport: Mapping[str, Any]) -> list[tuple[str, str]]:
    """«Основные технические данные»: материал и диаметр слоя — одной строкой («ПЭ, Ø 2,95 мм»), затем механические,
    климатические и справочные электрические данные кабеля."""
    certificate = passport.get("certificate") or {}
    rows = {row["label"]: row["value"] for row in _parameter_rows(passport)}
    order = list(rows)
    for material, diameter, title in _JOINED:
        if material in rows or diameter in rows:
            value = "; ".join(part for part in (rows.get(material, ""), f"Ø {rows[diameter]} мм" if rows.get(diameter) else "")
                              if part)
            anchor = order.index(material if material in rows else diameter)
            order[anchor] = title
            rows[title] = value
            for key in (material, diameter):
                if key in order and key != title:
                    order.remove(key)
    result = [(label, rows[label]) for label in order]
    for row in (*(certificate.get("mechanical") or ()), *(certificate.get("climatic") or ()),
                *(certificate.get("electrical") or ())):
        label = SHORT_LABELS.get(row["label"], row["label"].replace(" кабеля", ""))
        result.append((label, row["value"].replace(" (однократный изгиб)", " однократный").replace(
            " (многократный изгиб)", " многократный")))
    return result


SHORT_LABELS = {"Мин. радиус изгиба кабеля, мм": "Радиус изгиба, мм",
                "Диапазон рабочей температуры кабеля, °C": "Температура, °C",
                "Вносимые потери кабеля, дБ/м": "Потери, дБ/м", "Погонная ёмкость, пФ/м": "Ёмкость, пФ/м",
                "Волновое сопротивление, Ом": "Сопротивление, Ом"}


def _section_1(pdf: FraxisPdf, passport: Mapping[str, Any], factory: str) -> None:
    product, etk = passport.get("product") or {}, passport.get("etk") or {}
    certificate = passport.get("certificate") or {}
    revision = etk.get("revision") if etk.get("revision") is not None else DASH
    pdf.section("1. Основные сведения об изделии")
    rows = [
        [("Наименование", product.get("name") or etk.get("product_name") or DASH)],
        [("Обозначение", product_designation(factory) or DASH), ("Заводской номер", factory or "не выдан")],
        [("Изготовитель", COMPANY), ("Дата изготовления", day(certificate.get("made_on")))],
        [("Заказ", certificate.get("order_number") or product.get("project") or ""),
         ("Получатель", certificate.get("customer") or "")],
    ]
    if etk.get("techcard_id"):
        rows.append([("Изготовлено по", f"ЭТК {etk.get('item_index')}, ред. {revision} (технологическая документация изготовителя)")])
    pdf.fields(rows)


def _section_2(pdf: FraxisPdf, passport: Mapping[str, Any]) -> None:
    rows = technical_rows(passport)
    pdf.section("2. Основные технические данные", keep=min(10 + 5.4 * ((len(rows) + 1) // 2), 40))
    if rows:
        pdf.pairs(rows)
    pdf.fields([[("КСВН", norm_line(passport.get("norm") or {}))]])


def _section_3(pdf: FraxisPdf) -> None:
    pdf.section("4. Ресурсы, сроки службы и хранения, гарантии изготовителя", keep=12)
    pdf.paragraph(RESOURCES)


def _section_4(pdf: FraxisPdf) -> None:
    pdf.section("5. Свидетельство об упаковывании", keep=12)
    pdf.paragraph(f"Изделие упаковано {COMPANY} согласно требованиям действующей технической документации.")
    pdf.blanks(("должность", "личная подпись", "расшифровка подписи", "год, месяц, число"))


def _acceptance_rows(passport: Mapping[str, Any]) -> list[list[tuple[str, str]]]:
    rows = []
    for check in passport.get("checks") or ():
        measurement = check.get("measurement") or {}
        manual = f"; вердикт назначен вручную: {measurement.get('verdict_reason')}" if measurement.get("verdict_manual") else ""
        worst = measurement.get("max_vswr")
        at = measurement.get("max_vswr_mhz")
        value = (f"{number(worst, 3)} (наибольший, на {frequency_text(at)})" if worst is not None else DASH)
        allowance = (measurement.get("decision") or {}).get("uncertainty")
        zone = f" (норма ± U ВАЦ, U ±{number(allowance, 3)})" if check.get("verdict") == "border" and allowance else ""
        rows.append([("КСВН измеренный", f"{value} — {check.get('verdict_name') or DASH}{zone}{manual}")])
        rows.append([("Средство измерений", instrument_text(check.get("instrument")))])
        if check.get("conditions"):
            rows.append([("Условия замера", str(check["conditions"]))])
    control = passport.get("control") or {}
    if rows and control.get("mode") == "sample":
        rows.append([("Контроль КСВН партии", f"выборочный, 1 из {control.get('every')}")])
    return rows


DRAFT_MARK = "на границе — требуется перемер"
DRAFT_TEXT = ("КСВН на границе допуска (в пределах ± U ВАЦ от нормы, СТО ФРАК-002-2026 п. 13.3) — требуется перемер; "
              "паспорт не выдаётся до повторного замера или решения контролёра (п. 12.4)")


def is_draft(passport: Mapping[str, Any]) -> bool:
    """Изделие «на границе допуска» (три зоны, как у стенда ВАЦ): паспорт только черновиком, в архив не идёт."""
    return any(check.get("verdict") == "border" for check in passport.get("checks") or ())


def _accepted(passport: Mapping[str, Any]) -> bool:
    checks = list(passport.get("checks") or ())
    if checks:
        return all(check.get("verdict") == "pass" for check in checks)
    units = [unit for unit in (passport.get("vswr_sample") or {}).get("units") or () if unit.get("verdict")]
    return bool(units) and all(unit.get("verdict") == "pass" for unit in units)


def _section_5(pdf: FraxisPdf, passport: Mapping[str, Any], factory: str) -> None:
    product, etk = passport.get("product") or {}, passport.get("etk") or {}
    name = product.get("name") or etk.get("product_name") or "Изделие"
    pdf.section("3. Свидетельство о приёмке", keep=40)
    identity = f"{name}, обозначение {product_designation(factory) or DASH}, заводской номер {factory or 'не выдан'},"
    if _accepted(passport):
        pdf.paragraph(f"{identity} изготовлено и принято в соответствии с обязательными требованиями государственных "
                      "(национальных) стандартов, действующей технической документацией и признано годным для эксплуатации.")
    elif is_draft(passport):
        pdf.paragraph(f"{identity} решение о приёмке не принято: {DRAFT_TEXT}.", bold=True)
    else:
        pdf.paragraph(f"{identity} по результатам приёмки годным для эксплуатации не признано.")
    rows = _acceptance_rows(passport)
    if rows:
        pdf.fields(rows)
    sample = passport.get("vswr_sample")
    if not passport.get("checks") and sample:
        pdf.paragraph(f"КСВН: контроль выборочный 1 из {sample['every']} — изделие в выборку не входило. "
                      "Результаты выборки партии:")
        pdf.rows(("№ в партии", "Заводской №", "Результат", "Наибольший КСВН"), [
            (str(unit.get("position")), unit.get("factory_number") or "не выдан", unit.get("verdict_name") or "не измерено",
             number(unit.get("max_vswr"), 3) if unit.get("max_vswr") is not None else DASH)
            for unit in sample.get("units") or ()], (14, 44, 22, 20), align=("RIGHT", "LEFT", "LEFT", "RIGHT"))
    _chart(pdf, passport)
    _signs(pdf, passport)


def _section_6(pdf: FraxisPdf) -> None:
    pdf.section("6. Сведения об утилизации", keep=8)
    pdf.paragraph(DISPOSAL)


def _section_7(pdf: FraxisPdf, passport: Mapping[str, Any]) -> None:
    """«Особые отметки» (бумажный ПС — место для записей) и «Лист регистрации изменений»: строка на каждую выданную
    редакцию паспорта этого заводского номера (архив 0226), до текущей включительно."""
    revisions = list(passport.get("revisions") or ())
    if not revisions:
        # Лист не из архива: годное изделие — первая редакция на дату решения ОТК, иначе строка для руки.
        revisions = [{"version": 1, "date": decision_date(passport), "change": "Первая выдача"} if _accepted(passport)
                     else {"version": "", "date": "", "change": ""}]
    pdf.section("7. Особые отметки", keep=8 + 5.4 * (len(revisions) + 1))
    pdf.ruled(1)
    pdf.rows(("Ред.", "Дата", "Лист регистрации изменений: что изменено", "Подпись"),
             [(str(row.get("version")), day(row.get("date")) or str(row.get("date") or ""), str(row.get("change") or ""), "")
              for row in revisions], (8, 14, 58, 20), align=("RIGHT", "LEFT", "LEFT", "LEFT"))


def _signs(pdf: FraxisPdf, passport: Mapping[str, Any]) -> None:
    """Подписи приёмки по форме ГОСТ Р 2.610-2019 (7.14, рис. 4): контролёр ОТК, проводивший замер, и начальник ОТК с
    местом печати (М.П.)."""
    if pdf.get_y() + 26 > pdf.h - pdf.b_margin:
        pdf.add_page()
    pdf.ln(2)
    top = pdf.get_y()
    stamp = 30.0
    pdf.set_draw_color(*RULE)
    pdf.set_line_width(0.21)
    pdf.set_dash_pattern(dash=1, gap=1)
    pdf.rect(pdf.l_margin, top, stamp, 20)
    pdf.set_dash_pattern()
    pdf.set_font(FONT, size=8)
    pdf.set_text_color(*MUTED)
    pdf.text(pdf.l_margin + 2, top + 4, "М.П. (штамп ОТК)")
    inspector = ((passport.get("inspector") or {}).get("name") or "").strip()
    pdf.set_y(top)
    pdf.signs([
        ("Контролёр ОТК", (("ФИО", inspector), ("Подпись", ""), ("Дата", decision_date(passport)))),
        ("Начальник ОТК", (("Подпись", ""), ("Расшифровка", ""), ("Дата", ""))),
    ], first=stamp + 6, step=6.2)
    pdf.set_y(max(pdf.get_y(), top + 21))


def _qr(pdf: FraxisPdf, url: str, top: float, size: float) -> None:
    x = pdf.w - pdf.r_margin - size
    pdf.image(BytesIO(png_qr(url)), x=x, y=top, w=size, h=size)
    pdf.set_font(FONT, size=5.6)
    pdf.set_text_color(*SOFT)
    caption = "Электронный паспорт"
    pdf.text(x + (size - pdf.get_string_width(caption)) / 2, top + size + 2.2, caption)
    pdf.set_text_color(*INK)


def _sheet(passport: Mapping[str, Any], factory: str, created: datetime | None, public_url: str) -> FraxisPdf:
    """Паспорт (ПС) по ГОСТ Р 2.610-2019, разд. 8: первый лист — заглавный (наименование «Паспорт», обозначение
    документа), разделы 1–7 в порядке 8.1; неприменимые к кабельной сборке («Комплектность» — изделие поставляется
    одно, 7.10; «Консервация», «Движение изделия при эксплуатации», «Ремонт», «Заметки по эксплуатации», «Сведения о
    цене») исключены по 8.1 / 7.3."""
    designation = document_designation(factory)
    pdf = FraxisPdf(form=f"{designation} · Паспорт{' · ЧЕРНОВИК' if is_draft(passport) else ''} · Fraxis ERP",
                    created=created)
    pdf.set_title(f"Паспорт {designation}")
    qr_size = 22.0 if public_url else 0.0
    meta = (f"ЧЕРНОВИК: {DRAFT_MARK}",) if is_draft(passport) else ()
    top = pdf.top("Паспорт", "Passport", designation, meta, aside_width=qr_size)
    if public_url:
        _qr(pdf, public_url, top, qr_size)
    # Первая страница самодостаточна (владелец 01.12): сведения, технические данные, приёмка с графиком и подписями.
    # Сроки, упаковывание, утилизация и особые отметки — одним блоком после неё; не помещаются целиком — с новой
    # страницы, без висячих строк.
    _section_1(pdf, passport, factory)
    _section_2(pdf, passport)
    _section_5(pdf, passport, factory)
    revisions = len(passport.get("revisions") or ()) or 1
    if pdf.get_y() + LEGAL_HEIGHT + 5.6 * revisions > pdf.h - pdf.b_margin:
        pdf.add_page()
    _section_3(pdf)
    _section_4(pdf)
    _section_6(pdf)
    _section_7(pdf, passport)
    return pdf


def coax_passport_pdf(passport: Mapping[str, Any], *, public_url: str = "") -> bytes:
    """PDF «Паспорта качества» по JSON `serial_passport`; `public_url` — адрес электронного паспорта для QR (пусто —
    публичный адрес ERP или ключ не заданы: QR нет, лист тот же)."""
    product = passport.get("product") or {}
    factory = str(product.get("factory_number") or "").strip()
    created = None
    stamp = passport.get("inspected_at") or (passport.get("certificate") or {}).get("issued_on")
    if stamp:
        try:
            created = datetime.fromisoformat(str(stamp)) if "T" in str(stamp) else datetime.combine(
                date.fromisoformat(str(stamp)[:10]), time())
        except ValueError:
            created = None
    if created is not None and created.tzinfo is None:
        created = created.replace(tzinfo=MOSCOW)
    # Один лист A4 (владелец 01.12): разделы сжаты, график по месту (40–62 мм); не поместилось — переносится.
    pdf = _sheet(passport, factory, created, public_url)
    return bytes(pdf.output())
