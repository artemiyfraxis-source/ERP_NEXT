"""«Паспорт качества» кабельной сборки — PDF на сервере в фирменном виде Fraxis (владелец 01.12.2026: «нужен как
электронный паспорт, так и печатный документ в нашем дизайне», «дизайн как на PL / DN»).

Содержание — форма Василия Касаточкина без чертежа заказчика (`coax_passport_form.py`, #1069), разложенная по листу PL / DN
(`app/shared/fraxis_document.py`): шапка с логотипом, реквизитами, крупным заводским номером и QR-кодом электронного
паспорта; «Изделие» сеткой; разделы параметров таблицами; нормы КСВН и затухания; итог приёмки коротко (пик, норма,
решение), средство измерений простым текстом и четыре графика (КСВН портов, затухание S21 / S12) с линиями норм; подписи
контролёра и начальника ОТК и штамп ОТК «Принято» на месте «М.П.».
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

from app.modules.production.instrument_norms import spread_text
from app.modules.production.vna_profiles import stand_note_of
from app.modules.production.vswr import item_band_of, repeat_spread
from app.shared.clock import SHOP_TZ
from app.shared.fraxis_document import COMPANY, FONT, INK, RULE, SOFT, FraxisPdf
from app.workflows.passport_sheet import (  # noqa: F401 — общий лист паспорта; имена — и для прежних импортов отсюда
    BLANK,
    DASH,
    DISPOSAL,
    DISPOSAL_TITLE,
    NBSP,
    RESOURCES,
    RESOURCES_TITLE,
    SECTION_HEAD,
    SIGNS_HEIGHT,
    STAMP_COLOR,
    VERDICT_OPTIONS,
    acceptance_fields,
    concession_of,
    concession_text,
    sample_units,
    approval_of,
    checklist_table,
    day,
    document_designation,
    legal,
    legal_blocks,
    options as _options,
    otk_decided,
    product_designation,
    qr,
    resources_texts,
    section_1,
    short_name,
    signs,
    stamp as _stamp,
    texts_height as _texts_height,
)

NORM_COLOR = (200, 30, 30)

# Раздел 3 — редакция владельца 02.12.2026.
ACCEPTANCE_TEXT = (
    "{company} изготовило кабельную сборку {name}{length}, обозначение {designation}, заводской номер {factory}, по "
    "чертежу и техническим характеристикам заказчика. Изготовитель отвечает за качество изготовления сборки. {result} "
    "Управление производством и выпуск продукции осуществляются в соответствии с пп. 8.5.1 и 8.6 ГОСТ Р ИСО 9001-2015 и "
    "IPC/WHMA-A-620E, класс 3. Пригодность сборки для работы в конкретной аппаратуре при условиях эксплуатации, "
    "неизвестных изготовителю, настоящим паспортом не подтверждается."
)
ACCEPTED_RESULT = ("По результатам приёмки ОТК подтверждает соответствие сборки требованиям чертежа и согласованным "
                   "техническим характеристикам.")
REJECTED_RESULT = "По результатам приёмки ОТК сборка требованиям не соответствует."
# До решения ОТК (QUALITY-22): ни фразы о приёмке, ни фамилии контролёра; API такой лист не выдаёт (409), а построитель
# на прямой вызов отвечает черновиком.
UNDECIDED = ("приёмка ОТК не завершена", "приёмка ОТК не проведена — документ паспортом не является")
# «Брак» ОТК без решения по несоответствию: приёмка была, итог — брак; паспорта нет до решения (ревью #1288).
REJECTED_UNDECIDED = ("брак ОТК, решения по несоответствию нет",
                      "ОТК признал изделие несоответствующим («Брак»), решения по несоответствию нет — документ "
                      "паспортом не является")


def undecided_reason(passport: Mapping[str, Any]) -> tuple[str, str]:
    """(метка «ЧЕРНОВИК», текст раздела 3) листа без решения ОТК о приёмке."""
    status = str((passport.get("product") or {}).get("status") or "")
    return REJECTED_UNDECIDED if status == "Брак" else UNDECIDED
_NAME_PREFIX = re.compile(r"^\s*кабельная\s+сборка\s+", re.IGNORECASE)
_NAME_LENGTH = re.compile(r"\s+\d+(?:[.,]\d+)?\s*(?:mm|мм|m|м)\.?\s*$", re.IGNORECASE)


def assembly_name(name: str) -> str:
    """«Кабельная сборка SMA-Male to SMA-Male RG58C/U 1000mm» → «SMA-Male to SMA-Male RG58C/U» (длина — отдельно)."""
    return _NAME_LENGTH.sub("", _NAME_PREFIX.sub("", " ".join(str(name or "").split()))).strip()


def acceptance_text(passport: Mapping[str, Any], factory: str, accepted: bool) -> str:
    product, etk = passport.get("product") or {}, passport.get("etk") or {}
    name = assembly_name(product.get("name") or etk.get("product_name") or "") or DASH
    length = _length_mm(product.get("length_m")) if product.get("length_m") is not None else ""
    concession = concession_of(passport)
    result = concession_text(concession) if concession is not None else ACCEPTED_RESULT if accepted else REJECTED_RESULT
    return ACCEPTANCE_TEXT.format(company=COMPANY, name=name, length=f" длиной {length}{NBSP}мм" if length else "",
                                  designation=product_designation(factory) or DASH, factory=factory or "не выдан",
                                  result=result)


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


def band_text(band: Sequence[Any] | None) -> str:
    """[10, 1000] → «10 МГц – 1 ГГц»."""
    if not band or len(band) < 2 or band[0] is None or band[1] is None:
        return ""
    return f"{frequency_text(band[0])} – {frequency_text(band[1])}"


def written_norm(value: Any) -> float | None:
    """Норма КСВН, как она пишется в паспорте: как её дал расчёт нормы (`coax_vswr.norm_step` — до ближайших 0,05) или
    заказчик; паспорт сам не округляет."""
    return float(value) if value is not None else None


def norm_max_of(norm: Mapping[str, Any]) -> float | None:
    """Написанная норма КСВН для графика и таблиц; норма не определена — None."""
    return written_norm(norm.get("vswr_max")) if norm.get("status") == "ok" else None


def above_norm(worst: Any, norm_max: Any) -> bool:
    """Пик выше нормы: годна, если не выше нормы + U ВАЦ (СТО ФРАК-002-2026 п. 13.3, решает один замер)."""
    return worst is not None and norm_max is not None and float(worst) > float(norm_max)


def allowance_text(worst: Any, norm_max: Any, allowance: Any) -> str:
    """«, U ВАЦ ±0,027» — когда пик выше нормы и U известна: число, по которому решено (13.3); иначе ""."""
    return f", U ВАЦ ±{number(allowance, 3)}" if above_norm(worst, norm_max) and allowance else ""


def loss_max_of(norm: Mapping[str, Any]) -> float | None:
    """Норма вносимых потерь сборки, дБ (`norm.loss`, `insertion_loss_norm`); не определена — None."""
    loss = norm.get("loss") if isinstance(norm.get("loss"), Mapping) else {}
    return float(loss["loss_max_db"]) if loss.get("status") == "ok" and loss.get("loss_max_db") is not None else None


def norm_number(value: float, unit: str = "") -> str:
    """Норма как написана: КСВН — «1,45», потери — «2,3» (до 0,1 дБ)."""
    return number(value, 1 if unit else 2)


def plural(count: int, one: str, few: str, many: str) -> str:
    tail = count % 100
    if 11 <= tail <= 14:
        return many
    return one if count % 10 == 1 else few if 2 <= count % 10 <= 4 else many


def vswr_check(passport: Mapping[str, Any]) -> Mapping[str, Any] | None:
    return next((check for check in passport.get("checks") or () if check.get("kind") == "vswr"), None)


def norm_text(norm: Mapping[str, Any]) -> str:
    if norm.get("status") != "ok":
        return f"не определена — {norm.get('reason') or 'причина не указана'}"
    customer = " (норма заказчика)" if norm.get("source") == "customer" else ""
    return f"не более {number(written_norm(norm.get('vswr_max')))}{customer}"


def measured_text(passport: Mapping[str, Any]) -> str:
    check = vswr_check(passport)
    measurement = (check or {}).get("measurement") or {}
    if measurement.get("max_vswr") is not None:
        at = measurement.get("max_vswr_mhz")
        allowance = (measurement.get("decision") or {}).get("uncertainty")
        return (number(measurement["max_vswr"], 3) + (f" (наибольший, на {frequency_text(at)})" if at is not None else "")
                + allowance_text(measurement["max_vswr"], norm_max_of(passport.get("norm") or {}), allowance))
    sample = passport.get("vswr_sample")
    if sample:
        return f"выборочный контроль 1 из {sample['every']}"
    return DASH


# Тип СИ в реестре — коротко («ВАЦ»), в паспорте — словами.
INSTRUMENT_KINDS = {"ВАЦ": "Векторный анализатор цепей"}


def instrument_text(instrument: Mapping[str, Any] | None) -> str:
    """Средство измерений простым текстом (владелец 01.12.2026: «прибор такой-то»): «Векторный анализатор цепей Planar
    S50180, зав. № 26030095, поверка до 20.08.2027». Инвентарный номер — внутренний, в паспорт не идёт."""
    if not instrument:
        return "СИ не указано"
    name = str(instrument.get("name") or "").strip()
    kind = INSTRUMENT_KINDS.get(str(instrument.get("instrument_type") or "").strip(), str(instrument.get("instrument_type") or "").strip())
    text = " ".join(part for part in (kind if kind and not name.casefold().startswith(kind.casefold()) else "", name) if part)
    if instrument.get("serial_number"):
        text += f", зав. № {instrument['serial_number']}"
    if instrument.get("verification_due"):
        text += f", поверка до {day(instrument['verification_due'])}"
        if instrument.get("verification_number"):
            text += f" (свидетельство № {instrument['verification_number']})"
    else:
        text += ", поверка не подтверждена"
    return text


def decision_date(passport: Mapping[str, Any]) -> str:
    """Дата выдачи паспорта — дата решения ОТК по изделию (последний замер); без своего замера — из `certificate`."""
    return day(passport.get("inspected_at")) or day((passport.get("certificate") or {}).get("issued_on"))


BAND_TOLERANCE = 0.005   # допуск полосы замера, ±0,5 %: точка на самой границе не теряется из-за округления


def in_band(points: Sequence[tuple[float, float]], band: Sequence[Any] | None) -> list[tuple[float, float]]:
    """Точки (МГц, значение) только внутри полосы замера `band_mhz` (концы включены, допуск ±0,5 %). Полосы нет —
    все точки. Единственное место отбора: графики, шкалы, пики и итог паспорта берут кривые отсюда, сам замер не
    меняется (стенд качает 1–18 ГГц, а замер заявлен на 1–6 ГГц)."""
    if not band or len(band) < 2 or band[0] is None or band[1] is None:
        return list(points)
    low, high = float(band[0]), float(band[1])
    return [point for point in points if low * (1 - BAND_TOLERANCE) <= point[0] <= high * (1 + BAND_TOLERANCE)]


# Свойство PDF: лист построен по файлу замера (`judged`). Выданный до #1657 его не несёт — он построен по кривой записи.
FROM_FILE = "Точки, полоса и графики КСВН — по файлу замера"


def drawn_from_file(content: bytes) -> bool:
    """Построен ли этот лист по файлу замера — спрашивают сам выданный PDF."""
    from pypdf import PdfReader

    try:
        return (PdfReader(BytesIO(content)).metadata or {}).get("/Keywords") == FROM_FILE
    except Exception:  # noqa: BLE001 — pypdf raises many types on damaged files: the page stays as it was
        return False


def _curves(check: Mapping[str, Any] | None, quantity: str) -> list[Mapping[str, Any]]:
    """Кривые величины: из файла замера (`judged`, `coax_vswr_api._judged`) — только точки, по которым судили; чего там нет —
    своя сборка, файл не прочитать, затухание замера до 0226 — из самой записи."""
    for source in ("judged", "measurement"):
        found = [trace for trace in ((check or {}).get(source) or {}).get("traces") or () if trace.get("quantity") == quantity]
        if found:
            return found
    return []


def vswr_series(check: Mapping[str, Any] | None) -> list[tuple[str, list[tuple[float, float]]]]:
    """Кривые КСВН замера: по концам сборки (`traces` с величиной vswr), иначе общая `trace`. Точки — (МГц, КСВН)."""
    measurement = (check or {}).get("measurement") or {}
    series = []
    for trace in _curves(check, "vswr"):
        if not trace.get("trace"):
            continue
        label = str(trace.get("name") or "")
        points = [(float(point["mhz"]), float(point["value"])) for point in trace["trace"]
                  if point.get("mhz") is not None and point.get("value") is not None]
        points = in_band(points, measurement.get("band_mhz"))
        if points:
            series.append((label, points))
    if not series and (single := ((check or {}).get("judged") or {}).get("trace") or measurement.get("trace")):
        points = [(float(point["mhz"]), float(point["vswr"])) for point in single
                  if point.get("mhz") is not None and point.get("vswr") is not None]
        points = in_band(points, measurement.get("band_mhz"))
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


CURVE_COLOR = (25, 80, 190)
AXIS_ROOM = 9.0       # слева от поля графика — подписи шкалы
PANEL_EXTRA = 11.0    # заголовок над полем и подписи частот под ним, мм
PANEL_MAX = 80.0      # высота поля графика, мм — не выше
PANEL_MIN = 22.0      # графики КСВН на первой странице — не ниже этого поля, мм
MINOR_GRID = (238, 238, 238)
MAJOR_GRID = (210, 210, 210)


def loss_series(check: Mapping[str, Any] | None) -> list[tuple[str, list[tuple[float, float]]]]:
    """Кривые затухания замера: |S21| и |S12| (`traces` с величиной magnitude) → вносимые потери −20·lg|S|, дБ."""
    measurement = (check or {}).get("measurement") or {}
    series = []
    for trace in _curves(check, "magnitude"):
        name = str(trace.get("name") or "")
        if not name.endswith(("S21", "S12")):
            continue
        points = [(float(point["mhz"]), -20 * math.log10(float(point["value"]))) for point in trace.get("trace") or ()
                  if point.get("mhz") is not None and point.get("value") is not None and float(point["value"]) > 0]
        points = in_band(points, measurement.get("band_mhz"))
        if points:
            series.append((name, points))
    # Прямое направление первым: S21, затем S12.
    return sorted(series, key=lambda item: not item[0].endswith("S21"))


def peak(series: Sequence[tuple[str, Sequence[tuple[float, float]]]]) -> tuple[float, float] | None:
    """(МГц, значение) наибольшего значения всех кривых; кривых нет — None."""
    points = [point for _label, values in series for point in values]
    return max(points, key=lambda point: point[1]) if points else None


def peak_frequency(mhz: Any) -> str:
    """Частота пика в итоге и на графиках: «3,66 ГГц», «898 МГц»."""
    value = float(mhz)
    if value >= 1000:
        return f"{value / 1000:.2f}".replace(".", ",") + " ГГц"
    return f"{value:.0f} МГц"


@dataclass(frozen=True)
class Scale:
    """Шкала значений графика: от `minimum` до `maximum` круглыми делениями `step`."""
    minimum: float
    maximum: float
    step: float

    @property
    def ticks(self) -> list[float]:
        return [round(self.minimum + index * self.step, 4) for index in range(round((self.maximum - self.minimum) / self.step) + 1)]


def _scale(low: float, high: float, steps: Sequence[float], most: int) -> Scale:
    """От `low` до `high` и ещё больше полделения сверху (место подписи нормы над её линией), делений не больше `most`."""
    step = next((step for step in steps if (high + 0.6 * step - low) / step <= most), steps[-1])
    return Scale(low, round(math.ceil((high + 0.6 * step) / step - 1e-9) * step, 4), step)


def vswr_panel_scale(values: Sequence[float], norm_max: float | None) -> Scale:
    """КСВН от 1,0 делениями 0,1 (0,2 / 0,5 при большом КСВН) с местом над нормой и пиком (владелец 01.12: «читаемые
    деления»)."""
    return _scale(1.0, min(max([*values, norm_max or 1.0]), 6.0), (0.1, 0.2, 0.5, 1.0), 7)


def loss_panel_scale(values: Sequence[float], norm_max: float | None) -> Scale:
    """Затухание, дБ, от 0 круглыми делениями (0,1 … 5 дБ), с местом над нормой и пиком."""
    return _scale(0.0, max([*values, norm_max or 0.0, 0.1]), (0.1, 0.2, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0), 7)


@dataclass(frozen=True)
class Panel:
    title: str
    points: Sequence[tuple[float, float]]
    scale: Scale
    norm: float | None
    unit: str  # «» у КСВН, «дБ» у затухания


def vswr_title(label: str) -> str:
    """«S11» → «КСВН, порт 1 (S11)», «A:S11» → «КСВН, конец A (S11)»."""
    if ":" in label:
        end, parameter = label.split(":", 1)
        return f"КСВН, конец {end} ({parameter})"
    return {"S11": "КСВН, порт 1 (S11)", "S22": "КСВН, порт 2 (S22)"}.get(label, label or "КСВН")


def chart_panels(passport: Mapping[str, Any]) -> list[Panel]:
    """Графики паспорта (владелец 01.12: «два графика на одном плохо — лучше 4»): КСВН каждого порта и затухание S21 и
    S12 отдельно, у пары графиков одна шкала, на каждом — линия нормы."""
    check = vswr_check(passport)
    norm = passport.get("norm") or {}
    vswr, loss = vswr_series(check)[:2], loss_series(check)[:2]
    vswr_norm, loss_norm = norm_max_of(norm), loss_max_of(norm)
    panels = []
    if vswr:
        scale = vswr_panel_scale([value for _label, points in vswr for _mhz, value in points], vswr_norm)
        panels += [Panel(vswr_title(label), points, scale, vswr_norm, "") for label, points in vswr]
    if loss:
        scale = loss_panel_scale([value for _label, points in loss for _mhz, value in points], loss_norm)
        panels += [Panel(f"Затухание {label.split(':')[-1]}, дБ", points, scale, loss_norm, "дБ") for label, points in loss]
    return panels


def chart_axis(passport: Mapping[str, Any], panels: Sequence[Panel]) -> FrequencyAxis | None:
    """Ось частоты графиков — по полосе замера круглыми ГГц; полосы нет — по точкам."""
    check = vswr_check(passport)
    frequencies = [mhz for panel in panels for mhz, _value in panel.points]
    if not frequencies:
        return None
    band = ((check or {}).get("measurement") or {}).get("band_mhz") or ()
    low = float(band[0]) if len(band) > 1 and band[0] is not None else min(frequencies)
    high = float(band[1]) if len(band) > 1 and band[1] is not None else max(frequencies)
    return frequency_axis(low, high) if high > low else None


def _charts(pdf: FraxisPdf, panels: Sequence[Panel], axis: FrequencyAxis, height: float) -> None:
    """Графики на всю ширину листа один под другим (владелец 01.12.2026: «расположить подряд и растянуть в ширину»),
    все одной высоты поля `height`: круглые деления, мелкая сетка — полделения; норма — красной штриховой с подписью,
    пик — точкой и в заголовке графика."""
    top = pdf.get_y() + 1.0
    width = pdf.content_width - AXIS_ROOM - 1.0
    for index, panel in enumerate(panels):
        _panel(pdf, panel, axis, pdf.l_margin + AXIS_ROOM, top + index * (height + PANEL_EXTRA) + 5.4, width, height)
    pdf.set_fill_color(255, 255, 255)   # таблицы ниже берут текущую заливку
    pdf.set_y(top + len(panels) * (height + PANEL_EXTRA))


def chart_split(count: int, first_room: float, second_room: float) -> tuple[int, float]:
    """(графиков на первой странице, высота поля): все графики одной высоты, паспорт — ровно два листа. Из раскладок с
    высотой не ниже 90 % наибольшей берётся та, где на первой странице графиков больше (владелец 01.12.2026: на первой
    — КСВН обоих портов)."""
    options = []
    for first in range(count, -1, -1):
        rooms = ([first_room / first] if first else []) + ([second_room / (count - first)] if count - first else [])
        options.append((first, min(PANEL_MAX, min(rooms) - PANEL_EXTRA)))
    best = max(height for _first, height in options)
    return next((first, height) for first, height in options if height >= 0.9 * best)


def _panel(pdf: FraxisPdf, panel: Panel, axis: FrequencyAxis, left: float, top: float, width: float,
           height: float) -> None:
    scale = panel.scale

    def x_of(mhz: float) -> float:
        return left + (mhz - axis.minimum) / (axis.maximum - axis.minimum) * width

    def y_of(value: float) -> float:
        return top + (scale.maximum - min(scale.maximum, max(scale.minimum, value))) / (scale.maximum - scale.minimum) * height

    unit = f" {panel.unit}" if panel.unit else ""
    digits = 1 if scale.step >= 0.1 and abs(scale.step * 10 - round(scale.step * 10)) < 1e-9 else 2
    # Заголовок: что на графике — слева, пик — справа.
    worst = max(panel.points, key=lambda point: point[1])
    pdf.set_font(FONT, "B", 8.8)
    pdf.set_text_color(*INK)
    pdf.text(left, top - 2.0, panel.title)
    pdf.set_font(FONT, size=8.2)
    note = f"пик {number(worst[1])}{unit} на {peak_frequency(worst[0])}"
    pdf.text(left + width - pdf.get_string_width(note), top - 2.0, note)
    # Сетка: мелкая — полделения (0,5 ГГц; 0,05 КСВН), основная — на делениях с подписями.
    pdf.set_line_width(0.1)
    pdf.set_draw_color(*MINOR_GRID)
    for mhz in axis.minor:
        pdf.line(x_of(mhz), top, x_of(mhz), top + height)
    for value in scale.ticks[:-1]:
        pdf.line(left, y_of(value + scale.step / 2), left + width, y_of(value + scale.step / 2))
    pdf.set_draw_color(*MAJOR_GRID)
    pdf.set_font(FONT, size=7.6)
    pdf.set_text_color(*SOFT)
    for value in scale.ticks:
        pdf.line(left, y_of(value), left + width, y_of(value))
        label = number(value, digits)
        pdf.text(left - 1.4 - pdf.get_string_width(label), y_of(value) + 1.1, label)
    for index, mhz in enumerate(axis.ticks):
        pdf.line(x_of(mhz), top, x_of(mhz), top + height)
        label = axis.label(mhz)
        if index == len(axis.ticks) - 1:
            # Последнее деление — с единицей, выровнено по правому краю поля (не выходит за поле листа).
            label = f"{label} {axis.unit}"
            pdf.text(x_of(mhz) - pdf.get_string_width(label), top + height + 3.8, label)
        else:
            pdf.text(x_of(mhz) - pdf.get_string_width(label) / 2, top + height + 3.8, label)
    pdf.set_draw_color(*RULE)
    pdf.set_line_width(0.2)
    pdf.rect(left, top, width, height)
    # Норма — красная штриховая, подпись над ней у того края, где нет пика.
    if panel.norm is not None and scale.minimum <= panel.norm <= scale.maximum:
        pdf.set_draw_color(*NORM_COLOR)
        pdf.set_line_width(0.4)
        pdf.set_dash_pattern(dash=1.8, gap=1.1)
        pdf.line(left, y_of(panel.norm), left + width, y_of(panel.norm))
        pdf.set_dash_pattern()
        pdf.set_font(FONT, "B", 7.8)
        pdf.set_text_color(*NORM_COLOR)
        label = f"норма ≤ {norm_number(panel.norm, panel.unit)}{unit}"
        right = x_of(worst[0]) < left + width / 2
        x = left + width - pdf.get_string_width(label) - 1.0 if right else left + 1.0
        pdf.text(x, y_of(panel.norm) - 1.1, label)
    pdf.set_draw_color(*CURVE_COLOR)
    pdf.set_line_width(0.35)
    pdf.polyline([(x_of(mhz), y_of(value)) for mhz, value in sorted(panel.points)])
    pdf.set_fill_color(*NORM_COLOR)
    pdf.set_draw_color(255, 255, 255)
    pdf.set_line_width(0.25)
    pdf.ellipse(x_of(worst[0]) - 1.3, y_of(worst[1]) - 1.3, 2.6, 2.6, style="DF")
    pdf.set_text_color(*INK)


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
    return f"не более {number(written_norm(norm.get('vswr_max')))}" + (f" в полосе {band}" if band else "") + f" ({source})"


# Сокращения раздела 2 (владелец 01.12.2026: «ровно» — каждое значение в одну строку; материалы — русскими словами).
_SHORT_WORDS = (("лужёная", "луж."), ("лужёный", "луж."), ("лужёное", "луж."), ("луженая", "луж."), ("луженый", "луж."))
_BEND = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*\(однократный изгиб\);\s*(\d+(?:[.,]\d+)?)\s*\(многократный изгиб\)\s*$")
BEND_ONCE, BEND_MANY = "Радиус однокр., мм", "Радиус многокр., мм"
# Вид экрана — первые слова его материала в карточке кабеля («оплётка, лужёный омеднённый алюминий»).
SHIELD_KINDS = ("двойная оплётка", "двойная оплетка", "оплётка", "оплетка", "фольга", "обмотка", "спираль")


def _short(value: str) -> str:
    """«медь лужёная, 19×0,18» → «медь луж. 19×0,18»."""
    for word, short in _SHORT_WORDS:
        value = value.replace(word, short)
    return value.replace("., ", ". ")


def shield_parts(text: str) -> tuple[str, list[str]]:
    """(вид, материал от полного к короткому) экрана из карточки кабеля: «оплётка, лужёный омеднённый алюминий» и
    «оплётка алюминий омеднённый лужёный» → («оплётка», [«лужёный омеднённый алюминий», «луж. омедн. алюминий»]);
    материалы — русскими словами (владелец 01.12.2026: не «CCA» / «Al»). Вида нет — («», [материал])."""
    text = " ".join(str(text or "").split())
    kind = next((kind for kind in SHIELD_KINDS if text.casefold().startswith(kind)), "")
    material = text[len(kind):].strip(" ,;") if kind else text
    words = material.casefold()
    if "омедн" in words and "алюмини" in words:
        tinned = "лужён" in words or "лужен" in words
        return kind, [("лужёный " if tinned else "") + "омеднённый алюминий", ("луж. " if tinned else "") + "омедн. алюминий"]
    return kind, list(dict.fromkeys((material, _short(material))))


def _length_mm(value: object) -> str:
    """«1,0» (м) → «1000» (мм): длина в паспорте — в мм, как в тексте раздела 3."""
    try:
        metres = float(str(value).replace(",", ".").replace(NBSP, "").strip())
    except ValueError:
        return ""
    millimetres = metres * 1000
    return f"{millimetres:.0f}" if abs(millimetres - round(millimetres)) < 1e-6 else f"{millimetres:.1f}".replace(".", ",")


def _band_mhz(band: Sequence[Any] | None) -> str:
    """[10, 6000] → «10 – 6000» (МГц — в подписи)."""
    if not band or len(band) < 2 or band[0] is None or band[1] is None:
        return ""
    return " – ".join(f"{float(value):g}".replace(".", ",") for value in band[:2])


def technical_cells(passport: Mapping[str, Any], fits=None) -> dict[str, list[tuple[str, str, bool]]]:
    """Клетки раздела 2 по группам «Сборка», «Соединители», «Кабель» (ревью 02.12.2026: «разделить на разъёмы и провод»):
    единицы — только в подписи («Длина, мм», «Ø жилы, мм»), значения — без единиц; данные кабеля — из его карточки.
    `fits(text)` — помещается ли значение в клетку обычным шрифтом (экран — от полного названия к короткому)."""
    certificate = passport.get("certificate") or {}
    rows = {row["label"]: row["value"] for row in _parameter_rows(passport)}
    extra = {row["label"]: row["value"] for row in (*(certificate.get("mechanical") or ()),
                                                    *(certificate.get("climatic") or ()),
                                                    *(certificate.get("electrical") or ()))}
    norm = passport.get("norm") or {}
    assembly: list[tuple[str, str, bool]] = []
    if norm.get("status") == "ok":
        assembly.append(("КСВН, не более", number(written_norm(norm.get("vswr_max"))), True))
    loss = loss_max_of(norm)
    if loss is not None:
        assembly.append(("Затухание, не более, дБ", norm_number(loss, "дБ"), True))
    if norm.get("status") == "ok":
        assembly.append(("Диапазон частот, МГц", _band_mhz(norm.get("band_mhz")) or DASH, True))
    length = _length_mm(rows["Длина, м"]) if rows.get("Длина, м") else ""
    temperature = extra.get("Диапазон рабочей температуры кабеля, °C", "")
    assembly += [cell for cell in (("Длина, мм", length, False), ("Температура, °C", temperature, False)) if cell[1]]
    connectors = [(label, rows[label], False) for label in ("Разъём (сторона 1)", "Разъём (сторона 2)") if rows.get(label)]
    cable: list[tuple[str, str, bool]] = []

    def add(label: str, value: object) -> None:
        text = " ".join(str(value or "").split())
        if text:
            cable.append((label, text, False))

    add("Марка кабеля", rows.get("Марка кабеля"))
    add("Импеданс, Ом", extra.get("Волновое сопротивление, Ом"))
    add("Ёмкость, пФ/м", extra.get("Погонная ёмкость, пФ/м"))
    # Радиус изгиба — две строки (владелец 02.12.2026): однократный и многократный.
    bend = _BEND.match(str(extra.get("Мин. радиус изгиба кабеля, мм") or ""))
    if bend:
        add(BEND_ONCE, bend[1])
        add(BEND_MANY, bend[2])
    else:
        add("Радиус изгиба, мм", extra.get("Мин. радиус изгиба кабеля, мм"))
    add("Центр. проводник", _short(rows.get("Центральный проводник (материал)", "")))
    add("Ø жилы, мм", rows.get("Центральный проводник (диаметр), мм"))
    add("Изоляция", rows.get("Изоляция (материал)"))
    add("Ø изоляции, мм", rows.get("Изоляция (диаметр), мм"))
    if rows.get("Экран"):
        kind, materials = shield_parts(rows["Экран"])
        add(f"Экран ({kind})" if kind else "Экран",
            next((text for text in materials if fits is None or fits(text)), materials[-1]))
    add("Ø экрана, мм", rows.get("Диаметр экрана, мм"))
    jacket = rows.get("Внешняя оболочка (материал)", "")
    colour = rows.get("Цвет", "")
    add("Оболочка", f"{jacket}, {colour}" if jacket and colour and colour.casefold() not in jacket.casefold() else jacket or colour)
    add("Ø оболочки, мм", rows.get("Внешняя оболочка (диаметр), мм"))
    add("Экранное затухание, дБ", extra.get("Экранное затухание кабеля, дБ"))
    return {"Сборка": assembly, "Соединители": connectors, "Кабель": cable}


def technical_grid(passport: Mapping[str, Any], fits=None) -> list[list[tuple[str, str, bool]] | str]:
    """Раздел 2 сеткой: группа — серый заголовок на всю ширину, под ним клетки по две пары в строке; при нечётном
    числе на всю ширину — «Марка кабеля» (первой строкой группы), иначе последняя. Норма КСВН не определена — её строка
    первой в «Сборке» на всю ширину."""
    norm = passport.get("norm") or {}
    rows: list[list[tuple[str, str, bool]] | str] = []
    for title, cells in technical_cells(passport, fits).items():
        lead = [[("КСВН, не более", norm_line(norm), True)]] if title == "Сборка" and norm.get("status") != "ok" else []
        if not cells and not lead:
            continue
        rows.append(title)
        rows += lead
        if len(cells) % 2 and cells[0][0] == "Марка кабеля":
            rows.append(cells[:1])
            cells = cells[1:]
        rows += [cells[index:index + 2] for index in range(0, len(cells), 2)]
    return rows


def _section_1(pdf: FraxisPdf, passport: Mapping[str, Any], factory: str) -> None:
    section_1(pdf, passport, factory, "кабельная сборка")


def _section_2(pdf: FraxisPdf, passport: Mapping[str, Any]) -> None:
    """Как в паспортах Планара: сначала то, что проверяется при выпуске (нормы КСВН и затухания, полоса), затем данные
    кабеля и сборки — ровной сеткой, каждая строка в одну строчку (владелец 01.12.2026). Основание нормы — только в
    свойствах PDF (`norm_line`)."""
    rows = technical_grid(passport, fits=pdf.grid_fits)
    pdf.section("2 Основные технические данные", keep=min(10 + 5.1 * len(rows), 40))
    pdf.grid(rows)


def _legal_blocks(pdf: FraxisPdf, designation: str = "") -> list[tuple[str, tuple[str, ...], float]]:
    """Разделы 4 (подпункты 4.1–4.6, редакция владельца 02.12.2026) и 5 (ГОСТ Р 2.610-2019, 7.23) с их высотой."""
    return legal_blocks(pdf, designation, RESOURCES)


_legal = legal


def measured_band(check: Mapping[str, Any]) -> tuple[float, float] | None:
    """Полоса, которую замер действительно покрыл, — по его файлу (`judged`); без него — первая и последняя точки кривых КСВН
    внутри полосы замера (файл хранит только полосу изделия, `item_band_of`, — записанные); кривых нет — None."""
    if judged := check.get("judged"):
        return judged["band_mhz"][0], judged["band_mhz"][1]
    if held := item_band_of((check.get("measurement") or {}).get("file_meta")):
        return held["from_hz"] / 1e6, held["to_hz"] / 1e6
    frequencies = [mhz for _label, points in vswr_series(check) for mhz, _value in points]
    return (min(frequencies), max(frequencies)) if frequencies else None


def sweep_band_text(check: Mapping[str, Any], norm_band: Sequence[Any] | None = None) -> tuple[str, int | None]:
    """(полоса для строки «Средство измерений», точек в ней или None — как записано в замере) — QUALITY-02: печатается
    измеренная полоса, а не полоса нормы. Файл покрыл полосу замера — она («10 МГц – 6 ГГц»); замер до предела стенда —
    «1 ГГц – 18 ГГц; выше 18 ГГц не проверяется — предел стенда» (`stand_note_of`, #1261); файл короче полосы —
    «замер 1 ГГц – 18 ГГц из полосы нормы 1 ГГц – 26,5 ГГц» и число точек внутри неё. Файл с поправкой в полосе изделия
    (`item_band_of`) хранит каждую точку развёртки в ней: он не короче, и печатается, что в нём есть, — «109 МГц –
    10,998 ГГц» при полосе от 100 МГц."""
    measurement = check.get("measurement") or {}
    judged = measurement.get("band_mhz")
    stand = stand_note_of(measurement.get("file_meta"))
    found = measured_band(check)
    whole = band_text(judged)
    if found is None or not whole:
        return (f"{whole}; {stand}" if whole and stand else whole), None
    low, high = float(judged[0]), float(judged[1])
    held = item_band_of(measurement.get("file_meta"))
    counted = check.get("judged") or held   # по файлу; без него — по кривым
    short = not held and (found[0] > low * (1 + BAND_TOLERANCE) or found[1] < high * (1 - BAND_TOLERANCE))
    shown = band_text(found) if short or counted else whole
    if not short:
        return (f"{shown}; {stand}" if stand else shown), counted["points"] if counted else None
    points = counted["points"] if counted else max((len(points) for _label, points in vswr_series(check)), default=0) or None
    if stand:
        return f"{shown}; {stand}", points
    reference = band_text(norm_band) if norm_band and band_text(norm_band) else whole
    return f"замер {shown} из полосы нормы {reference}", points


def calibration_text(check: Mapping[str, Any], norm_band: Sequence[Any] | None = None) -> str:
    """Калибровка и настройка замера простым текстом (владелец 01.12.2026: «прибор такой-то, калибровка так»):
    «Калибровка: АКМ ACM2520, зав. № 26140008, 01.12.2026. Мощность −5 дБм, 533 точки, 10 МГц – 6 ГГц.» Полоса —
    измеренная (`sweep_band_text`). Поправки на переходы (СИ.034 / СИ.035) — внутренняя запись ОТК, в паспорт не идут."""
    measurement = check.get("measurement") or {}
    calibration = check.get("calibration") if isinstance(check.get("calibration"), Mapping) else {}
    sentences = []
    if calibration.get("kit"):
        sentences.append("Калибровка: " + ", ".join(part for part in (
            str(calibration["kit"]), f"зав. № {calibration['serial_number']}" if calibration.get("serial_number") else "",
            day(calibration.get("date"))) if part) + ".")
    band, in_band_points = sweep_band_text(check, norm_band)
    points = in_band_points or measurement.get("points") or max((len(points) for _label, points in vswr_series(check)),
                                                                 default=0)
    power = check.get("power_dbm")
    sweep = [f"Мощность {number(power, 0)}{NBSP}дБм" if power is not None else "",
             f"{points}{NBSP}{plural(int(points), 'точка', 'точки', 'точек')}" if points else "",
             band]
    sweep = [part for part in sweep if part]
    if sweep:
        sentences.append(", ".join(sweep) + ".")
    return " ".join(sentences)


VSWR_STATES = {"border": "На границе допуска"}


def sample_stand_note(sample: Mapping[str, Any] | None) -> str:
    """«выше 18 ГГц не проверяется — предел стенда» выборки партии (1 из N), если её образцы мерили до предела стенда
    (03.12.2026); "" — образцы измерены на всей полосе нормы."""
    notes = sorted({str(unit.get("stand_note") or "") for unit in (sample or {}).get("units") or ()} - {""})
    return "; ".join(notes)


def loss_outcome(check: Mapping[str, Any], norm: Mapping[str, Any]) -> dict[str, Any] | None:
    """Затухание замера: из паспорта (`check.loss` — записанное стендом или посчитанное сервером), иначе по трассам
    S21 / S12 и норме `norm.loss`. Трасс затухания нет — None."""
    if "loss" in check:
        loss = check.get("loss")
        return dict(loss) if isinstance(loss, Mapping) and loss.get("peak_db") is not None else None
    found = peak(loss_series(check))
    if found is None:
        return None
    limit = loss_max_of(norm)
    return {"peak_db": found[1], "peak_mhz": found[0], "norm_db": limit,
            "verdict": None if limit is None else "pass" if found[1] <= limit + 1e-9 else "fail"}


def _acceptance_rows(passport: Mapping[str, Any]) -> tuple[list[tuple[str, str, tuple[tuple[str, bool], ...]]],
                                                            list[list[tuple[str, str]]]]:
    """Итог приёмки коротко (владелец 01.12.2026: «итог нормальный — типа пик 1,38, норма»): строка КСВН и строка
    затухания «пик … (на … ГГц), норма ≤ …» с флажками «Годно» / «Не годно»; затем средство измерений простым текстом
    (обычным шрифтом)."""
    results: list[tuple[str, str, tuple[tuple[str, bool], ...]]] = []
    plain: list[list[tuple[str, str]]] = []
    norm = passport.get("norm") or {}
    for check in passport.get("checks") or ():
        measurement = check.get("measurement") or {}
        manual = f"; вердикт назначен вручную: {measurement.get('verdict_reason')}" if measurement.get("verdict_manual") else ""
        worst, at = measurement.get("max_vswr"), measurement.get("max_vswr_mhz")
        # Строка КСВН — решение по одному КСВН; решение изделия (`verdict`) — худшее из КСВН и затухания.
        vswr = check.get("vswr_verdict") or check.get("verdict")
        border = vswr == "border"   # только замеры до 04.12.2026: теперь решает один замер (≤ норма + U)
        norm_max = norm_max_of(norm)
        allowance = (measurement.get("decision") or {}).get("uncertainty")
        # Годен выше нормы, но в пределах её погрешности (СТО п. 13.3): три знака и U — числа, по которым решено.
        over = above_norm(worst, norm_max)
        value = DASH if worst is None else f"пик {number(worst, 3 if border or over else 2)}" + (
            f" (на {peak_frequency(at)})" if at is not None else "")
        if worst is not None and norm_max is not None:
            value += f", норма ≤ {number(norm_max)}"
        if not border:
            value += allowance_text(worst, norm_max, allowance)
        # Owner 03.12.2026 (70К.26.20): a band above the stand's top was measured up to it — the passport says so.
        if stand_note := stand_note_of(measurement.get("file_meta")):
            value += "; " + stand_note
        zone = f" (норма ± U ВАЦ, U ±{number(allowance, 3)})" if border and allowance else ""
        name = VSWR_STATES.get(vswr) or check.get("verdict_name") or DASH
        state = f" — {name}{zone}" if vswr not in ("pass", "fail") else ""
        reason = str(measurement.get("verdict_reason") or "").strip()
        if vswr == "fail" and not manual and reason and not over and reason.lower() not in value.lower():
            # «Не годно» при пике не выше нормы — по другой причине (файл не покрыл полосу нормы и т. п.): пишем её,
            # иначе «пик ≤ нормы» рядом с «Не годно» читается как ошибка (ревью #1288).
            state = f" — не годно: {reason}"
        results.append(("КСВН", f"{value}{state}{manual}", _options(vswr)))
        spread = repeat_spread(measurement.get("repeat_set"))
        if spread is not None:
            results.append(("Разброс повторных подключений", spread_text(spread), ()))
        loss = loss_outcome(check, norm)
        if loss is not None:
            text = f"пик {number(loss['peak_db'])}{NBSP}дБ (на {peak_frequency(loss['peak_mhz'])})"
            if loss["norm_db"] is not None:
                text += f", норма ≤ {norm_number(loss['norm_db'], 'дБ')}{NBSP}дБ"
                results.append(("Затухание", text, _options(loss["verdict"])))
            else:
                # Нормы затухания нет — оценивать не по чему: «не оценивается», без пустых флажков (QUALITY-M03).
                results.append(("Затухание", f"{text}, норма не определена — не оценивается", ()))
        plain.append([("Средство измерений", " ".join(part for part in (
            instrument_text(check.get("instrument")) + ".", calibration_text(check, norm.get("band_mhz"))) if part))])
    control = passport.get("control") or {}
    if results and control.get("mode") == "sample":
        plain.append([("Контроль КСВН партии", f"выборочный, 1 из {control.get('every')}")])
    return results, plain


DRAFTS = {
    # «На границе допуска» — только замеры до 04.12.2026.
    "border": ("на границе — требуется перемер",
               "КСВН на границе допуска (в пределах ± U ВАЦ от нормы, СТО ФРАК-002-2026 п. 13.3) — требуется перемер; "
               "паспорт не выдаётся до повторного замера или решения контролёра (п. 12.4)"),
    # «Годно» через переход без подтверждённых данных — до подтверждения контролёра ОТК.
    "held": ("ждёт подтверждения ОТК",
             "КСВН годен по стенду, но измерен через переход без подтверждённых данных — паспорт не выдаётся до "
             "подтверждения контролёра ОТК"),
}


def draft_reason(passport: Mapping[str, Any]) -> tuple[str, str] | None:
    """Почему паспорт только черновик (в архив не идёт): (метка в шапке, текст приёмки); None — не черновик."""
    for check in passport.get("checks") or ():
        if check.get("verdict") in DRAFTS:
            return DRAFTS[check["verdict"]]
    return None


def is_draft(passport: Mapping[str, Any]) -> bool:
    return draft_reason(passport) is not None


def _accepted(passport: Mapping[str, Any]) -> bool:
    checks = list(passport.get("checks") or ())
    if checks:
        # Решение изделия — худшее из КСВН и затухания (владелец 01.12.2026).
        norm = passport.get("norm") or {}
        return all(check.get("verdict") == "pass" and (loss_outcome(check, norm) or {}).get("verdict") != "fail"
                   for check in checks)
    units = sample_units(passport)
    return bool(units) and all(unit.get("verdict") == "pass" for unit in units)


def _section_5(pdf: FraxisPdf, passport: Mapping[str, Any], factory: str) -> None:
    product, etk = passport.get("product") or {}, passport.get("etk") or {}
    name = product.get("name") or etk.get("product_name") or "Изделие"
    pdf.section("3 Свидетельство о приёмке", keep=40)
    identity = f"{name}, обозначение {product_designation(factory) or DASH}, заводской номер {factory or 'не выдан'},"
    draft = draft_reason(passport)
    if draft is not None:
        pdf.paragraph(f"{identity} решение о приёмке не принято: {draft[1]}.", bold=True)
    elif not otk_decided(passport):
        pdf.paragraph(f"{identity} {undecided_reason(passport)[1]}.", bold=True)
    else:
        pdf.paragraph(acceptance_text(passport, factory, _accepted(passport)))
    results, plain = _acceptance_rows(passport)
    if results:
        pdf.verdicts(results)
    if plain:
        pdf.fields(plain, bold=False)
    sample = passport.get("vswr_sample")
    if not passport.get("checks") and sample:
        stand = sample_stand_note(sample)
        measured = [unit for unit in sample.get("units") or () if unit.get("verdict")]
        own = sample_units(passport)
        # В таблице есть негодный образец другой группы: назвать, чей образец отвечает за это изделие.
        whose = (f"; образец группы изделия — {own[0].get('factory_number') or '№ ' + str(own[0].get('position'))}"
                 if len(own) == 1 and any(unit.get("verdict") != "pass" for unit in measured) else "")
        pdf.paragraph(f"КСВН: контроль выборочный 1 из {sample['every']} — изделие в выборку не входило{whose}"
                      + (f"; образцы — {stand}" if stand else "") + ". Результаты выборки партии:")
        pdf.rows(("№ в партии", "Заводской №", "Результат", "Наибольший КСВН"), [
            (str(unit.get("position")), unit.get("factory_number") or "не выдан", unit.get("verdict_name") or "не измерено",
             number(unit.get("max_vswr"), 3) if unit.get("max_vswr") is not None else DASH)
            for unit in sample.get("units") or ()], (14, 44, 22, 20), align=("RIGHT", "LEFT", "LEFT", "RIGHT"))
    # Остальные проверки ОТК изделия (владелец 03.12.2026) — таблицей чек-листа под итогом КСВН и средством измерений;
    # строки КСВН в ней нет (у неё свои строки выше).
    checklist_table(pdf, passport.get("checklist") or ())
    batch = acceptance_fields(passport)
    if batch:
        pdf.fields(batch, bold=False)


# --- своя сборка стенда ВАЦ (без задания и ЭТК), владелец 17.12.2026: «один вид» с паспортом КБ -------------------------
# Пишется только сделанное: сборка измерена на ВАЦ (КСВН и затухание против норм по комплектующим). Внешнего осмотра,
# размеров, ЭТК, заказа и получателя нет — их строк нет; начальник ОТК — пустая строка для подписи.

ADHOC_ACCEPTANCE_TEXT = (
    "{company} изготовило кабельную сборку {name}{length}{identity}. {measured} {decided} {result}Пригодность сборки для "
    "работы в конкретной аппаратуре при условиях эксплуатации, неизвестных изготовителю, настоящим паспортом не "
    "подтверждается."
)
ADHOC_ACCEPTED = "По результатам измерения сборка соответствует нормам."
ADHOC_BY_NORM = ("Нормы — по комплектующим (СТО ФРАК-002-2026 п. 13.2), решение — по пику КСВН не выше нормы с учётом "
                 "неопределённости ВАЦ (п. 13.3).")
ADHOC_NO_NORM = "Норма КСВН не определена, принято решением контролёра ОТК."
ADHOC_BY_CONTROLLER = ("Нормы — по комплектующим (СТО ФРАК-002-2026 п. 13.2); КСВН на границе допуска, принято решением "
                       "контролёра ОТК после повторного измерения (п. 12.4).")


def _adhoc_decided(passport: Mapping[str, Any]) -> tuple[str, str, str]:
    """(что измерено, как решено, итог) — ровно так, как решали (ревью #1485): по норме с U; без нормы КСВН — решением
    контролёра; старый «на границе» — контролёром; «соответствует нормам» — только когда норма была; без результата
    затухания — «измерен КСВН»."""
    norm = passport.get("norm") or {}
    check = vswr_check(passport) or {}
    measurement = check.get("measurement") or {}
    loss = loss_outcome(check, norm) if check else None
    measured = ("При выпуске измерены КСВН и затухание на векторном анализаторе цепей." if loss is not None
                else "При выпуске измерен КСВН на векторном анализаторе цепей.")
    accepted = _accepted(passport)
    if norm.get("status") != "ok":
        return measured, ADHOC_NO_NORM, "" if accepted else ADHOC_REJECTED + " "
    if measurement.get("verdict_manual"):
        return measured, ADHOC_BY_CONTROLLER, "" if accepted else ADHOC_REJECTED + " "
    return measured, ADHOC_BY_NORM, (ADHOC_ACCEPTED if accepted else ADHOC_REJECTED) + " "


def own_designation(number: str) -> str:
    """Обозначение своей сборки — только у номера FRX.… (без «.N» в конце); свободный номер («A.1») обозначения не
    даёт и не обрезается (ревью #1485)."""
    number = number.strip()
    return product_designation(number) if number.upper().startswith("FRX.") else ""
# Раздел 4 своей сборки (координатор 17.12.2026): чертежа и ТХ заказчика нет — их и не упоминаем; сборка собрана из
# комплектующих по их справочным данным.
ADHOC_RESOURCES = (
    ("4.1 Гарантии изготовителя.",
     "{company} изготавливает кабельную сборку{designation}из комплектующих по их справочным данным и отвечает за "
     "качество её изготовления."),
    RESOURCES[1],
    ("4.3 Ресурс и сроки.",
     "Ресурс сборки, в том числе допустимое число циклов сочленения соединителей, — по данным изготовителей "
     "соединителей и кабеля. Срок службы, срок хранения и гарантийный срок определяются договором поставки. В ином "
     "случае гарантийный срок исчисляется с момента передачи сборки заказчику."),
    ("4.4 Повреждения и нарушения условий обращения.",
     "Гарантия не распространяется на недостаток, если изготовитель докажет, что он возник после передачи сборки "
     "заказчику вследствие нарушения установленных правил обращения с изделием либо действий третьих лиц. К таким случаям "
     "относятся повреждение соединителя, излом кабеля, изгиб с радиусом меньше допустимого для кабеля, вскрытие или "
     "переделка сборки, если установлена связь между таким воздействием и заявленным недостатком."),
    ("4.5 Транспортирование и хранение.",
     "Сборку транспортируют в закрытом транспорте, в упаковке, защищающей кабель и соединители от влаги и механических "
     "повреждений. Сборку хранят в упаковке изготовителя с соблюдением условий хранения кабеля и соединителей по данным "
     "их изготовителей. Общие требования к сохранению продукции, включая упаковку, хранение и транспортирование, "
     "приведены в п. 8.5.4 ГОСТ Р ИСО 9001-2015."),
    ("4.6 Рекламации.",
     "Рекламацию направляют изготовителю в порядке, установленном договором поставки. В рекламации указывают обозначение "
     "сборки, заводской номер и описание выявленного несоответствия; при отклонении технического параметра — значение "
     "по паспорту и, при наличии, результат измерения."),
)
_OWN_NAME = re.compile(r"^\s*(?:кабельная\s+)?сборка\s+|,\s*[\d\s]+(?:[.,]\d+)?\s*мм\s*$", re.IGNORECASE)
ADHOC_REJECTED = "По результатам измерения сборка нормам не соответствует."
ADHOC_PREVIEW = "ПРОСМОТР — паспорт не выдан"


def is_adhoc(passport: Mapping[str, Any]) -> bool:
    return isinstance(passport.get("adhoc"), Mapping)


def adhoc_factory(passport: Mapping[str, Any]) -> str:
    """Номер, которым паспорт своей сборки называет её: заводской № человека, без него — номер паспорта «дата-код»."""
    product = passport.get("product") or {}
    return str(product.get("factory_number") or "").strip() or str((passport.get("adhoc") or {}).get("number") or "")


def _adhoc_section_1(pdf: FraxisPdf, passport: Mapping[str, Any], factory: str) -> None:
    product = passport.get("product") or {}
    own = str(product.get("factory_number") or "").strip()
    pdf.section("1 Основные сведения об изделии")
    rows = [[("Наименование", product.get("name") or DASH)]]
    designation = own_designation(own)
    rows.append([("Обозначение", designation), ("Заводской номер", own)] if designation
                else [("Заводской номер", own)] if own else [("Номер паспорта", factory)])
    rows.append([("Изготовитель", COMPANY)])
    rows.append([("Комплект поставки", f"кабельная сборка — 1 шт.; паспорт {document_designation(factory)} — 1 экз.")])
    pdf.fields(rows)


def _adhoc_section_3(pdf: FraxisPdf, passport: Mapping[str, Any], factory: str) -> None:
    product = passport.get("product") or {}
    own = str(product.get("factory_number") or "").strip()
    pdf.section("3 Свидетельство о приёмке", keep=40)
    length = _length_mm(product.get("length_m")) if product.get("length_m") is not None else ""
    designation = own_designation(own)
    identity = (f", обозначение {designation}, заводской номер {own}" if designation
                else f", заводской номер {own}" if own else f", паспорт № {factory}")
    measured, decided, result = _adhoc_decided(passport)
    pdf.paragraph(ADHOC_ACCEPTANCE_TEXT.format(
        company=COMPANY, name=_OWN_NAME.sub("", " ".join(str(product.get("name") or "").split())).strip() or DASH,
        length=f" длиной {length}{NBSP}мм" if length else "", identity=identity, measured=measured, decided=decided,
        result=result))
    results, plain = _acceptance_rows(passport)
    note = str((passport.get("adhoc") or {}).get("note") or "")
    if note:
        # Ручная цепочка (17.12.2026): переход без поправки — его отражение вошло в измеренные КСВН и затухание.
        plain.insert(0, [("Переходы стенда", f"измерено {note} — его отражение входит в результат")])
    if results:
        pdf.verdicts(results)
    if plain:
        pdf.fields(plain, bold=False)


def _signs(pdf: FraxisPdf, passport: Mapping[str, Any]) -> None:
    """Подписи приёмки по форме ГОСТ Р 2.610-2019 (7.14, рис. 4): контролёр ОТК, проводивший замер, и начальник ОТК;
    штамп ОТК «Принято», когда изделие принято и известен начальник ОТК, иначе пустое «М.П.» (`passport_sheet.signs`)."""
    if is_adhoc(passport):
        # Своя сборка: контролёр, снявший замер, и дата замера; начальник ОТК — пустая строка для подписи, без штампа.
        signs(pdf, {**passport, "approval": None}, _accepted(passport), decision_date(passport))
        return
    if not otk_decided(passport):
        # Решения ОТК нет — строки подписей для руки: без фамилии, без штампа «Принято» (QUALITY-22).
        signs(pdf, {**passport, "inspector": None, "approval": None}, False, "")
        return
    signs(pdf, passport, _accepted(passport), decision_date(passport))


def _qr(pdf: FraxisPdf, url: str, top: float, size: float) -> None:
    qr(pdf, url, top, size)


def _sheet(passport: Mapping[str, Any], factory: str, created: datetime | None, public_url: str) -> FraxisPdf:
    """Паспорт (ПС) по ГОСТ Р 2.610-2019, разд. 8: первый лист — заглавный (наименование «Паспорт», обозначение
    документа), разделы 1–5 в порядке 8.1; неприменимые к кабельной сборке («Комплектность» — изделие поставляется
    одно, 7.10; «Консервация», «Свидетельство об упаковывании», «Особые отметки» — владелец 01.12.2026; «Движение
    изделия при эксплуатации», «Ремонт», «Заметки по эксплуатации», «Сведения о цене») исключены по 8.1 / 7.3."""
    designation = document_designation(factory)
    # Внизу листа — только «Стр. N из M» (владелец 01.12.2026); номер паспорта — в шапке, «ЧЕРНОВИК» — под ним.
    pdf = FraxisPdf(form="", created=created)
    pdf.set_title(f"Паспорт {designation}")
    pdf.set_subject(f"КСВН {norm_line(passport.get('norm') or {})}")
    if any(check.get("judged") for check in passport.get("checks") or ()):
        pdf.set_keywords(FROM_FILE)
    qr_size = 22.0 if public_url else 0.0
    adhoc = is_adhoc(passport)
    draft = None if adhoc else draft_reason(passport) or (None if otk_decided(passport) else undecided_reason(passport))
    meta = (f"ЧЕРНОВИК: {draft[0]}",) if draft is not None else ()
    if adhoc and (passport.get("adhoc") or {}).get("preview"):
        meta = (ADHOC_PREVIEW,)
    top = pdf.top("Паспорт", "Passport", designation, meta, aside_width=qr_size)
    if public_url:
        _qr(pdf, public_url, top, qr_size)
    # Владелец 01.12.2026: первая страница — сведения, технические данные, приёмка и сколько поместится графиков на всю
    # ширину; вторая — остальные графики, разделы 4 и 5, штамп ОТК и подписи. Графики одной высоты — по месту: паспорт
    # ровно на два листа.
    (_adhoc_section_1 if adhoc else _section_1)(pdf, passport, factory)
    _section_2(pdf, passport)
    (_adhoc_section_3 if adhoc else _section_5)(pdf, passport, factory)
    limit = pdf.h - pdf.b_margin
    if adhoc:
        # 4.1 своей сборки: обозначение FRX.…, иначе её заводской №, иначе — без номера (номер паспорта — не обозначение).
        own = str((passport.get("product") or {}).get("factory_number") or "").strip()
        legal = legal_blocks(pdf, f" {own_designation(own) or own} " if own else " ", ADHOC_RESOURCES)
    else:
        legal = _legal_blocks(pdf, product_designation(factory))
    panels = chart_panels(passport)
    axis = chart_axis(passport, panels) if panels else None
    if panels and axis is not None:
        legal_height = sum(height for _title, _texts, height in legal)
        second_room = limit - pdf.t_margin - legal_height - SIGNS_HEIGHT - 6.0
        first_room = limit - pdf.get_y() - 2.0
        first, height = chart_split(len(panels), first_room, second_room)
        # Владелец 01.12.2026: на первой странице — КСВН обоих портов, если поле графика не ниже PANEL_MIN.
        vswr_count = sum(1 for panel in panels if not panel.unit)
        if vswr_count and first_room / vswr_count - PANEL_EXTRA >= PANEL_MIN:
            first = vswr_count
        # Первая страница — графики во всё оставшееся место; вторая — не выше их, а если разделы 4 и 5 не оставляют
        # места, ниже (владелец 02.12.2026: «уменьшить высоту графиков затухания»).
        first_height = min(PANEL_MAX, first_room / first - PANEL_EXTRA) if first else height
        rest = len(panels) - first
        second_height = min(first_height, second_room / rest - PANEL_EXTRA) if rest else first_height
        if first:
            _charts(pdf, panels[:first], axis, first_height)
        pdf.add_page()
        if rest:
            _charts(pdf, panels[first:], axis, second_height)
        # Остаток второй страницы — поровну между графиками, разделами и подписями: без пустого низа листа.
        spare = max(0.0, limit - pdf.get_y() - legal_height - SIGNS_HEIGHT - 6.0)
        gap = min(spare / (len(legal) + 1), 20.0)
    else:
        gap = 0.0
    for title, texts, height in legal:
        pdf.ln(gap)
        _legal(pdf, title, texts, height)
    pdf.ln(3 + gap)
    _signs(pdf, passport)
    return pdf


def coax_passport_pdf(passport: Mapping[str, Any], *, public_url: str = "") -> bytes:
    """PDF «Паспорта качества» по JSON `serial_passport`; `public_url` — адрес электронного паспорта для QR (пусто —
    публичный адрес ERP или ключ не заданы: QR нет, лист тот же)."""
    product = passport.get("product") or {}
    factory = adhoc_factory(passport) if is_adhoc(passport) else str(product.get("factory_number") or "").strip()
    created = None
    stamp = passport.get("inspected_at") or (passport.get("certificate") or {}).get("issued_on")
    if stamp:
        try:
            created = datetime.fromisoformat(str(stamp)) if "T" in str(stamp) else datetime.combine(
                date.fromisoformat(str(stamp)[:10]), time())
        except ValueError:
            created = None
    if created is not None and created.tzinfo is None:
        created = created.replace(tzinfo=SHOP_TZ)
    # Один лист A4 (владелец 01.12): разделы сжаты, график по месту (40–62 мм); не поместилось — переносится.
    pdf = _sheet(passport, factory, created, public_url)
    return bytes(pdf.output())
