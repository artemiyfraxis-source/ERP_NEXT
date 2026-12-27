"""Замеры КСВН коаксиальных сборок по серийному номеру изделия (ОТК).

ОТК меряет каждую сборку на ВАЦ и прикладывает выгрузку прибора. ERP хранит каждый замер: какое изделие (серийный
номер задания), каким СИ (поверка не истекла), в какой полосе, наибольший КСВН в полосе и его частоту, норму из ЭТК
снимком на момент замера, вердикт, кто мерил и когда, сам файл (до 6 МиБ, 0234) и полные именованные трассы.
Для графика трассы прореживаются до 500 точек с сохранением пиков. Годно — когда все требуемые концы
измерены во всей полосе и укладываются в норму; S21/S12 сохраняются как справочные данные. Без нормы
полный замер оценивает контролёр с указанием причины. Изделие можно перемерить: действует последняя попытка;
повторная запись того же файла или серверного источника возвращает прежнюю попытку.
Изделие с последним замером «не годно» при приёмке коробки ОТК уходит в брак первым (SqlAlchemySerialRepository.assign_qc).
"""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from enum import Enum
from hashlib import sha256
import json
import math
from typing import TYPE_CHECKING, Any, Callable, Mapping, Protocol, Sequence
from uuid import UUID, uuid4

from app.shared.events import AuditEvent, OutboxMessage
from app.shared.identity import Actor

from .domain import ProductionValidationError
from .instrument_norms import spread_text, uncertainty_for, vna_model, vswr_resolvable, vswr_spread
from .traceability import InstrumentKind, SerialStatus, otk_accepted_status
from .vna_dsp import BAND_EDGE_HZ, inside_band, linear_grid, same_frequency
from .vna_files import VnaTrace, VswrPoint, parse_vna_traces, vna_header
from .vna_profiles import stand_limit_note, stand_note_of

if TYPE_CHECKING:
    from .quality import QualityUnitOfWork

VSWR_FILE_LIMIT = 6 * 1024 * 1024  # 0234: как ARTIFACT_LIMIT сеанса ВАЦ
TRACE_LIMIT = 500
NORM_LIMIT = 20_000  # символов JSON снимка нормы
_MHZ = Decimal("0.001")
_VSWR = Decimal("0.0001")


