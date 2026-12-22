"""The СИ passport sheet as the owner approved it 04.12.2026 (`docs/design/si-passport-2026-12-04/passport.html`).

One A4 page in the Fraxis document style (logo and requisites left, «Паспорт <инв. №>» and the QR to the card right),
then the item, the results per band, both charts on one frequency axis in colour, the measurement conditions, the
conclusion right above the only signature — the ОТК controller's (СТО ФРАК-002-2026 п. 14; the director's approval is
gone). Only real data: what the card, the norm file and the measurement file do not hold stays blank or «не указан».
`sheet` gathers the strings (tests read them), `render` draws them."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
import math
import re
from urllib.parse import unquote

from app.shared.clock import SHOP_TZ
from app.shared.fraxis_document import (COMPANY, FONT, HEAD_FILL, INK, LABEL_FILL, LOGO, MUTED, REQUISITES, RULE, SOFT,
                                        STRIPE_FILL, FraxisPdf, png_qr)

from .instrument_characterization import STEP_TOLERANCE_GHZ, Characterization, connector_line, number, step_stops
from .instrument_control import RECHECK_MATINGS, ControlDue, matings_word
from .instrument_norms import (Assessment, LossAssessment, Norm, _num, ghz_text, loss_db, norm_for, norms_data,
                               spread_text, transfer_points)
from .instrument_public import PublicPassport, split_method_line
from .instrument_serials import article_of
from .instrument_validity import due_day
from .rf_interfaces import NORM_ROLES, ROLE_LABELS, RfDetails, is_adapter_name, parse_interfaces
from .traceability import (CATEGORY_TITLES, InstrumentCategory, InstrumentKind, InstrumentStatus,
                           MeasurementInstrument)
from .vna_bench import verdict_of
from .vna_files import vna_header

FAINT = (119, 119, 119)
SIDE_1 = (0, 162, 142)       # teal, solid
SIDE_2 = (217, 119, 6)       # orange, dashed
LOSS = (37, 99, 235)         # blue
NORM = (220, 38, 38)         # red, dashed
NORM_TEXT = (200, 30, 30)
ZONE_FILL = (255, 245, 245)  # out of the norm: light red, hatched
ZONE_HATCH = (246, 201, 201)
GRID_LINE = (227, 227, 227)
AXIS_LINE = (154, 154, 154)
WIDTHS = (0.19, 0.31, 0.21, 0.29)   # «подпись — значение — подпись — значение»
LEFT, TOP, WIDTH = 11.0, 9.0, 188.0
ROW = 5.0
NOT_SET = "не указан"


@dataclass(frozen=True)
class Cell:
    text: str
    missing: bool = False    # «не указан»: regular, soft — not a value
    note: str = ""           # a regular tail after the bold value («· F в ГГц»)


@dataclass(frozen=True)
class Fact:
    caption: str
    value: str
    unit: str                    # the small tail of the value («на 13,01 ГГц»)
    refs: tuple[str, ...]        # «**bold**» marks the numbers


@dataclass(frozen=True)
class Point:
    ghz: float
    value: float                 # VSWR, or loss in dB (positive)
    side: int                    # 1 or 2 for VSWR; 0 for loss
    text: str                    # the chart callout


@dataclass(frozen=True)
class Verdict:
    stamp: str                   # ГОДЕН / НЕ ГОДЕН / ДОПУЩЕН / НЕ ОЦЕНИВАЕТСЯ
    use: str                     # «применять до 18 ГГц»
    band: str                    # «полоса замера 0,001–18 ГГц»
    facts: tuple[Fact, ...]
    next_parts: tuple[tuple[str, bool], ...]   # «Следующий контроль: **до …** или **на 100-м сочленении** — что раньше»
    now: str                     # «сейчас 3 сочленения»


@dataclass(frozen=True)
class Sheet:
    number: str
    dated: str
    document_id: str
    title: str
    method: str
    item_rows: tuple[tuple[tuple[str, Cell], ...], ...]
    measured: bool
    band_heads: tuple[str, ...] = ()
    band_rows: tuple[tuple[str, str, tuple[str, ...]], ...] = ()   # (kind: val|norm|gap, label, cells)
    worst_cell: tuple[int, int] | None = None                       # (row, column) of the worst VSWR
    sweep_note: str = ""
    condition_rows: tuple[tuple[tuple[str, Cell], ...], ...] = ()
    verdict: Verdict | None = None
    worst_vswr: Point | None = None
    worst_loss: Point | None = None
    signer: str = ""
    signed_on: str = ""
    generated: str = ""
    card_url: str = ""
    card: bool = False                                              # карточка СИ, не лист контроля на ВАЦ
    verification_rows: tuple[tuple[tuple[str, Cell], ...], ...] = ()
    verification_title: str = ""
    conclusion: str = ""


# ---- what the sheet says -------------------------------------------------------------------------------------------


def _plural(count: int, one: str, few: str, many: str) -> str:
    if count % 10 == 1 and count % 100 != 11:
        return one
    return few if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14 else many


def short_person(name: str) -> str:
    """«Васильев Артемий» → «Васильев А.»; one word stays as it is."""
    words = name.split()
    if len(words) < 2:
        return name.strip()
    return words[0] + " " + "".join(word[0].upper() + "." for word in words[1:3] if word[0].isalpha())


def document_id(inventory_number: str, day: date) -> str:
    return f"ПС-{inventory_number}-{day:%Y-%m-%d}"


def kind_of(item: MeasurementInstrument, rf: RfDetails) -> str:
    """«Переход коаксиальный» by the card's role; an unset role of a two-port adapter reads the same."""
    if rf.role != "unknown":
        return ROLE_LABELS[rf.role]
    if is_adapter_name(item.name) or len(rf.interfaces or parse_interfaces(item.name)) == 2:
        return ROLE_LABELS["adapter"]
    return item.instrument_type.strip()


def vna_controlled(item: MeasurementInstrument, rf: RfDetails) -> bool:
    """Контролируется ли запись на ВАЦ по СТО ФРАК-002 (лист «Контроль технических характеристик», строки КСВН на
    этикетке): переход или тестовый кабель по роли карточки, а без роли — переход по наименованию или два разъёма (как
    `kind_of`). Анализатор, АКМ, нагрузки, штангенциркуль, мультиметр — нет (QUALITY-10)."""
    if rf.role in NORM_ROLES:
        return True
    if rf.role != "unknown":
        return False
    return is_adapter_name(item.name) or len(rf.interfaces or parse_interfaces(item.name)) == 2


def verification_word(item: MeasurementInstrument) -> str:
    """«Поверка» у СИ, «Аттестация» у ИО; принадлежность, средство контроля и ВО — "" (подтверждение не требуется)."""
    if item.kind is not InstrumentKind.MEASURING or item.category is InstrumentCategory.AUXILIARY:
        return ""
    return "Аттестация" if item.category is InstrumentCategory.TEST else "Поверка"


def verification_state(item: MeasurementInstrument, today: date) -> str:
    """Состояние записи словами для этикетки и заключения карточки: «Поверен» / «Поверка просрочена» / «Срок поверки не
    указан» (у ИО — аттестация), «Поверка не требуется», «Не используется», «Поверка не подтверждена»."""
    if item.status is InstrumentStatus.INACTIVE:
        return "Не используется"
    word = verification_word(item)
    if not word:
        return "Поверка не требуется"
    if item.status is InstrumentStatus.UNVERIFIED:
        return f"{word} не подтверждена"
    due = item.verification_due
    if due is None:
        return f"Срок {'аттестации' if word == 'Аттестация' else 'поверки'} не указан"
    if due_day(due) < today:
        return f"{word} просрочена"
    return "Аттестован" if word == "Аттестация" else "Поверен"


