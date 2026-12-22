"""What the labels of the VNA, its calibration module (АКМ) and the kits of measures say (owner 22.12.2026).

The kind of label is the card's RF role; every line comes from the card. The big state line is never typed: status, kind,
verification dates, the kit's definition and published characterization decide it. «ПОВЕРЕН» appears only with its last
day; an АКМ or a kit never prints «ПОВЕРЕН» whatever the card says — neither is verified. Everything that forbids use is
`fit=False` (white on black)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime
import re

from app.modules.production.instrument_passport_sheet import verification_word
from app.modules.production.instrument_serials import article_of
from app.modules.production.instrument_validity import due_day
from app.modules.production.kit_characterization_run import TORQUE_PRECISION, TORQUE_SMA
from app.modules.production.rf_interfaces import RfDetails
from app.modules.production.rf_kit_characterization import CHARACTERIZED_DEFINITION, LOADS_DEFINITION
from app.modules.production.traceability import InstrumentKind, InstrumentStatus, MeasurementInstrument
from app.modules.warehouse.labels.instrument_kinds import ACM, KIT, LID, VNA, LidRow, form_content
from app.modules.warehouse.labels.template import LabelContent
from app.modules.warehouse.marking_render import Geometry, Rect, render as render_tag

ROLE_FORMS = {"vna": VNA, "auto_calibration": ACM, "solt_kit": KIT, "load_kit": KIT}
# The registry's own column («База данных» → «СИ» → «Добавить столбец»): the last day of the maker's characterization of an
# АКМ, or of the shop's one of a kit. An accessory card holds no verification dates (ck_production_instruments_accessory).
CHARACTERIZED_UNTIL = "Характеризация до"
NOT_VERIFIED = "Поверке не подлежит"
KIT_6650 = "6650F27-full"
# The maker's limits an operator needs at the instrument, by the model on the card.
PORT_NOTES = {"S50180": "На порт ≤ +23 дБм, 35 В · прогрев 40 мин", "ACM2520": "Порт ≤ 0 дБм"}
# ФГИС «Аршин»: С-<поверитель>/<день>-<месяц>-<год>/<запись ФИФ>.
FIF_NUMBER = re.compile(r"[СC]-[^/\s]+/\d{2}-\d{2}-\d{4}/(\d+)")


@dataclass(frozen=True)
class KitSpec:
    model: str
    series: str
    f_max_ghz: float
    serial_word: str
    # (kind, gender, second gender of a thru, upper band)
    pieces: tuple[tuple[str, str, str | None, float], ...]
    ambient: str = ""  # the maker's working temperature


def _set(series_max: float, female_reflect_max: float, thrus) -> tuple:
    reflect = tuple((kind, gender, None, female_reflect_max if gender == "female" and kind != "LOAD" else series_max)
                    for kind in ("SHORT", "OPEN", "LOAD") for gender in ("female", "male"))
    return reflect + tuple(("THRU", first, second, series_max) for first, second in thrus)


_SMA_MF06 = KitSpec("SMA-MF06", "SMA", 6, "Учётный №", _set(6, 3, (("male", "male"), ("female", "female"))))
# What `kit_definition` states: the complete M+F short/open/load set and the thrus of `rf_interfaces.RfDetails`.
KITS = {
    KIT_6650: KitSpec("6650F27", "3.5mm", 26.5, "Комплект №",
                      _set(26.5, 26.5, (("male", "male"), ("female", "female"), ("male", "female"))), "+20…+26 °C"),
    LOADS_DEFINITION: _SMA_MF06,
    CHARACTERIZED_DEFINITION: _SMA_MF06,
}
MEASURES = {"SHORT": ("КЗ", "Короткое замыкание (КЗ)"), "OPEN": ("ХХ", "Холостой ход (ХХ)"),
            "LOAD": ("Нагр.", "Согласованная нагрузка"), "THRU": ("ПЕРЕМ", "Перемычка")}
GENDERS = {"female": "розетка", "male": "вилка"}
SHORT_GENDERS = {"female": "роз.", "male": "вил."}
LETTERS = {"female": "Р", "male": "В"}

# The wrap tag of one measure: the 10 × 60 mm self-laminating label of the marking printer ОБ.102, its printed end turned
# along the wrap — «КЗ розетка» with 1.6 mm capitals is 13 mm long and does not fit across the 10 mm.
TAG_GEOMETRY = Geometry(width_mm=60, height_mm=10, rotation=90, zones=[Rect(x=1, y=1, width=13, height=8)],
                        blank_zones=[Rect(x=15, y=0, width=45, height=10)], min_font_mm=1.6, max_font_mm=1.6, max_lines=3)


@dataclass(frozen=True)
class KitPieces:
    """The kit's registry of measures: published generation, the day of its newest revision, marks by signature."""

    generation: int = 0
    characterized_on: date | None = None
    marks: tuple[tuple[tuple[str, str, str | None], str], ...] = ()


