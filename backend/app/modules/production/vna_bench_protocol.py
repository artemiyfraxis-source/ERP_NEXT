"""VNA bench contracts: Planar v2 and commissioning-gated Arinst v3.

Protocol v1 (`vna_sessions.py`) is unchanged; v2 adds ops and extends the capture receipt. No instrument IO, SCPI
text, COM member names or file paths live here — the agent maps each typed op to its own fixed calls.
Protocol v3 uses native exact-grid, raw partial-channel receipts; physical comparison still gates quality saves.
"""

from __future__ import annotations

import base64
import hashlib
import math
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, field_validator, model_validator

from .vna_deembed import DEEMBED_FILE, deembed_hash
from .vna_sessions import (ARGS, ARTIFACT_LIMIT, OPS, RESULTS, Applied, ApplyArgs, Artifact, CalibrationSaved, CaptureArgs,
                           Captured, Digest, EmptyArgs, Profile, Result, SaveArgs, StrictModel, Trace, fingerprint,
                           validate_result)

PROTOCOL_VERSIONS = (1, 2, 3)
V2_OPS = ("device_status", "apply_screen", "acm_confidence", "store_memory", "release", "read_kit")
OPS_V2 = OPS + V2_OPS
SCREEN_TRACES_MAX = 16
MARKERS_MAX = 15
LIMIT_SEGMENTS_MAX = 20
CONFIDENCE_POINTS_MAX = 4001  # keeps Data+Memory arrays of four traces well inside the 3 MiB result request

Hz = Annotated[float, Field(gt=0, le=1e12)]


def _sig9(value: float) -> float:
    """Screen numbers carry 9 significant digits on both sides, so a COM readback echo can equal the request."""
    return float(f"{value:.9g}")


ScreenHz = Annotated[float, Field(gt=0, le=1e12), AfterValidator(_sig9)]
Level = Annotated[float, Field(ge=-1e6, le=1e6), AfterValidator(_sig9)]
Celsius = Annotated[float, Field(ge=-50, le=150)]
Serial = Annotated[str, Field(min_length=1, max_length=300, pattern=r"\S")]
Format = Literal["SWR", "MLOG", "PHAS", "GDEL", "SMIT"]
Complex = tuple[float, float]
Samples = Annotated[list[Complex], Field(min_length=2, max_length=CONFIDENCE_POINTS_MAX)]
Position = Annotated[int, Field(ge=1, le=SCREEN_TRACES_MAX, strict=True)]


class Scale(StrictModel):
    """Y scale of one graph: value per division, reference level and reference line (0..10 divisions)."""

    pdiv: Annotated[float, Field(gt=0, le=1e6), AfterValidator(_sig9)]
    rlev: Level | None = None
    rpos: int | None = Field(default=None, ge=0, le=10, strict=True)


class LimitSegment(StrictModel):
    kind: Literal["upper", "lower"]
    start_hz: ScreenHz
    stop_hz: ScreenHz
    start_value: Level
    stop_value: Level

    @model_validator(mode="after")
    def ordered(self):
        if self.start_hz >= self.stop_hz:
            raise ValueError("Отрезок линии допуска: начало должно быть меньше конца")
        return self


class ScreenTrace(StrictModel):
    param: Trace
    format: Format
    scale: Scale | Literal["auto"]
    hidden: bool = False
    memory: bool = False
    limits: list[LimitSegment] = Field(default_factory=list, max_length=LIMIT_SEGMENTS_MAX)

    @model_validator(mode="after")
    def scale_fits_format(self):
        if isinstance(self.scale, Scale):
            smith = self.format == "SMIT"
            if smith != (self.scale.rlev is None) or smith != (self.scale.rpos is None):
                raise ValueError("Шкала Вольперта-Смита задаётся только pdiv; остальные форматы — pdiv, rlev и rpos")
        if self.format == "SMIT" and self.limits:
            raise ValueError("Линии допуска на диаграмме Вольперта-Смита не задаются")
        return self


class Screen(StrictModel):
    split: int = Field(ge=1, le=SCREEN_TRACES_MAX, strict=True)
    traces: list[ScreenTrace] = Field(min_length=1, max_length=SCREEN_TRACES_MAX)
    markers_hz: list[ScreenHz] = Field(default_factory=list, max_length=MARKERS_MAX)
    title: str = Field(default="", max_length=256, pattern=r"^[^\x00-\x1f\x7f]*$")

    @model_validator(mode="after")
    def ascending_markers(self):
        if any(a >= b for a, b in zip(self.markers_hz, self.markers_hz[1:])):
            raise ValueError("Маркеры задаются по возрастанию частоты без повторов")
        return self