class VswrVerdict(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    # «На границе допуска» — только у замеров до 04.12.2026 (владелец: «убрать понятие на границе»): новые замеры решает
    # один замер по СТО ФРАК-002-2026 п. 13.3 (≤ норма + U — годно); старые строки читаются и решаются как прежде.
    BORDER = "border"
    # «Ждёт подтверждения ОТК» — «годно» через переход без подтверждённых данных до решения контролёра (`outcome`,
    # `readiness`); только вычисляется, в базе не хранится (ck_production_vswr_verdict).
    HELD = "held"


VERDICT_NAMES = {VswrVerdict.PASS: "Годно", VswrVerdict.FAIL: "Не годно", VswrVerdict.BORDER: "На границе допуска",
                 VswrVerdict.HELD: "Ждёт подтверждения ОТК"}

# СТО ФРАК-002-2026 п. 11.1, 11.5 (РЭ ч. 1 п. 3.3.3; РЭ ч. 2, табл. 73): калибровка, пересчитанная на другую сетку
# («К?» — интерполяция, «К!» — экстраполяция), замер без коррекции («Нет», коррекция выключена) и сглаживание трассы
# искажают КСВН — такой замер не принимается.
INTERPOLATED_CALIBRATION = {"C?": "К?", "RC?": "К?", "C!": "К!", "RC!": "К!"}


def capture_refusal(settings: Mapping[str, Any] | None) -> str:
    """Почему замер с этими настройками ВАЦ не принимается; "" — принимается (или настройки не прочитаны)."""
    if not isinstance(settings, Mapping):
        return ""
    raw_status = str(settings.get("correction_status") or "")
    if raw_status == "NONE" or settings.get("correction_enabled") is False:
        return ("нет калибровки (коррекция выключена или статус «Нет»): замер без коррекции не отражает изделие — "
                "откалибруйте ВАЦ на полосе замера и повторите")
    status = INTERPOLATED_CALIBRATION.get(raw_status)
    if status == "К?":
        return ("калибровка интерполирована («К?»): сетка замера не совпадает с сеткой калибровки — "
                "откалибруйте ВАЦ на полосе и точках замера и повторите")
    if status == "К!":
        return ("калибровка экстраполирована («К!»): полоса замера шире калиброванной — "
                "откалибруйте ВАЦ на полосе замера и повторите")
    if settings.get("smoothing_enabled") is True:
        return "включено сглаживание трассы: оно занижает пики КСВН — выключите сглаживание и повторите замер"
    return ""


@dataclass(frozen=True)
class VswrTrace:
    name: str
    quantity: str
    points: int
    trace: tuple[tuple[float, float], ...]
    # Full-resolution evidence is stored separately and is not loaded for lists/passports.
    samples: tuple[VswrPoint, ...] = field(default=(), repr=False, compare=False)
    complex_samples: tuple[tuple[float, float, float], ...] = field(default=(), repr=False, compare=False)


@dataclass(frozen=True)
class VswrFile:
    end: str
    file_name: str
    file_meta: dict = field(default_factory=dict)
    content: bytes = field(default=b"", repr=False, compare=False)


class LossVerdict(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    UNDEFINED = "undefined"


@dataclass(frozen=True)
class LossResult:
    peak_db: Decimal | None = None
    peak_mhz: Decimal | None = None
    norm_db: Decimal | None = None
    verdict: LossVerdict = LossVerdict.UNDEFINED


def loss_result(traces: Sequence[VnaTrace], limit: Decimal | None, low: Decimal, high: Decimal) -> LossResult:
    """Затухание сборки в полосе замера: наибольшие вносимые потери −20·lg|S| по S21 и S12 (худшее) на полном
    разрешении файла против нормы `limit` (её считает слой workflows по комплектующим — `coax_vswr.measured_loss_norm`).
    Нет S21 / S12 — пусто; нормы нет — undefined."""
    points = [(frequency, -20 * math.log10(value)) for trace in traces if trace.name.endswith(("S21", "S12"))
              for frequency, value in trace.points
              if value > 0 and inside_band(frequency, float(low) * 1e6, float(high) * 1e6)]
    if not points:
        return LossResult()
    frequency, value = max(points, key=lambda point: point[1])
    peak = Decimal(str(value)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
    mhz = min(max(Decimal(str(frequency / 1e6)).quantize(_MHZ, rounding=ROUND_HALF_UP), low), high)
    if limit is None or limit <= 0:
        return LossResult(peak, mhz)
    limit = Decimal(str(limit)).quantize(Decimal("0.001"))
    return LossResult(peak, mhz, limit, LossVerdict.PASS if peak <= limit else LossVerdict.FAIL)


@dataclass(frozen=True)
class VswrMeasurement:
    id: UUID
    serial_id: UUID
    attempt: int
    instrument_id: UUID
    band_from_mhz: Decimal
    band_to_mhz: Decimal
    max_vswr: Decimal
    max_vswr_mhz: Decimal
    norm: dict
    norm_vswr_max: Decimal | None
    verdict: VswrVerdict
    verdict_manual: bool
    verdict_reason: str
    inspector_id: UUID
    inspector_name: str
    measured_at: datetime
    file_name: str
    points: int
    file_meta: dict = field(default_factory=dict)  # шапка выгрузки: start_hz, stop_hz, points, if_bandwidth_hz
    trace: tuple[tuple[float, float], ...] = field(default=(), repr=False)  # (МГц, КСВН)
    serial_number: str = ""
    evidence_key: str | None = None
    port_mapping: dict[str, str] | None = None
    required_ends: tuple[str, ...] = ()
    end_results: tuple[dict, ...] = ()
    complete: bool | None = None  # None identifies historical attempts, never re-evaluated.
    traces: tuple[VswrTrace, ...] = ()
    files: tuple[VswrFile, ...] = ()
    uncertainty: Decimal | None = None   # U ВАЦ на частоте максимума; None — погрешность ВАЦ неизвестна
    repeat_of: UUID | None = None        # замер «на границе», который этот замер повторяет
    repeat_set: tuple[dict, ...] = ()    # у замера, решившего повтор: все подключения повтора и их максимумы
    # Затухание сборки (0226, владелец 01.12.2026: «так же по затуханию»): наибольшие вносимые потери по S21 / S12 в
    # полосе нормы, норма по комплектующим и своё решение; `verdict` остаётся решением по КСВН.
    loss_peak_db: Decimal | None = None
    loss_peak_mhz: Decimal | None = None
    loss_norm_db: Decimal | None = None
    loss_verdict: LossVerdict = field(default_factory=lambda: LossVerdict.UNDEFINED)
    # Причина повторного измерения (0258, СТО ФРАК-002 п. 12.4.1); None — первая попытка или не измерение.
    remeasure_reason: str | None = None
    # Сколько раз изделие забраковали коробкой ОТК до этого замера (журнал 0269) и переделывали ли его после замера. В
    # строке замера этого нет — отметки ставит каждое чтение (`infrastructure.box_marks`).
    box_rejects: int = field(default=0, compare=False)
    before_rework: bool = field(default=False, compare=False)

    @property
    def outcome(self) -> VswrVerdict:
        """Готовность изделия по замеру — худшее из КСВН и затухания: затухание выше нормы — брак; затухание без
        нормы не мешает. «Годно» через переход без подтверждённых данных — совещательное (`awaits_confirmation`):
        до подтверждения контролёра изделие не готово — «ждёт подтверждения ОТК» (`HELD`: ни паспорта, ни приёмки)."""
        if self.loss_verdict is LossVerdict.FAIL:
            return VswrVerdict.FAIL
        return VswrVerdict.HELD if awaits_confirmation(self) else self.verdict

    @property
    def incomplete(self) -> bool:
        """«Брак» по КСВН, хотя выше нормы он не найден: замер не покрыл полосу или конец (QUALITY-04)."""
        return is_incomplete(self.verdict.value, self.max_vswr, self.norm_vswr_max, manual=self.verdict_manual)


# СТО ФРАК-002 (#1151): a КБ measured through a simple adapter whose maker data are unconfirmed (plan «Требуется
# согласование метода») — the bench «Годно» is advisory: `file_meta[CONFIRMATION_KEY]` holds why, and only the ОТК
# controller's confirmation with a reason (`confirm_pass`) makes it a pass. Fail and «на границе» are unaffected.
CONFIRMATION_KEY = "confirmation_required"
CONFIRMATION_NAME = "Требует подтверждения контролёра"


HELD = VswrVerdict.HELD.value   # stored PASS waiting for the controller (`readiness`); never a stored verdict


def is_incomplete(verdict: str, max_vswr, norm_vswr_max, *, manual: bool) -> bool:
    """«Брак», который поставил не человек и который КСВН не доказывает: файл не покрыл полосу или конец. Нормы нет — правило само
    ставит «брак» только неполному замеру, полный судит контролёр (`manual`)."""
    return verdict == VswrVerdict.FAIL.value and not manual and (norm_vswr_max is None or max_vswr <= norm_vswr_max)


@dataclass(frozen=True)
class VswrOutcome:
    """Замер без трасс и файлов — для правила свидетеля КСВН (`qc_items.witness_of`) по всему заданию одним запросом
    (`VswrRepository.outcomes`): чей, какая попытка, когда, готовность (`readiness`), неполный ли; `box_rejects`,
    `before_rework` — как у `VswrMeasurement`."""
    serial_id: UUID
    attempt: int
    measured_at: datetime
    outcome: VswrVerdict
    incomplete: bool = False
    box_rejects: int = 0
    before_rework: bool = False


# Почему изделию нужен свой новый замер: мерили только до доработки (`VswrWitness.gap`, окно КБ, очередь ВАЦ).
AFTER_REWORK_GAP = "нужен новый замер после доработки"


def valid_now(measurement):
    """Замер, если он стоит за изделием сейчас: после которого изделие переделывали (по браку коробки или по изделию) —
    нет, нужен новый. Одно правило для приёмки коробки, карточки изделия, окна КБ, паспортов, реестра, стенда и очереди
    ВАЦ, решений контролёра по замеру."""
    return None if measurement is None or measurement.before_rework else measurement


REWORKED_SINCE = ("Замер {what} сделан до доработки изделия {number}: решать по нему нечего — перемерьте изделие и решите "
                  "по новому замеру")


def _still_standing(latest: "VswrMeasurement", serial, what: str) -> None:
    """Решение контролёра по замеру («Подтвердить», «Принять» / «Брак» на границе) — новая запись того же замера этой
    минутой: по замеру до доработки оно сделало бы его действующим."""
    if valid_now(latest) is None:
        raise ProductionValidationError(REWORKED_SINCE.format(
            what=what, number=serial.factory_number or serial.serial_number))
HELD_NAME = "Ждёт подтверждения контролёра"


def readiness(verdict: str, loss_verdict: str, manual: bool, file_meta: Mapping[str, Any] | None) -> str:
    """The one hold rule over the stored columns (row readers without the domain object — `latest_verdicts`, the
    passports register, the products registry): «fail» — loss above its norm; «held» — a pass by the rule that waits for
    the controller's confirmation (`CONFIRMATION_KEY`, not a manual verdict); otherwise the stored verdict."""
    if loss_verdict == LossVerdict.FAIL.value:
        return VswrVerdict.FAIL.value
    if verdict == VswrVerdict.PASS.value and not manual and bool((file_meta or {}).get(CONFIRMATION_KEY)):
        return HELD
    return verdict


def awaits_confirmation(measurement: "VswrMeasurement") -> bool:
    """A pass by the rule that still waits for the controller (not a manual verdict, not a failed loss)."""
    return readiness(measurement.verdict.value, measurement.loss_verdict.value, measurement.verdict_manual,
                     measurement.file_meta) == HELD


def verdict_name(measurement: "VswrMeasurement") -> str:
    return CONFIRMATION_NAME if awaits_confirmation(measurement) else VERDICT_NAMES[measurement.outcome]


class VswrRepository(Protocol):
    def lock_task(self, task_id: UUID) -> None: ...
    def by_evidence(self, serial_id: UUID, evidence_key: str) -> VswrMeasurement | None: ...
    def next_attempt(self, serial_id: UUID) -> int: ...
    def add(self, measurement: VswrMeasurement, content: bytes) -> None: ...
    def list_for_task(self, task_id: UUID) -> Sequence[VswrMeasurement]: ...
    def outcomes(self, *, task_id: UUID | None = None, serial_ids: Sequence[UUID] = ()) -> list["VswrOutcome"]: ...
    def list_for_serial(self, serial_id: UUID) -> Sequence[VswrMeasurement]: ...
    def latest_for_serial(self, serial_id: UUID) -> VswrMeasurement | None: ...
    def samples(self, measurement_id: UUID) -> Mapping[str, Sequence[VswrPoint]]: ...
    def file(self, measurement_id: UUID, end: str | None = None) -> tuple[str, bytes] | None: ...


# --- Чистые правила ------------------------------------------------------------------------------------------------


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value).strip().replace(",", "."))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def norm_limit(norm: Mapping[str, Any]) -> Decimal | None:
    """Наибольший допустимый КСВН из снимка нормы ЭТК; None — норма не задана (статус не «ok» или числа нет)."""
    status = str(norm.get("status") or "ok").strip().lower()
    if status != "ok":
        return None
    limit = _decimal(norm.get("vswrMax"))
    if limit is None or limit < 1:
        return None
    return limit.quantize(_VSWR, rounding=ROUND_HALF_UP)


def norm_band(norm: Mapping[str, Any]) -> tuple[Decimal, Decimal] | None:
    """Полоса нормы, МГц: `bandMhz` — [от, до] или {"from", "to"}."""
    band = norm.get("bandMhz")
    if isinstance(band, Mapping):
        low, high = _decimal(band.get("from")), _decimal(band.get("to"))
    elif isinstance(band, (list, tuple)) and len(band) == 2:
        low, high = _decimal(band[0]), _decimal(band[1])
    else:
        return None
    if low is None or high is None:
        return None
    return low, high


def _peak_value(value: float, limit: Decimal | None) -> Decimal:
    precise = Decimal(str(value))
    rounded = precise.quantize(_VSWR, rounding=ROUND_HALF_UP)
    # Keep the existing 4dp summary schema without rounding a real exceedance into a pass.
    # A 1e-12 tolerance only removes floating-point noise in the gamma conversion.
    if limit is not None and precise > limit + Decimal("1e-12") and rounded <= limit:
        return limit + _VSWR
    return rounded


CUSTOMER_SOURCE = "customer"


def customer_band(norm: Mapping[str, Any]) -> tuple[Decimal, Decimal] | None:
    """Полоса нормы заказчика (технолог задаёт её в ЭТК, владелец 23.10); норма по комплектующим — None."""
    return norm_band(norm) if norm.get("source") == CUSTOMER_SOURCE else None


# A КБ corrected for its stand adapters inside its own band only (the VNA bench, `workflows/vna_band_correction.py`): the file
# of the result keeps the points of the sweep inside that band and may end below an edge the grid has no point at (11 ГГц:
# 10 998,389 and 11 007,388 МГц). `capture_settings` of its record say so under this key — `band_mhz` it was cut to; `points`,
# `from_hz`, `to_hz` it holds — beside the start, the stop and the number of points of the sweep: judged again at any time, by
# whatever switch, the same file gives the same result.
ITEM_BAND = "item_band"


def item_band_of(file_meta: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    """What a record says of a file that keeps the points of the item's band only; None — the file is all there is. Only the
    server's own evidence can say it (`capture_verified`): the settings of an uploaded file are the client's."""
    meta = file_meta or {}
    settings = meta.get("capture_settings")
    held = settings.get(ITEM_BAND) if meta.get("capture_verified") is True and isinstance(settings, Mapping) else None
    return held if isinstance(held, Mapping) else None


def swept_frequencies(file_meta: Mapping[str, Any] | None) -> tuple[float, ...]:
    """The sweep such a file was cut from; () — the file is all there is."""
    if item_band_of(file_meta) is None:
        return ()
    settings = file_meta["capture_settings"]
    return linear_grid(settings["start_hz"], settings["stop_hz"], settings["points"])


def require_coverage(points: Sequence[VswrPoint], low: Decimal, high: Decimal, swept_hz: Sequence[float] = ()) -> None:
    """Проверка всей требуемой полосы, независимо от источника нормы или измерения.

    `swept_hz` — развёртка, из которой взят файл с поправкой только в полосе изделия (`swept_frequencies`): сетка стенда не
    обязана иметь точку на границе полосы. Полоса покрыта, когда её покрывает развёртка и каждая её точка внутри полосы есть
    в файле; ни пропуск, ни файл, который кончился раньше, не покрывают."""
    frequencies, low_hz, high_hz = [frequency for frequency, _vswr in points], float(low) * 1e6, float(high) * 1e6
    if swept_hz:
        kept, wanted = (sorted(f for f in values if inside_band(f, low_hz, high_hz)) for values in (frequencies, swept_hz))
        if len(kept) == len(wanted) and all(map(same_frequency, kept, wanted)):
            frequencies = swept_hz
    if not frequencies or min(frequencies) > low_hz + BAND_EDGE_HZ or max(frequencies) < high_hz - BAND_EDGE_HZ:
        raise ProductionValidationError(
            f"Файл замера не покрывает полосу нормы {_mhz_text(low)}…{_mhz_text(high)} МГц",
        )


def validate_band(low: Decimal, high: Decimal) -> tuple[Decimal, Decimal]:
    low, high = Decimal(low).quantize(_MHZ), Decimal(high).quantize(_MHZ)
    if not low.is_finite() or not high.is_finite() or low <= 0 or high > Decimal("1000000"):
        raise ProductionValidationError("Полоса замера КСВН — от 0 до 1 000 000 МГц")
    if low >= high:
        raise ProductionValidationError("Начало полосы замера должно быть меньше конца")
    return low, high


def peak_index(points: Sequence[VswrPoint], low_mhz: Decimal, high_mhz: Decimal) -> int:
    """Индекс наибольшего КСВН среди точек полосы (границы включены; при равенстве — меньшая частота)."""
    low_hz, high_hz = float(low_mhz) * 1e6, float(high_mhz) * 1e6
    best: int | None = None
    for index, (frequency, vswr) in enumerate(points):
        if inside_band(frequency, low_hz, high_hz) and (best is None or vswr > points[best][1]):
            best = index
    if best is None:
        raise ProductionValidationError(
            f"В файле нет точек в полосе {_mhz_text(low_mhz)}–{_mhz_text(high_mhz)} МГц — проверьте полосу или файл",
        )
    return best


def judged_points(points: Sequence[VswrPoint], low_mhz: Decimal, high_mhz: Decimal) -> list[VswrPoint]:
    """The points of a curve a record is judged by: inside its band, the edges included."""
    return [point for point in points if inside_band(point[0], float(low_mhz) * 1e6, float(high_mhz) * 1e6)]


def covered_band(curves: Sequence[Sequence[VswrPoint]], low_mhz: Decimal, high_mhz: Decimal) -> list[float]:
    """The part of the band these curves cover, МГц: an edge of it where they have a point at the edge or beyond it, else
    their first (last) point inside."""
    frequencies = [hz for points in curves for hz, _value in points]
    inside = [hz for points in curves for hz, _value in judged_points(points, low_mhz, high_mhz)]
    low, high = float(low_mhz), float(high_mhz)
    return [low if min(frequencies) <= low * 1e6 + BAND_EDGE_HZ else round(min(inside) / 1e6, 6),
            high if max(frequencies) >= high * 1e6 - BAND_EDGE_HZ else round(max(inside) / 1e6, 6)]


def downsample(points: Sequence[VswrPoint], limit: int = TRACE_LIMIT, keep: Sequence[int] = (),
               *, lowest: bool = False) -> list[VswrPoint]:
    """Не больше `limit` точек: из каждого отрезка — точка с наибольшим КСВН (огибающая пиков) и точки `keep`;
    `lowest` — с наименьшим значением (|S21|: огибающая наибольших потерь, паспорт берёт из неё пик затухания)."""
    if len(points) <= limit:
        return list(points)
    chosen = {index for index in keep if 0 <= index < len(points)}
    buckets = limit - len(chosen)
    total = len(points)
    for bucket in range(buckets):
        start, end = bucket * total // buckets, (bucket + 1) * total // buckets
        if start < end:
            pick = min if lowest else max
            chosen.add(pick(range(start, end), key=lambda index: points[index][1]))
    return [points[index] for index in sorted(chosen)]


def decide_verdict(
    max_vswr: Decimal, limit: Decimal | None, manual: VswrVerdict | None, reason: str,
) -> tuple[VswrVerdict, bool, str]:
    """(вердикт, поставлен вручную, причина): по норме — сам; без нормы — только рукой контролёра с причиной."""
    reason = str(reason or "").strip()
    if limit is not None:
        automatic = VswrVerdict.PASS if max_vswr <= limit else VswrVerdict.FAIL
        if manual is not None and manual is not automatic:
            raise ProductionValidationError(
                f"Норма КСВН {_vswr_text(limit)} задана — вердикт «{VERDICT_NAMES[automatic]}» ставится по замеру",
            )
        return automatic, False, reason
    if manual is None:
        raise ProductionValidationError("Норма КСВН в ЭТК не задана — поставьте вердикт вручную и укажите причину")
    if not reason:
        raise ProductionValidationError("Вердикт без нормы КСВН ставится с причиной — напишите, по чему решено")
    return manual, True, reason


def is_vna(instrument, rf_role: str = "unknown") -> bool:
    """СИ — векторный анализатор цепей (QUALITY-01, координатор 08.12.2026): решает роль ВЧ-карточки прибора
    (`rf_infrastructure.RfDetails.role`): «vna» — да; любая другая заданная роль (набор мер, нагрузка, переход, кабель)
    — нет, что бы ни стояло в названии. Роль не задана («unknown») — программа ВАЦ (`vna_app`) или модель из справочника
    ВАЦ (`instrument_norms.vna_model`). По словам в названии — никогда."""
    if getattr(instrument, "kind", None) is not None and instrument.kind is not InstrumentKind.MEASURING:
        return False
    if rf_role == "vna":
        return True
    if rf_role not in ("", "unknown"):
        return False
    return bool(getattr(instrument, "vna_app", "") or vna_model(f"{instrument.name} {instrument.doc_designation or ''}"))


def rf_role(uow, instrument_id: UUID) -> str:
    """Роль ВЧ-карточки прибора; карточки нет (или репозиторий без сессии — тестовый двойник) — «unknown»."""
    session = getattr(uow, "session", None)
    if session is None:
        return "unknown"
    from .rf_infrastructure import RfRepository

    return RfRepository(session).get(instrument_id).role or "unknown"


def vna_refusal(instrument) -> str:
    return (f"Замер КСВН — только векторным анализатором цепей (СТО ФРАК-002-2026): «{instrument.inventory_number} "
            f"{instrument.name}» — не ВАЦ. Выберите ВАЦ стенда; если это ВАЦ — задайте роль «ВАЦ» в ВЧ-карточке прибора "
            "или программу ВАЦ в карточке СИ")


def vna_uncertainty(instrument, mhz: Decimal, limit: Decimal) -> Decimal | None:
    """U КСВН ВАЦ (по модели прибора из справочника ВАЦ норм СИ) на частоте `mhz` для значения нормы `limit`
    (СТО ФРАК-002-2026 п. 13.3, `Uncertainty.for_value` — та же, что у паспорта СИ, уже округлена до 0,0001 половиной
    вверх, как хранится); модель неизвестна — None."""
    found = uncertainty_for(vna_model(f"{instrument.name} {instrument.doc_designation or ''}"))
    if found is None:
        return None
    return Decimal(str(found.for_value(float(mhz) / 1000, float(limit)))).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


CONTROLLER_DECISION_TEXT = "перемер тоже на границе допуска — решает контролёр ОТК: «Принять» или «Брак»"


AWAITING_CONTROLLER = "Перемер изделия тоже на границе допуска — ожидается решение контролёра («Принять» или «Брак»)"


def awaiting_controller(latest: VswrMeasurement | None) -> bool:
    """Legacy (before 04.12.2026): a re-measure stored again «на границе» waits for the controller (`border_decision`);
    no new measurement of the position closes the series meanwhile. A loss above its norm (0226) already makes the item «брак» — nothing to
    decide, «Принять» is never offered."""
    return (latest is not None and latest.verdict is VswrVerdict.BORDER and latest.repeat_of is not None
            and latest.loss_verdict is not LossVerdict.FAIL)


def point_uncertainty(instrument, points, peak: Decimal, mhz: Decimal, limit: Decimal,
                      extra: Decimal = Decimal("0")) -> tuple[Decimal | None, Decimal]:
    """СТО ФРАК-002-2026 ред. 3 п. 4.1, 13.3.1: every point is judged with the U of its own band (formula (1) up to
    10 ГГц, (2) above), for the norm value — as the СИ passport judges (`instrument_norms._decide`). The deciding point:
    the one that exceeds [Норма + U(f)] the most (брак, even when the peak sits in a coarser band within its own U);
    else the highest point within ±U(f) of the norm (the peak itself when it is above the norm); else the peak with its
    own U (годен). Its U with the peak in `decide_by_rule` gives that same verdict — a fail point lies under the peak,
    and a peak above the norm is within its own U. `extra` — a stand adapter left in the КБ (12.5.4), added at every point. → (U, its frequency, МГц)."""
    base = vna_uncertainty(instrument, mhz, limit)
    if base is None:
        return None, mhz
    allowance = base + extra
    fail = border = None
    for frequency, value in points:
        point_mhz = Decimal(str(frequency / 1e6)).quantize(_MHZ, rounding=ROUND_HALF_UP)
        u = vna_uncertainty(instrument, point_mhz, limit) + extra
        measured = Decimal(str(value)).quantize(_VSWR, rounding=ROUND_HALF_UP)   # as the peak (review #1116)
        if measured > limit + u:
            if fail is None or measured - limit - u > fail[0]:
                fail = (measured - limit - u, u, point_mhz)
        elif measured >= limit - u and (border is None or measured > border[0]):
            border = (measured, u, point_mhz)
    chosen = fail or border
    return (chosen[1], chosen[2]) if chosen else (allowance, mhz)


def repeat_spread(repeat_set) -> float | None:
    """Разброс повторных подключений сборки по набору повтора (`repeat_set`); None - меньше двух подключений."""
    return vswr_spread(entry["max_vswr"] for entry in repeat_set or ())


def decide_by_rule(
    peak: Decimal, mhz: Decimal, limit: Decimal, allowance: Decimal | None, previous: Sequence[VswrMeasurement],
    vna_allowance: Decimal | None = None,
) -> tuple[VswrVerdict, str, UUID | None, tuple[dict, ...]]:
    """Правило решения СТО ФРАК-002-2026 п. 13.3 для замера сборки (владелец 04.12.2026: «убрать понятие на границе»):
    решает один замер — наибольший КСВН ≤ норма + U — годно, выше — брак; ни «на границе», ни перемера, ни решения
    контролёра. U — у каждого замера своя, на частоте его максимума; ВАЦ без известной U — простая приёмка по норме.
    Замер после старой серии «на границе» (до 04.12.2026, без перемера) ссылается на неё (`repeat_of`, набор повтора —
    для разброса) и решает её тем же правилом.
    → (вердикт, причина, какой замер повторяем, набор повтора у решившего замера)."""
    # 13.3 п. 4 is about the VNA's own accuracy: an adapter's widening (`allowance` − `vna_allowance`) never turns the
    # U zone off — that would let a cancelling reflection pass by the norm alone.
    if allowance is not None and not vswr_resolvable(limit, vna_allowance if vna_allowance is not None else allowance):
        return ((VswrVerdict.PASS if peak <= limit else VswrVerdict.FAIL),
                f"Норма {_vswr_text(limit)} ниже точности ВАЦ (норма − 1 < 2U, U ±{_vswr_text(allowance)}) — "
                "решено прямым сравнением с нормой", None, ())
    if allowance is None:
        return (VswrVerdict.PASS if peak <= limit else VswrVerdict.FAIL), "", None, ()
    verdict = VswrVerdict.PASS if peak <= limit + allowance else VswrVerdict.FAIL
    reason = (f"КСВН {_vswr_text(peak)} выше нормы {_vswr_text(limit)} с погрешностью ВАЦ ±{_vswr_text(allowance)}"
              if verdict is VswrVerdict.FAIL else
              f"КСВН {_vswr_text(peak)} при норме {_vswr_text(limit)}, погрешность ВАЦ ±{_vswr_text(allowance)}"
              if peak > limit else "")
    origin = next((item for item in reversed(previous) if item.verdict is VswrVerdict.BORDER and item.repeat_of is None), None)
    if origin is None or any(item.repeat_of == origin.id for item in previous) or previous[-1] is not origin:
        return verdict, reason, None, ()
    # Старая серия «на границе» (до 04.12.2026): этот замер — её перемер; решение то же, по одному замеру.
    done = ({"attempt": origin.attempt, "max_vswr": float(origin.max_vswr), "max_vswr_mhz": float(origin.max_vswr_mhz),
             "uncertainty": float(origin.uncertainty)},) if origin.uncertainty is not None else ()
    current = {"attempt": None, "max_vswr": float(peak), "max_vswr_mhz": float(mhz), "uncertainty": float(allowance)}
    spread = f"разброс {spread_text(vswr_spread((float(origin.max_vswr), float(peak))))}"
    return verdict, f"Перемер: {reason or f'КСВН {_vswr_text(peak)} в норме'}, {spread}", origin.id, (*done, current)


def _mhz_text(value: Decimal) -> str:
    return format(value.normalize(), "f").replace(".", ",")


def _vswr_text(value: Decimal) -> str:
    return format(value.normalize(), "f").replace(".", ",")


# --- Сценарии ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class VswrFileInput:
    file_name: str
    content: bytes
    end: str | None = None
    capture_settings: dict | None = None
    capture_verified: bool = False
    evidence_id: UUID | None = None


@dataclass(frozen=True)
class RecordVswrCommand:
    task_id: UUID
    position: int  # порядковый номер изделия в задании: серийный номер «<ПЗ>-0001» — позиция 1
    instrument_id: UUID
    file_name: str
    content: bytes
    norm: Mapping[str, Any]
    actor: Actor
    now: datetime
    band_from_mhz: Decimal | None = None  # пусто — полоса из нормы (bandMhz)
    band_to_mhz: Decimal | None = None
    verdict: VswrVerdict | None = None  # ручной вердикт — только когда нормы нет
    reason: str = ""
    capture_settings: dict | None = None
    capture_verified: bool = False
    port_mapping: Mapping[str, str] | None = None
    # Set only by a workflow after resolving owned, completed server evidence (capture/session).
    evidence_id: UUID | None = None
    files: tuple[VswrFileInput, ...] = ()
    # False: this attempt starts a new decision even after an open «на границе» series — the VNA workplace sets it
    # when the series' calibration was replaced (a repeat must be made under one calibration, СТО п. 11.5, 12.4).
    continue_series: bool = True
    # СТО 12.5.3 (изм. 1): a stand adapter left in the КБ (no correction) widens U by its worst mismatch over the band —
    # a reflection that cancels the КБ's own cannot turn a fail into a pass. Added to the VNA U of every point.
    extra_uncertainty: Decimal = Decimal("0")
    extra_uncertainty_reason: str = ""
    # Норма затухания сборки, дБ, на верхней частоте полосы замера (0226) — по комплектующим или заказчика; считает
    # слой workflows (`coax_vswr.measured_loss_norm`); None — нормы нет, решение по затуханию undefined.
    loss_norm_db: Decimal | None = None
    # Why a pass by the rule is only advisory (`CONFIRMATION_KEY`); "" — an ordinary measurement.
    confirmation_required: str = ""
    # Owner 03.12.2026 (70К.26.20): the stand's top, МГц, when the norm band goes above it — the bench only (the VNA's
    # confirmed band, `vna_profiles.STAND_TOP_GHZ`). The band is judged up to it; the record keeps the note.
    stand_top_mhz: Decimal | None = None
    # СТО ФРАК-002 п. 12.4.1: the controller's reason for measuring the item again (`remeasure_reason`); required for every
    # attempt after the first that is not a legacy «на границе» series' re-measure.
    remeasure_reason: str = ""
    # Поздний замер (координатор 08.12.2026, п. 6 ревью #1289): изделие уже принято ОТК, а годного замера, которого
    # требует ЭТК, нет — (uow, serial, последняя попытка ОТК) → почему нет («» / None — покрыто). Задаёт слой workflows
    # (`otk_sample.late_vswr_gap`); None — после решения ОТК замер не записывается.
    vswr_gap: Callable[[Any, Any, Any], str | None] | None = None


def required_ends(norm: Mapping[str, Any]) -> tuple[str, ...]:
    explicit = norm.get("requiredEnds")
    if explicit is not None:
        if (not isinstance(explicit, (list, tuple)) or not explicit
                or any(end not in ("A", "B") for end in explicit) or len(set(explicit)) != len(explicit)):
            raise ProductionValidationError("В норме неверно указаны требуемые концы сборки")
        return tuple(explicit)
    ends = norm.get("ends") or ()
    found = tuple(end for end in ("A", "B") if any(
        isinstance(item, Mapping) and item.get("side") == end and item.get("article") for item in ends
    ))
    # Absence of topology is not evidence that only one connector needs measuring.
    return found or ("A", "B")


def _port_mapping(value: Mapping[str, str] | None) -> dict[str, str]:
    mapping = dict(value) if value is not None else {"1": "A", "2": "B"}
    if set(mapping) != {"1", "2"} or set(mapping.values()) != {"A", "B"}:
        raise ProductionValidationError("Укажите разные концы А и Б для портов 1 и 2")
    return mapping


def _evaluate(
    parsed: tuple[VnaTrace, ...], norm: dict, mapping: dict[str, str], low: Decimal, high: Decimal,
    command: RecordVswrCommand, end_traces: Mapping[str, str] | None = None, files: Sequence[VswrFile] = (),
) -> tuple[tuple[dict, ...], bool, VswrVerdict, bool, str, Decimal, Decimal, tuple[VswrTrace, ...]]:
    limit = norm_limit(norm)
    swept = {name: swept_frequencies(file.file_meta) for file in files for name in file.file_meta["trace_names"]}
    results = []
    peaks: dict[str, int] = {}
    for end in required_ends(norm):
        name = ((end_traces or {}).get(end) or ("S11" if mapping["1"] == end else "S22"))
        source = next((item for item in parsed if item.name == name), None)
        result = {"end": end, "trace_name": name, "verdict": "incomplete", "complete": False,
                  "max_vswr": None, "max_vswr_mhz": None, "reason": ""}
        label = "А" if end == "A" else "Б"
        if source is None:
            result["reason"] = f"Не измерен конец {label}"
            results.append(result)
            continue
        try:
            require_coverage(source.points, low, high, swept.get(name, ()))
            result["complete"] = True
        except ProductionValidationError:
            result["reason"] = f"Конец {label}: файл не покрывает полосу нормы целиком"
        try:
            peak = peak_index(source.points, low, high)
        except ProductionValidationError:
            result["complete"] = False
            result["reason"] = f"Конец {label}: нет точек в требуемой полосе"
            results.append(result)
            continue
        peaks[name] = peak
        frequency, value = source.points[peak]
        maximum = _peak_value(value, limit)
        mhz = min(max(Decimal(str(frequency / 1e6)).quantize(_MHZ, rounding=ROUND_HALF_UP), low), high)
        result.update(max_vswr=float(maximum), max_vswr_raw=value, max_vswr_mhz=float(mhz))
        if limit is not None and maximum > limit:
            result.update(verdict="fail", reason=f"Конец {label}: КСВН выше нормы")
        elif result["complete"]:
            if limit is not None:
                result["verdict"] = "pass"
            elif command.verdict is not None:
                result["verdict"] = command.verdict.value
        results.append(result)
    complete = all(item["complete"] for item in results)
    measured = [item for item in results if item["max_vswr"] is not None]
    if measured:
        worst = max(measured, key=lambda item: item["max_vswr"])
        maximum, mhz = Decimal(str(worst["max_vswr"])), Decimal(str(worst["max_vswr_mhz"]))
    else:
        # A measured, non-required end is still evidence, but cannot make the attempt pass.
        primary = next(item for item in parsed if item.name.endswith(("S11", "S22")))
        peak = peak_index(primary.points, low, high)
        peaks[primary.name] = peak
        frequency, value = primary.points[peak]
        maximum = Decimal(str(value)).quantize(_VSWR, rounding=ROUND_HALF_UP)
        mhz = min(max(Decimal(str(frequency / 1e6)).quantize(_MHZ), low), high)
    if complete:
        verdict, manual, reason = decide_verdict(maximum, limit, command.verdict, command.reason)
    else:
        verdict, manual = VswrVerdict.FAIL, False
        reason = "; ".join(item["reason"] for item in results if item["reason"])
        if command.verdict is VswrVerdict.PASS:
            raise ProductionValidationError("Неполный замер нельзя принять: " + reason)
    traces = tuple(VswrTrace(
        name=item.name, quantity="vswr" if item.name.endswith(("S11", "S22")) else "magnitude",
        points=len(item.points),
        trace=tuple((round(f / 1e6, 6), round(v, 4)) for f, v in downsample(
            item.points, keep=((peaks[item.name],) if item.name in peaks else ()),
            lowest=not item.name.endswith(("S11", "S22")),
        )), samples=item.points, complex_samples=item.complex_points,
    ) for item in sorted(parsed, key=lambda item: item.name))
    return tuple(results), complete, verdict, manual, reason, maximum, mhz, traces


def _norm_snapshot(norm: Mapping[str, Any]) -> dict:
    if not isinstance(norm, Mapping):
        raise ProductionValidationError("Норма КСВН передана не объектом")
    try:
        text = json.dumps(dict(norm), ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError) as error:
        raise ProductionValidationError("Норму КСВН не сохранить: в ней не JSON-значения") from error
    if len(text) > NORM_LIMIT:
        raise ProductionValidationError("Снимок нормы КСВН слишком большой")
    return json.loads(text)


def _prepare_files(
    command: RecordVswrCommand, mapping: dict[str, str],
) -> tuple[tuple[VnaTrace, ...], tuple[VswrFile, ...], list[dict], dict[str, str]]:
    if command.files and (command.content or command.file_name or command.capture_settings is not None
                          or command.capture_verified or command.evidence_id is not None):
        raise ProductionValidationError("Передайте либо один файл замера, либо список файлов по концам")
    inputs = command.files or (VswrFileInput(
        file_name=command.file_name, content=command.content, capture_settings=command.capture_settings,
        capture_verified=command.capture_verified, evidence_id=command.evidence_id,
    ),)
    if not 1 <= len(inputs) <= 2:
        raise ProductionValidationError("В одной попытке допускается не больше двух файлов")
    source_ids = [item.evidence_id for item in inputs if item.evidence_id is not None]
    if len(source_ids) != len(set(source_ids)):
        raise ProductionValidationError("Одно задание ВАЦ нельзя использовать как два замера разных концов")
    parsed, files, signature, end_traces = [], [], [], {}
    for item in inputs:
        content = bytes(item.content or b"")
        if not content:
            raise ProductionValidationError("Приложите файл замера ВАЦ")
        if len(content) > VSWR_FILE_LIMIT:
            raise ProductionValidationError("Файл замера больше 6 МБ")
        file_name = str(item.file_name or "").strip()[:255]
        if not file_name:
            raise ProductionValidationError("У файла замера нет имени")
        if item.end not in (None, "A", "B"):
            raise ProductionValidationError("Для файла укажите конец А или Б")
        traces = parse_vna_traces(content, file_name)
        if len(traces) > 1:
            if len(inputs) != 1:
                raise ProductionValidationError("Файл .s2p нельзя объединять с другим файлом в одной попытке")
            if item.end is not None:
                raise ProductionValidationError("Для .s2p задайте привязку портов, а не один конец")
            ends = ("A", "B")
        else:
            source = traces[0]
            if item.capture_verified and item.capture_settings and item.capture_settings.get("s_parameter") == "S22":
                source = VnaTrace("S22", source.points, source.complex_points)
            if command.files and item.end is None:
                raise ProductionValidationError("Для каждого однопортового файла укажите конец А или Б")
            end = item.end or mapping["1" if source.name == "S11" else "2"]
            name = f"{end}:{source.name}" if command.files else source.name
            if end in end_traces:
                raise ProductionValidationError(f"Для конца {'А' if end == 'A' else 'Б'} передано два файла")
            end_traces[end] = name
            traces = (VnaTrace(name, source.points, source.complex_points),)
            ends = (end,)
        if refusal := capture_refusal(item.capture_settings):
            raise ProductionValidationError("Замер не принят: " + refusal)
        file_meta = vna_header(content)
        if item.capture_settings is not None:
            file_meta.update(capture_settings=item.capture_settings, capture_verified=item.capture_verified)
        content_hash = sha256(content).hexdigest()
        if item.evidence_id is not None:
            file_meta.update(evidence_id=str(item.evidence_id), content_sha256=content_hash,
                             capture_verified=item.capture_verified)
        file_meta["trace_names"] = [trace.name for trace in traces]
        files.extend(VswrFile(end, file_name, dict(file_meta), content) for end in ends)
        signature.append({
            "assigned_end": item.end, "ends": list(ends), "trace_names": file_meta["trace_names"], "content_sha256": content_hash,
            "evidence_id": str(item.evidence_id) if item.evidence_id is not None else None,
            "capture_verified": item.capture_verified,
            "capture_settings": item.capture_settings if item.evidence_id is not None else None,
        })
        parsed.extend(traces)
    return tuple(parsed), tuple(sorted(files, key=lambda file: file.end)), sorted(signature, key=lambda entry: entry["ends"]), end_traces


# Замер и решение ОТК (координатор 08.12.2026, ревью #1289 п. 3, 6). Замер после ОКОНЧАТЕЛЬНОГО решения («Годен»,
# «Использовать как есть», коробка принята) не записывается: решение он не меняет и не переоткрывает (так проще и
# честнее: решение по изделию принято по тому замеру, что был). Одно исключение — поздний замер: изделие принято без
# годного замера, которого требует ЭТК (решение до 09.12.2026 или образец группы перемерен негодно), — ОТК закрывает
# пробел замером; запись помечена (`LATE_KEY`, журнал `late_measurement`), больше у изделия ничего не меняется. Брак
# без решения можно мерить: «как есть» требует годного замера («Сначала измерьте КСВН»).
LATE_KEY = "late_after_decision"
AFTER_DECISION = ("Изделие {number} уже решено ОТК ({what}) — замер после решения не записывается и решение не меняет. "
                  "Перемерить можно до решения")


def _measurable(uow, serial, command: "RecordVswrCommand") -> str:
    """Можно ли мерить изделие сейчас: "" — обычный замер; текст — поздний замер (почему нет покрытия); иначе отказ."""
    reviews = getattr(uow, "qc_reviews", None)
    history = list(reviews.for_serial(serial.id)) if reviews is not None else []
    review = max(history, key=lambda item: item.attempt, default=None)
    state = getattr(getattr(review, "state", None), "value", None)
    disposition = getattr(review, "disposition", None)
    use_as_is = disposition is not None and disposition.value == "Использовать как есть"
    accepted = otk_accepted_status(serial.status.value, serial.current_box_id is not None) or (
        serial.status is SerialStatus.IN_PROGRESS and (state == "accepted" or (state == "rejected" and use_as_is)))
    if serial.status is SerialStatus.IN_PROGRESS and not accepted:
        return ""
    if serial.status is SerialStatus.DEFECT and state == "rejected" and disposition is None:
        return ""   # брак ждёт решения — замер до решения («как есть» только по годному замеру)
    if accepted:
        gap = command.vswr_gap(uow, serial, review) if command.vswr_gap is not None else None
        if gap:
            return gap
        what = ("«Использовать как есть»" if use_as_is else "«Годен»" if state == "accepted"
                else f"«{serial.status.value}»")
        raise ProductionValidationError(AFTER_DECISION.format(number=serial.factory_number or serial.serial_number,
                                                              what=what))
    raise ProductionValidationError(
        f"Изделие {serial.serial_number} уже прошло ОТК («{serial.status.value}») — КСВН меряют до приёмки")


def record_vswr(
    command: RecordVswrCommand, uow: QualityUnitOfWork, *, manage_transaction: bool = True,
) -> VswrMeasurement:
    """Record an attempt; workflows may supply an entered UOW and own the single commit."""
    return _record_attempt(command, uow, manage_transaction=manage_transaction, dry_run=False)[0]


def preview_vswr(command: RecordVswrCommand, uow: QualityUnitOfWork) -> tuple[VswrMeasurement, bool]:
    """The same attempt as `record_vswr`, never committed («Замеры КСВН партии», 10.12.2026): files are parsed and judged
    BEFORE the unit of work is entered, the locked part is exactly the real write's, and leaving it without commit rolls
    back the row, the audit event and the outbox message. Returns the measurement and whether that file is already stored
    (`record_vswr` would return the stored one instead of writing)."""
    return _record_attempt(command, uow, manage_transaction=True, dry_run=True)


def _own_file_again(uow, serial_id: UUID, signature: Sequence[Mapping[str, Any]]) -> VswrMeasurement | None:
    """The record of the bench whose file, kept to the band of the item (`ITEM_BAND`), is uploaded by hand: it is that evidence
    already. By itself it would read as a sweep that ends too early, and a good item as «брак»."""
    if len(signature) != 1 or signature[0]["evidence_id"] is not None:
        return None
    return next((item for item in uow.vswr.list_for_serial(serial_id) if item_band_of(item.file_meta) is not None
                 and item.file_meta.get("content_sha256") == signature[0]["content_sha256"]), None)


def _record_attempt(
    command: RecordVswrCommand, uow: QualityUnitOfWork, *, manage_transaction: bool, dry_run: bool,
) -> tuple[VswrMeasurement, bool]:
    mapping = _port_mapping(command.port_mapping)
    parsed, files, signature, end_traces = _prepare_files(command, mapping)
    # Order and filenames do not change evidence identity; assignment to ends/ports does.
    identities = [{"end": entry["assigned_end"], "source": entry["evidence_id"] or entry["content_sha256"]} for entry in signature]
    evidence_key = sha256(json.dumps({"files": identities, "mapping": mapping}, sort_keys=True).encode()).hexdigest()
    with uow if manage_transaction else nullcontext(uow):
        # Serialize serial creation, duplicate lookup and attempt numbering on PostgreSQL.
        uow.vswr.lock_task(command.task_id)
        task = uow.production.get(command.task_id)
        if task is None:
            raise KeyError(f"Production task not found: {command.task_id}")
        if not 1 <= command.position <= task.quantity:
            raise ProductionValidationError(f"В задании {task.number} изделия с 1 по {task.quantity}")
        uow.serials.ensure_task(task.id, task.number, task.quantity)
        serial = uow.serials.by_position(task.id, command.position)
        if serial is None:
            raise KeyError(f"Serial not found: {task.number} #{command.position}")
        stored = uow.vswr.by_evidence(serial.id, evidence_key)
        existing = stored or _own_file_again(uow, serial.id, signature)
        if existing is not None:
            if existing.port_mapping != mapping or existing.instrument_id != command.instrument_id:
                raise ProductionValidationError("Этот файл уже сохранён с другой привязкой портов или СИ")
            if stored is not None and stored.file_meta.get("evidence_signature") != signature:
                raise ProductionValidationError("Сохранённое измерение этого источника содержит другие данные")
            return existing, True
        late = _measurable(uow, serial, command)
        # Старая серия «на границе» до доработки решения контролёра не ждёт (его не принять) — новый замер её закрывает.
        if awaiting_controller(valid_now(uow.vswr.latest_for_serial(serial.id))):
            raise ProductionValidationError(AWAITING_CONTROLLER)
        instrument = uow.instruments.get(command.instrument_id)
        if instrument is None:
            raise ProductionValidationError("Средство измерения не найдено")
        instrument.validate_for(command.now)
        if not is_vna(instrument, rf_role(uow, instrument.id)):
            raise ProductionValidationError(vna_refusal(instrument))   # QUALITY-01: не штангенциркуль, не мультиметр
        norm = _norm_snapshot(command.norm)
        # A specified norm band always wins; callers cannot shorten the acceptance band.
        band = norm_band(norm)
        if band is None:
            if command.band_from_mhz is None or command.band_to_mhz is None:
                raise ProductionValidationError("Укажите полосу замера: в норме ЭТК её нет")
            band = (command.band_from_mhz, command.band_to_mhz)
        low, high = validate_band(*band)
        norm_top, stand_note = high, ""
        if command.stand_top_mhz is not None:
            # The one narrowing of the norm band: the stand's top (03.12.2026), stated in the record and the passport.
            top = Decimal(str(command.stand_top_mhz)).quantize(Decimal("0.001"))
            if not low < top < high:
                raise ProductionValidationError("Предел стенда должен лежать внутри полосы нормы")
            high, stand_note = top, stand_limit_note(float(top))
        results, complete, verdict, manual, reason, max_vswr, max_mhz, traces = _evaluate(
            parsed, norm, mapping, low, high, command, end_traces, files,
        )
        limit = norm_limit(norm)
        allowance, allowance_mhz = None, None
        if limit is not None:
            judged = {item["trace_name"] for item in results}
            points = [point for trace in parsed if trace.name in judged for point in judged_points(trace.points, low, high)]
            allowance, allowance_mhz = point_uncertainty(instrument, points, max_vswr, max_mhz, limit,
                                                         command.extra_uncertainty)
        repeat_of, repeat_set = None, ()
        if complete and not manual and limit is not None:
            verdict, rule_reason, repeat_of, repeat_set = decide_by_rule(
                max_vswr, max_mhz, limit, allowance,
                [item for item in uow.vswr.list_for_serial(serial.id) if valid_now(item)] if command.continue_series else (),
                allowance - command.extra_uncertainty if allowance is not None else None)
            reason = "; ".join(filter(None, (rule_reason, reason)))   # e.g. a band not measured (изм. 1 к ред. 2)
        if stand_note and stand_note.lower() not in reason.lower():
            reason = "; ".join(filter(None, (reason, stand_note)))
        # Затухание — своё решение рядом с КСВН (0226); готовность изделия — худшее из двух (`outcome`).
        loss = loss_result(parsed, command.loss_norm_db, low, high)
        primary_name = next((item["trace_name"] for item in results if item["max_vswr"] == float(max_vswr)), None)
        primary = next(item for item in traces if item.name == primary_name) if primary_name else next(
            item for item in traces if item.name.endswith(("S11", "S22")))
        primary_file = next(file for file in files if primary.name in file.file_meta["trace_names"])
        file_name, content = primary_file.file_name, primary_file.content
        file_meta = {key: value for key, value in primary_file.file_meta.items() if key != "trace_names"}
        file_meta["evidence_signature"] = signature
        if len(traces) > 1 or primary.name != "S11":
            file_meta["summary_trace"] = primary.name
        if allowance is not None:
            file_meta["uncertainty_at_mhz"] = float(allowance_mhz)
        if command.extra_uncertainty:
            file_meta.update(uncertainty_extra=float(command.extra_uncertainty),
                             uncertainty_extra_reason=command.extra_uncertainty_reason)
        if any(entry["capture_verified"] for entry in signature) and not complete:
            file_meta["capture_warnings"] = [item["reason"] for item in results if not item["complete"]]
        if command.confirmation_required.strip():
            file_meta[CONFIRMATION_KEY] = command.confirmation_required.strip()
        if stand_note:
            file_meta.update(stand_top_mhz=float(high), norm_band_to_mhz=float(norm_top), stand_note=stand_note)
        if late:
            file_meta[LATE_KEY] = late
        attempt = uow.vswr.next_attempt(serial.id)
        # СТО ФРАК-002 п. 12.4.1 (0258): a re-measure is made only on the controller's decision and with its reason —
        # also when the verdict is set by hand (no norm). Exempt: a legacy «на границе» series' re-measure (`repeat_of`).
        # The controller's decision rows (`border_decision`, `confirm_pass`) never come here; the DB check exempts any
        # `verdict_manual` row — wider than this rule, never contradicting it.
        remeasure = remeasure_reason(command.remeasure_reason) if attempt > 1 else None
        if attempt > 1 and repeat_of is None and not remeasure:
            raise ProductionValidationError(REMEASURE_REQUIRED)
        measurement = VswrMeasurement(
            id=uuid4(), serial_id=serial.id, attempt=attempt,
            instrument_id=instrument.id, band_from_mhz=low, band_to_mhz=high,
            max_vswr=max_vswr, max_vswr_mhz=max_mhz, norm=norm, norm_vswr_max=limit,
            verdict=verdict, verdict_manual=manual, verdict_reason=reason,
            inspector_id=command.actor.id, inspector_name=command.actor.name,
            measured_at=command.now, file_name=file_name, points=primary.points,
            file_meta=file_meta, trace=primary.trace, serial_number=serial.serial_number,
            evidence_key=evidence_key, port_mapping=mapping, required_ends=required_ends(norm),
            end_results=results, complete=complete, traces=traces, files=files,
            uncertainty=allowance, repeat_of=repeat_of,
            repeat_set=tuple({**entry, "attempt": entry["attempt"] or attempt} for entry in repeat_set),
            loss_peak_db=loss.peak_db, loss_peak_mhz=loss.peak_mhz, loss_norm_db=loss.norm_db, loss_verdict=loss.verdict,
            remeasure_reason=remeasure,
        )
        uow.vswr.add(measurement, content)
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=serial.id, event_type="production.vswr_recorded",
            actor=command.actor, occurred_at=command.now, details={
                "serial_number": serial.serial_number, "attempt": measurement.attempt,
                "instrument": instrument.inventory_number,
                "band_mhz": [str(low), str(high)], "max_vswr": str(max_vswr), "max_vswr_mhz": str(max_mhz),
                "norm_vswr_max": str(limit) if limit is not None else None,
                "verdict": verdict.value, "manual": manual, "file_name": file_name,
                "uncertainty": str(allowance) if allowance is not None else None,
                "repeat_of": str(repeat_of) if repeat_of is not None else None,
                "loss_peak_db": str(loss.peak_db) if loss.peak_db is not None else None,
                "loss_norm_db": str(loss.norm_db) if loss.norm_db is not None else None,
                "loss_verdict": loss.verdict.value,
                "remeasure_reason": measurement.remeasure_reason,
                **({"late_measurement": late} if late else {}),
            },
        ))
        publish_passed(uow, measurement, task.id, command.position, command.actor, command.now)
        if manage_transaction and not dry_run:
            uow.commit()
        return measurement, False


