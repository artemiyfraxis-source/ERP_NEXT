"""The VNA workplace session (purpose='bench', protocol v2): one ACM calibration, then many items.

СТО ФРАК-002-2026: калибровка АКМ (11.2; доверительный тест и LOAD после неё отменены владельцем 26.11.2026), условия
действия калибровки (11.5: 4 ч, ±1 °C, те же приборы, тот же профиль, «Кор»), замер перехода (12.2, 13.1, 13.3 с
повтором 12.4 — три подключения с поворотом 120°), сборка (12.3, 13.2), проверка на изгиб (10.6) и контроль точности
(разд. 14: еженедельно СИ.009 по эталонной кривой, ежемесячно меры 6650F27).

Pure: the profile, ordered steps, item metadata and judgements. The workflow (`workflows/vna_bench_api.py`) owns the
cards, journal rows, matings and VSWR records; the repository owns the state machine.
Arinst helpers keep its diagnostic SOL/THRU acquisitions separate from Planar's ACM validity policy.
"""

from __future__ import annotations

import math
import re
from dataclasses import asdict, replace
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from app.shared.clock import as_utc
from .domain import ProductionValidationError
from .instrument_characterization import Application, Characterization, characterization
from .instrument_norms import Norm, spread_text
from .traceability import InstrumentFile, InstrumentFileKind
from .vna_bench_protocol import ArinstProfile, Screen, command_args, screen_hash
from . import arinst_calibration as arinst_math
from . import vna_failures as failures
from .vna_checks import KitStandard, LOAD_LIMIT
from .vna_deembed import deembed_hash
from .vna_dsp import (Resampled, TwoPort, remove_fixture_chains, remove_fixtures, resample, select_band,
                       write_touchstone)
from .vna_sessions import Profile, Standard, fingerprint
from .vna_screens import FULL_BAND_HZ

# «adhoc» — сборка из справочников без задания (владелец 01.12.2026, 0223).
ITEM_KINDS = ("instrument", "assembly", "load", "flex", "control_standard", "kit_standards", "adhoc")
TARGETS = ("dut", "port1", "port2", "thru", "thru_bent")
VERDICTS = ("pass", "border", "fail", "not_judged")   # "border" — only rows stored before 04.12.2026 (СТО п. 13.3)
ALL_TRACES = ("S11", "S21", "S12", "S22")
CALIBRATION_VALID = timedelta(hours=4)       # 11.5
# `calibrated_at` is the start of the request that completed the calibration: a state read that began a moment earlier
# sees it in the future. The same server's clock, so this much is an overlap of two requests, not a moved clock.
REQUEST_OVERLAP = timedelta(minutes=1)
TEMPERATURE_DRIFT_C = 1.0                    # 11.5, 4.2
REPEATS = 3                                  # kit standards (разд. 14); legacy «на границе» series of an СИ
KIT_LABEL = "6650F27"
VNA_MODEL = "S50180"
# Ops every bench session sends besides the v1 ones; the monthly kit check additionally needs `read_kit`.
SESSION_OPS = frozenset({"device_status", "apply_screen", "store_memory", "release"})
UNCALIBRATED = dict(calibrated_at=None, calibration_temps=None, profile_hash=None, calibration_check_id=None)
PORT_TO_END = {"1": "А", "2": "Б"}
ARINST_COMMISSIONING = ("Сохранение Arinst заблокировано: требуется стендовое сравнение "
                        "с подтверждёнными характеристиками калибровочных мер")
ARINST_RAW_EVIDENCE = "arinst-native-bench-2026-11-23"
# СТО прил. Б: any joint with an SMA side — 0,56 Н·м (the SMA cable plug on a 3,5 мм ACM port included); a precision
# 3,5 мм pair without SMA (the ACM on a 3,5 мм port adapter СИ.006/СИ.007) — 0,9 Н·м, the 6650F27 wrench.
TORQUE_SMA = "0,56 Н·м"
TORQUE_PRECISION = "0,9 Н·м"
CONNECT_ACM = ("Подключите АКМ к концам обоих кабелей (порт 1 АКМ — к кабелю порта 1), не сдвигая кабели; "
               f"вилки SMA кабелей на портах АКМ затяните моментом SMA — {TORQUE_SMA} (СТО п. 11.2, прил. Б)")