def _day(moment: datetime | None) -> str:
    """Дата поверки «09.12.2026» — календарный день (instrument_validity.due_day), не дата момента в каком-то поясе."""
    return f"{due_day(moment):%d.%m.%Y}" if moment is not None else ""


def card_sheet(item: MeasurementInstrument, rf: RfDetails, *, generated: datetime, card_url: str = "") -> Sheet:
    """Лист записи реестра, которую не контролируют на ВАЦ (QUALITY-10): что это за прибор, его номера и поверка —
    без нормы КСВН, «Замер не проведён» и подписи контролёра (контроля не было)."""
    today = generated.date()
    word = verification_word(item)
    model = item.article.strip() or article_of(item) or item.doc_designation.strip()
    kind = (ROLE_LABELS[rf.role] if rf.role not in ("unknown", "adapter", "test_cable") else "") or item.instrument_type.strip()
    rows = (
        (("Тип", _cell(kind)), ("Категория", _cell(CATEGORY_TITLES.get(item.category, "")))),
        (("Модель / артикул", _cell(model)), ("Изготовитель", _cell(item.manufacturer))),
        (("Заводской №", _cell(item.serial_number)), ("Инв. №", _cell(item.inventory_number))),
        (("Статус", _cell(item.status.value)),),
    )
    checks: tuple[tuple[tuple[str, Cell], ...], ...] = ()
    if word:
        test = word == "Аттестация"
        checks = (
            (("Аттестат №" if test else "Свидетельство №", _cell(item.verification_number or "")),
             ("Дата аттестации" if test else "Дата поверки", _cell(_day(item.verified_at), "не указана"))),
            (("Действительна до", _cell(_day(item.verification_due), "не указана")),),
        )
    state = verification_state(item, today)
    conclusion = state
    if state in ("Поверен", "Аттестован"):
        conclusion = f"{word} действительна до {_day(item.verification_due)}"
    elif state.endswith("просрочена"):
        conclusion = f"{word} просрочена: срок истёк {_day(item.verification_due)}"
    elif state == "Поверка не требуется":
        conclusion = f"Поверка не требуется ({(CATEGORY_TITLES.get(item.category) or item.kind.value).lower()})"
    return Sheet(number=f"Карточка {item.inventory_number}", dated=f"от {today:%d.%m.%Y}",
                 document_id=f"КР-{item.inventory_number}-{today:%Y-%m-%d}", title=item.name.strip() or item.inventory_number,
                 method="", item_rows=rows, measured=False, generated=f"Fraxis ERP {generated:%d.%m.%Y %H:%M}",
                 card_url=card_url, card=True, verification_rows=checks, verification_title=word, conclusion=conclusion)


def title_of(item: MeasurementInstrument, rf: RfDetails) -> str:
    """«Переход коаксиальный SMA вилка – SMA розетка»: the type and both ends with their gender; else the card's name."""
    if not (rf.interfaces or parse_interfaces(item.name)):
        return item.name
    return " ".join(filter(None, (kind_of(item, rf), connector_line(item.name, item.serial_number, rf))))


def _cell(text: str, missing: str = NOT_SET) -> Cell:
    return Cell(text) if text.strip() else Cell(missing, True)


def norm_cell(norm: Norm | None, band: tuple[float, float] | None) -> Cell:
    """«ESCC 3402/003: КСВН ≤ 1,1 + 0,008·F до 18 ГГц; потери ≤ 0,02 + 0,06·√F дБ» + «· F в ГГц»."""
    if norm is None:
        return Cell("не назначена", True)
    start, stop = band or (norm.from_ghz, norm.to_ghz)
    text = norm.brief(start, stop).replace(" — ", ": ", 1)
    # «…до 18 ГГц; потери ≤ … дБ до 18 ГГц»: the loss band said once when it is the VSWR band
    vswr_part, _, loss_part = text.partition("; потери ")
    tail = re.search(r" до [\d,]+ ГГц$", vswr_part)
    if tail and loss_part.endswith(tail[0]) and "; " not in loss_part:
        text = f"{vswr_part}; потери {loss_part.removesuffix(tail[0])}"
    formula = "·F" in text or "√F" in text
    return Cell(text, note="· F в ГГц" if formula else "")


def item_rows(item: MeasurementInstrument, rf: RfDetails, projection: PublicPassport,
              norm: Norm | None) -> tuple[tuple[tuple[str, Cell], ...], ...]:
    spec = projection.spec
    resource = rf.mating_resource or (spec.mating_resource if spec else None)
    impedance = projection.impedance_warning or projection.impedance
    model = item.article.strip() or article_of(item) or item.doc_designation.strip()
    band = projection.measurement.band if projection.measurement else None
    return (
        (("Тип", _cell(kind_of(item, rf))), ("Модель / артикул", _cell(model))),
        (("Заводской №", _cell(item.serial_number)), ("Изготовитель", _cell(projection.manufacturer))),
        (("Разъёмы", _cell(projection.connectors)), ("Волновое сопротивление", _cell(impedance))),
        (("Ресурс", _cell(matings_word(resource) if resource else "")),
         ("Рабочая температура", _cell(spec.temperature_line if spec else "", "не указана"))),
        (("Норма", norm_cell(norm, band)),),
    )


def _three(value: float) -> str:
    """«1,195», «0,075», «1,230»: the conclusion's figures with three decimals, as the bench and the label quote them."""
    return f"{value:.3f}".replace(".", ",").replace("-", "−")


def _two(value: float | None) -> str:
    """The norm at a band edge to two decimals, half up (1,1 + 0,008·1 = 1,108 → «1,11»)."""
    if value is None:
        return "—"
    return str(Decimal(repr(round(value, 9))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)).replace(".", ",")


def bands(measurement, norm: Norm | None, worst: Point | None):
    """The table «Результаты по полосам»: per cumulative band the maximum of each side and of the loss, and the norm at
    the band's upper edge. Returns (heads, rows, worst cell)."""
    from .instrument_passport import band_rows   # the label's and the old passport's own band maxima

    start, stop = measurement.band
    highs = [edge for edge in step_stops(stop) if edge > start]
    columns = list(band_rows(measurement))
    heads = tuple(column[0] for column in columns)
    rows = [("val", "КСВН, сторона 1 (S11)", tuple(column[1] for column in columns)),
            ("val", "КСВН, сторона 2 (S22)", tuple(column[2] for column in columns))]
    if norm is not None:
        rows.append(("norm", "Норма КСВН ≤", tuple(_two(norm.limit(high)) for high in highs)))
    rows.append(("gap", "Потери, дБ (худшее S21/S12)", tuple(column[3] for column in columns)))
    if norm is not None and norm.loss is not None and norm.loss.segments:
        rows.append(("norm", "Норма потерь, дБ ≤", tuple(_two(norm.loss.limit(high)) for high in highs)))
    cell = None
    if worst is not None:
        column = next((index for index, high in enumerate(highs) if worst.ghz <= high + STEP_TOLERANCE_GHZ), None)
        cell = (worst.side - 1, column) if column is not None else None
    return heads, tuple(rows), cell