def screen_hash(screen: Screen) -> str:
    """ERP identity of a requested screen; the agent stores the spec under it and only echoes it."""
    return fingerprint(screen.model_dump(mode="json"))


class DeembedAdapter(StrictModel):
    """One stand adapter of a port network (from the VNA port toward the item) — ERP's provenance, the agent ignores it."""

    instrument_id: str = Field(min_length=1, max_length=64)
    file_id: str = Field(min_length=1, max_length=64)
    sha256: Digest
    reversed: bool


class DeembedPort(StrictModel):
    """The network S2VNA de-embeds on one VNA port, its port 1 toward that VNA port. The agent downloads the .s2p by its
    SHA-256 from ERP (GET /api/stock/vna/sessions/{session}/deembed/{sha256}) and keeps it under a path of its own."""

    port: Literal[1, 2]
    sha256: Digest
    size: int = Field(ge=1, le=ARTIFACT_LIMIT, strict=True)
    adapters: list[DeembedAdapter] = Field(min_length=1, max_length=4)


class Deembed(StrictModel):
    """De-embedding of the stand adapters on S2VNA (owner 02.12.2026): `ports` empty — the fixture simulator off."""

    ports: list[DeembedPort] = Field(max_length=2)
    hash: Digest
    top_hz: Hz

    @model_validator(mode="after")
    def consistent(self):
        if len({p.port for p in self.ports}) != len(self.ports):
            raise ValueError("Поправка на переходы: порт повторяется")
        if self.hash != deembed_hash([p.model_dump() for p in self.ports]):
            raise ValueError("Отпечаток поправки на переходы не совпадает с её описанием")
        return self


class ApplyScreenArgs(StrictModel):
    screen: Screen
    screen_hash: Digest
    # None — the de-embedding on S2VNA stays as it is (a view, the bend screen); set — exactly this one (item start).
    deembed: Deembed | None = None

    @model_validator(mode="after")
    def hash_matches(self):
        if self.screen_hash != screen_hash(self.screen):
            raise ValueError("Отпечаток экрана не совпадает с его описанием")
        return self


class AcmConfidenceArgs(StrictModel):
    profile: Profile
    module_serial: Serial

    @model_validator(mode="after")
    def bounded_grid(self):
        if self.profile.points > CONFIDENCE_POINTS_MAX:
            raise ValueError(f"Доверительный тест АКМ — не более {CONFIDENCE_POINTS_MAX} точек")
        return self


class StoreMemoryArgs(StrictModel):
    screen_hash: Digest
    traces: list[Position] = Field(min_length=1, max_length=SCREEN_TRACES_MAX)

    @model_validator(mode="after")
    def unique(self):
        if len(set(self.traces)) != len(self.traces):
            raise ValueError("Графики повторяются")
        return self


class ReleaseArgs(StrictModel):
    screen_hash: Digest | None


class CaptureArgsV2(CaptureArgs):
    screen_hash: Digest
    # The de-embedding S2VNA holds for this item: the agent sweeps raw (fixture simulator off) for ERP, then with it on
    # and returns that too for the cross-check. None — no adapters to remove on the instrument.
    deembed: Deembed | None = None


class Temperatures(StrictModel):
    """Unknown sensor readings stay null — never a fabricated 0 °C."""

    vna_c: list[Celsius | None] = Field(min_length=1, max_length=4)
    acm_c: Celsius | None = None


class AcmStatus(StrictModel):
    model: str = Field(min_length=1, max_length=100, pattern=r"\S")
    serial: Serial
    min_hz: float = Field(ge=0, le=1e12)
    max_hz: Hz

    @model_validator(mode="after")
    def band(self):
        if self.min_hz >= self.max_hz:
            raise ValueError("Некорректная полоса АКМ")
        return self


# ---- a calibration kept on the VNA's PC (agent ≥ 2.17.0, `workflows/vna_kept_calibration.py`) -----------------------------------

COEFFICIENT_TOLERANCE = 1e-6   # of one number of the error coefficients read back against the file (agent.ps1 holds the same)