# Годный окончательный замер (КСВН и затухание годны — затухание с нормой, решение не ждёт контролёра) → после коммита воркер очереди
# (`workflows/otk_passport_print.py`): автоматическая приёмка ОТК по замеру, если чек-лист больше ничего не ждёт, и
# паспорт на принтер ПК ОТК (владелец 02.12.2026: «паспорт должен так же печататься, как сегодня — после замера»).
VSWR_PASSED_TOPIC = "production.vswr_passed"


def publish_passed(uow, measurement: VswrMeasurement, task_id: UUID, position: int, actor: Actor, now: datetime) -> None:
    """В той же транзакции, что замер: годный замер — сообщение очереди; у UoW без очереди (тесты) — ничего."""
    outbox = getattr(uow, "outbox", None)
    # Затухание без нормы («не оценено») — не автоматом: такой замер решает контролёр. «Годно», ждущее подтверждения
    # контролёра (`awaits_confirmation`), — тоже: его `outcome` не PASS.
    if (outbox is None or measurement.outcome is not VswrVerdict.PASS or measurement.loss_verdict is not LossVerdict.PASS
            or not measurement.complete):
        return
    outbox.add(OutboxMessage(
        id=uuid4(), topic=VSWR_PASSED_TOPIC, idempotency_key=f"{VSWR_PASSED_TOPIC}:{measurement.id}", created_at=now,
        payload={"measurement_id": str(measurement.id), "serial_id": str(measurement.serial_id), "task_id": str(task_id),
                 "position": str(position), "actor_id": str(actor.id), "actor_name": actor.name,
                 "actor_department": actor.department}))