def _nearest(points, ghz: float) -> float:
    return min(points, key=lambda point: abs(point[0] - ghz * 1e9))[1]


def worst_vswr(measurement, check: Assessment | None) -> Point:
    """The point the verdict rests on: the first excess above norm + U when it fails, else the worst measured value."""
    if check is not None and check.status == "fail":
        ghz, value = check.at_ghz, check.vswr
    elif check is not None and check.status in ("pass", "below_accuracy"):
        ghz, value = check.peak_ghz, check.peak
    else:
        ghz, value = max(((f / 1e9, v) for name in ("S11", "S22") for f, v in measurement.points(name)),
                         key=lambda point: point[1])
    side = 1 if _nearest(measurement.points("S11"), ghz) >= _nearest(measurement.points("S22"), ghz) else 2
    text = f"{_three(value)} на {ghz_text(ghz)} ГГц"
    if check is not None and check.status in ("pass", "fail", "below_accuracy") and check.limit:
        text += f" · норма {_three(check.limit)}"
    return Point(ghz, value, side, text)


def worst_loss(measurement, check: LossAssessment | None) -> Point | None:
    if check is not None and check.status == "fail":
        ghz, value = check.at_ghz, check.loss
    elif check is not None and check.status in ("pass", "below_accuracy"):
        ghz, value = check.peak_ghz, check.peak
    else:
        points = [(f / 1e9, loss_db(v)) for f, v in transfer_points(measurement)]
        if not points:
            return None
        ghz, value = max(points, key=lambda point: point[1])
    if not math.isfinite(value):
        return Point(ghz, value, 0, f"∞ дБ на {ghz_text(ghz)} ГГц")
    text = f"{_three(value)} дБ на {ghz_text(ghz)} ГГц"
    if check is not None and check.status in ("pass", "fail", "below_accuracy") and check.limit:
        text += f" · норма {_three(check.limit)} дБ"
    return Point(ghz, value, 0, text)


def _vswr_fact(point: Point, check: Assessment | None) -> Fact:
    failed = check is not None and check.status == "fail"
    caption = f"{'КСВН вне нормы' if failed else 'Худший КСВН'} (сторона {point.side})"
    unit = f"на {ghz_text(point.ghz)} ГГц"
    if check is None or check.status not in ("pass", "fail", "below_accuracy"):
        return Fact(caption, _three(point.value), unit, ("норма не назначена",) if check is None or check.status == "none"
                    else ("нет точек замера в полосе нормы",))
    refs = [f"норма там ≤ **{_three(check.limit)}**"]
    if check.status == "below_accuracy":
        refs.append("ниже точности ВАЦ — не оценивается")
    elif check.uncertainty:
        refs.append(f"с U ВАЦ ±{_three(check.uncertainty)}: ≤ **{_three(check.limit + check.uncertainty)}**")
    return Fact(caption, _three(point.value), unit, tuple(refs))


def _loss_fact(point: Point | None, check: LossAssessment | None) -> Fact | None:
    if point is None:
        return None
    failed = check is not None and check.status == "fail"
    caption = f"{'Потери вне нормы' if failed else 'Худшие потери'} (S21/S12)"
    value = _three(point.value) if math.isfinite(point.value) else "∞"
    unit = f"дБ на {ghz_text(point.ghz)} ГГц"
    if check is None or check.status not in ("pass", "fail", "below_accuracy"):
        return Fact(caption, value, unit, ("норма потерь не назначена" if check is None or check.status == "none"
                                           else check.short,))
    refs = [f"норма там ≤ **{_three(check.limit)} дБ**"]
    if check.status == "below_accuracy":
        refs.append("ниже точности ВАЦ — не оценивается")
    elif point.value <= check.limit:
        refs.append(f"запас {_three(check.limit - point.value)} дБ")
    elif check.uncertainty_db is not None:
        refs.append(f"с U ВАЦ ±{_num(check.uncertainty_db, 3)} дБ: ≤ **{_three(check.limit + check.uncertainty_db)} дБ**")
    else:
        refs.append(f"сверх нормы {_three(point.value - check.limit)} дБ")
    return Fact(caption, value, unit, tuple(refs))


def next_parts(control: ControlDue | None) -> tuple[tuple[str, bool], ...]:
    """«Следующий контроль: до 04.12.2027 или на 100-м сочленении — что раньше» — the round counter value of
    `MatingRepository.control_limit`; «через N сочленений» only when the counter was not read."""
    if control is None:
        return ()
    if control.overdue:
        reason = control.reason
        return ((reason[0].upper() + reason[1:], True),)
    if control.threshold is not None:
        matings = f"на {control.threshold}-м сочленении"
    else:
        left = RECHECK_MATINGS if control.matings_left is None else control.matings_left
        matings = f"через {matings_word(left)}"
    if control.due_on is None:
        return (("Следующий контроль: ", False), (matings, True))
    return (("Следующий контроль: ", False), (f"до {control.due_on:%d.%m.%Y}", True), (" или ", False), (matings, True),
            (" — что раньше", False))


def verdict(projection: PublicPassport, vswr: Point, loss: Point | None, matings_now: int | None) -> Verdict:
    usage, measured = projection.usage, projection.measurement
    code = verdict_of(usage) if usage is not None else "not_judged"
    start, stop = measured.band
    if usage is not None and usage.concession is not None:
        stamp, use = "ДОПУЩЕН", f"применять до {number(usage.concession.fmax_ghz)} ГГц"
    elif usage is not None and usage.limit_ghz and code in ("pass", "fail"):
        stamp, use = "ГОДЕН", f"применять до {number(usage.limit_ghz)} ГГц"
    elif code == "fail":
        stamp, use = "НЕ ГОДЕН", "не соответствует норме"
    else:
        stamp, use = "НЕ ОЦЕНИВАЕТСЯ", (usage.range_line.lower() if usage is not None else "норма не назначена")
    spread = usage.vswr_spread if usage is not None else None
    repeat = (Fact("Повторяемость подключения", spread_text(spread), "", ("разброс КСВН по", "повторным подключениям"))
              if spread is not None else Fact("Повторяемость подключения", "—", "", ("одно подключение",)))
    facts = tuple(fact for fact in (_vswr_fact(vswr, projection.norm_check), _loss_fact(loss, projection.loss_check),
                                    repeat) if fact is not None)
    return Verdict(stamp, use, f"полоса замера {number(start)}–{number(stop)} ГГц", facts, next_parts(projection.control),
                   f"сейчас {matings_word(matings_now)}" if matings_now is not None else "")


_ACM = re.compile(r"\bACM[\w-]*\d[\w-]*", re.I)


def _calibrated_at(measurement: Characterization) -> str:
    """«04.12.2026, 10:08» from the bench record «calibration=<ISO>» or the header «… at <ISO>», shop time."""
    for comment in measurement.comments:
        match = re.search(r"(?:calibration=| at )(\d{4}-\d{2}-\d{2}T[0-9:.+Z-]{5,32})", comment)
        if match is None:
            continue
        try:
            moment = datetime.fromisoformat(match[1].replace("Z", "+00:00"))
        except ValueError:
            continue
        moment = moment.astimezone(SHOP_TZ) if moment.tzinfo else moment
        return f"{moment:%d.%m.%Y, %H:%M}"
    return ""