class CalibrationStore(StrictModel):
    """`store` of save_calibration: keep the accepted calibration in a file, one per instrument and profile, `keep_s` long."""

    profile_hash: Digest
    part_hash: Digest      # the cables and permanent port adapters it was made with
    keep_s: int = Field(ge=60, le=86_400)


class CalibrationFile(StrictModel):
    """What was kept: the channel state with the calibration, every error coefficient read back over COM, the ACM definition
    of the station it was made with — each by its SHA-256, never by a path."""

    state_sha256: Digest
    coefficients_sha256: Digest
    definition_hash: Digest


class KeptCalibration(CalibrationFile):
    """`calibration` of apply_profile: bring this one back together with its profile."""

    profile_hash: Digest
    part_hash: Digest


class CalibrationReturned(CalibrationFile):
    loaded: bool
    largest_difference: float | None = Field(default=None, ge=0)   # of one number of the coefficients against the file
    reason: str | None = Field(default=None, max_length=500)


class SaveArgsV2(SaveArgs):
    store: CalibrationStore | None = None


class CalibrationSavedV2(CalibrationSaved):
    stored: CalibrationFile | None = None
    store_warning: str | None = Field(default=None, max_length=500)   # why there is no file; the calibration is good


class ApplyArgsV2(ApplyArgs):
    calibration: KeptCalibration | None = None


class AppliedV2(Applied):
    calibration: CalibrationReturned | None = None


class DeviceStatus(Result):
    name: str = Field(min_length=1, max_length=500)
    ready: bool
    warmup_min: float | None = Field(ge=0, le=1e6)
    temperatures: Temperatures
    acm: AcmStatus | None
    correction: dict[Trace, Annotated[str, Field(pattern=r"^[A-Z?!]{1,8}$")]] = Field(max_length=4)
    screen_hash: Digest | None


class ScreenApplied(Result):
    screen: Screen
    screen_hash: Digest
    deembed_hash: Digest | None = None   # agent ≥ 2.14.0: the de-embedding it set on S2VNA (None — not set)
    deembed_warning: str | None = Field(default=None, max_length=500)   # why S2VNA was left without it


class AcmConfidence(Result):
    module_serial: Serial
    frequencies_hz: list[Hz] = Field(min_length=2, max_length=CONFIDENCE_POINTS_MAX)
    data: dict[Trace, Samples] = Field(min_length=1, max_length=4)
    memory: dict[Trace, Samples] = Field(min_length=1, max_length=4)
    temperatures: Temperatures

    @model_validator(mode="after")
    def aligned(self):
        f = self.frequencies_hz
        if any(a >= b for a, b in zip(f, f[1:])):
            raise ValueError("Частоты доверительного теста не возрастают")
        if set(self.data) != set(self.memory):
            raise ValueError("Измеренные и сохранённые в АКМ трассы различаются")
        if any(len(s) != len(f) for s in (*self.data.values(), *self.memory.values())):
            raise ValueError("Длина трассы не совпадает с сеткой частот")
        return self


class MemoryStored(Result):
    screen_hash: Digest
    memorized: list[Position] = Field(min_length=1, max_length=SCREEN_TRACES_MAX)


class Released(Result):
    released: Literal[True]
    continuous: Literal[True]
    screen_hash: Digest | None


KitType = Literal["OPEN", "SHORT", "LOAD", "THRU"]
Coefficient = Annotated[float, Field(ge=-1e6, le=1e6)]
KitLabel = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[^\x00-\x1f\x7f]*\S[^\x00-\x1f\x7f]*$")]


class ReadKitArgs(StrictModel):
    """The commissioned manual kit by its S2VNA label (e.g. 6650F27); the agent finds its slot itself."""

    label: KitLabel


class KitStandardDefinition(StrictModel):
    """One standard as S2VNA defines it (vna_checks.KitStandard): C0…C3 in 1e-15/-27/-36/-45 F, L0…L3 in
    1e-12/-24/-33/-42 H, offset delay in s, offset loss in Ω/s, offset Z0 in Ω."""

    label: str = Field(default="", max_length=64, pattern=r"^[^\x00-\x1f\x7f]*$")
    type: KitType
    delay: Annotated[float, Field(ge=-1, le=1)] = 0.0
    loss: Annotated[float, Field(ge=0, le=1e15)] = 0.0
    z0: Annotated[float, Field(gt=0, le=1e4)] = 50.0
    c: tuple[Coefficient, Coefficient, Coefficient, Coefficient] = (0.0, 0.0, 0.0, 0.0)
    l: tuple[Coefficient, Coefficient, Coefficient, Coefficient] = (0.0, 0.0, 0.0, 0.0)  # noqa: E741 — S2VNA's own name


