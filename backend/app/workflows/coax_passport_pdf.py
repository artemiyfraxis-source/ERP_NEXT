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
from typing import Any

from app.shared.clock import MOSCOW
from app.shared.fraxis_document import COMPANY, FONT, INK, MUTED, RULE, SOFT, FraxisPdf, png_qr

DASH = "—"
BLANK = "____________"
NORM_COLOR = (200, 30, 30)

TRANSPORT = ("Перевозить в закрытом транспорте, в упаковке, защищающей от влаги и механических повреждений. Хранить в "
             "упаковке изготовителя. Особые условия по документации заказа (пункт, температура, влажность) "
             "________________________________.")
USAGE = (
    "Изготовитель отвечает за качество изготовления сборки. Если конечное применение и режимы работы изготовителю "
    "неизвестны, гарантия работы сборки в конкретной аппаратуре настоящим паспортом не предоставляется. Пригодность для "
    "такого применения оценивает заказчик. Обязательства по договору и закону сохраняются.",
    "При выявлении несоответствия укажите заводской номер изделия, номер заказа и пункт паспорта, опишите дефект. Порядок "
    "рассмотрения рекламации определяется договором и применимым законодательством.",
)
NORMS = ("ГОСТ Р ИСО 9001-2015, п. 8.2.3.1 — анализ требований, п. 8.6 — выпуск продукции. ГОСТ Р 2.601-2019, п. 5.1.2, "
         "табл. 1 — сведения в паспорте. IPC/WHMA-A-620E, класс 3, и СТО КОАК-008-3-2026 применяют при приёмке в объёме, "
         "установленном документацией заказа.")
WARRANTY = (
    ("Гарантийный срок на качество изготовления", "По договору, п. ______   Срок __________"),
    ("Гарантийный срок хранения", "Документ и пункт __________   Срок __________"),
    ("Срок службы сборки", "Документ и пункт __________   Срок __________"),
)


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
CHART_MIN_HEIGHT = 42.0