def connect_acm_text(snapshot: dict) -> str:
    """The ACM connection hint, port by port. A port whose cable carries a permanent port adapter (СИ.006/СИ.007, owner
    03.12.2026) takes the ACM on the adapter's outer 3,5 мм end — 3,5 мм to 3,5 мм, 0,9 Н·м; a port without one takes it
    on the SMA cable plug — 0,56 Н·м (СТО прил. Б). Old snapshots (no `port_adapter`) keep the cable-end text."""
    adapters = [(c.get("port_adapter") or {}).get("inventory_number") for c in snapshot.get("cables") or ()]
    adapters = (adapters + [None, None])[:2]
    if not any(adapters):
        return CONNECT_ACM
    if all(adapters):
        return (f"Подключите АКМ к внешним концам {adapters[0]} (порт 1) и {adapters[1]} (порт 2) — они постоянно стоят "
                "на кабелях; порт 1 АКМ — к порту 1, не сдвигая кабели; соединения 3,5 мм — 3,5 мм затяните моментом "
                f"{TORQUE_PRECISION} (ключ из набора 6650F27; СТО п. 11.2, прил. Б)")
    ports = [f"порт {i} АКМ — к внешнему концу {number} (3,5 мм — 3,5 мм, {TORQUE_PRECISION}, ключ из набора 6650F27)"
             if number else f"порт {i} АКМ — к кабелю порта {i} (вилка SMA, {TORQUE_SMA})"
             for i, number in enumerate(adapters, start=1)]
    return f"Подключите АКМ, не сдвигая кабели: {'; '.join(ports)} (СТО п. 11.2, прил. Б)"


KIT_ORDER = tuple((kind, port) for port in (1, 2) for kind in ("OPEN", "SHORT", "LOAD")) + (("THRU", 0),)


def arinst_step(op, args=None, *, human=False, label="", item=None):
    return dict(op=op, args=command_args(3, op, args or {}), human=human, label=label, item=item)


def arinst_invalidated(snapshot, reason):
    """Keep immutable artifacts/history, remove every reusable calibration reference — including the server-built
    characterized standards and their context, which belong to one calibration run only."""
    kept = {k: v for k, v in snapshot.items() if k not in ("calibration_context", "characterized_standards")}
    return {**kept, "calibration": dict(valid=False, status="required", reason=reason, coefficient_artifact_id=None)}


def arinst_license(state):
    """The native ArinstVL protocol needs no licence; anything else is simply not ready."""
    if state == "not_required":
        return dict(state="not_required", message="Связь: протокол ArinstVL")
    return dict(state="UNKNOWN", message="Связь с Arinst не подтверждена агентом ERP")


def arinst_calibration_steps(snapshot, *, orientation, transmission, run_id, labels=None):
    """`labels`: the identified physical piece of each kind (a characterized kit), shown in the prompt."""
    profile = ArinstProfile.model_validate(snapshot["profile"]).model_dump(mode="json")
    standards = ("OPEN", "SHORT", "LOAD", "THRU") if transmission else ("OPEN", "SHORT", "LOAD")
    return [arinst_step("measure_standard", dict(profile=profile, orientation=orientation, standard=standard),
                       human=True, label=f"Подключите {(labels or {}).get(standard) or standard} в плоскости измерения "
                                         "и подтвердите",
                       item=dict(kind="arinst_calibration", run_id=run_id)) for standard in standards]


def arinst_acquisition(receipt, evidence_id, context):
    """Use the validated native grid and bench-confirmed raw semantics in T3."""
    data = receipt["acquisition"]
    if (data.get("grid_confirmed") is not True or not data.get("frequencies_hz")
            or data.get("correction_origin") != "raw" or receipt.get("correction_origin") != "raw"):
        raise ValueError("Для калибровки Arinst нужны исходные данные с подтверждённой сеткой")
    parsed_profile = ArinstProfile.model_validate(receipt["profile"])
    profile = parsed_profile.model_dump(mode="json")
    if (context.instrument_uid != receipt["hardware_uid"] or context.firmware != receipt["firmware"]
            or context.profile_fingerprint != fingerprint(profile)
            or context.if_bandwidth_hz != profile["if_bandwidth_hz"]
            or context.orientation != data["orientation"]
            or data["frequencies_hz"] != parsed_profile.frequencies()):
        raise ValueError("Настройка Arinst изменилась после калибровки")
    return arinst_math.Acquisition(context, tuple(data["frequencies_hz"]),
        tuple(complex(*p) for p in data["data"]["S11"]), evidence_id,
        tuple(complex(*p) for p in data["data"]["S21"]) if "S21" in data["data"] else None,
        correction_origin="raw", raw_semantics_evidence=ARINST_RAW_EVIDENCE, grid_confirmed=True)


