"""What the labels of the VNA, its calibration module (АКМ) and the kits of measures say (owner 22.12.2026).

The kind of label is the card's RF role; every line comes from the card. The big state line is never typed: status, kind,
verification dates, the kit's definition and published characterization decide it. «ПОВЕРЕН» appears only with its last
day; an АКМ or a kit never prints «ПОВЕРЕН» whatever the card says — neither is verified. Everything that forbids use is
`fit=False` (white on black)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime
import re

from sqlalchemy import select

from app.modules.production.infrastructure import SqlAlchemyInstrumentRepository
from app.modules.production.instrument_passport_sheet import verification_word
from app.modules.production.instrument_serials import article_of
from app.modules.production.instrument_validity import due_day
from app.modules.production.kit_characterization_run import TORQUE_PRECISION, TORQUE_SMA
from app.modules.production.rf_interfaces import RfDetails
from app.modules.production.rf_infrastructure import RfDetailsRow, RfRepository
from app.modules.production.rf_kit_characterization import CHARACTERIZED_DEFINITION, LOADS_DEFINITION
from app.modules.production.rf_kit_characterization_infrastructure import RfKitStandardRow, RfStandardCharacterizationRow
from app.modules.production.traceability import InstrumentKind, InstrumentStatus, MeasurementInstrument
from app.modules.warehouse.labels.instrument_kinds import ACM, FORM_FORMATS, FORM_TITLES, KIT, LID, LID_ROWS, VNA, LidRow, form_content
from app.modules.warehouse.labels.template import FORMATS, LabelContent
from app.modules.warehouse.marking_render import Geometry, Rect, render as render_tag
from app.shared.clock import SHOP_TZ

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
# (the word on the tag, the row of the lid sheet): the sheet names the tag's word, so a tag is matched to its row.
MEASURES = {"SHORT": ("КЗ", "Короткое замыкание (КЗ)"), "OPEN": ("ХХ", "Холостой ход (ХХ)"),
            "LOAD": ("СН", "Согласованная нагрузка (СН)"), "THRU": ("Перем.", "Перемычка (Перем.)")}
GENDERS = {"female": "розетка", "male": "вилка"}
LETTERS = {"female": "р", "male": "в"}

# The wrap tag of one measure: the 10 × 60 mm self-laminating label of the marking printer ОБ.102, its printed end turned
# along the wrap — «КЗ розетка» with 1.6 mm capitals is 13 mm long and does not fit across the 10 mm.
TAG_GEOMETRY = Geometry(width_mm=60, height_mm=10, rotation=90, zones=[Rect(x=1, y=1, width=13, height=8)],
                        blank_zones=[Rect(x=15, y=0, width=45, height=10)], min_font_mm=1.6, max_font_mm=1.6, max_lines=3)


@dataclass(frozen=True)
class Piece:
    kind: str
    gender: str
    gender2: str | None
    f_max_ghz: float
    mark: str = ""  # the measure's own number; "" — ERP does not know it


@dataclass(frozen=True)
class KitPieces:
    """The kit's registry of measures: published generation, the day of its newest revision, the registered measures."""

    generation: int = 0
    characterized_on: date | None = None
    registered: tuple[Piece, ...] = ()


ORDER = ("SHORT", "OPEN", "LOAD", "THRU")


def kit_measures(rf: RfDetails, pieces: KitPieces) -> tuple[Piece, ...]:
    """What the kit consists of: its registry of measures when one is kept, else the composition the card states
    (`kit_definition`). The count, the lid sheet and the tags all read this one list; () — the card says nothing."""
    if pieces.registered:
        return tuple(sorted(pieces.registered, key=lambda p: (ORDER.index(p.kind), p.gender if p.kind != "THRU" else "", p.mark)))
    spec = KITS.get(rf.kit_definition)
    return tuple(Piece(*piece) for piece in spec.pieces) if spec else ()