BORDER_DECISION_TEXT = {True: "принято", False: "брак"}


def border_decision(
    task_id: UUID, position: int, accept: bool, actor: Actor, now: datetime, uow: QualityUnitOfWork,
    expected_id: UUID | None = None,
) -> VswrMeasurement:
    """Решение контролёра по сборке «на границе» после перемера (владелец 01.12.2026): если и перемер на границе, ОТК
    решает сам — «Принять» или «Брак». Решение — новая попытка изделия с вердиктом рукой контролёра и причиной (то же,
    что вердикт без нормы): максимум, полоса, норма и выгрузка — последнего перемера; повтор закрыт (`repeat_set`),
    следующий замер начинает новую серию. Без перемера, не «на границе» или после приёмки — отказ. С 04.12.2026 новые
    замеры «на границе» не получают (решает один замер, СТО п. 13.3) — решение остаётся для старых открытых серий."""
    uow.vswr.lock_task(task_id)
    serial = uow.serials.by_position(task_id, position)
    if serial is None:
        raise KeyError(f"Serial not found: task {task_id} #{position}")
    if serial.status is not SerialStatus.IN_PROGRESS:
        raise ProductionValidationError(f"Изделие {serial.serial_number} уже прошло ОТК («{serial.status.value}»)")
    latest = uow.vswr.latest_for_serial(serial.id)
    if latest is None or latest.verdict is not VswrVerdict.BORDER or latest.repeat_of is None:
        raise ProductionValidationError("Решение контролёра — только когда и перемер «на границе»: сначала перемерьте изделие")
    _still_standing(latest, serial, "«на границе»")
    if expected_id is not None and latest.id != expected_id:
        raise ProductionValidationError("Замер изделия изменился — обновите экран и решите по последнему замеру")
    if accept and latest.loss_verdict is LossVerdict.FAIL:
        raise ProductionValidationError("Затухание выше нормы — изделие не годно, «Принять» нельзя")
    stored = uow.vswr.file(latest.id)
    if stored is None:
        raise KeyError(f"VSWR measurement not found: {latest.id}")
    repeats = [item for item in uow.vswr.list_for_serial(serial.id) if item.repeat_of == latest.repeat_of]
    done = tuple({"attempt": item.attempt, "max_vswr": float(item.max_vswr), "max_vswr_mhz": float(item.max_vswr_mhz),
                  "uncertainty": float(item.uncertainty) if item.uncertainty is not None else None} for item in repeats)
    limit = _vswr_text(latest.norm_vswr_max) if latest.norm_vswr_max is not None else "—"
    reason = (f"Решение контролёра: {BORDER_DECISION_TEXT[accept]} — перемер тоже на границе допуска "
              f"(КСВН {_vswr_text(latest.max_vswr)} на {_mhz_text(latest.max_vswr_mhz)} МГц, норма {limit}"
              + (f", разброс {spread_text(repeat_spread(done))}" if repeat_spread(done) is not None else "") + ")")
    if stand_note := stand_note_of(latest.file_meta):   # 03.12.2026: the decision keeps «выше … не проверяется»
        reason += "; " + stand_note
    decision = VswrMeasurement(
        id=uuid4(), serial_id=serial.id, attempt=uow.vswr.next_attempt(serial.id), instrument_id=latest.instrument_id,
        band_from_mhz=latest.band_from_mhz, band_to_mhz=latest.band_to_mhz, max_vswr=latest.max_vswr,
        max_vswr_mhz=latest.max_vswr_mhz, norm=latest.norm, norm_vswr_max=latest.norm_vswr_max,
        verdict=VswrVerdict.PASS if accept else VswrVerdict.FAIL, verdict_manual=True, verdict_reason=reason,
        inspector_id=actor.id, inspector_name=actor.name, measured_at=now, file_name=stored[0], points=latest.points,
        file_meta={**latest.file_meta, "decision_of": str(latest.id)}, trace=latest.trace, serial_number=serial.serial_number,
        # Its own evidence: the decision on that re-measure, once per re-measure (uq serial + evidence).
        evidence_key=sha256(f"border-decision:{latest.id}".encode()).hexdigest(),
        port_mapping=latest.port_mapping, required_ends=latest.required_ends, end_results=latest.end_results,
        complete=latest.complete, uncertainty=latest.uncertainty, repeat_of=latest.repeat_of, repeat_set=done,
        # Затухание перемера идёт в решение: готовность изделия — худшее из КСВН и затухания (0226).
        loss_peak_db=latest.loss_peak_db, loss_peak_mhz=latest.loss_peak_mhz, loss_norm_db=latest.loss_norm_db,
        loss_verdict=latest.loss_verdict,
    )
    uow.vswr.add(decision, stored[1])
    uow.audit.add(AuditEvent(
        id=uuid4(), aggregate_id=serial.id, event_type="production.vswr_border_decided", actor=actor, occurred_at=now,
        details={"serial_number": serial.serial_number, "attempt": decision.attempt, "decision_of": str(latest.id),
                 "verdict": decision.verdict.value, "max_vswr": str(latest.max_vswr), "reason": reason},
    ))
    publish_passed(uow, decision, task_id, position, actor, now)
    return decision