def _acm_serial(measurement: Characterization) -> str:
    for comment in measurement.comments:
        match = (re.search(r"ACM serial=([A-Za-z0-9-]{1,32})", comment)
                 or re.match(r"^Planar S\d{3,8} [A-Za-z0-9-]{1,32}, cal АКМ ACM\d{3,8} ([A-Za-z0-9-]{1,32}) at ", comment)
                 or re.fullmatch(r"Калибровка: АКМ №([A-Za-z0-9-]{1,32})", comment))
        if match:
            return match[1]
    return ""


_CHECK_ID = re.compile(r"(?:^|;\s*)check=([0-9a-fA-F-]{32,36})(?:;|$)")
_PROFILE_IF = re.compile(r"ПЧ (\d+(?:[.,]\d+)?) Гц")
_PROFILE_POWER = re.compile(r"(?<![\w.,])([-−]?\d+(?:[.,]\d+)?) дБм")


def calibration_check_id(measurement: Characterization | None) -> str:
    """The calibration journal row a bench file was measured under: «…; calibration=<ISO>; check=<id>; …» (15.1)."""
    for comment in measurement.comments if measurement is not None else ():
        if match := _CHECK_ID.search(comment):
            return match[1]
    return ""


def _profile_number(pattern: re.Pattern, text: str) -> float | None:
    match = pattern.search(text or "")
    return float(match[1].replace(",", ".").replace("−", "-")) if match else None


def _sweep(measurement: Characterization, calibration_profile: str = "") -> str:
    """«1601 точка · ПЧ 1 кГц · −5 дБм»: the points of the file; the IF bandwidth from the file header, else from the
    calibration journal row the file names (its profile «…, ПЧ 1000 Гц, -5 дБм» — the session profile cannot change
    after the calibration without a new one); the power only from that row. Nothing found — not printed."""
    count = len(measurement.points("S11"))
    parts = [f"{count} {_plural(count, 'точка', 'точки', 'точек')}"]
    header = vna_header("\n".join("! " + comment for comment in measurement.comments).encode())
    bandwidth = header.get("if_bandwidth_hz") or _profile_number(_PROFILE_IF, calibration_profile)
    if bandwidth:
        parts.append(f"ПЧ {number(bandwidth / 1000)} кГц" if bandwidth >= 1000 else f"ПЧ {number(bandwidth)} Гц")
    power = _profile_number(_PROFILE_POWER, calibration_profile)
    if power is not None:
        parts.append(f"{number(power).replace('-', '−')} дБм")
    return " · ".join(parts)


def _uncertainty_text(projection: PublicPassport) -> str:
    """«0,015·КСВН² до 10 ГГц; 0,020·КСВН² выше 10 ГГц» — the rule this measurement was judged by."""
    u = projection.uncertainty
    if u is None:
        return ""
    parts, low = [], None
    for top, value in u.steps:
        rule = (f"±{_num(value)} при КСВН {_num(u.at_vswr)}" if u.at_vswr
                else f"{value / 100:.3f}".replace(".", ",") + "·КСВН²")
        parts.append(f"{rule} " + (f"до {ghz_text(top)} ГГц" if low is None else f"выше {ghz_text(low)} ГГц"))
        low = top
    return "; ".join(parts)


def condition_rows(measurement: Characterization, projection: PublicPassport, registry=(), calibration_profile: str = ""):
    from .instrument_norms import resolve_vna

    model, vna = resolve_vna((projection.measurement.instrument, *measurement.comments, measurement.file_name), registry)
    title = next((entry["title"] for entry in norms_data()["vna"] if entry["model"] == model), "")
    name = title or projection.measurement.instrument.removeprefix("ВАЦ ").strip()
    vna_text = " · ".join(filter(None, (name, vna.inventory_number if vna is not None else "")))
    due = due_day(vna.verification_due) if vna is not None and vna.verification_due is not None else None
    serial = _acm_serial(measurement)
    acm = next((entry for entry in registry if serial and entry.serial_number == serial), None)
    if acm is not None:
        found = _ACM.search(f"{acm.name} {acm.doc_designation or ''}")
        kit = "АКМ " + (found[0] if found else f"№{serial}")
        calibration = f"{kit} · {acm.inventory_number}"
    else:
        calibration = projection.measurement.calibration
    rows = [
        (("ВАЦ", _cell(vna_text)), ("Поверка ВАЦ", _cell(f"до {due:%d.%m.%Y}" if due else "", "не указана"))),
        (("Калибровка", _cell(calibration, "не указана")), ("Время калибровки", _cell(_calibrated_at(measurement),
                                                                                     "не указано"))),
        (("Развёртка", Cell(_sweep(measurement, calibration_profile))), ("Температура воздуха", Cell("____ °C"))),
        (("Неопределённость U", _cell(_uncertainty_text(projection), "не указана")),),
    ]
    if method := split_method_line(projection):
        rows.append((("Способ", Cell(method)),))
    return tuple(rows)


def sheet(item: MeasurementInstrument, rf: RfDetails, measurement: Characterization | None, projection: PublicPassport,
          *, generated: datetime, card_url: str = "", registry=(), matings_now: int | None = None,
          calibration_profile: str = "") -> Sheet:
    if measurement is None and not vna_controlled(item, rf):
        # Анализатор, штангенциркуль, мультиметр: не лист контроля перехода, а карточка с поверкой (QUALITY-10).
        return card_sheet(item, rf, generated=generated, card_url=card_url)
    norm = projection.norm_check.norm if projection.norm_check else norm_for(item.name, item.doc_designation or "", rf)
    day = measurement.measured_on if measurement else generated.date()
    common = dict(number=f"Паспорт {item.inventory_number}", dated=f"от {day:%d.%m.%Y}",
                  document_id=document_id(item.inventory_number, day), title=title_of(item, rf),
                  method=norms_data()["method"]["code"], item_rows=item_rows(item, rf, projection, norm),
                  generated=f"Fraxis ERP {generated:%d.%m.%Y %H:%M}", card_url=card_url)
    if measurement is None or projection.measurement is None:
        return Sheet(measured=False, **common)
    vswr = worst_vswr(measurement, projection.norm_check)
    loss = worst_loss(measurement, projection.loss_check)
    heads, rows, cell = bands(measurement, norm, vswr)
    start, stop = measurement.band
    count = len(measurement.points("S11"))
    return Sheet(measured=True, band_heads=heads, band_rows=rows, worst_cell=cell,
                 sweep_note=f"{number(start)}–{number(stop)} ГГц · {count} {_plural(count, 'точка', 'точки', 'точек')}",
                 condition_rows=condition_rows(measurement, projection, registry, calibration_profile),
                 verdict=verdict(projection, vswr, loss, matings_now), worst_vswr=vswr, worst_loss=loss,
                 signer=short_person(measurement.operator), signed_on=f"{measurement.measured_on:%d.%m.%Y}", **common)


# ---- drawing -------------------------------------------------------------------------------------------------------


class _SheetPdf(FraxisPdf):
    def footer(self) -> None:   # the sheet draws its own footer line
        return


def _fit(pdf: FraxisPdf, text: str, style: str, size: float, width: float, smallest: float) -> float:
    pdf.set_font(FONT, style, size)
    while size > smallest and pdf.get_string_width(text) > width:
        size = round(size - 0.2, 1)
        pdf.set_font(FONT, style, size)
    return size