@dataclass(frozen=True)
class State:
    text: str
    fit: bool
    note: str = ""


def _day(value: date) -> str:
    return f"{value:%d.%m.%Y}"


def _ghz(value: float) -> str:
    return format(value, ".8g").replace(".", ",")


def frequency(value_ghz: float) -> str:
    """0.0001 → «100 кГц», 0.3 → «300 МГц», 26.5 → «26,5 ГГц»."""
    for unit, scale in (("ГГц", 1), ("МГц", 1e3), ("кГц", 1e6)):
        if value_ghz * scale >= 1 - 1e-9:
            return f"{_ghz(round(value_ghz * scale, 6))} {unit}"
    return f"{_ghz(value_ghz)} ГГц"


def _band(rf: RfDetails, fallback: float | None = None) -> str:
    tops = [port.f_max_ghz for port in rf.interfaces if port.f_max_ghz is not None]
    top = min(tops) if tops else fallback
    if top is None:
        return ""
    if not rf.f_min_ghz:
        return f"0–{frequency(top)}" if rf.f_min_ghz == 0 or fallback is not None else f"до {frequency(top)}"
    return f"{frequency(rf.f_min_ghz)} – {frequency(top)}"


def _series(series: str) -> str:
    return "3,5 мм" if series == "3.5mm" else series


def _connectors(rf: RfDetails) -> str:
    ends = [f"{_series(port.series)} {'вилка' if port.center == 'штырь' else 'розетка'}" for port in rf.interfaces]
    return f"{ends[0]} ×2" if len(ends) == 2 and ends[0] == ends[1] else " – ".join(ends)


def _torque(series: str) -> str:
    return {"SMA": f"ключ {TORQUE_SMA}", "3.5mm": f"ключ {TORQUE_PRECISION} (с SMA {TORQUE_SMA.split()[0]})"}.get(series, "")


def _join(*parts: str) -> str:
    return " · ".join(part for part in parts if part)


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:]


def model_of(item: MeasurementInstrument) -> str:
    return item.article.strip() or article_of(item) or item.doc_designation.strip()