class KitRead(Result):
    label: KitLabel
    standards: list[KitStandardDefinition] = Field(min_length=1, max_length=12)


class CapturedV2(Captured):
    temperatures: Temperatures
    screen_hash: Digest
    deembed_hash: Digest | None = None
    deembedded: Artifact | None = None   # the same sweep de-embedded by S2VNA (fixture simulator on), never judged
    deembed_warning: str | None = Field(default=None, max_length=500)


ARGS_V2 = {**ARGS, "apply_profile": ApplyArgsV2, "save_calibration": SaveArgsV2, "capture": CaptureArgsV2, "device_status": EmptyArgs, "apply_screen": ApplyScreenArgs,
           "acm_confidence": AcmConfidenceArgs, "store_memory": StoreMemoryArgs, "release": ReleaseArgs,
           "read_kit": ReadKitArgs}
RESULTS_V2 = {**RESULTS, "apply_profile": AppliedV2, "save_calibration": CalibrationSavedV2, "capture": CapturedV2, "device_status": DeviceStatus, "apply_screen": ScreenApplied,
              "acm_confidence": AcmConfidence, "store_memory": MemoryStored, "release": Released, "read_kit": KitRead}


def command_args(protocol: int, op: str, raw: dict) -> dict:
    """Validated, canonical args of one command; unknown protocols and ops are refused."""
    table = {1: ARGS, 2: ARGS_V2, 3: ARGS_V3}.get(protocol)
    if table is None or op not in table:
        raise ValueError(f"Операция {op!r} не входит в протокол vna_control версии {protocol}")
    args = table[op].model_validate(raw).model_dump(mode="json")
    if protocol == 2 and args.get("deembed", ...) is None:
        args.pop("deembed")   # no de-embedding asked: the args stay as before 2.14.0
    if protocol == 2 and op in CALIBRATION_ASKS and args[CALIBRATION_ASKS[op]] is None:
        args.pop(CALIBRATION_ASKS[op])   # nothing asked about a kept calibration: the args stay as before 2.17.0
    return args


# What a command asks about a calibration file, and what of its receipt answers that.
CALIBRATION_ASKS = {"save_calibration": "store", "apply_profile": "calibration"}
CALIBRATION_ANSWERS = {"save_calibration": ("stored", "store_warning"), "apply_profile": ("calibration",)}


def _calibration_answer(op: str, args: dict, serial: str, raw: dict):
    """The v1 rules of the op on the v1 part of its receipt, plus the answer about the file — only when it was asked for."""
    asked, keys = args.get(CALIBRATION_ASKS[op]), CALIBRATION_ANSWERS[op]
    result = RESULTS_V2[op].model_validate(raw)
    saved, artifacts = validate_result(op, {k: v for k, v in args.items() if k != CALIBRATION_ASKS[op]}, serial,
                                       {k: v for k, v in raw.items() if k not in keys})
    answered = {k: v for k, v in result.model_dump(mode="json", include=set(keys)).items() if v is not None}
    if answered and not asked:
        raise ValueError("Сохранение или возврат калибровки не запрашивались")
    if op == "apply_profile" and asked and (back := answered.get("calibration")) and any(
            back[name] != asked[name] for name in CalibrationFile.model_fields):
        raise ValueError("Возвращена не та калибровка")
    return {**saved, **answered}, artifacts


def _deembedded(args: dict, result: CapturedV2) -> Artifact | None:
    """The instrument's de-embedded sweep: required exactly when the capture asked for de-embedding on S2VNA."""
    wanted = args.get("deembed")
    if not wanted or not wanted["ports"]:
        if result.deembed_hash is not None or result.deembedded is not None:
            raise ValueError("Поправка на переходы в S2VNA не запрашивалась")
        return None
    data = result.deembedded
    if result.deembed_hash is None and data is None:
        return None   # S2VNA could not de-embed (the agent says why): ERP judges the raw sweep as always
    if result.deembed_hash != wanted["hash"] or data is None:
        raise ValueError("Нет развёртки с поправкой ВАЦ на переходы стенда или поправка не та")
    if data.file_name != DEEMBED_FILE or sorted(data.traces) != sorted(args["profile"]["traces"]):
        raise ValueError("Развёртка с поправкой ВАЦ неполная")
    return data