def _spaced(pdf: FraxisPdf, x: float, y: float, text: str, size: float, spacing: float, color=(51, 51, 51)) -> float:
    """Small capitals heading; returns its width."""
    pdf.set_font(FONT, "B", size)
    pdf.set_text_color(*color)
    pdf.set_char_spacing(spacing)
    pdf.text(x, y, text.upper())
    width = pdf.get_string_width(text.upper())
    pdf.set_char_spacing(0)
    return width


def _heading(pdf: FraxisPdf, y: float, title: str, note: str = "") -> float:
    """«ИЗДЕЛИЕ» left, a small note right; returns the y under it."""
    _spaced(pdf, LEFT, y + 3.4, title, 7.8, 0.55)
    if note:
        pdf.set_font(FONT, size=7)
        pdf.set_text_color(*SOFT)
        pdf.text(LEFT + WIDTH - pdf.get_string_width(note), y + 3.4, note)
    return y + 5.0


def _value(pdf: FraxisPdf, x: float, y: float, width: float, height: float, cell: Cell, size: float = 8.6) -> None:
    pad = 1.5
    if cell.missing:
        _fit(pdf, cell.text, "", size, width - 2 * pad, 6)
        pdf.set_text_color(*SOFT)
        pdf.text(x + pad, y + height / 2 + 1.1, cell.text)
        return
    note = (" " + cell.note) if cell.note else ""
    pdf.set_font(FONT, "B", size)
    current = size
    while current > 6 and pdf.get_string_width(cell.text) + (pdf.get_string_width(note) * 0.95 if note else 0) > width - 2 * pad:
        current = round(current - 0.2, 1)
        pdf.set_font(FONT, "B", current)
    pdf.set_text_color(*INK)
    pdf.text(x + pad, y + height / 2 + 1.1, cell.text)
    if note:
        shift = pdf.get_string_width(cell.text)
        pdf.set_font(FONT, size=current)
        pdf.set_text_color(*SOFT)
        pdf.text(x + pad + shift, y + height / 2 + 1.1, note)


def _fields(pdf: FraxisPdf, y: float, rows) -> float:
    widths = [WIDTH * part for part in WIDTHS]
    pdf.set_line_width(0.21)
    for row in rows:
        x = LEFT
        spans = [(widths[0], widths[1]), (widths[2], widths[3])] if len(row) == 2 else [(widths[0], sum(widths[1:]))]
        for (label, cell), (label_w, value_w) in zip(row, spans):
            pdf.set_draw_color(*RULE)
            pdf.set_fill_color(*LABEL_FILL)
            pdf.rect(x, y, label_w, ROW, style="DF")
            pdf.rect(x + label_w, y, value_w, ROW, style="D")
            size = _fit(pdf, label, "", 7.8, label_w - 3, 6)
            pdf.set_font(FONT, size=size)
            pdf.set_text_color(*MUTED)
            pdf.text(x + 1.5, y + ROW / 2 + 1.05, label)
            _value(pdf, x + label_w, y, value_w, ROW, cell)
            x += label_w + value_w
        y += ROW
    return y


def _header(pdf: FraxisPdf, data: Sheet) -> float:
    logo_w = 35.2
    pdf.image(str(LOGO), x=LEFT + 3.5, y=TOP + 1.6, w=logo_w)
    lines = (f"{COMPANY} · {REQUISITES[0].split(' · ')[0]}", REQUISITES[1],
             f"{REQUISITES[2].split(' · ')[0]} · {REQUISITES[3]}")
    pdf.set_font(FONT, size=6.8)
    pdf.set_text_color(*MUTED)
    y = TOP + 1.6 + logo_w * 376 / 1542 + 2.6
    for line in lines:
        y += 3.2
        pdf.text(LEFT, y, line)
    qr_size = 22.0
    right = LEFT + WIDTH
    if data.card_url:
        pdf.image(png_qr(data.card_url), x=right - qr_size, y=TOP, w=qr_size, h=qr_size, link=data.card_url)
        caption = f"карточка {data.number.removeprefix('Паспорт ').removeprefix('Карточка ')}"
        pdf.set_font(FONT, size=6)
        pdf.set_text_color(*SOFT)
        pdf.text(right - qr_size / 2 - pdf.get_string_width(caption) / 2, TOP + qr_size + 2.2, caption)
        right -= qr_size + 5
    size = _fit(pdf, data.number, "B", 22, right - (LEFT + 95), 12)
    pdf.set_text_color(*INK)
    pdf.text(right - pdf.get_string_width(data.number), TOP + 3 + size * 0.3528 * 0.9, data.number)
    pdf.set_font(FONT, size=9)
    pdf.set_text_color(*MUTED)
    pdf.text(right - pdf.get_string_width(data.dated), TOP + 3 + size * 0.3528 + 3.8, data.dated)
    bottom = max(y, TOP + (qr_size + 3 if data.card_url else 15)) + 2.4
    pdf.set_draw_color(*INK)
    pdf.set_line_width(0.53)
    pdf.line(LEFT, bottom, LEFT + WIDTH, bottom)
    return bottom


def _title(pdf: FraxisPdf, y: float, data: Sheet) -> float:
    stamp = "НЕ ЯВЛЯЕТСЯ ПОВЕРКОЙ"
    pdf.set_font(FONT, "B", 7.6)
    pdf.set_char_spacing(0.3)
    box_w = pdf.get_string_width(stamp) + 4.4
    pdf.set_char_spacing(0)
    _fit(pdf, data.title, "B", 13, WIDTH - box_w - 4, 8)
    pdf.set_text_color(*INK)
    pdf.text(LEFT, y + 5.6, data.title)
    lead, code = "Контроль технических характеристик · методика ", data.method
    pdf.set_font(FONT, size=8.4)
    pdf.set_text_color(*MUTED)
    pdf.text(LEFT, y + 10.6, lead)
    shift = pdf.get_string_width(lead)
    pdf.set_font(FONT, "B", 8.4)
    pdf.set_text_color(*INK)
    pdf.text(LEFT + shift, y + 10.6, code)
    box_x, box_y, box_h = LEFT + WIDTH - box_w, y + 5.6, 5.6
    pdf.set_draw_color(*INK)
    pdf.set_line_width(0.35)
    pdf.rect(box_x, box_y, box_w, box_h)
    _spaced(pdf, box_x + 2.2, box_y + 3.9, stamp, 7.6, 0.3, INK)
    return y + 12.2


def _bands(pdf: FraxisPdf, y: float, data: Sheet) -> float:
    first = WIDTH * 0.30
    count = len(data.band_heads)
    other = (WIDTH - first) / max(count, 1)
    pdf.set_line_width(0.21)

    def row(cells, *, fill=None, style="", color=INK, label_color=None, size=8.6, top_rule=False):
        nonlocal y
        x = LEFT
        for index, text in enumerate(cells):
            width = first if index == 0 else other
            pdf.set_draw_color(*RULE)
            if fill:
                pdf.set_fill_color(*fill)
            pdf.rect(x, y, width, ROW, style="DF" if fill else "D")
            current = _fit(pdf, text, style, size, width - 3, 6)
            pdf.set_font(FONT, style, current)
            pdf.set_text_color(*(label_color or color) if index == 0 else color)
            tx = x + 1.5 if index == 0 else x + width - 1.5 - pdf.get_string_width(text)
            pdf.text(tx, y + ROW / 2 + 1.1, text)
            x += width
        if top_rule:
            pdf.set_draw_color(*INK)
            pdf.set_line_width(0.35)
            pdf.line(LEFT, y, LEFT + WIDTH, y)
            pdf.set_line_width(0.21)
        y += ROW

    row(("Полоса, ГГц", *data.band_heads), fill=HEAD_FILL, style="B", size=7.8)
    for kind, label, cells in data.band_rows:
        if kind == "norm":
            row((label, *cells), fill=STRIPE_FILL, color=SOFT)
        else:
            row((label, *cells), style="B", top_rule=kind == "gap")
    if data.worst_cell is not None:
        index, column = data.worst_cell
        pdf.set_draw_color(*INK)
        pdf.set_line_width(0.35)
        top = y - ROW * len(data.band_rows) + ROW * index
        pdf.rect(LEFT + first + other * column + 0.25, top + 0.25, other - 0.5, ROW - 0.5)
        pdf.set_line_width(0.21)
    return y