def kit_pieces_in(session, kit_id) -> KitPieces:
    details = session.get(RfDetailsRow, kit_id)
    rows = session.scalars(select(RfKitStandardRow).where(RfKitStandardRow.kit_instrument_id == kit_id)).all()
    current = [row.current_revision_id for row in rows if row.current_revision_id]
    moments = session.scalars(select(RfStandardCharacterizationRow.created_at).where(
        RfStandardCharacterizationRow.id.in_(current))).all() if current else []
    days = [(moment if moment.tzinfo is None else moment.astimezone(SHOP_TZ)).date() for moment in moments]
    return KitPieces(details.characterization_generation if details else 0, max(days, default=None),
                     tuple(Piece(row.kind, row.gender, row.gender2, row.f_max_hz / 1e9, row.piece_label) for row in rows))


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


def _term_text(item: MeasurementInstrument) -> str:
    return str(item.custom_fields.get(CHARACTERIZED_UNTIL) or "").strip()


def characterized_until(item: MeasurementInstrument) -> date | None:
    """The day of the card's column, ДД.ММ.ГГГГ only; anything but a whole date is «not given» — never a guess."""
    text = _term_text(item)
    if not re.fullmatch(r"[0-9]{2}\.[0-9]{2}\.[0-9]{4}", text):
        return None
    try:
        return datetime.strptime(text, "%d.%m.%Y").date()
    except ValueError:
        return None


def _barred(item: MeasurementInstrument, today: date) -> State | None:
    """What the card forbids for an АКМ or a kit: taken out of use, or carded as a measuring instrument whose verification
    is not confirmed or has run out."""
    if item.status is InstrumentStatus.INACTIVE:
        return State("НЕ ДЛЯ ПРИЁМКИ", False, "Не используется")
    if item.status is InstrumentStatus.UNVERIFIED:
        return State("НЕ ДЛЯ ПРИЁМКИ", False, f"{verification_word(item) or 'Поверка'} не подтверждена")
    return _expired(item, today)


def _expired(item: MeasurementInstrument, today: date) -> State | None:
    due = due_day(item.verification_due) if item.verification_due else None
    if due is None or due >= today:
        return None
    return State(f"{(verification_word(item) or 'Поверка').upper()} ИСТЕКЛА {_day(due)}", False, "Для приёмки не применять")


def vna_state(item: MeasurementInstrument, today: date) -> State:
    if item.status is InstrumentStatus.INACTIVE:
        return State("НЕ ДЛЯ ПРИЁМКИ", False, "Не используется")
    word = verification_word(item) or "Поверка"
    if item.verification_due is None:
        return State(f"{word.upper()} НЕ УКАЗАНА", False, "Для приёмки не применять")
    if expired := _expired(item, today):
        return expired
    due = due_day(item.verification_due)
    done = "Аттестован" if word == "Аттестация" else "Поверен"
    number = (item.verification_number or "").strip()
    match = FIF_NUMBER.fullmatch(number)
    return State(f"{done.upper()} ДО {_day(due)}", True, _join(f"{done} {_day(due_day(item.verified_at))}" if item.verified_at else "",
                 f"запись ФИФ {match[1]}" if match else f"№ {number}" if number else ""))


def _not_verified(item: MeasurementInstrument) -> str:
    """«Поверке не подлежит» — only when the card says so too (an accessory, not «Средство измерений»)."""
    return "" if item.kind is InstrumentKind.MEASURING else NOT_VERIFIED


def acm_state(item: MeasurementInstrument, today: date, vna_number: str = "") -> State:
    if barred := _barred(item, today):
        return replace(barred, note=_sentence(_join(_not_verified(item), barred.note[:1].lower() + barred.note[1:])))
    until, plain = characterized_until(item), _not_verified(item)
    if until is None:
        return State("ХАРАКТЕРИЗАЦИЯ НЕ УКАЗАНА", False, _sentence(_join(plain, "срок в карточке — не дата" if _term_text(item) else "в карточке нет срока")))
    if until < today:
        return State(f"ХАРАКТЕРИЗАЦИЯ ИСТЕКЛА {_day(until)}", False, _sentence(_join(plain, "для калибровки не применять")))
    use = f"средство калибровки {vna_number or 'ВАЦ'}"
    return State(f"ХАРАКТЕРИЗАЦИЯ ДО {_day(until)}", True, _sentence(_join(plain, use)))