def _acceptance_height(passport: Mapping[str, Any]) -> float:
    """Примерная высота «Приёмки ОТК» (мм): подпись и строка текста, по проверке — решение, СИ, условия замера."""
    height = 14.0
    for check in passport.get("checks") or ():
        height += 6 + 10 + (len(str(check.get("conditions") or "")) // 95 + 1) * 4.6 * bool(check.get("conditions"))
    return height + (6 if (passport.get("control") or {}).get("mode") == "sample" else 0)
S11_COLOR, S22_COLOR = (25, 80, 190), (17, 17, 17)
# Линии кривых: S11 — синяя сплошная, S22 — чёрная штриховая (различимы и на чёрно-белой печати).
TRACE_STYLES = ((S11_COLOR, 0.6, None), (S22_COLOR, 0.45, (1.4, 0.8)), ((120, 120, 120), 0.45, None))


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
    left, top = pdf.l_margin + 11, pdf.get_y() + 5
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


def _product(pdf: FraxisPdf, passport: Mapping[str, Any], factory: str) -> None:
    product, etk = passport.get("product") or {}, passport.get("etk") or {}
    certificate = passport.get("certificate") or {}
    pdf.section("Изделие")
    pdf.fields([
        [("Наименование изделия", product.get("name") or etk.get("product_name") or DASH)],
        [("Заводской №", factory or "не выдан"), ("Кол-во", f"{certificate.get('quantity') or 1} шт.")],
        [("Дата изготовления", day(certificate.get("made_on"))), ("Номер заказа",
                                                                   certificate.get("order_number") or product.get("project") or "")],
        [("Кому выдан", certificate.get("customer") or "")],
        [("Конечное применение", "☐ не сообщено     ☐ см. документ __________")],
    ])


def _basis(pdf: FraxisPdf, passport: Mapping[str, Any]) -> None:
    etk = passport.get("etk") or {}
    documentation = (f" (ЭТК {etk.get('item_index')}, ревизия {etk.get('revision') if etk.get('revision') is not None else DASH})"
                     if etk.get("techcard_id") else "")
    pdf.section("Назначение и основание изготовления", keep=10)
    pdf.paragraph(f"{COMPANY} изготавливает кабельную сборку по технологической документации изготовителя{documentation}. "
                  "Паспорт подтверждает соответствие изделия параметрам, установленным этой документацией и проверенным "
                  "при приёмке.")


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


def _parameters(pdf: FraxisPdf, passport: Mapping[str, Any]) -> None:
    """«Параметры» одной таблицей в две пары столбцов: разъёмы, длина, кабель и его конструкция, механические,
    климатические и справочные электрические параметры кабеля — лист «итогового паспорта» помещается на страницу."""
    certificate = passport.get("certificate") or {}
    rows = [*_parameter_rows(passport), *(certificate.get("mechanical") or ()), *(certificate.get("climatic") or ()),
            *(certificate.get("electrical") or ())]
    if not rows:
        return
    pdf.section("Параметры", keep=min(8 + 5 * ((len(rows) + 1) // 2), 40))
    pdf.pairs([(row["label"], row["value"]) for row in rows])


def _electrical(pdf: FraxisPdf, passport: Mapping[str, Any]) -> None:
    """КСВН — норма против измеренного (наибольший, три знака, на какой частоте), полоса; ниже — график."""
    norm = passport.get("norm") or {}
    check = vswr_check(passport)
    measurement = (check or {}).get("measurement") or {}
    rows = [("КСВН", norm_text(norm), measured_text(passport))]
    band, measured_band = band_text(norm.get("band_mhz")), band_text(measurement.get("band_mhz"))
    if band or measured_band:
        rows.append(("Диапазон рабочих частот", band or DASH, measured_band))
    pdf.section("Электрические характеристики", keep=10 + 6 * len(rows))
    pdf.rows(("Характеристика", "Норма", "Измерено"), rows, (30, 34, 36))
    if norm.get("basis"):
        pdf.note(f"Норма КСВН: {norm['basis']}.")
    _chart(pdf, passport)


def _acceptance(pdf: FraxisPdf, passport: Mapping[str, Any]) -> None:
    pdf.section("Приёмка ОТК", keep=24)
    pdf.paragraph("ОТК подтверждает соответствие изделия требованиям, указанным в паспорте.", size=8)
    checks = list(passport.get("checks") or ())
    rows = []
    for check in checks:
        measurement = check.get("measurement") or {}
        manual = f" (вердикт назначен вручную: {measurement.get('verdict_reason')})" if measurement.get("verdict_manual") else ""
        attempt = f", попытка {measurement['attempt']}" if measurement.get("attempt") else ""
        rows.append([(check.get("title") or "Проверка", f"{check.get('verdict_name') or DASH}{manual}"),
                     ("Дата замера", f"{day(check.get('inspected_at'))}{attempt}")])
        rows.append([("Средство измерений", instrument_text(check.get("instrument")))])
        if check.get("conditions"):
            rows.append([("Условия замера", str(check["conditions"]))])
    control = passport.get("control") or {}
    if checks and control.get("mode") == "sample":
        rows.append([("Контроль КСВН партии", f"выборочный, 1 из {control.get('every')}")])
    sample = passport.get("vswr_sample")
    if rows:
        pdf.fields(rows)
    if not checks and sample:
        pdf.paragraph(f"КСВН: контроль выборочный 1 из {sample['every']} — изделие в выборку не входило. "
                      "Результаты выборки партии:")
        pdf.rows(("№ в партии", "Заводской №", "Результат", "Наибольший КСВН"), [
            (str(unit.get("position")), unit.get("factory_number") or "не выдан", unit.get("verdict_name") or "не измерено",
             number(unit.get("max_vswr")) if unit.get("max_vswr") is not None else DASH)
            for unit in sample.get("units") or ()], (14, 44, 22, 20), align=("RIGHT", "LEFT", "LEFT", "RIGHT"))
    elif not checks:
        pdf.paragraph("Протокол (запись) приёмки № __________________ от ______________.")


def _texts(pdf: FraxisPdf) -> None:
    pdf.section("Условия транспортирования и хранения", keep=10)
    pdf.paragraph(TRANSPORT)
    pdf.section("Гарантии изготовителя", keep=16)
    pdf.fields([[(label, value)] for label, value in WARRANTY])
    pdf.section("Применение в аппаратуре заказчика и рекламации", keep=16)
    for text in USAGE:
        pdf.paragraph(text)
    pdf.section("Нормативные ссылки", keep=10)
    pdf.paragraph(NORMS, size=7.6)


def _signs(pdf: FraxisPdf, passport: Mapping[str, Any]) -> None:
    if pdf.get_y() + 32 > pdf.h - pdf.b_margin:
        pdf.add_page()
    pdf.ln(4)
    top = pdf.get_y()
    stamp = 34.0
    pdf.set_draw_color(*RULE)
    pdf.set_line_width(0.21)
    pdf.set_dash_pattern(dash=1, gap=1)
    pdf.rect(pdf.l_margin, top, stamp, 24)
    pdf.set_dash_pattern()
    pdf.set_font(FONT, size=7)
    pdf.set_text_color(*MUTED)
    pdf.text(pdf.l_margin + 2, top + 4, "Место штампа ОТК")
    inspector = ((passport.get("inspector") or {}).get("name") or "").strip()
    pdf.set_y(top)
    pdf.signs([
        ("Контролёр ОТК", (("ФИО", inspector), ("Подпись", ""), ("Дата", decision_date(passport)))),
        ("Начальник ОТК", (("ФИО", ""), ("Подпись", ""), ("Дата", ""))),
    ], first=stamp + 6)
    pdf.set_y(max(pdf.get_y(), top + 26))


def _qr(pdf: FraxisPdf, url: str, top: float, size: float) -> None:
    x = pdf.w - pdf.r_margin - size
    pdf.image(BytesIO(png_qr(url)), x=x, y=top, w=size, h=size)
    pdf.set_font(FONT, size=5.6)
    pdf.set_text_color(*SOFT)
    caption = "Электронный паспорт"
    pdf.text(x + (size - pdf.get_string_width(caption)) / 2, top + size + 2.2, caption)
    pdf.set_text_color(*INK)


def _sheet(passport: Mapping[str, Any], factory: str, issued: str, created: datetime | None, public_url: str, *,
           split: bool) -> FraxisPdf:
    pdf = FraxisPdf(form=f"Паспорт качества {factory}".strip() + " · Fraxis ERP", created=created)
    pdf.set_title(f"Паспорт качества {factory}".strip())
    qr_size = 22.0 if public_url else 0.0
    top = pdf.top("Паспорт качества", "Quality certificate", f"№ {factory}" if factory else "№ ____________",
                  [f"Дата выдачи {issued or '______________'}"], aside_width=qr_size)
    if public_url:
        _qr(pdf, public_url, top, qr_size)
    _product(pdf, passport, factory)
    _parameters(pdf, passport)
    _electrical(pdf, passport)
    _acceptance(pdf, passport)
    if split:
        pdf.add_page()
    _basis(pdf, passport)
    _texts(pdf)
    _signs(pdf, passport)
    if public_url:
        pdf.note(f"Электронный паспорт: {public_url}")
    return pdf


def coax_passport_pdf(passport: Mapping[str, Any], *, public_url: str = "") -> bytes:
    """PDF «Паспорта качества» по JSON `serial_passport`; `public_url` — адрес электронного паспорта для QR (пусто —
    публичный адрес ERP или ключ не заданы: QR нет, лист тот же)."""
    product = passport.get("product") or {}
    factory = str(product.get("factory_number") or "").strip()
    issued = decision_date(passport)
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
    # «Итоговый паспорт» (владелец 01.12): всё на одной странице, если помещается; иначе первая — изделие, параметры,
    # КСВН с графиком и решение ОТК, вторая — основание, условия, гарантии и подписи.
    pdf = _sheet(passport, factory, issued, created, public_url, split=False)
    if pdf.page_no() > 1:
        pdf = _sheet(passport, factory, issued, created, public_url, split=True)
    return bytes(pdf.output())