def _legend(pdf: FraxisPdf, y: float) -> float:
    pdf.set_font(FONT, size=7.4)
    x = LEFT
    items = (("КСВН S11, сторона 1", SIDE_1, None), ("КСВН S22, сторона 2", SIDE_2, (1.6, 0.8)),
             ("потери, худшее из S21/S12", LOSS, None), ("норма", NORM, (1.0, 0.6)), ("вне нормы", None, None))
    for text, color, dash in items:
        middle = y + 1.6
        if color is None:
            _zone_swatch(pdf, x, middle - 1.3, 7.0, 2.6)
        else:
            pdf.set_draw_color(*color)
            pdf.set_line_width(0.55 if color != NORM else 0.42)
            if dash:
                pdf.set_dash_pattern(dash=dash[0], gap=dash[1])
            pdf.line(x, middle, x + 7.0, middle)
            pdf.set_dash_pattern()
        pdf.set_text_color(*MUTED)
        pdf.text(x + 8.4, middle + 1.0, text)
        x += 8.4 + pdf.get_string_width(text) + 4.0
    return y + 4.2


def _zone_swatch(pdf: FraxisPdf, x: float, y: float, w: float, h: float) -> None:
    pdf.set_fill_color(*ZONE_FILL)
    pdf.set_draw_color(242, 184, 184)
    pdf.set_line_width(0.21)
    pdf.rect(x, y, w, h, style="DF")
    pdf.set_draw_color(*ZONE_HATCH)
    pdf.set_line_width(0.3)
    with pdf.rect_clip(x, y, w, h):
        step = 0.9
        offset = -h
        while offset < w:
            pdf.line(x + offset, y + h, x + offset + h, y)
            offset += step


def _halo_text(pdf: FraxisPdf, x: float, y: float, text: str, color=INK, style="B", size=7.0) -> None:
    """Text with a white outline, readable over the grid, the hatch and the curves."""
    pdf.set_font(FONT, style, size)
    with pdf.local_context(text_mode="STROKE", draw_color=(255, 255, 255), line_width=0.9):
        pdf.text(x, y, text)
    pdf.set_text_color(*color)
    pdf.text(x, y, text)


class _Panel:
    def __init__(self, left: float, top: float, width: float, height: float, scale, stop: float):
        self.left, self.top, self.width, self.height, self.scale, self.stop = left, top, width, height, scale, stop

    def x(self, ghz: float) -> float:
        return self.left + min(max(ghz, 0.0), self.stop) / self.stop * self.width

    def y(self, value: float) -> float:
        lo, hi = self.scale.minimum, self.scale.maximum
        return self.top + (hi - min(hi, max(lo, value))) / (hi - lo) * self.height

    def inside(self, value: float) -> bool:
        return self.scale.minimum <= value <= self.scale.maximum


def _grid(pdf: FraxisPdf, panel: _Panel, title: str) -> None:
    pdf.set_line_width(0.21)
    pdf.set_font(FONT, size=6.8)
    for value in panel.scale.ticks:
        y = panel.y(value)
        pdf.set_draw_color(*(AXIS_LINE if abs(value - panel.scale.minimum) < 1e-9 else GRID_LINE))
        pdf.line(panel.left, y, panel.left + panel.width, y)
        label = panel.scale.label(value)
        pdf.set_text_color(*SOFT)
        pdf.text(panel.left - 1.2 - pdf.get_string_width(label), y + 0.9, label)
    for edge in (0.0, *panel.scale.band_edges, panel.stop):
        pdf.set_draw_color(*(AXIS_LINE if edge in (0.0, panel.stop) else GRID_LINE))
        pdf.line(panel.x(edge), panel.top, panel.x(edge), panel.top + panel.height)
    pdf.set_font(FONT, "B", 7.0)
    pdf.set_text_color(*INK)
    middle = panel.top + panel.height / 2
    with pdf.rotation(90, LEFT + 2.6, middle):
        pdf.text(LEFT + 2.6 - pdf.get_string_width(title) / 2, middle, title)


def _zone(pdf: FraxisPdf, panel: _Panel, limit, above: bool) -> None:
    """Out of the norm: from the norm line to the panel's far edge, light red and hatched at 45°."""
    if not limit:
        return
    edge = panel.top if above else panel.top + panel.height
    outline = [(panel.x(f), panel.y(v)) for f, v in limit if f <= panel.stop + 1e-9]
    if len(outline) < 2:
        return
    polygon = [(outline[0][0], edge), *outline, (outline[-1][0], edge)]
    pdf.set_fill_color(*ZONE_FILL)
    pdf.polygon(polygon, style="F")
    xs = [point[0] for point in outline]

    def boundary(x: float) -> float | None:
        if x < xs[0] or x > xs[-1]:
            return None
        for (x0, y0), (x1, y1) in zip(outline, outline[1:]):
            if x0 <= x <= x1:
                return y0 if x1 == x0 else y0 + (y1 - y0) * (x - x0) / (x1 - x0)
        return None

    pdf.set_draw_color(*ZONE_HATCH)
    pdf.set_line_width(0.28)
    step, sample = 1.3, 0.25
    with pdf.rect_clip(panel.left, panel.top, panel.width, panel.height):
        offset = -panel.height
        while offset < panel.width:
            run = None
            t = 0.0
            while t <= panel.height + 1e-9:
                x, y = panel.left + offset + t, panel.top + panel.height - t
                line = boundary(x)
                inside = line is not None and (y <= line if above else y >= line)
                if inside and run is None:
                    run = (x, y)
                if (not inside or t + sample > panel.height) and run is not None:
                    pdf.line(run[0], run[1], x, y)
                    run = None
                t += sample
            offset += step


def _norm_line(pdf: FraxisPdf, panel: _Panel, limit) -> None:
    if not limit:
        return
    pdf.set_draw_color(*NORM)
    pdf.set_line_width(0.42)
    pdf.set_dash_pattern(dash=1.6, gap=0.95)
    pdf.polyline([(panel.x(f), panel.y(v)) for f, v in limit if f <= panel.stop + 1e-9])
    pdf.set_dash_pattern()