def kit_state(item: MeasurementInstrument, rf: RfDetails, pieces: KitPieces, today: date) -> State:
    plain = _not_verified(item)
    if barred := _barred(item, today):
        note = barred.note if rf.kit_definition else "нет данных о мерах"
        return State(barred.text, False, _sentence(_join(plain, note[:1].lower() + note[1:])))
    if not rf.kit_definition:
        return State("НЕ ДЛЯ ПРИЁМКИ", False, _sentence(_join(plain, "нет данных о мерах")))
    if rf.kit_definition != KIT_6650 and (rf.kit_definition != CHARACTERIZED_DEFINITION or not pieces.generation):
        return State("НЕ ХАРАКТЕРИЗОВАН", False, _sentence(_join(plain, "для приёмки не применять")))
    # A term written on the card binds any kit; one that is not a date may already have passed.
    until = characterized_until(item)
    if until is None and _term_text(item):
        return State("ХАРАКТЕРИЗАЦИЯ НЕ УКАЗАНА", False, _sentence(_join(plain, "срок в карточке — не дата")))
    if until is not None and until < today:
        return State(f"ХАРАКТЕРИЗАЦИЯ ИСТЕКЛА {_day(until)}", False, _sentence(_join(plain, "для приёмки не применять")))
    if rf.kit_definition == KIT_6650:
        return State("МЕРЫ ДЛЯ ПРОВЕРКИ ВАЦ", True, _join(plain, "СТО ФРАК-002, разд. 14"))
    note = _join(plain, "СТО ФРАК-002, п. 12.6")
    if until is not None:
        return State(f"ХАРАКТЕРИЗОВАН ДО {_day(until)}", True, note)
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


def _measures_word(count: int) -> str:
    if count % 10 == 1 and count % 100 != 11:
        return "мера"
    return "меры" if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14) else "мер"


def kit_content(item: MeasurementInstrument, rf: RfDetails, pieces: KitPieces, today: date, *, code: str) -> LabelContent:
    state, spec, count = kit_state(item, rf, pieces, today), KITS.get(rf.kit_definition), len(kit_measures(rf, pieces))
    ohms = {port.impedance_ohm for port in rf.interfaces} - {None}
    details = ((_join(_band(rf, spec.f_max_ghz), f"{_ghz(next(iter(ohms)))} Ом" if len(ohms) == 1 else ""),
                _join(f"{count} {_measures_word(count)}", "" if lid_problem(rf, pieces) else "состав в крышке")) if spec else ("", ""))
    return form_content(KIT, item.inventory_number, state.text, fit_for_use=state.fit, code=code, model=_kit_title(item, spec),
                        serial=_serial(item, spec.serial_word if spec else "Зав. №"), details=details,
                        notes=(state.note, _sentence(_join(f"Работать при {spec.ambient}" if spec and spec.ambient else "",
                                                           _torque(spec.series) if spec else ""))))


def lid_content(item: MeasurementInstrument, rf: RfDetails, pieces: KitPieces, today: date) -> LabelContent:
    """The composition sheet; ValueError — the card does not say what the kit consists of."""
    spec, state = _spec(rf), kit_state(item, rf, pieces, today)
    if problem := lid_problem(rf, pieces):
        raise ValueError(problem)
    rows = tuple(LidRow(MEASURES[p.kind][1], f"{GENDERS[p.gender]} – {GENDERS[p.gender2]}" if p.gender2 else GENDERS[p.gender],
                        f"до {frequency(p.f_max_ghz)}", p.mark) for p in kit_measures(rf, pieces))
    return form_content(LID, item.inventory_number, state.text, fit_for_use=state.fit, model=_kit_title(item, spec),
                        serial=_serial(item, spec.serial_word), notes=(state.note,), rows=rows)