REMEASURE_REQUIRED = ("Повторное измерение — только с причиной (СТО ФРАК-002 п. 12.4.1): укажите, что было не так с "
                      "подключением — момент затяжки, загрязнение соединителей, не тот переход")


def remeasure_reason(reason: str) -> str | None:
    """Причина повторного измерения одной строкой, не длиннее 500 знаков; пусто — None."""
    text = " ".join(str(reason or "").split())
    if len(text) > CONFIRMATION_REASON_MAX:
        raise ProductionValidationError(f"Причина повторного измерения — не длиннее {CONFIRMATION_REASON_MAX} символов")
    return text or None


CONFIRMATION_REASON_MAX = 500


def confirmation_reason(reason: str) -> str:
    """The controller's reason for confirming a held pass: required, one line, at most 500 characters."""
    text = " ".join(str(reason or "").split())
    if not text:
        raise ProductionValidationError("Укажите причину подтверждения: почему замер через этот переход принимается")
    if len(text) > CONFIRMATION_REASON_MAX:
        raise ProductionValidationError(f"Причина — не длиннее {CONFIRMATION_REASON_MAX} символов")
    return text


def confirm_pass(
    task_id: UUID, position: int, reason: str, actor: Actor, now: datetime, uow: QualityUnitOfWork,
    expected_id: UUID | None = None,
) -> VswrMeasurement:
    """Подтверждение контролёра ОТК по «Годно» через переход без подтверждённых данных (`awaits_confirmation`) — как
    решение по «на границе» (`border_decision`): новая попытка изделия с вердиктом «Годно» рукой контролёра и его
    причиной (тот же текст причины, что согласование метода сессии ОТК — `qualification_reason`), запись в журнал и
    сообщение очереди о годном замере (приёмка и паспорт — только теперь). Без причины, не ждущий замер — отказ."""
    text = confirmation_reason(reason)
    uow.vswr.lock_task(task_id)
    serial = uow.serials.by_position(task_id, position)
    if serial is None:
        raise KeyError(f"Serial not found: task {task_id} #{position}")
    if serial.status is not SerialStatus.IN_PROGRESS:
        raise ProductionValidationError(f"Изделие {serial.serial_number} уже прошло ОТК («{serial.status.value}»)")
    latest = uow.vswr.latest_for_serial(serial.id)
    if latest is None or not awaits_confirmation(latest):
        raise ProductionValidationError("Подтверждать нечего: последний замер изделия не ждёт подтверждения контролёра")
    _still_standing(latest, serial, "«ждёт подтверждения»")
    if expected_id is not None and latest.id != expected_id:
        raise ProductionValidationError("Замер изделия изменился — обновите экран и решите по последнему замеру")
    stored = uow.vswr.file(latest.id)
    if stored is None:
        raise KeyError(f"VSWR measurement not found: {latest.id}")
    why = latest.file_meta[CONFIRMATION_KEY]
    verdict_reason = f"Подтверждение контролёра: {text} ({why})"
    if stand_note := stand_note_of(latest.file_meta):   # 03.12.2026: the decision keeps «выше … не проверяется»
        verdict_reason += "; " + stand_note
    confirmed = VswrMeasurement(
        id=uuid4(), serial_id=serial.id, attempt=uow.vswr.next_attempt(serial.id), instrument_id=latest.instrument_id,
        band_from_mhz=latest.band_from_mhz, band_to_mhz=latest.band_to_mhz, max_vswr=latest.max_vswr,
        max_vswr_mhz=latest.max_vswr_mhz, norm=latest.norm, norm_vswr_max=latest.norm_vswr_max,
        verdict=VswrVerdict.PASS, verdict_manual=True, verdict_reason=verdict_reason,
        inspector_id=actor.id, inspector_name=actor.name, measured_at=now, file_name=stored[0], points=latest.points,
        file_meta={**latest.file_meta, "confirmation_of": str(latest.id), "confirmation_reason": text},
        trace=latest.trace, serial_number=serial.serial_number,
        evidence_key=sha256(f"pass-confirmation:{latest.id}".encode()).hexdigest(),
        port_mapping=latest.port_mapping, required_ends=latest.required_ends, end_results=latest.end_results,
        complete=latest.complete, uncertainty=latest.uncertainty, repeat_of=latest.repeat_of,
        repeat_set=latest.repeat_set, loss_peak_db=latest.loss_peak_db, loss_peak_mhz=latest.loss_peak_mhz,
        loss_norm_db=latest.loss_norm_db, loss_verdict=latest.loss_verdict,
    )
    uow.vswr.add(confirmed, stored[1])
    uow.audit.add(AuditEvent(
        id=uuid4(), aggregate_id=serial.id, event_type="production.vswr_pass_confirmed", actor=actor, occurred_at=now,
        details={"serial_number": serial.serial_number, "attempt": confirmed.attempt, "confirmation_of": str(latest.id),
                 "verdict": confirmed.verdict.value, "max_vswr": str(latest.max_vswr), "reason": text,
                 "held_because": why},
    ))
    publish_passed(uow, confirmed, task_id, position, actor, now)
    return confirmed


def list_vswr_for_task(task_id: UUID, uow: QualityUnitOfWork) -> Sequence[VswrMeasurement]:
    """Все замеры задания: по позиции изделия, затем по попытке."""
    with uow:
        return uow.vswr.list_for_task(task_id)


def list_vswr_for_serial(serial_id: UUID, uow: QualityUnitOfWork) -> Sequence[VswrMeasurement]:
    """Все замеры изделия, первая попытка первой."""
    with uow:
        return uow.vswr.list_for_serial(serial_id)


def latest_vswr(serial_id: UUID, uow: QualityUnitOfWork) -> VswrMeasurement | None:
    """Действующий замер изделия — последняя попытка."""
    with uow:
        return uow.vswr.latest_for_serial(serial_id)


def vswr_file(measurement_id: UUID, uow: QualityUnitOfWork, end: str | None = None) -> tuple[str, bytes]:
    """Имя и байты приложенной выгрузки ВАЦ."""
    with uow:
        stored = uow.vswr.file(measurement_id, end)
    if stored is None:
        raise KeyError(f"VSWR measurement not found: {measurement_id}")
    return stored