def _curve(pdf: FraxisPdf, panel: _Panel, points, color, dash=None) -> bool:
    """Draws one series; True when some value lies beyond the scale (drawn on its edge)."""
    from .instrument_passport import _envelope

    visible = [(f, v) for f, v in points if f <= panel.stop * 1e9 + 0.5]
    outside = any(not panel.inside(v) for f, v in visible)
    path = [(panel.x(f / 1e9), panel.y(v if math.isfinite(v) else (panel.scale.minimum if v < 0 else panel.scale.maximum)))
            for f, v in _envelope(visible, panel.stop)]
    if len(path) < 2:
        return outside
    pdf.set_draw_color(*color)
    pdf.set_line_width(0.5)
    if dash:
        pdf.set_dash_pattern(dash=dash[0], gap=dash[1])
    pdf.polyline(path)
    pdf.set_dash_pattern()
    return outside


def _limit_label(pdf: FraxisPdf, panel: _Panel, limit, text: str, *, at_end: bool, prefer_above: bool) -> None:
    if not limit or not text:
        return
    pdf.set_font(FONT, size=6.8)
    width = pdf.get_string_width(text)
    if at_end:
        ghz, value = limit[-1]
        x = panel.x(ghz) - width - 1.2
        anchor = panel.y(value)
    else:
        ghz, value = limit[len(limit) // 2]
        x = panel.x(ghz) - width / 2
        anchor = panel.y(value)
    room_above, room_below = anchor - panel.top, panel.top + panel.height - anchor
    y = anchor - 1.6 if (prefer_above and room_above > 4) or room_below < 5 else anchor + 4.0
    _halo_text(pdf, max(panel.left + 1, x), y, text, NORM_TEXT, "", 6.8)


def _callout(pdf: FraxisPdf, panel: _Panel, point: Point, value: float, color, *, up: bool) -> None:
    if point is None or not math.isfinite(value):
        return
    px, py = panel.x(point.ghz), panel.y(value)
    pdf.set_font(FONT, "B", 7.0)
    width = pdf.get_string_width(point.text)
    left_side = px - panel.left > width + 10
    ty = (max(panel.top + 3.2, py - 6.5) if up and py - panel.top > 7 else min(panel.top + panel.height - 1.5, py + 8.5)) \
        if up else (min(panel.top + panel.height - 1.5, py + 8.5) if panel.top + panel.height - py > 10 else max(panel.top + 3.2, py - 6.5))
    tx = px - 7 - width if left_side else px + 7
    end_x = tx + width + 0.6 if left_side else tx - 0.6
    pdf.set_draw_color(*INK)
    pdf.set_line_width(0.25)
    pdf.line(px + (-1.1 if left_side else 1.1), py + (-1.1 if ty < py else 1.1), end_x, ty - 1.0)
    pdf.set_fill_color(255, 255, 255)
    pdf.set_draw_color(*color)
    pdf.set_line_width(0.45)
    pdf.circle(px, py, 1.1, style="DF")
    _halo_text(pdf, tx, ty, point.text)


def _charts(pdf: FraxisPdf, y: float, height: float, data: Sheet, measurement, norm: Norm | None) -> float:
    from .instrument_passport import chart_scale, curves

    y = _legend(pdf, y)
    left = LEFT + 15.0
    width = WIDTH - 15.0 - 1.5
    gap, axis = 4.5, 4.6
    panel_h = (height - 4.2 - gap - axis) / 2
    vswr_scale = chart_scale(measurement, True, norm)
    loss_scale = chart_scale(measurement, False, norm)
    stop = vswr_scale.stop_ghz
    top = _Panel(left, y, width, panel_h, vswr_scale, stop)
    bottom = _Panel(left, y + panel_h + gap, width, panel_h, loss_scale, stop)
    _zone(pdf, top, vswr_scale.limit, above=True)
    _zone(pdf, bottom, loss_scale.limit, above=False)
    _grid(pdf, top, "КСВН")
    _grid(pdf, bottom, "Потери, дБ")
    _norm_line(pdf, top, vswr_scale.limit)
    _norm_line(pdf, bottom, loss_scale.limit)
    side_1, side_2 = curves(measurement, True)
    outside = _curve(pdf, top, side_2, SIDE_2, (2.4, 0.9))
    outside |= _curve(pdf, top, side_1, SIDE_1)
    (transfer,) = curves(measurement, False)
    loss_points = tuple((f, 20 * math.log10(v) if v > 0 else -math.inf) for f, v in transfer)
    outside |= _curve(pdf, bottom, loss_points, LOSS)
    label = vswr_scale.limit_label.replace("норма ≤ ", "норма ")
    _limit_label(pdf, top, vswr_scale.limit, label, at_end=True, prefer_above=True)
    loss_label = loss_scale.limit_label.replace("норма потерь ≤ ", "норма ").removesuffix(" дБ")
    _limit_label(pdf, bottom, loss_scale.limit, loss_label, at_end=False, prefer_above=False)
    if data.worst_vswr is not None:
        _callout(pdf, top, data.worst_vswr, data.worst_vswr.value, SIDE_1 if data.worst_vswr.side == 1 else SIDE_2, up=True)
    if data.worst_loss is not None:
        _callout(pdf, bottom, data.worst_loss, -data.worst_loss.value, LOSS, up=False)
    base = bottom.top + bottom.height
    pdf.set_font(FONT, size=6.8)
    pdf.set_text_color(51, 51, 51)
    for edge in (0.0, *vswr_scale.band_edges, stop):
        text = f"{number(round(edge, 2))} ГГц" if edge == stop else number(round(edge, 2))
        x = bottom.x(edge) - (pdf.get_string_width(text) if edge == stop else pdf.get_string_width(text) / 2)
        pdf.text(x, base + 3.4, text)
    if outside:
        note = "значения вне шкалы показаны на её границе"
        pdf.set_font(FONT, size=6.4)
        pdf.set_text_color(*SOFT)
        pdf.text(LEFT + WIDTH / 2 - pdf.get_string_width(note) / 2, base + 3.4, note)
    return base + axis


def _markdown_text(pdf: FraxisPdf, x: float, y: float, text: str, size: float) -> None:
    for index, part in enumerate(text.split("**")):
        pdf.set_font(FONT, "B" if index % 2 else "", size)
        pdf.set_text_color(*INK)
        pdf.text(x, y, part)
        x += pdf.get_string_width(part)


VERDICT_H = 23.5
NEXT_H = 6.0


def _verdict(pdf: FraxisPdf, y: float, verdict: Verdict) -> float:
    stamp_w = 46.0
    pdf.set_fill_color(*INK)
    pdf.rect(LEFT, y, stamp_w, VERDICT_H, style="F")
    size, spacing = 25.0, 0.9
    pdf.set_font(FONT, "B", size)
    while size > 9 and pdf.get_string_width(verdict.stamp) + spacing * len(verdict.stamp) > stamp_w - 4:
        size, spacing = size - 0.5, max(0.3, spacing - 0.03)
        pdf.set_font(FONT, "B", size)
    stamp_width = pdf.get_string_width(verdict.stamp) + spacing * (len(verdict.stamp) - 1)
    pdf.set_char_spacing(spacing)
    pdf.set_text_color(255, 255, 255)
    pdf.text(LEFT + (stamp_w - stamp_width) / 2, y + 4 + size * 0.3528 * 0.72, verdict.stamp)
    pdf.set_char_spacing(0)
    use = verdict.use
    _fit(pdf, use, "B", 9.5, stamp_w - 3, 6.5)
    pdf.text(LEFT + (stamp_w - pdf.get_string_width(use)) / 2, y + 16.0, use)
    _fit(pdf, verdict.band, "", 7, stamp_w - 3, 5.5)
    pdf.set_text_color(230, 230, 230)
    pdf.text(LEFT + (stamp_w - pdf.get_string_width(verdict.band)) / 2, y + 20.0, verdict.band)
    facts_w = (WIDTH - stamp_w) / 3
    for index, fact in enumerate(verdict.facts[:3]):
        x = LEFT + stamp_w + index * facts_w
        if index:
            pdf.set_draw_color(*RULE)
            pdf.set_line_width(0.21)
            pdf.line(x, y, x, y + VERDICT_H)
        pad = 2.4
        pdf.set_font(FONT, size=7.2)
        pdf.set_text_color(*SOFT)
        pdf.text(x + pad, y + 3.9, fact.caption)
        pdf.set_font(FONT, "B", 13)
        pdf.set_text_color(*INK)
        pdf.text(x + pad, y + 10.0, fact.value)
        if fact.unit:
            shift = pdf.get_string_width(fact.value) + 1.4
            pdf.set_font(FONT, size=8)
            pdf.text(x + pad + shift, y + 10.0, fact.unit)
        for line_no, ref in enumerate(fact.refs[:2]):
            _markdown_text(pdf, x + pad, y + 14.6 + line_no * 3.7, ref, 7.6)
    ny = y + VERDICT_H
    pdf.set_fill_color(*LABEL_FILL)
    pdf.set_draw_color(*RULE)
    pdf.set_line_width(0.21)
    pdf.rect(LEFT, ny, WIDTH, NEXT_H, style="DF")
    x = LEFT + 2.4
    for text, bold in verdict.next_parts:
        pdf.set_font(FONT, "B" if bold else "", 8.6)
        pdf.set_text_color(*INK)
        pdf.text(x, ny + 4.1, text)
        x += pdf.get_string_width(text)
    if verdict.now:
        pdf.set_font(FONT, size=7.6)
        pdf.set_text_color(*SOFT)
        pdf.text(LEFT + WIDTH - 2.4 - pdf.get_string_width(verdict.now), ny + 4.1, verdict.now)
    pdf.set_draw_color(*INK)
    pdf.set_line_width(0.42)
    pdf.rect(LEFT, y, WIDTH, VERDICT_H + NEXT_H)
    return ny + NEXT_H


SIGN_H = 14.5


def _signature(pdf: FraxisPdf, y: float, data: Sheet) -> float:
    _spaced(pdf, LEFT, y + 3.2, "Контролёр ОТК", 7.8, 0.45)
    width = (WIDTH - 8) / 2
    columns = (width - 26 - 22 - 6, 26.0, 22.0)
    values = (data.signer, "", data.signed_on)
    captions = ("фамилия, инициалы", "подпись", "дата")
    x = LEFT
    line_y = y + 11.0
    for column, value, caption in zip(columns, values, captions):
        pdf.set_draw_color(*INK)
        pdf.set_line_width(0.21)
        pdf.line(x, line_y, x + column, line_y)
        if value:
            size = _fit(pdf, value, "B", 8.8, column - 1.2, 6.5)
            pdf.set_font(FONT, "B", size)
            pdf.set_text_color(*INK)
            pdf.text(x + 0.6, line_y - 1.2, value)
        pdf.set_font(FONT, size=6.4)
        pdf.set_text_color(*FAINT)
        pdf.text(x + (column - pdf.get_string_width(caption)) / 2, line_y + 2.6, caption)
        x += column + 3
    return y + SIGN_H


def _footer(pdf: FraxisPdf, data: Sheet) -> None:
    y = 297 - 6 - 4.4
    pdf.set_draw_color(*RULE)
    pdf.set_line_width(0.21)
    pdf.line(LEFT, y, LEFT + WIDTH, y)
    pdf.set_font(FONT, size=6.6)
    pdf.set_text_color(*FAINT)
    left = f"{data.document_id} · {data.generated}"
    pdf.text(LEFT, y + 3.2, left)
    page = "Стр. 1 из 1"
    pdf.text(LEFT + WIDTH - pdf.get_string_width(page), y + 3.2, page)
    if data.card_url:
        shown = unquote(re.sub(r"^https?://", "", data.card_url))
        low, high = LEFT + pdf.get_string_width(left) + 4, LEFT + WIDTH - pdf.get_string_width(page) - 4
        _fit(pdf, shown, "", 6.6, high - low, 4.5)
        start = low + (high - low - pdf.get_string_width(shown)) / 2
        pdf.set_xy(start, y + 0.8)
        pdf.cell(pdf.get_string_width(shown), 3.2, shown, link=data.card_url)


def _card(pdf: FraxisPdf, y: float, data: Sheet) -> bytes:
    """Карточка записи реестра (`card_sheet`): наименование, сведения, поверка или аттестация, заключение словами."""
    _fit(pdf, data.title, "B", 13, WIDTH, 8)
    pdf.set_text_color(*INK)
    pdf.text(LEFT, y + 6.8, data.title)
    pdf.set_font(FONT, size=8.4)
    pdf.set_text_color(*MUTED)
    pdf.text(LEFT, y + 11.8, "Сведения из реестра средств измерений и оборудования ERP")
    y = _heading(pdf, y + 14.4, "Сведения")
    y = _fields(pdf, y, data.item_rows)
    if data.verification_rows:
        y = _heading(pdf, y + 2.4, data.verification_title)
        y = _fields(pdf, y, data.verification_rows)
    y = _heading(pdf, y + 2.4, "Заключение")
    _fit(pdf, data.conclusion, "B", 14, WIDTH, 9)
    pdf.set_text_color(*INK)
    pdf.text(LEFT, y + 7, data.conclusion)
    _footer(pdf, data)
    return bytes(pdf.output())


def render(data: Sheet, measurement: Characterization | None, norm: Norm | None, *, created: datetime | None = None) -> bytes:
    pdf = _SheetPdf(form="", created=created)
    pdf.set_auto_page_break(False)
    pdf.set_title(f"{data.number} — {data.title}")
    y = _header(pdf, data)
    if data.card:
        return _card(pdf, y, data)
    y = _title(pdf, y + 1.2, data)
    y = _heading(pdf, y + 1.6, "Изделие")
    y = _fields(pdf, y, data.item_rows)
    if not data.measured or measurement is None:
        y = _heading(pdf, y + 4, "Заключение")
        pdf.set_font(FONT, "B", 14)
        pdf.set_text_color(*INK)
        pdf.text(LEFT, y + 7, "Замер не проведён")
        _footer(pdf, data)
        return bytes(pdf.output())
    y = _heading(pdf, y + 2.4, "Результаты по полосам", "максимум в полосе; норма — на верхней границе полосы")
    y = _bands(pdf, y, data)
    footer_top = 297 - 6 - 4.4
    fixed = (5.0 + ROW * len(data.condition_rows) + 2.4) + (5.0 + VERDICT_H + NEXT_H + 2.4) + (SIGN_H + 2.0)
    charts_h = footer_top - (y + 2.4 + 5.0) - fixed - 1.0
    y = _heading(pdf, y + 2.4, "Графики", data.sweep_note)
    y = _charts(pdf, y, charts_h, data, measurement, norm)
    y = _heading(pdf, y + 2.4, "Условия измерений")
    y = _fields(pdf, y, data.condition_rows)
    y = _heading(pdf, y + 2.4, "Заключение")
    y = _verdict(pdf, y, data.verdict)
    _signature(pdf, y + 2.4, data)
    _footer(pdf, data)
    return bytes(pdf.output())