def lid_problem(rf: RfDetails, pieces: KitPieces) -> str:
    """Why the lid sheet cannot be printed whole; "" — it can. A sheet never drops a measure the case label counts."""
    count = len(kit_measures(rf, pieces))
    return f"В наборе {count} {_measures_word(count)}, а на лист 100 × 50 мм помещается {LID_ROWS} — лист не печатается" if count > LID_ROWS else ""


def _spec(rf: RfDetails) -> KitSpec:
    spec = KITS.get(rf.kit_definition)
    if spec is None:
        raise ValueError("Состав набора в карточке не указан — лист состава и бирки мер печатать не из чего")
    return spec


def _tag_number(inventory_number: str, mark: str) -> str:
    """The first line of a tag: the measure's own number, else the kit's. «903-5» of the kit «ВО.903» reads «ВО.903-5»."""
    kit = inventory_number.strip()
    if not mark:
        return kit
    prefix, dot, digits = kit.rpartition(".")
    return f"{prefix}{dot}{mark}" if dot and mark.startswith(f"{digits}-") else mark


def tag_texts(item: MeasurementInstrument, rf: RfDetails, pieces: KitPieces = KitPieces()) -> tuple[str, ...]:
    """One tag per measure: its number, what it is, and the upper band where the kit's measures differ in it. The words
    are never cut and the type size is one for all; ValueError — a number too long for the tag."""
    _spec(rf)
    measures = kit_measures(rf, pieces)
    banded = len({piece.f_max_ghz for piece in measures}) > 1
    texts = []
    for piece in measures:
        ends = f"{LETTERS[piece.gender]}–{LETTERS[piece.gender2]}" if piece.gender2 else GENDERS[piece.gender]
        texts.append("\n".join([_tag_number(item.inventory_number, piece.mark), f"{MEASURES[piece.kind][0]} {ends}",
                                *([f"≤ {frequency(piece.f_max_ghz)}"] if banded else [])]))
    return tuple(texts)


def tag_png(text: str) -> bytes:
    """The very raster the marking printer gets with the turned 10 × 60 profile."""
    return render_tag(text, TAG_GEOMETRY)[0]


CARD, SHEET = "card", "lid"  # what a person asks to print: the instrument's own label, the sheet for a kit's lid


def label_form(rf: RfDetails, asked: str = CARD) -> str | None:
    """The built-in form of this card's label; None — the shared «instrument» label."""
    own = ROLE_FORMS.get(rf.role)
    if asked == SHEET:
        if own != KIT:
            raise ValueError("Лист состава бывает только у набора мер")
        return LID
    return own


def own_content(session, item: MeasurementInstrument, rf: RfDetails, today: date, form: str, *, type_line: str,
                code: str) -> LabelContent:
    if form == VNA:
        return vna_content(item, rf, today, type_line=type_line, code=code)
    if form == ACM:
        return acm_content(item, rf, today, vna_number=_calibrated_vna(session, item), code=code)
    pieces = kit_pieces_in(session, item.id)
    return lid_content(item, rf, pieces, today) if form == LID else kit_content(item, rf, pieces, today, code=code)


def _calibrated_vna(session, item: MeasurementInstrument) -> str:
    """The number of the VNA the АКМ is registered under («Родитель» of the card); "" — none or not a VNA."""
    if item.parent_id is None or RfRepository(session).get(item.parent_id).role != "vna":
        return ""
    parent = SqlAlchemyInstrumentRepository(session).get(item.parent_id)
    return parent.inventory_number if parent else ""


def forms_view(rf: RfDetails, pieces: KitPieces = KitPieces()) -> list[dict]:
    """The labels this card has of its own; [] — only the shared one."""
    own = ROLE_FORMS.get(rf.role)
    asked = [(CARD, own)] if own else []
    if own == KIT and rf.kit_definition in KITS and not lid_problem(rf, pieces):
        asked.append((SHEET, LID))
    result = []
    for name, form in asked:
        width, height = FORMATS[FORM_FORMATS[form]]
        result.append({"form": name, "title": FORM_TITLES[form], "width_mm": width, "height_mm": height})
    return result