def _near(actual: float, expected: float) -> bool:
    return math.isclose(actual, expected, rel_tol=1e-9, abs_tol=1e-3)


def validate_result_v2(op: str, args: dict, serial: str, raw: dict):
    """Protocol v2 receipt check; v1 ops other than capture keep their v1 rules unchanged."""
    if op not in RESULTS_V2:
        raise ValueError(f"Операция {op!r} не входит в протокол vna_control версии 2")
    if op in CALIBRATION_ASKS:
        return _calibration_answer(op, args, serial, raw)
    if op in OPS and op != "capture":
        return validate_result(op, args, serial, raw)
    result = RESULTS_V2[op].model_validate(raw)
    if result.serial != serial:
        raise ValueError("Серийный номер прибора не совпадает с сессией")
    if op == "capture":
        if result.screen_hash != args["screen_hash"]:
            raise ValueError("Экран ВАЦ изменён после настройки из ERP")
        base_args = {k: v for k, v in args.items() if k not in ("screen_hash", "deembed")}
        base_raw = {k: v for k, v in raw.items()
                    if k not in ("temperatures", "screen_hash", "deembed_hash", "deembedded", "deembed_warning")}
        saved, artifacts = validate_result("capture", base_args, serial, base_raw)
        saved.update(temperatures=result.temperatures.model_dump(mode="json"), screen_hash=result.screen_hash)
        deembedded = _deembedded(args, result)
        if result.deembed_warning:
            saved["deembed_warning"] = result.deembed_warning
        if deembedded is not None:
            content = deembedded.content()
            artifacts.append((deembedded, content))
            saved.update(deembed_hash=result.deembed_hash, deembedded=dict(
                file_name=deembedded.file_name, traces=deembedded.traces, sha256=hashlib.sha256(content).hexdigest()))
        return saved, artifacts
    if op == "apply_screen":
        requested = ApplyScreenArgs.model_validate(args)
        if result.screen != requested.screen or result.screen_hash != requested.screen_hash:
            raise ValueError("Прочитанный экран ВАЦ не совпадает с заданным")
        wanted = requested.deembed
        # The instrument's de-embedding is extra (ERP's own is the result): when the agent could not set it, it says
        # so (None + `deembed_warning`) and the item goes on without it; an echo can only name what was asked.
        if result.deembed_hash is not None and (wanted is None or result.deembed_hash != wanted.hash):
            raise ValueError("S2VNA подтвердил не ту поправку на переходы стенда")
    elif op == "acm_confidence":
        profile = Profile.model_validate(args["profile"])
        if result.module_serial != args["module_serial"]:
            raise ValueError("Серийный номер АКМ не совпадает с сессией")
        f = result.frequencies_hz
        if (set(result.data) != set(profile.traces) or len(f) != profile.points
                or not _near(f[0], profile.start_hz) or not _near(f[-1], profile.stop_hz)):
            raise ValueError("Доверительный тест выполнен не на сетке калибровки")
    elif op == "store_memory":
        if result.screen_hash != args["screen_hash"] or sorted(result.memorized) != sorted(args["traces"]):
            raise ValueError("В память записаны не те графики")
    elif op == "release" and result.screen_hash != args["screen_hash"]:
        raise ValueError("После освобождения на ВАЦ не экран ERP")
    elif op == "read_kit" and result.label != args["label"]:
        raise ValueError("Прочитан другой калибровочный набор")
    return result.model_dump(mode="json"), []


# Persist the established command op names (the database CHECK is shared with Planar).
# Only the protocol-3 wire envelope translates these aliases; there is no Arinst abort/RF-off.
ARINST_WIRE_OPS = {"prepare": "connect", "device_status": "read_profile", "release": "close",
                   "abort": "close"}
ARINST_OPS = ("connect", "read_profile", "apply_profile", "measure_standard", "capture", "close")