def arinst_json(value):
    """Lossless JSON representation of T3 dataclasses, including complex coefficients."""
    if isinstance(value, complex):
        return [value.real, value.imag]
    if isinstance(value, dict):
        return {k: arinst_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [arinst_json(v) for v in value]
    return value


def arinst_solve(snapshot, standards):
    """Map immutable acquisitions and server-owned characterized definitions to SOL/THRU.

    Browser input cannot set characterized standard coefficients. A numerical solution also needs
    a separate physical verification before it may authorize any quality result.
    """
    if not snapshot.get("calibration_context") or not snapshot.get("characterized_standards"):
        raise ValueError("Для калибровки Arinst нужны подтверждённые характеристики мер и плоскость измерения")
    context = arinst_math.CalibrationContext(**snapshot["calibration_context"])
    measured = []
    for receipt, artifact_id, artifact_hash in standards:
        if receipt["standard"] not in snapshot["characterized_standards"]:
            raise ValueError("Не подтверждены характеристики калибровочной меры Arinst")
        definition = dict(snapshot["characterized_standards"][receipt["standard"]])
        definition["response"] = tuple(complex(*v) for v in definition["response"])
        standard = arinst_math.CalibrationStandard(**definition)
        measured.append(arinst_math.StandardMeasurement(standard,
            arinst_acquisition(receipt, artifact_id, context)))
    thru = next((m for m in measured if m.standard.kind == "THRU"), None)
    solved = arinst_math.solve_sol([m for m in measured if m.standard.kind != "THRU"], thru=thru)
    return dict(schema="arinst.calibration.v1", coefficients=arinst_json(asdict(solved)),
                calibration_id=solved.calibration_id, method=solved.method,
                raw_artifacts=[dict(id=i, sha256=h) for _, i, h in standards],
                characterized_kit_sha256=fingerprint(snapshot["characterized_standards"]),
                operator=snapshot["operator"], verification=dict(status="required", passed=False),
                acceptance_eligible=False)


# Owner 02.12.2026: 1601 points (step 11,25 МГц) refused a 1 m КБ by прил. А.2 (≤ 9,8 МГц) — the full grid is 2001 points
# (step 9,0 МГц) by default and finer when the chosen КБ needs it (`points_for_step`).
ADAPTER_POINTS = 2001
# The finest full grid the bench opens (review #1093): a КБ that needs more points is calibrated on its own ETK band
# (СТО-002 ред. 3, прил. А.2: on the VNA's maximum when А.2 asks for more).
FULL_GRID_MAX_POINTS = 4001


def points_for_step(step_mhz: float | None) -> int:
    """Points of the full grid 1 МГц – 18 ГГц whose step is not coarser than `step_mhz` (never below the default)."""
    if step_mhz is None or step_mhz <= 0:
        return ADAPTER_POINTS
    span_mhz = (FULL_BAND_HZ[1] - FULL_BAND_HZ[0]) / 1e6
    return max(ADAPTER_POINTS, math.ceil(span_mhz / step_mhz - 1e-9) + 1)


def adapter_profile(points: int = ADAPTER_POINTS) -> Profile:
    """Приложение А.1: the calibration grid of the «ОТК — переход» screen — 1 МГц – 18 ГГц, 1 kHz IF, −5 dBm, four traces
    (1 МГц, not 10, since изм. 1 к ред. 2: new adapter files cover КБ bands natively); 2001 points by default."""
    return Profile(start_hz=FULL_BAND_HZ[0], stop_hz=FULL_BAND_HZ[1], points=points, if_bandwidth_hz=1000, power_dbm=-5,
                   traces=list(ALL_TRACES), vswr_limit=LOAD_LIMIT)


def profile_hash(profile: Profile | dict) -> str:
    return fingerprint(Profile.model_validate(profile).model_dump(mode="json"))


def executing_state(op: str) -> str:
    return {"acm_calibrate": "acquiring_standard", "acm_confidence": "acquiring_standard",
            "save_calibration": "saving_calibration", "release": "releasing",
            "prepare": "preparing", "apply_profile": "preparing", "begin_calibration": "preparing",
            "abort": "aborting", "restore": "aborting"}.get(op, "acquiring_dut")


def step(op: str, args: dict | None = None, *, human: bool = False, label: str = "", item: dict | None = None) -> dict:
    return dict(op=op, args=command_args(2, op, args or {}), human=human, label=label, item=item)


def run(kind: str, **extra) -> dict:
    """A run: one item of the operator (a СИ, a КБ position, a check) or the calibration."""
    return dict(run_id=str(uuid4()), kind=kind, **extra)


def connection(run_item: dict, target: str, number: int = 1, group_id: str | None = None, **extra) -> dict:
    return {**run_item, "target": target, "connection_no": number, "group_id": group_id or str(uuid4()), **extra}


def fit_screen(screen: Screen, profile: Profile) -> Screen:
    """The screen the agent can put on this calibration: limit lines clipped to the swept band, markers inside it,
    and every captured trace present (hidden when the screen does not show it) — the agent refuses a capture
    whose profile traces are not on the ERP screen."""
    start, stop = profile.start_hz, profile.stop_hz
    traces = []
    for trace in screen.model_dump(mode="json")["traces"]:
        limits = []
        for segment in trace["limits"]:
            low, high = max(segment["start_hz"], start), min(segment["stop_hz"], stop)
            if high <= low:
                continue
            span = segment["stop_hz"] - segment["start_hz"]

            def at(hz, s=segment, span=span):
                return s["start_value"] + (s["stop_value"] - s["start_value"]) * (hz - s["start_hz"]) / span
            limits.append({**segment, "start_hz": low, "stop_hz": high, "start_value": at(low), "stop_value": at(high)})
        traces.append({**trace, "limits": limits})
    shown = {trace["param"] for trace in traces}
    traces += [dict(param=name, format="MLOG", scale="auto", hidden=True, memory=False, limits=[])
               for name in profile.traces if name not in shown]
    markers = [hz for hz in screen.markers_hz if start <= hz <= stop]
    return Screen.model_validate(dict(split=screen.split, traces=traces, markers_hz=markers, title=screen.title))


def screen_step(screen: Screen, item: dict | None = None, deembed: dict | None = None) -> dict:
    """`deembed` (vna_bench_protocol.Deembed): the stand adapters S2VNA removes from now on; None leaves it as it is."""
    args = dict(screen=screen, screen_hash=screen_hash(screen))
    if deembed is not None:
        args["deembed"] = deembed
    return step("apply_screen", args, item=item)


def capture_step(profile: Profile, hash_: str, label: str, item: dict, *, human: bool = True,
                 deembed: dict | None = None) -> dict:
    """A sweep. `human=False` when the operator's own click («Измерить», «Дальше») already confirmed the connection.
    With `deembed` (the one S2VNA holds) the agent also returns the instrument's de-embedded sweep for the cross-check."""
    args = dict(profile=profile, orientation="both", port_to_end=PORT_TO_END, screen_hash=hash_)
    if deembed is not None and deembed["ports"]:
        args["deembed"] = deembed
    return step("capture", args, human=human, label=label, item=item)


# A step that failed and was left behind keeps its place in the history, marked with what became of it on the instrument
# (`left`: a `vna_failures` outcome). Steps without the mark — all of them before 22.12.2026 — were carried out.

def last_screen_hash(steps: list[dict]) -> str | None:
    """The last ERP screen S2VNA confirmed: a series goes on with it."""
    return next((s["args"]["screen_hash"] for s in reversed(steps) if s["op"] == "apply_screen" and not s.get("left")), None)


def released_screen_hash(steps: list[dict]) -> str | None:
    """The screen `release` names: the agent refuses one it did not put on last. None (always accepted) — no screen of ERP,
    or the last one failed on the instrument and nobody knows whether the agent keeps it as put on."""
    last = next((s for s in reversed(steps) if s["op"] == "apply_screen" and s.get("left") != failures.UNSENT), None)
    return None if last is None or last.get("left") else last["args"]["screen_hash"]


def last_screen(steps: list[dict]) -> Screen | None:
    found = next((s["args"]["screen"] for s in reversed(steps) if s["op"] == "apply_screen" and not s.get("left")), None)
    return Screen.model_validate(found) if found is not None else None


def shown_screen_hash(steps: list[dict]) -> str | None:
    """The screen on S2VNA now. None — none of ERP's (the profile writes its own four traces over it), or a later one failed
    half-way and nobody knows what is there."""
    for found in reversed(steps):
        if found["op"] in ("apply_screen", "apply_profile") and found.get("left") != failures.UNSENT:
            return None if found.get("left") or found["op"] == "apply_profile" else found["args"]["screen_hash"]
    return None


def profile_overlaid(steps: list[dict]) -> bool:
    """An ERP screen stands where the profile put its own four traces and limit lines. The agent begins a calibration only on
    those (Assert-S2Profile): СИ.002, 17.12.2026 15:43 — the only recalibration ever tried after an item was refused with
    «проверка чтением не совпала: …LIMit.DATA», and only a new session helped."""
    for found in reversed(steps):
        if found["op"] in ("apply_screen", "apply_profile") and found.get("left") != failures.UNSENT:
            return found["op"] == "apply_screen" or bool(found.get("left"))
    return False


# Ops after which S2VNA holds no ERP de-embedding: the profile write and a calibration switch the fixture simulator off.
DEEMBED_RESET_OPS = ("apply_profile", "begin_calibration")


def held_deembed(commands) -> dict | None:
    """The de-embedding S2VNA really holds after these commands (session order; dicts with op, args, status, result):
    the last apply_screen the agent confirmed it for — not one it could not set — unless a profile write or a
    calibration came after it. None — none (a later item or repeat sets it again)."""
    held = None
    for command in commands:
        if command["status"] == "failed" and failures.outcome((command["result"] or {}).get("error")) == failures.UNSENT:
            continue   # it never reached the instrument: S2VNA holds what it held
        if command["op"] in DEEMBED_RESET_OPS:
            held = None
        elif command["op"] == "apply_screen" and "deembed" in command["args"]:
            wanted = command["args"]["deembed"]
            confirmed = command["status"] == "done" and (command["result"] or {}).get("deembed_hash") == wanted["hash"]
            held = wanted if confirmed and wanted["ports"] else None
    return held


def release_step(hash_: str | None) -> dict:
    return step("release", dict(screen_hash=hash_), item=dict(kind="close"))


def calibration_steps(snapshot: dict, *, acm_connected: bool = False, done: list | tuple = (), store: dict | None = None) -> list[dict]:
    """11.2: the ACM calibration on the session profile, «Кор» checked, then the device read once more — its accepted
    reading (ready, the same ACM, «Кор» on every trace, readable temperatures) makes the calibration valid and gives the
    temperatures it holds. The confidence test and LOAD on each port were dropped by the owner (26.11.2026).
    `acm_connected` — the operator's click already says the ACM is on the cables (no separate confirmation); `done` — the
    steps of the session so far: after an item's screen the profile is written again first (`profile_overlaid`); `store` —
    the agent keeps the calibration in a file (`workflows/vna_kept_calibration.py`)."""
    profile, acm = Profile.model_validate(snapshot["profile"]), snapshot["acm"]
    calibration = run("calibration")
    standard = Standard(kind="ACM", ports=[1, 2], label="Подключите АКМ", kit_ports=[1, 2])
    return [
        *([step("apply_profile", dict(profile=profile), item=calibration)] if profile_overlaid(done) else []),
        step("begin_calibration", dict(method="acm", kit_id=acm["id"], kit_fingerprint=fingerprint(acm["definition"]),
                                       standards=[standard], orientation="both"), item=calibration),
        step("acm_calibrate", dict(ports=[1, 2], kit_ports=[1, 2], module_serial=acm["serial"], start_hz=profile.start_hz,
                                   stop_hz=profile.stop_hz), human=not acm_connected, label=connect_acm_text(snapshot), item=calibration),
        step("save_calibration", dict(method="acm", traces=profile.traces, store=store), item=calibration),
        step("device_status", item=calibration),
    ]


def session_steps(snapshot: dict) -> list[dict]:
    """Opening a session: prepare and the profile. No calibration — it starts only on the operator's «Калибровать АКМ»
    click (`calibration_steps(acm_connected=True)`): a session that calibrated by itself once ran with the ACM off USB."""
    profile = Profile.model_validate(snapshot["profile"])
    return [step("prepare"), step("apply_profile", dict(profile=profile))]


def item_steps(profile: Profile, screen: Screen, capture_label: str | None, item: dict, target: str = "dut",
               deembed: dict | None = None, **capture_extra) -> list[dict]:
    """A new item: read the device (temperatures, ACM, «Кор»), put its screen with its de-embedding on S2VNA (`deembed`,
    none — the previous item's is switched off), then — when `capture_label` is given — the first sweep at once (the
    operator clicked «Измерить» with the item connected)."""
    screen = fit_screen(screen, profile)
    deembed = deembed if deembed is not None else deembed_off(profile)
    steps = [step("device_status", item=item), screen_step(screen, item, deembed)]
    if capture_label is not None:
        steps.append(capture_step(profile, screen_hash(screen), capture_label, connection(item, target, **capture_extra),
                                  human=False, deembed=deembed))
    return steps


def plain_screen(profile: Profile) -> Screen:
    """The four captured traces and nothing S2VNA could refuse (no lines, markers, title or fixed scales): the screen an
    item is swept on when its own was refused. ERP judges the raw sweep, so the result is the same."""
    return Screen.model_validate(dict(split=8, traces=[
        dict(param=name, format="SWR" if name in ("S11", "S22") else "MLOG", scale="auto", hidden=False, memory=False, limits=[])
        for name in profile.traces]))


def on_plain_screen(profile: Profile, failed: dict, tail: list[dict]) -> list[dict]:
    """The rest of a run after S2VNA refused its screen: the plain one with the same de-embedding, then the same sweeps on it."""
    plain = plain_screen(profile)
    item = {**(failed.get("item") or {}), "plain_screen": True}
    steps = [screen_step(plain, item, failed["args"].get("deembed"))]
    for found in tail:
        args = {**found["args"], "screen_hash": screen_hash(plain)} if found["op"] == "capture" else found["args"]
        steps.append({**found, "args": args, "item": {**(found.get("item") or {}), "plain_screen": True}})
    return steps


def deembed_off(profile: Profile) -> dict:
    """No adapter removal on S2VNA (the fixture simulator off)."""
    return dict(ports=[], hash=deembed_hash([]), top_hz=profile.stop_hz)


def run_meta(item: dict) -> dict:
    """The run part of a step's item (without the connection keys)."""
    return {k: v for k, v in item.items() if k not in ("target", "connection_no", "group_id", "standard", "port", "definition")}


def assembly_repeat_label(what: str) -> str:
    """Legacy (before 04.12.2026): a КБ stored «на границе» is re-measured once; the re-measure decides by itself."""
    return (f"Отключите {what}, поверните разъём примерно на 120° и подключите снова — перемер. Кабели не двигайте")


def repeat_label(number: int, what: str) -> str:
    return (f"Отключите {what}, поверните разъём примерно на 120° и подключите снова — подключение {number} из {REPEATS}. "
            "Кабели не двигайте")


# ---- gates (СТО 11.5) ------------------------------------------------------------------------------------------------

# Operator-facing reasons and the stable codes the screen translates (frontend/src/vnaBenchApi.ts REFUSALS).
REFUSAL_CODES = (
    ("Нет действующей калибровки", "calibration_expired"),
    ("Калибровка старше 4 часов", "calibration_expired"),
    ("Температура ВАЦ ушла", "temperature_drift"),
    ("Температура ВАЦ или АКМ не прочитана", "temperature_unknown"),
    ("Температура не прочитана", "temperature_unknown"),
    ("ВАЦ не готов", "not_ready"),
    ("АКМ заменён или не подключён", "acm_missing"),
    ("Статус коррекции не «Кор»", "correction_lost"),
    ("Профиль сессии изменён", "profile_changed"),
    ("ВАЦ ждёт восстановления настроек", "vna_unrestored"),   # vna_sessions.UNRESTORED_FENCE
)


def refusal_code(message: str, default: str = "refused") -> str:
    return next((code for prefix, code in REFUSAL_CODES if message.startswith(prefix)), default)

def aware(moment: datetime, now: datetime) -> datetime:
    """SQLite drops the zone of a stored moment: it was written in the clock's zone."""
    return moment.replace(tzinfo=now.tzinfo) if moment.tzinfo is None and now.tzinfo is not None else moment


def calibration_refusal(calibrated_at: datetime | None, now: datetime) -> str:
    if calibrated_at is None:
        return "Нет действующей калибровки — выполните калибровку АКМ"
    age = as_utc(now) - as_utc(aware(calibrated_at, now))
    if age < -REQUEST_OVERLAP or age > CALIBRATION_VALID:
        return "Калибровка старше 4 часов или часы изменены — откалибруйте заново (СТО ФРАК-002-2026 п. 11.5)"
    return ""


def temperature_refusal(calibration: dict | None, temperatures: dict | None, *, require_acm: bool = True) -> str:
    """Every VNA sensor within ±1 °C of the calibration; an unknown reading (null) refuses, never passes.
    `require_acm=False` after the calibration was accepted (owner 01.12.2026): the ACM is unplugged then — its
    temperature mattered at calibration time only."""
    if not calibration or not temperatures:
        return "Температура не прочитана — откалибруйте заново"
    before, now = calibration.get("vna_c") or [], temperatures.get("vna_c") or []
    if (not before or len(before) != len(now) or any(v is None for v in (*before, *now))
            or (require_acm and (calibration.get("acm_c") is None or temperatures.get("acm_c") is None))):
        return "Температура ВАЦ или АКМ не прочитана — замер не принимается, откалибруйте заново"
    if any(abs(a - b) > TEMPERATURE_DRIFT_C + 1e-9 for a, b in zip(before, now)):
        return "Температура ВАЦ ушла от калибровочной больше чем на 1 °C — откалибруйте заново (СТО п. 11.5)"
    return ""


def failed_command(row):
    """The failed (or never answered) command a Planar bench session stands on; None — it stands on something else.
    A stop that failed is one too: its command is not the interrupted step's."""
    if row.purpose != "bench" or row.snapshot.get("source") == "arinst" or row.state != "recovery_required":
        return None
    last = row.last_command
    return last if last is not None and last.status in ("failed", "uncertain") else None


def retryable(row) -> bool:
    """«Повторить» is offered: the step never reached the instrument, or repeating it cannot harm the calibration. Never
    after a stop: `restore` loads the state of before the session with its own calibration, which also reads «Кор»."""
    last = failed_command(row)
    step = row.steps[row.step] if row.step < len(row.steps) else {}
    if last is None or step.get("op") != last.op:
        return False
    error = (last.result or {}).get("error")
    if failures.follow_up(last.op, error, reissued=failures.REISSUES) != failures.RETRY:
        return False
    # An uncalibrated session has nothing to re-read, except the reading that completes a calibration.
    return failures.outcome(error) == failures.UNSENT or last.op == "device_status" or row.calibration_check_id is not None


def of_calibration(row, command) -> bool:
    """The command is a step of an ACM calibration run (the profile written before a new one included)."""
    return command.expected_step < len(row.steps) and (row.steps[command.expected_step].get("item") or {}).get("kind") == "calibration"


def leavable(row) -> bool:
    """Any other action of the operator may leave the failed step behind (`VnaSessionRepository.leave`)."""
    return retryable(row) and (row.last_command.op in failures.LEAVABLE or of_calibration(row, row.last_command))


def retry_steps(row) -> list[dict]:
    """«Повторить». An unsent step, or a reading of the device, simply runs again. Else the device is read first (the
    calibration «Кор», 4 h, VNA temperature — `retry_check`), then the same step; the step itself re-checks the profile
    and the screen on the agent (Assert-S2BenchReady)."""
    current = row.steps[row.step]
    unsent = failures.outcome((row.last_command.result or {}).get("error")) == failures.UNSENT
    if unsent or current["op"] == "device_status":
        return [current]
    return [step("device_status", item=dict(kind="retry_check", retry_op=current["op"])), current]


def device_refusal(status: dict, acm_serial: str, traces, *, at_calibration: bool = False) -> str:
    """A reading of the device (protocol v2 `device_status`). The ACM identity is checked only when the calibration is
    accepted (`at_calibration`): after that the operator unplugs it (USB and RF) and connects adapters and the item —
    the calibration stays valid by time (4 h), VNA temperature and the profile (СТО 11.5; owner 01.12.2026). Another
    ACM appearing later matters only for the next calibration."""
    if not status.get("ready"):
        return "ВАЦ не готов (строка состояния S2VNA не «Готов»)"
    acm = status.get("acm") or {}
    if at_calibration and acm.get("serial") != acm_serial:
        return "АКМ заменён или не подключён по USB — откалибруйте заново"
    correction = status.get("correction") or {}
    bad = [name for name in traces if correction.get(name) != "COR"]
    if bad:
        return f"Статус коррекции не «Кор» на {', '.join(bad)} — работа при «К?»/«К!» запрещена, откалибруйте заново"
    return ""


# ---- СИ (переход) --------------------------------------------------------------------------------------------------

def series_fmax_hz(name: str) -> float:
    """12.2.3: SMA, 3,5 мм and N — 18 GHz; TNC — 11 GHz; BNC — 4 GHz (the bench program's name rule)."""
    if re.search(r"(?i)\bBNC\b|\b(?:SB|TB|B)-\d", name or ""):
        return 4e9
    if re.search(r"(?i)\bTNC\b|\b(?:ST|TN|T)-\d", name or ""):
        return 11e9
    return 18e9


def fmax_hz(name: str, series_cap_ghz: float | None, norm: Norm | None, profile: Profile,
            requested_ghz: float | None = None) -> float:
    """The upper frequency of an item: the series, the norm band and the swept band; the operator may only lower it."""
    top = min(series_fmax_hz(name), profile.stop_hz)
    if series_cap_ghz:
        top = min(top, series_cap_ghz * 1e9)
    if norm is not None:
        top = min(top, norm.to_ghz * 1e9)
    if requested_ghz is not None:
        if not math.isfinite(requested_ghz) or requested_ghz * 1e9 > top + 1 or requested_ghz <= 0.01:
            raise ProductionValidationError(f"Верхняя частота должна быть больше 0,01 ГГц и не выше {top / 1e9:g} ГГц")
        top = requested_ghz * 1e9
    if top <= profile.start_hz:
        raise ProductionValidationError("Верхняя частота ниже начала полосы калибровки")
    return top


def reversed_two_port(data: TwoPort) -> TwoPort:
    """A fixture standing reversed: its side 2 faces VNA port 1."""
    return TwoPort(data.frequencies, data.s22, data.s12, data.s21, data.s11)


def session_grid(profile: Profile) -> tuple[float, ...]:
    """The frequencies S2VNA sweeps for a linear profile."""
    step = (profile.stop_hz - profile.start_hz) / (profile.points - 1)
    return tuple(profile.start_hz + step * i for i in range(profile.points))


def oriented_adapter(data: TwoPort, reversed_: bool, frequencies, what: str) -> Resampled:
    """The adapter file on the session points (СТО 12.5.3, изм. 1: its own points, phase-safe interpolation, the first
    point held down to 1 МГц), turned when its side 2 faces VNA port 1."""
    found = resample(data, frequencies, what)
    return replace(found, data=reversed_two_port(found.data)) if reversed_ else found


def assembly_without_adapters(raw: TwoPort, left: list[TwoPort], right: list[TwoPort]) -> TwoPort:
    """12.5.4: the КБ at its own connectors — the stand adapters removed by T-matrices on the same points
    (`left` from VNA port 1 toward the КБ, `right` from VNA port 2 toward the КБ)."""
    return remove_fixture_chains(raw, left, right)


def adapter_data(raw: TwoPort, top_hz: float, left: TwoPort | None, right: TwoPort | None) -> TwoPort:
    """The item itself: the sweep cut at its upper frequency, fixtures removed on the very same grid (T-matrices)."""
    def cut(data):
        return select_band(data, top_hz) if data is not None else None
    return remove_fixtures(cut(raw), cut(left), cut(right))


def characterize(file_name: str, content: bytes, instrument_id, operator: dict, now: datetime) -> Characterization:
    file = InstrumentFile(id=uuid4(), instrument_id=instrument_id, kind=InstrumentFileKind.OTHER, file_name=file_name,
                          size=len(content), uploaded_at=as_utc(now), uploaded_by=UUID(str(operator["id"])),
                          uploaded_by_name=operator["name"], content=content)
    measured = characterization(file)
    if measured is None:
        raise ProductionValidationError("Файл замера не читается как двухпортовый замер ВАЦ")
    return measured


def verdict_of(application: Application) -> str:
    """13.3 over VSWR and loss (one measurement decides, owner 04.12.2026): any point above norm + U fails, else pass;
    without a norm or below the VNA accuracy there is no conclusion."""
    statuses = {a.status for a in (application.check, application.loss_check) if a is not None}
    for status in ("fail", "border", "pass"):
        if status in statuses:
            return status
    return "not_judged"


def application_view(application: Application) -> dict:
    check, loss = application.check, application.loss_check
    return dict(fit_ghz=application.fit_ghz, limit_ghz=application.limit_ghz, range_line=application.range_line,
                vswr_status=check.status if check else None, vswr_line=check.brief if check else "",
                vswr_uncertainty=check.uncertainty if check else None, vswr_spread=application.vswr_spread,
                vswr_spread_text=spread_text(application.vswr_spread),
                loss_status=loss.status if loss else None, loss_line=loss.brief if loss else "",
                bands=[dict(stop_ghz=s.stop_ghz, vswr=_finite(s.vswr), loss_db=_finite(s.loss_db)) for s in application.bands])


def _finite(value: float) -> float | None:
    return value if math.isfinite(value) else None


# ---- 6650F27 (разд. 14, ежемесячно) ---------------------------------------------------------------------------------

def kit_standard(definition: dict) -> KitStandard:
    return KitStandard(definition["type"], definition["delay"], definition["loss"], definition["z0"],
                       tuple(definition["c"]), tuple(definition["l"]), definition.get("label", ""))


def kit_choice(standards: list[dict], selection: dict[str, str]) -> list[tuple[str, int, dict]]:
    """Which standard is connected where: OPEN, SHORT, LOAD on ports 1 and 2, then a thru. One candidate of a type is
    taken as is; several (both genders, MA6666A/B/C) need the operator's choice by the gender of the cable ends."""
    plan = []
    for kind, port in KIT_ORDER:
        candidates = [s for s in standards if s["type"] == kind]
        if not candidates:
            raise ProductionValidationError(f"В описании набора нет меры {kind}")
        key = kind if kind == "THRU" else f"{kind}_{port}"
        chosen = selection.get(key)
        if chosen is not None:
            candidates = [s for s in candidates if s.get("label") == chosen]
            if len(candidates) != 1:
                raise ProductionValidationError(f"Мера «{chosen}» для {key} не найдена в наборе (или не единственная)")
        elif len(candidates) > 1:
            labels = ", ".join(s.get("label") or "без названия" for s in candidates)
            raise ProductionValidationError(f"Выберите меру {key} по полу разъёма на конце кабеля: {labels}")
        plan.append((kind, port, candidates[0]))
    return plan


def kit_label(kind: str, port: int, standard: dict, number: int) -> str:
    where = f"к порту {port}" if port else "между концами кабелей"
    return (f"Подключите {standard.get('label') or kind} ({kind}) {where} — подключение {number} из {REPEATS}, "
            "каждый раз с поворотом на 120°")