def characterized_until(item: MeasurementInstrument) -> date | None:
    """The day of the card's column; anything but a whole date is «not given» — never a guess."""
    text = str(item.custom_fields.get(CHARACTERIZED_UNTIL) or "").strip()
    for form in ("%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, form).date()
        except ValueError:
            continue
    return None


def _barred(item: MeasurementInstrument) -> State | None:
    """What the card forbids for any role: taken out of use, or a measuring instrument without its verification."""
    if item.status is InstrumentStatus.INACTIVE:
        return State("НЕ ДЛЯ ПРИЁМКИ", False, "Не используется")
    if item.status is InstrumentStatus.UNVERIFIED:
        return State("НЕ ДЛЯ ПРИЁМКИ", False, f"{verification_word(item) or 'Поверка'} не подтверждена")
    return None


def vna_state(item: MeasurementInstrument, today: date) -> State:
    if barred := _barred(item):
        return barred
    word = verification_word(item)
    if not word or item.verified_at is None or item.verification_due is None:
        return State("НЕ ДЛЯ ПРИЁМКИ", False, "В карточке нет поверки")
    due = due_day(item.verification_due)
    if due < today:
        return State(f"{word.upper()} ИСТЕКЛА {_day(due)}", False, "Для приёмки не применять")
    done = "Аттестован" if word == "Аттестация" else "Поверен"
    number = (item.verification_number or "").strip()
    match = FIF_NUMBER.fullmatch(number)
    return State(f"{done.upper()} ДО {_day(due)}", True, _join(f"{done} {_day(due_day(item.verified_at))}",
                 f"запись ФИФ {match[1]}" if match else f"№ {number}" if number else ""))


def _not_verified(item: MeasurementInstrument) -> str:
    """«Поверке не подлежит» — only when the card says so too (an accessory, not «Средство измерений»)."""
    return "" if item.kind is InstrumentKind.MEASURING else NOT_VERIFIED


def acm_state(item: MeasurementInstrument, today: date, vna_number: str = "") -> State:
    if barred := _barred(item):
        return replace(barred, note=_sentence(_join(_not_verified(item), barred.note[:1].lower() + barred.note[1:])))
    until, plain = characterized_until(item), _not_verified(item)
    if until is None:
        return State("ХАРАКТЕРИЗАЦИЯ НЕ УКАЗАНА", False, _sentence(_join(plain, "в карточке нет срока")))
    if until < today:
        return State(f"ХАРАКТЕРИЗАЦИЯ ИСТЕКЛА {_day(until)}", False, _sentence(_join(plain, "для калибровки не применять")))
    use = f"средство калибровки {vna_number or 'ВАЦ'}"
    return State(f"ХАРАКТЕРИЗАЦИЯ ДО {_day(until)}", True, _sentence(_join(plain, use)))


def kit_state(item: MeasurementInstrument, rf: RfDetails, pieces: KitPieces, today: date) -> State:
    plain = _not_verified(item)
    if barred := _barred(item):
        note = barred.note if rf.kit_definition else "нет данных о мерах"
        return State(barred.text, False, _sentence(_join(plain, note[:1].lower() + note[1:])))
    if not rf.kit_definition:
        return State("НЕ ДЛЯ ПРИЁМКИ", False, _sentence(_join(plain, "нет данных о мерах")))
    if rf.kit_definition == KIT_6650:
        return State("МЕРЫ ДЛЯ ПРОВЕРКИ ВАЦ", True, _join(plain, "СТО ФРАК-002, разд. 14"))
    if rf.kit_definition != CHARACTERIZED_DEFINITION or not pieces.generation:
        return State("НЕ ХАРАКТЕРИЗОВАН", False, _sentence(_join(plain, "для приёмки не применять")))
    until = characterized_until(item)
    note = _join(plain, "СТО ФРАК-002, п. 12.6")
    if until is not None:
        return (State(f"ХАРАКТЕРИЗАЦИЯ ИСТЕКЛА {_day(until)}", False, _sentence(_join(plain, "для приёмки не применять"))) if until < today
                else State(f"ХАРАКТЕРИЗОВАН ДО {_day(until)}", True, note))
    return State(f"ХАРАКТЕРИЗОВАН {_day(pieces.characterized_on)}" if pieces.characterized_on else "ХАРАКТЕРИЗОВАН", True, note)


def _serial(item: MeasurementInstrument, word: str = "Зав. №") -> str:
    return f"{word} {item.serial_number.strip()}" if item.serial_number.strip() else ""


def _port_note(model: str) -> str:
    return next((note for prefix, note in PORT_NOTES.items() if model.upper().startswith(prefix)), "")


def vna_content(item: MeasurementInstrument, rf: RfDetails, today: date, *, type_line: str, code: str) -> LabelContent:
    state, model = vna_state(item, today), model_of(item)
    return form_content(VNA, item.inventory_number, state.text, fit_for_use=state.fit, code=code,
                        type_line=type_line, model=model, serial=_serial(item),
                        details=(_join(_connectors(rf), _band(rf)),), notes=(state.note, _port_note(model)))


def acm_content(item: MeasurementInstrument, rf: RfDetails, today: date, *, vna_number: str, code: str) -> LabelContent:
    state, model = acm_state(item, today, vna_number), model_of(item)
    torque = _torque(rf.interfaces[0].series) if rf.interfaces else ""
    return form_content(ACM, item.inventory_number, state.text, fit_for_use=state.fit, code=code,
                        model=f"АКМ {model}".strip(), serial=_serial(item), details=(_connectors(rf), _band(rf)),
                        notes=(state.note, _sentence(_join(_port_note(model), torque))))


def _kit_title(item: MeasurementInstrument, spec: KitSpec | None) -> str:
    return f"Меры {spec.model} · {_series(spec.series)}" if spec else item.name.strip()


def kit_content(item: MeasurementInstrument, rf: RfDetails, pieces: KitPieces, today: date, *, code: str) -> LabelContent:
    state, spec = kit_state(item, rf, pieces, today), KITS.get(rf.kit_definition)
    ohms = {port.impedance_ohm for port in rf.interfaces} - {None}
    details = ((_join(_band(rf, spec.f_max_ghz), f"{_ghz(next(iter(ohms)))} Ом" if len(ohms) == 1 else ""),
                f"{len(spec.pieces)} мер · состав в крышке") if spec else ("", ""))
    return form_content(KIT, item.inventory_number, state.text, fit_for_use=state.fit, code=code, model=_kit_title(item, spec),
                        serial=_serial(item, spec.serial_word if spec else "Зав. №"), details=details,
                        notes=(state.note, _sentence(_join(f"Работать при {spec.ambient}" if spec and spec.ambient else "",
                                                           _torque(spec.series) if spec else ""))))


def lid_content(item: MeasurementInstrument, rf: RfDetails, pieces: KitPieces, today: date) -> LabelContent:
    """The composition sheet; ValueError — the card does not say what the kit consists of."""
    spec, state = _spec(rf), kit_state(item, rf, pieces, today)
    marks = dict(pieces.marks)
    rows = tuple(LidRow(MEASURES[kind][1], f"{GENDERS[gender]} – {GENDERS[second]}" if second else GENDERS[gender],
                        f"до {frequency(top)}", marks.get((kind, gender, second), ""))
                 for kind, gender, second, top in spec.pieces)
    return form_content(LID, item.inventory_number, state.text, fit_for_use=state.fit, model=_kit_title(item, spec),
                        serial=_serial(item, spec.serial_word), notes=(state.note,), rows=rows)


def _spec(rf: RfDetails) -> KitSpec:
    spec = KITS.get(rf.kit_definition)
    if spec is None:
        raise ValueError("Состав набора в карточке не указан — лист состава и бирки мер печатать не из чего")
    return spec


def tag_texts(item: MeasurementInstrument, rf: RfDetails) -> tuple[str, ...]:
    """One tag per measure: the kit's number, what it is, and the upper band where the kit's measures differ in it."""
    spec = _spec(rf)
    banded = len({top for *_, top in spec.pieces}) > 1
    texts = []
    for kind, gender, second, top in spec.pieces:
        word = MEASURES[kind][0]
        name = (f"{word} {LETTERS[gender]}–{LETTERS[second]}" if second
                else f"{word} {(SHORT_GENDERS if kind == 'LOAD' else GENDERS)[gender]}")
        texts.append("\n".join([item.inventory_number.strip(), name, *([f"≤ {frequency(top)}"] if banded else [])]))
    return tuple(texts)


def tag_png(text: str) -> bytes:
    """The very raster the marking printer gets with the turned 10 × 60 profile."""
    return render_tag(text, TAG_GEOMETRY)[0]