class ArinstProfile(StrictModel):
    start_hz: int = Field(ge=1_000_000, le=9_000_000_000)
    stop_hz: int = Field(ge=1_000_000, le=9_000_000_000)
    points: int = Field(ge=2, le=1000, strict=True)
    if_bandwidth_hz: int = Field(ge=1, le=1_000_000, strict=True)

    @field_validator("start_hz", "stop_hz", mode="before")
    @classmethod
    def integer_hz(cls, value):
        if isinstance(value, int) and not isinstance(value, bool):
            return value  # Field bounds also reject integers too large to convert to a float.
        if isinstance(value, float) and math.isfinite(value) and value.is_integer():
            return int(value)
        raise ValueError("Частоты Arinst задаются целым числом герц")

    @model_validator(mode="after")
    def ordered(self):
        if self.start_hz >= self.stop_hz:
            raise ValueError("Начало диапазона должно быть меньше конца")
        if self.stop_hz - self.start_hz < self.points - 1:
            raise ValueError("Шаг сетки Arinst должен быть не меньше одного герца")
        return self

    def frequencies(self) -> list[int]:
        """The exact integer-Hz grid sent by the native agent, including both endpoints."""
        return [self.start_hz + i * (self.stop_hz - self.start_hz) // (self.points - 1)
                for i in range(self.points)]


class ArinstOptions(StrictModel):
    scan_range_hz: tuple[Annotated[int, Field(ge=1_000_000, le=9_000_000_000, strict=True)],
                         Annotated[int, Field(ge=1_000_000, le=9_000_000_000, strict=True)]]
    bandwidths_hz: list[Annotated[int, Field(ge=1, le=1_000_000, strict=True)]] = Field(min_length=1, max_length=256)
    max_slice_points: int = Field(ge=1, le=255, strict=True)
    raw: str = Field(min_length=1, max_length=4096)

    @model_validator(mode="after")
    def ordered(self):
        if self.scan_range_hz[0] >= self.scan_range_hz[1] or len(set(self.bandwidths_hz)) != len(self.bandwidths_hz):
            raise ValueError("Некорректные возможности Arinst")
        return self

    def validate_profile(self, profile: ArinstProfile):
        if (profile.start_hz < self.scan_range_hz[0] or profile.stop_hz > self.scan_range_hz[1]
                or profile.if_bandwidth_hz not in self.bandwidths_hz):
            raise ValueError("Профиль не поддерживается подключённым Arinst")


class ArinstApply(StrictModel):
    profile: ArinstProfile


class ArinstCapture(ArinstApply):
    orientation: Literal["forward", "reverse"]


class ArinstStandard(ArinstCapture):
    standard: Literal["OPEN", "SHORT", "LOAD", "THRU"]


ARGS_V3 = {"prepare": EmptyArgs, "device_status": EmptyArgs, "apply_profile": ArinstApply,
           "capture": ArinstCapture, "measure_standard": ArinstStandard, "release": EmptyArgs, "abort": EmptyArgs}


class ArinstLicense(StrictModel):
    """Native ArinstVL needs no licence: the only accepted state is 'not_required'."""
    license_state: Literal["not_required"]
    message: str = Field(max_length=300)

    @model_validator(mode="before")
    @classmethod
    def legacy_null_trial(cls, data):
        # Agents of the first native build still sent an always-null trial field; drop only that.
        if isinstance(data, dict) and "trial_remaining_seconds" in data and data["trial_remaining_seconds"] is None:
            data = {key: value for key, value in data.items() if key != "trial_remaining_seconds"}
        return data


class ArinstDrain(StrictModel):
    discarded_bytes: int = Field(ge=0, le=2097152, strict=True)
    discarded_base64: str = Field(max_length=2796204)

    @model_validator(mode="after")
    def content(self):
        if len(base64.b64decode(self.discarded_base64, validate=True)) != self.discarded_bytes:
            raise ValueError("Размер сброшенных байтов не совпадает")
        return self


class ArinstWire(StrictModel):
    tx_base64: str = Field(min_length=1, max_length=4096)
    rx_base64: str = Field(max_length=2796204)
    complete: Literal[True]

    @model_validator(mode="after")
    def content(self):
        base64.b64decode(self.tx_base64, validate=True)
        base64.b64decode(self.rx_base64, validate=True)
        return self


class ArinstEvidence(StrictModel):
    drain: ArinstDrain
    wire: list[ArinstWire] = Field(min_length=1, max_length=1004)


class ArinstPartial(StrictModel):
    schema_: Literal["arinst.partial.v1"] = Field(alias="schema")
    measured_channels: list[Literal["S11", "S21"]] = Field(min_length=1, max_length=2)
    data: dict[Literal["S11", "S21"], Annotated[list[Complex], Field(min_length=2, max_length=1000)]]
    orientation: Literal["forward", "reverse"]
    points: int = Field(ge=2, le=1000, strict=True)
    grid_confirmed: Literal[True]
    frequencies_hz: list[Annotated[int, Field(ge=1_000_000, le=9_000_000_000, strict=True)]] = Field(min_length=2, max_length=1000)
    correction_origin: Literal["raw"]

    @model_validator(mode="after")
    def channels(self):
        if (len(set(self.measured_channels)) != len(self.measured_channels)
                or set(self.measured_channels) != set(self.data)
                or set(self.data) != {"S11", "S21"}
                or any(len(v) != self.points for v in self.data.values())):
            raise ValueError("Неполные или повторяющиеся каналы Arinst")
        if (len(self.frequencies_hz) != self.points
                or any(a >= b for a, b in zip(self.frequencies_hz, self.frequencies_hz[1:]))):
            raise ValueError("Неверная сетка частот Arinst")
        return self


class ArinstResult(StrictModel):
    source: Literal["arinst"]
    serial: str = Field(pattern=r"^arinst:(0|[1-9][0-9]{0,9})-(0|[1-9][0-9]{0,9})-(0|[1-9][0-9]{0,9})$")
    hardware_uid: str = Field(min_length=5, max_length=32)
    firmware: str = Field(min_length=1, max_length=80)
    model: Literal["VNA-DL"]
    options: ArinstOptions
    license: ArinstLicense
    op: Literal["connect", "read_profile", "apply_profile", "measure_standard", "capture", "close"]
    started_at: datetime
    finished_at: datetime
    duration_ms: int = Field(ge=0, le=180000, strict=True)
    parser_status: Literal["complete"]
    correction_origin: Literal["raw"]
    profile: ArinstProfile | None = None
    acquisition: ArinstPartial | None = None
    standard: Literal["OPEN", "SHORT", "LOAD", "THRU"] | None = None
    closed: Literal[True] | None = None
    rf_stopped: None = None
    raw_evidence: ArinstEvidence
    raw_sha256: Digest


def validate_result_v3(op: str, args: dict, serial: str, raw: dict) -> dict:
    command_args(3, op, args)
    result = ArinstResult.model_validate(raw)
    if (result.serial != serial or result.serial != "arinst:" + result.hardware_uid
            or any(int(word) > 4294967295 for word in result.hardware_uid.split("-"))):
        raise ValueError("UID Arinst не совпадает с сессией")
    if result.op != ARINST_WIRE_OPS.get(op, op):
        raise ValueError("Ответ относится к другой операции Arinst")
    if (result.started_at.utcoffset() is None or result.finished_at.utcoffset() is None
            or result.started_at.utcoffset().total_seconds() != 0
            or result.finished_at.utcoffset().total_seconds() != 0 or result.finished_at < result.started_at):
        raise ValueError("Некорректное время квитанции Arinst")
    # The wire structure contains only base64, booleans and integer byte counts:
    # canonical JSON therefore agrees with the agent, without float/Unicode differences.
    if fingerprint(result.raw_evidence.model_dump()) != result.raw_sha256:
        raise ValueError("Контрольная сумма исходного обмена не совпадает")
    acquisition = op in ("capture", "measure_standard")
    if (result.acquisition is not None) != acquisition:
        raise ValueError("Данные развёртки не соответствуют операции")
    if op != "device_status" and (result.profile is not None) != (acquisition or op == "apply_profile"):
        raise ValueError("Нет профиля сеанса Arinst")
    if result.profile is not None:
        result.options.validate_profile(result.profile)
    if result.profile is not None and "profile" in args and result.profile != ArinstProfile.model_validate(args["profile"]):
        raise ValueError("Прочитанный профиль Arinst не совпадает с заданным")
    if acquisition and (result.acquisition.points != result.profile.points
                        or result.acquisition.orientation != args["orientation"]
                        or result.acquisition.frequencies_hz != result.profile.frequencies()):
        raise ValueError("Сетка или ориентация развёртки не соответствует команде")
    if result.standard != (args["standard"] if op == "measure_standard" else None):
        raise ValueError("Измерена другая калибровочная мера")
    if (result.closed is True) != (result.op == "close"):
        raise ValueError("Закрытие не подтверждено")
    return result.model_dump(mode="json", by_alias=True)
