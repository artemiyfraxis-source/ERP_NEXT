"""«ВАЦ — рабочее место» from ERP: a bench session (purpose='bench', protocol v2), one ACM calibration, many items.

S3: open a session (the station: S2VNA card, its PC, its АКМ and two test cables) → profile → «подключите АКМ» →
acm_calibrate → «Кор» → the device read again (judged here) → journal row «только калибровка» (form В.1) → calibrated.
The confidence test and LOAD on each port after the ACM were dropped by the owner (26.11.2026); an old session that
still holds those steps is shown and judged as before. Before every item the calibration must still hold (п. 11.5): < 4 h, ±1 °C, the
same ВАЦ/АКМ, the same profile, «Кор»; a failed weekly/monthly control stops measurements (разд. 14).
S4: items — a СИ (переход, 12.2/13.1/13.3, «на границе» → 12.4 three connections, «Записать в карточку»), a КБ
position (12.3 through the ОТК VSWR record), and checks — weekly control standard, monthly 6650F27.

The screen's contract is `frontend/src/vnaBenchApi.ts` (S5): every POST queues agent work and returns the state at once,
the screen polls `GET state`; refusals are `detail: {code, message}`. Each accepted capture is judged in the agent's
result request in the same unit of work as its receipt (journal row, matings, VSWR attempt, the session's next step).
Arinst v3 selects a separate diagnostic state DTO and preserves raw receipt artifacts. Quality save endpoints
remain blocked until characterized standards and an independent physical bench comparison are commissioned.
"""

from __future__ import annotations

from collections.abc import Collection
from contextlib import contextmanager
from dataclasses import asdict, dataclass, fields
from datetime import date, datetime, time, timedelta
from decimal import ROUND_CEILING, Decimal
from heapq import nlargest
from types import SimpleNamespace
import hashlib
import json
import logging
import math
import re
from time import monotonic
from typing import Annotated, Callable, Literal, NamedTuple
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field, field_validator
from sqlalchemy import Integer, func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import object_session

from app.modules.production import kit_characterization_run as kc
from app.modules.production import vna_bench as bench
from app.modules.production import vna_failures as failures
from app.modules.production.api import production_read_uow_factory, production_uow_factory, techcards_uow_factory
from app.modules.production.adapter_band import (adapter_band, band_points, correction_sweeps, correction_ways,
                                                 pooled_file_text)
from app.modules.production.adapter_files import adapter_file_problem
from app.modules.production.arinst_calibration import CalibrationContext
from app.modules.production.application import ConcurrentProductionUpdate
from app.modules.production.autoplan_api import references_uow_factory
from app.modules.production.domain import ProductionValidationError
from app.modules.production.infrastructure import (SqlAlchemyProductionReadUnitOfWork, ProductionInstrumentFileRow, ProductionInstrumentRow,
                                                   ProductionSerialRow, ProductionTaskRow, ProductionVswrMeasurementRow)
from app.workflows.instrument_labels import (LabelAgentOffline, LabelPrinting, queue_instrument_labels_in,
                                             withdraw_instrument_labels_in)
from app.workflows.series_names import unify_series
from app.modules.production.instrument_characterization import application, characterization, connector_line, series_cap_ghz
from app.modules.production.instrument_characterization import _date as _measurement_date_hint
from app.modules.production.instrument_norms import U_RED2_MARK, loss_uncertainty_for, norm_for, uncertainty_for, vna_model, vswr_resolvable, vswr_spread
from app.modules.production.mating_api import record_batch
from app.modules.production.mating_infrastructure import MatingBatchRow, MatingRepository
from app.modules.production.matings import end_names, resource_problem, resource_refusal, resource_text, status_for
from app.modules.production.kit_characterization_data import CharacterizationCurve
from app.modules.production.rf_infrastructure import RfDetailsRow, RfInterfaceRow, RfRepository
from app.modules.production.rf_kit_characterization import CHARACTERIZED_DEFINITION, LOADS_DEFINITION, REQUIRED_PIECES
from app.modules.production.rf_kit_characterization_infrastructure import (RfKitRepository, RfKitStandardRow,
                                                                           RfStandardCharacterizationRow)
from app.modules.production.rf_interfaces import RfDetails, RfInterface, parse_interfaces
from app.modules.production.vna_profiles import stand_limit_note
from app.modules.production.vna_port_adapters import (PortPlane, adapters_turned, cables_in_order, calibrated_part_hash, in_use, plane_record,
                                                      port_adapter_places, port_adapter_sides, port_planes, select_in_order)
from app.modules.production.vna_port_cables import SEEN_OLD, PortCablesRepository
from app.modules.production.resource_claims import ResourcesBusy
from app.modules.production.vna_planner import frequency_limit_note, rf_data_unconfirmed
from app.modules.production.traceability import (InstrumentFile, InstrumentFileKind, bare_number_candidates,
                                                 factory_number_key, instrument_number_key,
                                                 normalize_instrument_number)
from app.modules.production.vna_bench_protocol import ArinstOptions, ArinstProfile, Screen, screen_hash
from app.modules.production.vna_check_infrastructure import BENCH_SOURCE, VALUE_FIELDS, VnaCheckRepository, VnaCheckRow
from app.modules.production.vna_characterization import is_characterization_file
from app.modules.production.vna_checks import (against, CALIBRATION_ONLY_NOTE, CONFIDENCE_TX_LIMIT_DB, LOAD_LIMIT,
                                               confidence_from_receipt, expected_verdict, journal_number, load_vswr)
from app.modules.production.vna_deembed import DEEMBED_FILE, cross_check, deembed_hash, erp_reference, network_file, port_networks
from app.modules.production.vna_dsp import (TwoPort, VnaDataError, on_frequencies, read_touchstone, resample, same_frequency,
                                            select_band, summary, vswr, write_touchstone)
from app.modules.production.instrument_norms import Norm
from app.modules.production.vna_pair_split import (INNER_FACE_NOTE, split_file_name, split_info, split_mark, split_pair,
                                                   split_widening)
from app.modules.production.vna_screen_infrastructure import VnaScreenRepository, definition_of
from app.modules.production.vna_screens import ItemLimits, ScreenDef, item_limits, number_text, screen as bench_screen
from app.modules.production.vna_session_infrastructure import (VnaBenchItemRow, VnaCommandRow, VnaSessionRepository,
                                                               VnaSessionRow, protocol)
from app.modules.production.vna_sessions import (ARTIFACT_LIMIT, TERMINAL, Profile, SessionConflict, StrictModel,
                                                closed_unrestored, resolved_profile)
from app.modules.production.vswr import (AWAITING_CONTROLLER, CONFIRMATION_REASON_MAX, ITEM_BAND, REMEASURE_REQUIRED,
                                         RecordVswrCommand, VswrFileInput, awaiting_controller, awaits_confirmation, border_decision,
                                         confirm_pass, confirmation_reason, is_incomplete, readiness, record_vswr, remeasure_reason,
                                         valid_now)
from app.modules.references.coax_vswr import (GENERIC_MAKER, STATUS_OK, assembly_loss_norm, cable_card, cable_type_name,
                                              cable_types, connector_cells, connector_kind, measured_loss_norm, vswr_norm)
from app.modules.warehouse import vna_jobs
from app.modules.warehouse.agent_release import version_tuple
from app.modules.warehouse.devices import DeviceRow, VnaBindingRow, VnaControlRow, instrument_identity
from app.modules.warehouse.label_jobs import (EXPIRED, FAILED, KEEP_FINISHED, OPEN_STATUSES, WAITING_MAX,
                                              instrument_job_states)
from app.modules.warehouse.scan_agents import LIVE_FOR, ScanAgentRow
from app.modules.warehouse.scan_jobs import ScanJobClosed
from app.modules.warehouse import document_print
from app.modules.warehouse.api import warehouse_uow_factory
from app.modules.warehouse.domain import WarehouseValidationError
from app.shared.clock import SHOP_TZ, as_utc, shop_moment
from app.shared.http_auth import Principal
from app.workflows.otk_passport_print import passport_queue_principal
from app.shared.stored_files import file_response
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from .coax_vswr_api import CoaxRefs, _instrument_result, _norm_result, _task_etk, task_norm
from .otk_sample import ETK_UNREAD_REFUSAL, read_task_etk
from .techcard_build import load_coax_refs
from .vna_capture_instrument import arinst_station, capture_instrument
from .vna_measurement_api import Factory, Now, Person, _expire
from .vna_plan_api import vna_plan
from . import vna_band_correction as band_correction, vna_stand_api as stand_api
from .vna_stand import mating_key

router = APIRouter(tags=["production"])
PREFIX = "/api/production/vna-bench"
Techcards = Annotated[Callable | None, Depends(techcards_uow_factory)]
ReadFactory = Annotated[Callable, Depends(production_read_uow_factory)]   # GETs: no production write lock (prod 23.11)


def recovery_uow_factory(request: Request) -> Callable:
    """The WRITING unit of work, handed to a GET only for the lazy watchdog (`expire`): it is entered when a session
    really is due for recovery (`expiry_due` is asked on the read unit of work first), never on an ordinary poll."""
    return production_uow_factory(request)


RecoveryFactory = Annotated[Callable, Depends(recovery_uow_factory)]
Refs = Annotated[Callable | None, Depends(references_uow_factory)]
MEASURING = ("instrument", "assembly", "kit_characterization", "adhoc")   # stopped by a failed weekly/monthly control (разд. 14)
ITEMS = ("instrument", "assembly", "adhoc")
ADHOC_PARTS = ("connector_a", "connector_b", "cable", "length_mm")   # an own assembly is the same one by its parts
ADHOC_NUMBER_MAX = 64   # заводской № своей сборки (производственный — до 128 в `production_serials`)
# "flex" stays only to show the bend checks already made (history, an old open session); it is no longer started.
CHECKS = {"flex": "flex", "weekly": "control_standard", "monthly": "kit_standards"}
CHECK_NAMES = {v: k for k, v in CHECKS.items()}
SWEPT_ON_SCREEN = (*ITEMS, "control_standard", "kit_standards")   # the bend check memorizes graphs of its own screen
LOG = logging.getLogger(__name__)
JUDGE_ERRORS = (ProductionValidationError, VnaDataError, ValueError, KeyError)
VERDICT_CODES = {"pass": "pass", "border": "border", "fail": "fail", "not_judged": "not_assessed"}
OP_LABELS = {"prepare": "сохранение настроек оператора", "apply_profile": "профиль стимула",
             "begin_calibration": "подготовка калибровки", "acm_calibrate": "калибровка АКМ",
             "save_calibration": "проверка коррекции «Кор»", "acm_confidence": "доверительный тест АКМ",
             "apply_screen": "экран ERP на приборе", "device_status": "чтение прибора", "capture": "развёртка",
             "store_memory": "запоминание графиков", "read_kit": "чтение описания мер", "release": "закрытие сеанса",
             "abort": "остановка", "restore": "возврат настроек оператора"}
class Refusal(Exception):
    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def _agent_code(message: str) -> str:
    if "Подключённый ВАЦ с нужным серийным номером не найден" in message:
        return "vna_not_connected"
    if "Агент на закреплённом ПК не отвечает" in message:
        return "agent_offline"
    if "не закреплён" in message:
        return "station_setup"
    if "Привязка ВАЦ изменилась" in message:
        return "conflict"
    if "Метод калибровки не подтверждён" in message:
        return "agent_capability_missing"
    if "версии 1" in message or "не поддерживает рабочее место" in message:
        return "agent_old"
    if "серийный" in message.lower():
        return "serial_changed"
    if "занят" in message or "Сначала завершите" in message:
        return "device_busy"
    return "refused"


@contextmanager
def _refusals():
    try:
        yield
    except Refusal as error:
        raise HTTPException(error.status, {"code": error.code, "message": error.message}) from error
    except HTTPException:
        raise
    except KeyError as error:
        raise HTTPException(404, {"code": "not_found", "message": str(error.args[0]) if error.args else "Не найдено"}) from error
    except ScanJobClosed as error:
        raise HTTPException(409, {"code": _agent_code(str(error)), "message": str(error)}) from error
    except SessionConflict as error:
        text = str(error)
        code = "stale" if "изменилась" in text else bench.refusal_code(text, "conflict")
        raise HTTPException(409, {"code": code, "message": text}) from error
    except stand_api.StandRefused as error:   # #1548: the reasons one by one beside the text
        raise HTTPException(422, {"code": "invalid", "message": str(error), "problems": error.problems}) from error
    except (ValueError, ProductionValidationError) as error:
        raise HTTPException(422, {"code": bench.refusal_code(str(error), "invalid"), "message": str(error)}) from error


# ---- inputs (frontend/src/vnaBenchApi.ts) ----------------------------------------------------------------------------

class Cable(StrictModel):
    instrument_id: UUID
    end: Literal["A", "B"] = "B"   # the side of the cable toward the item (RF interface order in its card)


class AssemblyProfile(StrictModel):
    task_id: UUID
    operation_id: UUID | None = None


class CharacterizationTarget(StrictModel):
    kit_id: UUID   # СИ.004 SMA-MF06


class SessionInput(StrictModel):
    """Everything optional: by default the station is the S2VNA card with its accessories (АКМ, two test cables)."""
    agent_id: str | None = Field(default=None, min_length=1, max_length=80)
    instrument_id: UUID | None = None
    acm_id: UUID | None = None
    cables: list[Cable] | None = Field(default=None, min_length=2, max_length=2)
    # Calibrate on the ETK band of this КБ (СТО прил. А.2); without it — the «ОТК — переход» grid (СИ and checks).
    assembly: AssemblyProfile | None = None
    # «Характеристика мер»: the SMA-MF06 kit, calibrated on the 1 MHz grid «до 3 ГГц», then «3–6 ГГц».
    characterization: CharacterizationTarget | None = None
    arinst_profile: ArinstProfile | None = None
    # The full grid 1 МГц – 18 ГГц with a step not coarser than this (прил. А.2 of the КБ chosen next; owner 02.12.2026).
    step_mhz: float | None = Field(default=None, gt=0, le=1000)
    # The ports whose permanent adapter is off: the АКМ goes on the free end of the cable there (owner 22.12.2026). It is
    # part of the calibration, so it is chosen here and never changes within the session.
    without_port_adapter: list[Literal[1, 2]] = Field(default_factory=list, max_length=2)
    # The version of «Кабели на портах» the screen showed (`stand.port_cables`): another one now — nothing opens. None — an
    # older screen, not compared.
    cables_version: int | None = Field(default=None, ge=0)


class Version(StrictModel):
    version: int = Field(ge=1, strict=True)


MAX_FIXTURES = 3   # fixtures per side of a СИ: 3,5 F–F + a simple SMA adapter, one spare (owner 03.12.2026)


class Fixture(StrictModel):
    instrument_id: UUID
    reversed: bool | None = None   # port 1: its side 2 faces the VNA; port 2: its side 1 does. None — the request does not say


class Target(StrictModel):
    kind: Literal["instrument", "assembly", "adhoc"]
    instrument_id: UUID | None = None
    number: str = ""
    name: str = ""
    serial_number: str | None = None
    task_id: UUID | None = None
    task_number: str = ""
    position: int | None = Field(default=None, ge=1, le=1_000_000)
    serial: str | int | None = None
    item: str = ""
    operation_id: UUID | None = None
    # СИ only (12.2): the fixture chain and a lower upper frequency than the series/norm allow. One fixture (old
    # clients) or a list from the VNA port toward the item, at most MAX_FIXTURES per side (owner 03.12.2026).
    left: Fixture | Annotated[list[Fixture], Field(max_length=MAX_FIXTURES)] | None = None
    right: Fixture | Annotated[list[Fixture], Field(max_length=MAX_FIXTURES)] | None = None
    fmax_ghz: float | None = Field(default=None, gt=0, le=1000)
    # «Собрать сборку из базы» (adhoc): разъёмы сторон А и Б, кабель и длина из справочников.
    connector_a: str = Field(default="", max_length=120)
    connector_b: str = Field(default="", max_length=120)
    cable: str = Field(default="", max_length=120)
    length_mm: float | None = Field(default=None, gt=0, le=1_000_000)
    # «Своя сборка»: заводской № по выбору человека (владелец 17.12.2026, «FRX.M.x.SMSF.1») — текст как набран, без формата;
    # пусто — без номера. Другим объектам не нужен — сервер его не читает.
    factory_number: str | None = Field(default=None, max_length=300)   # обрезанный — до ADHOC_NUMBER_MAX (`adhoc_number`)
    # КБ and «своя сборка»: the stand adapter the operator put on the cable of port 1 / port 2 (owner 02.12.2026: the
    # planner's guess is only the default); it must be an adapter of the same kind as the plan's on that port.
    port1: UUID | None = None
    port2: UUID | None = None
    # СИ of another series (T6, main 04.12.2026): the partner adapter B screwed to the item A by their foreign faces; the
    # pair is measured SMA to SMA and split into two halves, each written to its own card.
    pair_with: UUID | None = None
    # «Своя сборка», ручная цепочка (владелец 17.12.2026): переходы каждого порта по порядку от порта к изделию; [] — напрямую,
    # None — автоподбор. `chain_confirmed` — человек подтвердил предупреждения цепочки (износ прецизионного перехода,
    # переход без поправки).
    chain1: Annotated[list[UUID], Field(max_length=MAX_FIXTURES)] | None = None
    chain2: Annotated[list[UUID], Field(max_length=MAX_FIXTURES)] | None = None
    chain_confirmed: bool = False
    # Display-only keys the server itself puts into an item's target (`_run_view`): the screen sends that target back
    # as is after a reload (prod 04.12.2026: «HTTP 422» under a recorded СИ.057). Accepted and ignored.
    ports: str | None = Field(default=None, max_length=500, exclude=True)
    pair_number: str | None = Field(default=None, max_length=120, exclude=True)
    kit: str | None = Field(default=None, max_length=40, exclude=True)   # `resolve` answers it with every СИ (22.12.2026)

    @field_validator("factory_number")
    @classmethod
    def _factory_number(cls, value: str | None) -> str | None:
        return adhoc_number(value)


class StopInput(Version):
    """«Прервать сеанс»: stopping gives the instrument back its state of before the session, with the calibration of then."""
    drop_calibration: bool = False   # the operator confirmed that the valid calibration of the session is lost


class ChainInput(Version):
    # The `chain_token` of the plan the screen showed: sent back, the measurement starts only through that very chain
    # (`_refuse_changed_chain`); absent (a screen that does not send it yet) — nothing is compared.
    chain_token: str | None = Field(default=None, min_length=1, max_length=1000)


class KitFixture(StrictModel):
    instrument_id: UUID
    reversed: bool | None = None   # port 1 side: its side 2 faces the cable; port 2 side: its side 1 faces the cable


class KitSubject(StrictModel):
    standard_id: UUID | None = None    # a registered piece of the session's kit …
    fixture_id: UUID | None = None     # … or an F–F fixture itself, between the two cable ends
    fixtures: list[KitFixture] = Field(default_factory=list, max_length=2)   # male pieces: port 1 side first


class RetryInput(ChainInput):
    """«Повторить» says what the screen has chosen (22.12.2026): the object of «Измерить», the piece of «Снять» or the check it
    goes through. The sweep measures whatever is between the cables now — `_refuse_another_object`."""
    target: Target | None = None
    capture: KitSubject | None = None
    check_id: str | None = Field(default=None, max_length=40)
    mode: Literal["reference"] | None = None   # said by a window that knows a new reference curve (`vna_bench_checks.NextInput`)


class ItemInput(ChainInput):
    target: Target
    # «Измерить заново» (СТО ФРАК-002 п. 12.4.1, 0258): причина контролёра — обязательна, если объект уже измерен.
    reason: str = Field(default="", max_length=600)


class PlanInput(StrictModel):
    target: Target


class ResolveInput(StrictModel):
    query: str = Field(min_length=1, max_length=200)


class ShowScreenInput(Version):
    screen_id: UUID


class PreviewInput(Version):
    target: Target


class PortsInput(Version):
    """The stand adapters mounted on the cables of port 1 / 2 for the whole session; None — the plan's own pick."""
    port1: UUID | None = None
    port2: UUID | None = None


class StandLink(StrictModel):
    instrument_id: UUID
    # Its side 2 faces VNA port 1 (port 1) / its side 1 faces port 2 (port 2). None — not said: never taken for «as measured».
    reversed: bool | None = None
    source: Literal["proposed-confirmed", "scan", "picked", "carried-over"] = "picked"


class StandInput(Version):
    """T4b: what is mounted on ONE port, from the plane toward the item ([] — nothing), and/or the mode of the stand."""
    port: Literal[1, 2] | None = None
    links: Annotated[list[StandLink], Field(max_length=8)] | None = None   # over 3 is refused in words (`declare`)
    mode: Literal["two_port", "one_port"] | None = None


# ---- station and state ---------------------------------------------------------------------------------------------

def _station(uow, instrument_id=None):
    """The bench ВАЦ: the given card or the S2VNA card with a serial bound to a PC (one bench in the shop)."""
    query = select(ProductionInstrumentRow).where(ProductionInstrumentRow.vna_app.in_(
        ("S2VNA", "Arinst VL") if instrument_id else ("S2VNA",)))
    if instrument_id is not None:
        query = query.where(ProductionInstrumentRow.id == instrument_id)
    cards = [c for c in uow.session.scalars(query.order_by(ProductionInstrumentRow.inventory_number))
             if (c.serial_number or "").strip() or c.vna_app == "Arinst VL"]
    bound = [c for c in cards if uow.session.get(VnaBindingRow, c.serial_number.strip()) is not None]
    return (bound or cards or [None])[0]


def _accessories(uow, vna_id, role):
    rf = RfRepository(uow.session)
    rows = uow.session.scalars(select(ProductionInstrumentRow).where(ProductionInstrumentRow.parent_id == vna_id)
                               .order_by(ProductionInstrumentRow.inventory_number))
    return [r for r in rows if rf.get(r.id).role == role]


def _cables_problem(cables) -> str | None:
    """Why the ports have no pair of test cables, naming what is on the VNA card («Не используется» left out); None — there are two.
    The scheme before a session and the refusal to open one say the same words."""
    in_hand = [card for card in cables if _active_adapter(card)]
    if len(in_hand) == 2:
        return None
    listed = lambda cards: ", ".join(card.inventory_number for card in cards)  # noqa: E731
    away = [card for card in cables if not _active_adapter(card)]
    now = (f"сейчас их {len(in_hand)} ({listed(in_hand)})" if in_hand else "сейчас ни одного") + (
        f"; не используются: {listed(away)}" if away else "")
    return (f"В карточке ВАЦ должно быть два тестовых кабеля — по одному на порт; {now}. "
            + ("Лишнему поставьте «Не используется» или уберите его из карточки ВАЦ" if len(in_hand) > 2
               else "Добавьте кабель в карточку ВАЦ"))


def _port_cables(uow, vna_id) -> list:
    """The test cables of the VNA port by port: by inventory number, or as a person stated the order of these two. A cable out of
    use is not on a port."""
    cards = {card.id: card for card in _accessories(uow, vna_id, "test_cable") if _active_adapter(card)}
    return [cards[key] for key in cables_in_order(cards, PortCablesRepository(uow.session).stated(vna_id))[0]]


def _session_row(uow, vna_id):
    return uow.session.scalar(select(VnaSessionRow).where(
        VnaSessionRow.instrument_id == vna_id, VnaSessionRow.purpose == "bench",
        VnaSessionRow.state.not_in(TERMINAL)).limit(1)) if vna_id else None


def _admin(principal) -> bool:
    return bool(principal.full_access and not principal.service and principal.viewer is None)


def _owned(uow, session_id, principal, *, admin_ok=False):
    """The opener's session. `admin_ok`: an administrator may also stop or recover someone else's session
    (the opener is away and the bench is stuck); such actions are journaled."""
    row = VnaSessionRepository(uow.session).get(session_id)
    if row.purpose != "bench" or (row.operator_id != principal.actor.id and not (admin_ok and _admin(principal))):
        raise KeyError("Сеанс рабочего места ВАЦ не найден")
    return row


def _actor(snapshot) -> Actor:
    operator = snapshot["operator"]
    return Actor(id=UUID(operator["id"]), name=operator["name"], department=operator["department"])


def _profile(row) -> Profile:
    _planar_only(row)
    return Profile.model_validate(row.snapshot["profile"])


def _planar_only(row):
    if row.snapshot.get("source") == "arinst":
        raise Refusal("commissioning_required", bench.ARINST_COMMISSIONING)


def _screen_loss_db(norm: dict | None, top_hz: float) -> float | None:
    """The КБ loss norm (dB) the assembly screen draws as its S21/S12 line: the same `assembly_loss_norm` the passport
    and the verdict use, at the top of the swept band; none known — no line."""
    if not norm:
        return None
    found = assembly_loss_norm(norm, top_hz / 1e6)
    value = found.get("lossMaxDb") if found.get("status") == STATUS_OK else None
    return float(value) if value is not None and float(value) > 0 else None


def _screen(uow, purpose: str) -> ScreenDef:
    """The stored default screen of a purpose (production_vna_screens; the code preset while the table is empty)."""
    return VnaScreenRepository(uow.session).default(purpose, upgrade=not isinstance(uow, SqlAlchemyProductionReadUnitOfWork))


def _commands(uow, row):
    return list(uow.session.scalars(select(VnaCommandRow).where(VnaCommandRow.session_id == row.id)
                                    .order_by(VnaCommandRow.created_at, VnaCommandRow.expected_version)))


def _latest_status(commands):
    done = [c for c in commands if c.op == "device_status" and c.status == "done"]
    return done[-1] if done else None


def _device(uow, vna, row, commands, now, *, can_transfer=False):
    serial = (vna.serial_number or "").strip() if vna else ""
    binding = uow.session.get(VnaBindingRow, serial) if serial else None
    agent = uow.session.get(ScanAgentRow, binding.machine_id) if binding else None
    live = lambda moment: moment is not None and as_utc(bench.aware(moment, now)) >= as_utc(now) - LIVE_FOR  # noqa: E731
    reports = list(uow.session.execute(select(DeviceRow, ScanAgentRow).join(ScanAgentRow).where(
        DeviceRow.kind == "s2vna", DeviceRow.device_id == serial, ScanAgentRow.legacy.is_(False))
        .order_by(DeviceRow.last_seen.desc(), ScanAgentRow.machine_id))) if serial else []
    device = next((d for d, pc in reports if binding and pc.machine_id == binding.machine_id), None)
    agent_online = bool(agent and not agent.legacy and live(agent.last_seen))
    vna_online = bool(agent_online and device and device.present and live(device.last_seen))
    last_device, last_pc = reports[0] if reports else (None, None)
    targets = [dict(id=pc.machine_id, pc=pc.pc_name or pc.machine_id, version=pc.version,
                    vna=dict(name=d.name, ready=True)) for d, pc in reports
               if binding and pc.machine_id != binding.machine_id and live(pc.last_seen) and d.present
               and live(d.last_seen) and (device is None or as_utc(d.last_seen) > as_utc(device.last_seen))]
    transfer_blocked = bool(targets and VnaSessionRepository(uow.session).active(vna.id, serial))
    status = _latest_status(commands)
    reading = status.result if status and vna_online and row and row.machine_id == binding.machine_id else {}
    temperatures = reading.get("temperatures")
    if temperatures is None and row is not None and row.calibration_temps:
        temperatures = row.calibration_temps
    refusal = None
    if vna is None:
        refusal = dict(code="station_setup", message="В реестре нет карточки ВАЦ S2VNA с заводским номером")
    else:
        try:   # lock=False: the station check is read-only here (the binding row lock is a write)
            vna_jobs.control_station(uow.session, serial, now, methods={"acm"}, ops=set(bench.SESSION_OPS), lock=False)
        except ScanJobClosed as error:
            refusal = dict(code=_agent_code(str(error)), message=str(error))
    if refusal and refusal["code"] == "vna_not_connected":
        seen = (f" Последний раз виден {_shop_text(last_device.last_seen, now)}"
                f" на {last_pc.pc_name or last_pc.machine_id}." if last_device else "")
        refusal["message"] = f"ВАЦ не подключён.{seen} Включите ВАЦ, подключите USB и запустите S2VNA."
    model = row.snapshot.get("vna_model") if row else (vna_model(f"{vna.name} {vna.doc_designation or ''}") if vna else "")
    acm = reading.get("acm")
    bound_pc = (agent.pc_name or agent.machine_id) if agent else None
    return dict(pc_name=bound_pc, bound_pc=bound_pc, bound_agent_id=binding.machine_id if binding else None,
                agent_online=agent_online, vna_online=vna_online,
                agent_last_seen=bench.aware(agent.last_seen, now) if agent else None,
                agent_ip=(agent.ip_lan or agent.ip_seen) if agent else None,
                last_seen_pc=(last_pc.pc_name or last_pc.machine_id) if last_pc else None,
                last_seen_at=bench.aware(last_device.last_seen, now) if last_device else None,
                transfer=dict(serial=serial, owner_id=binding.machine_id, agents=targets)
                if can_transfer and targets and not vna_online and not transfer_blocked else None,
                transfer_blocked_reason="Сначала завершите сеанс ВАЦ на закреплённом ПК, затем перенесите прибор"
                if can_transfer and transfer_blocked and not vna_online else None,
                agent_version=agent.version if agent else None,
                instrument_number=vna.inventory_number if vna else "", instrument_id=str(vna.id) if vna else None,
                model=f"Planar {model}" if model else (vna.name if vna else ""),
                serial=serial if vna_online else None,
                s2vna_ready=reading.get("ready") if reading else (True if vna_online else None),
                warmup_min=reading.get("warmup_min"), temperatures=temperatures,
                acm=dict(model=acm["model"], serial=acm["serial"]) if acm else None, refusal=refusal,
                read_at=status.finished_at if status else None)


# «Закрыть без ВАЦ» (04.12.2026): a stopped session whose VNA is gone, closed by an admin without the operator's backup.
CLOSE_WITHOUT_VNA_AFTER = timedelta(minutes=10)
CLOSE_WITHOUT_VNA_AGENT = "2.15.0"   # older agents drop owner.json on `aborted` without restoring the settings


def _shop_text(moment, now) -> str:
    """«22.12 14:05» — момент по времени цеха (все часы ERP — время цеха, пояс не подписывается)."""
    return f"{as_utc(bench.aware(moment, now)).astimezone(SHOP_TZ):%d.%m %H:%M}"


def _close_without_vna_refusal(uow, principal, row, commands, now) -> Refusal | None:
    """Why «Закрыть без ВАЦ» is not allowed now (None — allowed): admin, `aborting`, nothing claimed by the agent, the VNA
    off for ≥ 10 min on the session's PC and an agent there that restores the backup itself (≥ 2.15.0)."""
    if not _admin(principal):
        return Refusal("forbidden", "Закрыть без ВАЦ может только администратор", 403)
    if row.purpose != "bench" or row.state != "aborting" or protocol(row) == 3:
        return Refusal("stale", "Закрыть без ВАЦ можно только остановленный сеанс, который ждёт ВАЦ — экран обновлён")
    open_commands = [c for c in commands if c.status in ("pending", "claimed")]
    if any(c.status == "claimed" for c in open_commands):
        return Refusal("device_busy", "Агент уже взял команду остановки — дождитесь её завершения")
    live = lambda moment: moment is not None and as_utc(bench.aware(moment, now)) >= as_utc(now) - LIVE_FOR  # noqa: E731
    agent = uow.session.get(ScanAgentRow, row.machine_id)
    device = uow.session.get(DeviceRow, (row.machine_id, "s2vna", row.instrument_serial))
    agent_online = bool(agent and not agent.legacy and live(agent.last_seen))
    if agent_online and device and device.present and live(device.last_seen):
        return Refusal("vna_online", "ВАЦ на связи — агент сам выполнит остановку и вернёт настройки")
    # The VNA was last seen then; never seen on that PC — the stop has waited since it was queued.
    since = device.last_seen if device else max((c.created_at for c in open_commands), default=row.updated_at)
    if as_utc(bench.aware(since, now)) > as_utc(now) - CLOSE_WITHOUT_VNA_AFTER:
        return Refusal("too_early", "ВАЦ пропал меньше 10 минут назад — закрыть без ВАЦ можно после "
                       + _shop_text(bench.aware(since, now) + CLOSE_WITHOUT_VNA_AFTER, now))
    version = agent.version if agent else ""
    if version_tuple(version) < version_tuple(CLOSE_WITHOUT_VNA_AGENT):
        pc = (agent.pc_name or agent.machine_id) if agent else row.machine_id
        return Refusal("agent_restore_old", f"Агент на ПК {pc} версии {version or 'неизвестной'} — нужна {CLOSE_WITHOUT_VNA_AGENT} или "
                       "новее: старый агент снял бы владение прибором без возврата настроек")
    return None


def _restore_fence(uow, principal, vna) -> dict | None:
    """The instrument's last session was closed without its VNA and its settings are not back yet: no new session opens
    until the agent restores them (it does so itself when the VNA is connected) or an admin waives a lost backup."""
    if vna is None:
        return None
    row = VnaSessionRepository(uow.session).unrestored(vna.id, (vna.serial_number or "").strip())
    if row is None:
        return None
    unrestored = row.snapshot.get("unrestored") or {}
    agent = uow.session.get(ScanAgentRow, row.machine_id)
    return dict(session_id=str(row.id), version=row.version, closed_at=unrestored.get("at"), closed_by=unrestored.get("by"),
                pc=(agent.pc_name or agent.machine_id) if agent else row.machine_id,
                note="ждёт восстановления настроек прошлого сеанса", can_waive_restore=_admin(principal))


def _calibration(row, now):
    if row is None:
        return dict(valid=False, calibrated_at=None, valid_until=None, reason="Сеанс не открыт", temperatures=None)
    reason = bench.calibration_refusal(row.calibrated_at, now)
    return dict(valid=not reason, calibrated_at=row.calibrated_at,
                valid_until=(as_utc(bench.aware(row.calibrated_at, now)) + bench.CALIBRATION_VALID
                             if row.calibrated_at else None),
                reason=reason or None, temperatures=row.calibration_temps)


def _due(uow, vna, row, now):
    if vna is None:
        return []
    # The weekly and monthly controls only: the bend check after every calibration was dropped by the owner (26.11.2026).
    statuses = {"ok": "ok", "overdue": "overdue", "never": "due", "failed": "failed"}
    return [dict(kind=CHECK_NAMES[d["kind"]], due_at=d["due_at"], last_at=d["last_at"], status=statuses[d["status"]],
                 annulled=d["annulled"])
            for d in VnaCheckRepository(uow.session).due(vna.id, now)]


def _runs(row) -> list[dict]:
    seen, runs = set(), []
    for index, step in enumerate(row.steps):
        item = step.get("item") or {}
        if item.get("run_id") and item["run_id"] not in seen:
            seen.add(item["run_id"])
            runs.append({**bench.run_meta(item), "first_step": index})
    return runs


def _run_steps(row, run_id):
    return [(i, s) for i, s in enumerate(row.steps) if (s.get("item") or {}).get("run_id") == run_id]


def _run_screen(row, run_id) -> Screen:
    applied = [s for _, s in _run_steps(row, run_id) if s["op"] == "apply_screen"]
    return Screen.model_validate(applied[-1]["args"]["screen"])


def _latest_run(row, kinds):
    runs = [r for r in _runs(row) if r["kind"] in kinds]
    return runs[-1] if runs else None


def _command_for(commands, index):
    found = [c for c in commands if c.expected_step == index]
    return found[-1] if found else None


def _status(command) -> str:
    if command is None:
        return "pending"
    return {"done": "passed", "failed": "failed", "uncertain": "refused", "cancelled": "refused"}.get(command.status, "running")


def _refusal(row, run, all_runs):
    """An unfinished run refused: the latest one shows the session's reason, an older one was left."""
    if all_runs and all_runs[-1]["run_id"] == run["run_id"]:
        if row.error and row.error.startswith("Пару нельзя разделить"):   # vna_pair_split.SplitRefusal (T6)
            return dict(code=PAIR_SPLIT_REFUSAL, message=row.error)
        steps = _run_steps(row, run["run_id"])
        if bench.failed_command(row) is not None or (not row.error and steps and steps[-1][1].get("left")):
            # Its command failed. Why and what to press the session says once (`_failure`); a refused item is measured anew
            # (`benchMainAction` of the screen: without a refusal it would ask for the next connection of a series).
            return dict(code="refused", message="Замер не снят: ВАЦ не выполнил шаг")
        return dict(code=bench.refusal_code(row.error), message=row.error) if row.error else None
    return dict(code="stopped", message="Прервано — начат следующий объект или проверка")


def _steps_view(uow, row, commands, items):
    """The calibration's steps for the screen: since 26.11.2026 one «Калибровка АКМ» (acm_calibrate → «Кор» → the
    device reading that makes it valid); an old session that still holds the confidence test and LOAD shows all four."""
    calibration = _latest_run(row, ("calibration",))
    if calibration is not None and row.calibration_check_id is not None:
        # A recalibration that failed before it began left the accepted one in force: that one is the session's calibration.
        failed = {(s.get("item") or {}).get("run_id") for s in row.steps if s.get("left")}
        if bench.failed_command(row) is not None and row.step < len(row.steps):
            failed.add((row.steps[row.step].get("item") or {}).get("run_id"))
        calibration = next((r for r in reversed(_runs(row)) if r["kind"] == "calibration" and r["run_id"] not in failed), calibration)
    if calibration is None:
        # Not started yet: it starts only on the «Калибровать АКМ» click (`run_step`) — shown pending, as before.
        return [_step_view(row, "calibration", "pending", None, None)] if row.snapshot.get("acm") else []
    indexes = {s["op"]: i for i, s in _run_steps(row, calibration["run_id"])}
    if "acm_confidence" not in indexes:
        return [_calibration_step(uow, row, commands, calibration, indexes)]
    loads = [(i, s) for i, s in enumerate(row.steps) if (s.get("item") or {}).get("calibration_run") == calibration["run_id"]]
    view = []
    for key, index in (("calibration", indexes.get("acm_calibrate")), ("confidence", indexes.get("acm_confidence")),
                       ("load_port1", next((i for i, s in loads if s["item"]["target"] == "port1"), None)),
                       ("load_port2", next((i for i, s in loads if s["item"]["target"] == "port2"), None))):
        command = _command_for(commands, index) if index is not None else None
        status, text = _status(command), None
        if index is None or index >= len(row.steps):
            status = "refused" if row.error else "pending"
        if key == "confidence" and command is not None and command.status == "done":
            check = confidence_from_receipt(command.result)
            status = "passed" if check.passed else "failed"
            text = (f"передача {number_text(check.tx_dev_db, 3)} дБ {against(check.tx_dev_db, CONFIDENCE_TX_LIMIT_DB)} 0,1"
                    + (f"; отражение {number_text(check.rx_dev_db, 3)} дБ {'≤' if check.rx_passed else '>'} 0,4/0,5"
                       if check.rx_dev_db is not None else ""))
        if key.startswith("load") and command is not None and command.status == "done":
            found = next((it for it in items if it.command_id == command.id), None)
            if found is not None and found.verdict is not None:
                status = "passed" if found.verdict == "pass" else "failed"
                text = f"КСВН {number_text(found.result['vswr'], 4)} {against(found.result['vswr'], LOAD_LIMIT)} 1,06"
        view.append(_step_view(row, key, status, text, command))
    return view


def _calibration_step(uow, row, commands, calibration, indexes) -> dict:
    """One step over the whole calibration run: running while any of its commands is, passed once the closing device
    reading was accepted (its journal row exists), failed when a command or the judgement refused it."""
    run_commands = [c for i, _ in _run_steps(row, calibration["run_id"]) if (c := _command_for(commands, i)) is not None]
    final = indexes.get("device_status")
    last = run_commands[-1] if run_commands else None
    if any(c.status in ("pending", "claimed") for c in run_commands):
        status = "running"
    elif last is None:
        status = "pending"
    elif last.status != "done":
        # The instrument refused a step of it and the session went on (`_after_failure`): why, beside the button.
        status = "refused" if any(s.get("left") for _, s in _run_steps(row, calibration["run_id"])) else _status(last)
    elif final is None or last.expected_step != final:
        # The judgement cut the calibration short (e.g. a grid the ACM cannot cover), or the ACM is still to connect.
        status = "failed" if final is None else "pending"
    else:
        accepted = VnaCheckRepository(uow.session).by_source(f"{BENCH_SOURCE}{last.id}") is not None
        status = "passed" if accepted else "failed"
        if accepted and row.calibration_check_id is None:
            status = "pending"   # dropped since (another characterization pass): the next one waits for the click
    return _step_view(row, "calibration", status, None, last if status != "pending" else None)


def _step_view(row, key, status, text, command) -> dict:
    refusal = None
    if status in ("failed", "refused") and row.error:
        refusal = dict(code=bench.refusal_code(row.error), message=row.error)
    if command is not None and command.status == "failed":
        error = command.result.get("error", "")
        refusal = dict(code=bench.refusal_code(error), message=failures.reason(error))
    return dict(key=key, status=status, result_text=text, refusal=refusal,
                finished_at=command.finished_at if command else None)


def _failure(uow, row, commands, now, can_retry: bool) -> dict | None:
    """The failed command the session stands on: what happened and what to do in the operator's words, the raw text of the
    agent apart (`detail`, for «Подробности»). Also a recalibration refused before it began — the calibration before it goes
    on, so no step of the screen would say why. None — the last command did not fail, or its own step shows the reason."""
    last = commands[-1] if commands else None
    if last is None or last.status not in ("failed", "uncertain") or not row.error or not (
            row.state == "recovery_required" or (row.state == "ready" and row.calibration_check_id and bench.of_calibration(row, last))):
        return None
    error = (last.result or {}).get("error")
    return dict(text=failures.operator_text(last.op, error, OP_LABELS.get(last.op, last.op), retry=can_retry,
                                            calibrated=not bench.calibration_refusal(row.calibrated_at, now)),
                detail=failures.operator_detail(error),
                # Any other action leaves the step behind (`_act`): not the opening or the closing of the session, and nothing
                # can be measured before there is a calibration.
                go_on=can_retry and bench.leavable(row) and not bench.calibration_refusal(row.calibrated_at, now),
                **_lost_object_view(uow, row))


def _lost_object(row) -> dict | None:
    """What the sweep still ahead of the failed step measures: «Повторить» measures this one, whatever the screen shows. None —
    a calibration, a view, the opening or the closing of a session: nothing is between the cables for them."""
    sweep = next((s for s in row.steps[row.step:] if s["op"] == "capture"), None)
    item = (sweep or {}).get("item") or {}
    return item if item.get("kind") in (*ITEMS, "kit_characterization", *CHECK_NAMES) else None


def _lost_object_view(uow, row) -> dict:
    """The lost object for the key «Повторить: <name>» and, to compare with what the screen has chosen, in the form the screen
    sends: `target` (an item's own, with the stand links that were set for it), `capture` («Характеристика мер») or `check_id` — for a
    new reference curve with its `mode`.
    `through` — its adapters in words, `chain_token` — the same as the plan's: is the chain on the screen the lost one?"""
    lost = _lost_object(row) if row.state == "recovery_required" else None
    kind = lost["kind"] if lost else None
    target, links = _target_view(uow, lost) if kind in ITEMS else None, _chain_links(row, lost) if kind in ITEMS else []
    if kind == "instrument":
        target.update({side: [dict(instrument_id=one["instrument_id"], reversed=one["reversed"]) for one in links if one["port"] == n]
                       or None for side, n in (("left", 1), ("right", 2))})
    elif kind == "adhoc" and lost["adhoc"].get("chain_manual"):
        target.update({f"chain{n}": [one["instrument_id"] for one in links if one["port"] == n] for n in (1, 2)})
    return dict(name=_object_name(uow, lost) if lost else None, target=target,
                through=_links_text(uow, links) if target else None, chain_token=_chain_token(row, lost) if target else None,
                capture=dict(standard_id=lost.get("standard_id"), fixture_id=lost.get("instrument_id"),
                             fixtures=[dict(instrument_id=f["instrument_id"], reversed=bool(f["reversed"]))
                                       for f in lost.get("fixtures") or ()]) if kind == "kit_characterization" else None,
                check_id=lost["run_id"] if kind in CHECK_NAMES else None,
                mode="reference" if kind == "control_standard" and lost.get("mode") == "reference" else None)


def _object_name(uow, item: dict) -> str:
    """What the operator has in his hands, in short: the number of a СИ (of both in a pair), the factory number of a КБ."""
    kind = item["kind"]
    if kind == "instrument":
        return " + ".join(filter(None, (item["number"], (item.get("pair") or {}).get("number"))))
    if kind == "adhoc":
        return item["adhoc"].get("factory_number") or f"«{item['adhoc']['name']}»"
    if kind == "assembly":
        number = _factory_numbers(uow, UUID(item["task_id"])).get(item["product_position"]) if item.get("task_id") else None
        return number or f"{item.get('task_item') or 'изделие'} № {item['product_position']}"
    if kind == "kit_characterization":
        through = ", ".join(f["number"] + (" развёрнута" if f["reversed"] else "") for f in item.get("fixtures") or ())
        return (item["piece_label"] if item.get("standard_id") else item["number"]) + (f" через {through}" if through else "")
    if kind == "kit_standards":
        return (f"мера {item.get('piece') or item.get('standard') or ''} набора {item.get('number') or ''}"
                + (f", порт {item['port']}" if item.get("port") else ""))
    if kind == "control_standard":
        return f"контрольный переход {item.get('number') or ''}".rstrip()
    return "проверка кабелей"   # the bend check of an old session: it has no card


def _links_text(uow, links: list[dict]) -> str:
    """The adapters between the cables and the object, as the operator tells them apart."""
    named = [f"{getattr(uow.instruments.get(UUID(one['instrument_id'])), 'inventory_number', None) or 'переход не из реестра'} (порт "
             f"{one['port']}{', развёрнут' if one.get('reversed') else ''})" for one in links]
    return "через " + ", ".join(named) if named else "напрямую"


def _screen_note(row) -> str | None:
    """The last item went without its own screen (`bench.on_plain_screen`): why S2VNA shows no norm lines."""
    runs = _runs(row)
    if not runs or not any((s.get("item") or {}).get("plain_screen") for _, s in _run_steps(row, runs[-1]["run_id"])):
        return None
    return "ВАЦ не принял экран изделия — замер снят на простом экране без линий нормы; на результат ERP это не влияет"


def _command_view(row, commands):
    active = [c for c in commands if c.status in ("pending", "claimed")]
    if not active:
        return None
    command = active[-1]
    step = row.steps[command.expected_step] if command.expected_step < len(row.steps) else {}
    label = OP_LABELS.get(command.op, command.op)
    if command.op == "apply_screen" and (step.get("item") or {}).get("kind") == "view":
        label = f"экран «{step['item']['name']}» на ВАЦ"
    if command.op == "capture" and step.get("label"):
        label = "развёртка: " + step["label"]
    if len(commands) > 1 and (commands[-2].result or {}).get("reissued"):
        label += " — повтор: ПК не получил ответ ERP"
    return dict(label=label, state="queued" if command.status == "pending" else "running",
                since=command.claimed_at or command.created_at)


def _trace(data: TwoPort):
    return [dict(mhz=f / 1e6, vswr=min(max(vswr(a), vswr(b)), 1000.0)) for f, a, b in zip(data.frequencies, data.s11, data.s22)]


def _controller_decision(uow, decided):
    """The controller's «Принять»/«Брак» on a КБ still «на границе» after its re-measure (`border_decision`): the manual
    attempt that closes this repeat (same `repeat_of`) after the bench item's measurement; None — not decided."""
    origin = decided.result.get("repeat_of")
    if decided.verdict != "border" or decided.vswr_measurement_id is None or origin is None:
        return None
    measurement = ProductionVswrMeasurementRow
    after = select(measurement.attempt).where(measurement.id == decided.vswr_measurement_id).scalar_subquery()
    return uow.session.scalars(select(measurement).where(
        measurement.repeat_of == UUID(origin), measurement.verdict_manual.is_(True), measurement.attempt > after)
        .order_by(measurement.attempt).limit(1)).first()


def _confirmation_required(adapters) -> str:
    """СТО ФРАК-002 (#1151): why a КБ pass through these stand adapters is only advisory — a simple adapter whose maker
    data are not confirmed (the plan's «Требуется согласование метода»); "" — none. Old sessions: by the adapter reason."""
    numbers = [a.get("inventory_number") or a.get("number") for a in adapters or ()
               if a.get("unconfirmed") or str(a.get("reason") or "").startswith("данные производителя не подтверждены")]
    if not numbers:
        return ""
    return (f"замер через переход {', '.join(numbers)} без подтверждённых данных производителя — "
            "план «Требуется согласование метода»")


def _pass_confirmation(uow, decided):
    """The controller's confirmation (`confirm_pass`) of a КБ pass held for it: the manual attempt after the bench
    item's measurement that names it in `confirmation_of`; None — not confirmed yet."""
    if decided.verdict != "pass" or not decided.result.get("confirmation_required") or decided.vswr_measurement_id is None:
        return None
    measurement = ProductionVswrMeasurementRow
    source = uow.session.get(measurement, decided.vswr_measurement_id)
    if source is None:
        return None
    later = uow.session.scalars(select(measurement).where(
        measurement.serial_id == source.serial_id, measurement.verdict_manual.is_(True),
        measurement.attempt > source.attempt).order_by(measurement.attempt))
    return next((m for m in later if (m.file_meta or {}).get("confirmation_of") == str(source.id)), None)


# ---- adapters between the stand's cables and the item (owner, 01.12.2026) ------------------------------------------------
# The stand always works with its two test cables (SMA ends); any other item connector goes through an adapter from the
# registry, and ERP removes the adapter by its own characterization file `.s2p` (T-matrices, СТО 12.2.2). An adapter
# without its file blocks the measurement: «Сначала померьте переход СИ.0xx».

_COAX_TYPE = re.compile(r"^\s*(.+?)[-\s]+(male|female|plug|jack)\b", re.IGNORECASE)


# ---- permanent port adapters (owner, 03.12.2026) -----------------------------------------------------------------------
# СИ.006 (port 1) and СИ.007 (port 2), 3.5 mm male-female, stay on the port cables INSIDE the АКМ calibration: the plane
# is their outer end. A session snapshot keeps `cables[i]["port_adapter"] = {instrument_id, inventory_number, end}`;
# an old snapshot has no such key and the plane stays at the cable end. A port the operator opened the session without its
# adapter on (22.12.2026) has `cables[i]["port_adapter_off"] = {instrument_id, inventory_number}` instead — the card that
# usually stands there, None when the registry has only one for both ports: an ordinary stand link for this session.

def _plane_end(cable: dict) -> dict:
    """{instrument_id, end} of the connector the calibration plane sits on — whose matings the ledger counts: the session's
    own `plane` record; a session opened before it (22.12.2026) keeps the end its calibration was booked on: the port
    adapter's outer one, else the cable's stated one."""
    plane = cable.get("plane") or cable.get("port_adapter") or cable
    return dict(instrument_id=plane["instrument_id"], end=plane["end"])


def _planes(row, details: dict) -> list[PortPlane]:
    """The calibration plane of ports 1 and 2 (`vna_port_adapters.port_planes`): what every engine of the bench starts the
    chain of a port from. `details` — {card id: RF data}."""
    vna = details.get(row.instrument_id)
    return port_planes(row.snapshot.get("cables") or (), vna.interfaces if vna else (), lambda key: details.get(UUID(key)))


def _plane_face(plane: PortPlane | None) -> tuple[str, str] | None:
    return _face(plane.interface) if plane is not None and plane.interface is not None else None


def _port_adapter_numbers(snapshot: dict) -> list[str | None]:
    return [(c.get("port_adapter") or {}).get("inventory_number") for c in snapshot.get("cables") or ()]


def _is_sma_ff(rf: RfDetails) -> bool:
    """SMA female-female: never used on the bench (owner, 03.12.2026), whatever the registry says."""
    return len(rf.interfaces) == 2 and all(p.series == "SMA" and p.center == "гнездо" for p in rf.interfaces)


def _is_35_ff(rf: RfDetails) -> bool:
    return len(rf.interfaces) == 2 and all(p.series == "3.5mm" and p.body == "розетка" for p in rf.interfaces)


def _snapshot_permanent(snapshot: dict) -> set[str]:
    return {c["port_adapter"]["instrument_id"] for c in snapshot.get("cables") or () if c.get("port_adapter")}


def _opened_without(snapshot: dict) -> frozenset[int]:
    """The ports the session was opened without the permanent adapter on — its configuration for the КБ planner."""
    return frozenset(port for port, c in enumerate(snapshot.get("cables") or (), start=1) if "port_adapter_off" in c)


def _find_port_adapters(uow, vna_id, cable_ids, without=()) -> tuple[list[dict | None], list[dict | None]]:
    """(the permanent adapters of ports 1 and 2 — 3,5 мм M–F child cards of the VNA or of a port cable, None on a port
    without one; the `port_adapter_off` of each port the operator chose to work `without`, None on the others): the card
    that belongs to the port (`port_adapter_places`, as `/state` names it), unless it stands on the other one. Two of them
    stand as a person stated their order (`adapters_turned`)."""
    rf = RfRepository(uow.session)
    rows = uow.session.scalars(select(ProductionInstrumentRow).where(
        ProductionInstrumentRow.parent_id.in_([vna_id, *cable_ids])).order_by(ProductionInstrumentRow.inventory_number))
    known = [(r, r.inventory_number, rf.get(r.id)) for r in rows if r.id not in cable_ids]
    everyone = [(*one, _active_adapter(one[0])) for one in known]
    turned, _ = adapters_turned([(r.id, *rest) for r, *rest in everyone], PortCablesRepository(uow.session).stated(vna_id))
    chosen, problem = select_in_order([one for one in known if _active_adapter(one[0])], without,
                                      [one for one in known if not _active_adapter(one[0])], turned)
    if problem:
        raise Refusal("station_setup", problem)
    if not chosen:   # no such card in use: the plane is the cable end anyway, there is nothing to take off
        return [None, None], [None, None]
    places = [None if r in chosen else r for r in port_adapter_places(everyone)[::-1 if turned else 1]]
    return ([r and dict(instrument_id=str(r.id), inventory_number=r.inventory_number,
                        end="A" if port_adapter_sides(rf.get(r.id))[1] == 0 else "B") for r in chosen],
            [dict(instrument_id=str(r.id) if r else None, inventory_number=r.inventory_number if r else None)
             if port in without else None for port, r in enumerate(places, start=1)])


def _port_adapter_mismatch(snapshot: dict, connections) -> str | None:
    """The KB plan's permanent adapters must be the ones the session was calibrated with."""
    planned = {c["port"]: (c.get("port_adapter") or {}).get("instrument_id") for c in connections or ()}
    held = [(c.get("port_adapter") or {}).get("instrument_id") for c in snapshot["cables"]]
    if any(planned.get(i) != held[i - 1] for i in (1, 2)):
        return ("Постоянные переходы портов в плане не совпадают с теми, на которых откалиброван сеанс — "
                "откройте новый сеанс")
    return None


def _series_key(series: str) -> str:
    """The mating key of a series (`vna_stand.mating_key`): SMA, 3,5 мм and 2,92 мм screw together."""
    return mating_key(series)


_SERIES_LABELS = {"3.5MM": "3,5 мм", "3,5 ММ": "3,5 мм", "3.5 ММ": "3,5 мм", "2.92MM": "2,92 мм", "2,92 ММ": "2,92 мм",
                  "2.92 ММ": "2,92 мм", "ТИП III": "тип III"}


def _series_label(series: str) -> str:
    """The series as the person reads it («3,5 мм», «SMA»): the registry's own series, never the mating key."""
    key = " ".join(str(series or "").upper().split())
    return _SERIES_LABELS.get(key, " ".join(str(series or "").split()))


class _Face(tuple):
    """(mating key, body) — compares and sorts as that pair; `shown` is the series for the screen (3,5 мм mates SMA, but
    a person must read «3,5 мм»)."""
    shown: str

    def __new__(cls, key: str, body: str, shown: str = ""):
        face = super().__new__(cls, (key, body))
        face.shown = shown or key
        return face

    def __getnewargs__(self):   # copy.deepcopy / pickle rebuild through __new__(key, body, shown)
        return (self[0], self[1], self.shown)


def _coax_interface(rows, article: str) -> tuple[str, str] | None:
    """(series, «вилка»/«розетка») of a БД.КОАКС connector from its «Тип/Серия» («SMA-male R/A», «N-female»)."""
    key = " ".join(str(article or "").casefold().split())
    for fields in rows:
        if " ".join(str(fields.get("coaxArticle") or fields.get("Артикул") or "").casefold().split()) != key:
            continue
        found = _COAX_TYPE.match(str(fields.get("coaxType") or fields.get("Тип/Серия") or ""))
        if found:
            return _Face(_series_key(found.group(1)), "вилка" if found.group(2).lower() in ("male", "plug") else "розетка",
                         _series_label(found.group(1)))
    return None


def _mates(a: tuple[str, str] | None, b: tuple[str, str] | None) -> bool:
    return a is not None and b is not None and a[0] == b[0] and a[1] != b[1]


def _face(interface) -> tuple[str, str]:
    return _Face(_series_key(interface.series), interface.body, _series_label(interface.series))


def _face_text(face: tuple[str, str]) -> str:
    """What a person reads for a face: the real series, not the mating key."""
    return f"{getattr(face, 'shown', face[0])} {face[1]}"


_MODEL = re.compile(r"(?<![A-Za-z0-9])[A-Z][A-Za-z0-9.-]*\d[A-Za-z0-9.-]*")


def _article(card) -> str:
    """The card's «Артикул»; empty → the model inside its name; nothing when neither exists."""
    return (getattr(card, "article", "") or "").strip() or _adapter_model(card.name, getattr(card, "serial_number", "") or "")


_IDENT = ("article", "serial_number", "grn")


def _ident(card) -> dict:
    """What the person looks for on the instrument, each as its own field (empty = not set): its «Артикул»
    (else the model of its name), the factory number and our ГРН."""
    if card is None:
        return dict(article="", serial_number="", grn="")
    return dict(article=_article(card), serial_number=(card.serial_number or "").strip(),
                grn=(getattr(card, "warehouse_grn", "") or "").strip())


_SIZE = re.compile(r"\d+(?:[.,]\d+)?(?:mm|мм|ghz|ггц|mhz|мгц|cm|см|m|м)", re.IGNORECASE)


def _adapter_model(name: str, serial: str = "") -> str:
    """The model inside a card name («Переход коаксиальный ADP1A-35F-35F (3,5 мм розетка – …)» → «ADP1A-35F-35F»):
    the first Latin token with a digit, outside the brackets; never the card's own serial number or a bare size
    («2.92mm», «6GHz»); empty when the name carries none."""
    own = " ".join(str(serial or "").split()).casefold()
    for found in _MODEL.finditer(re.sub(r"\([^)]*\)", " ", str(name or ""))):
        token = found.group(0).rstrip(".-")
        if any(ch.isdigit() for ch in token) and token.casefold() != own and not _SIZE.fullmatch(token):
            return token
    return ""


def _end_face(rf: RfDetails | None, end: str) -> tuple[str, str] | None:
    """The face of end А (interface 1) or Б (interface 2) of a two-connector card; None when the registry does not say."""
    interfaces = rf.interfaces if rf is not None else ()
    if len(interfaces) != 2:
        return None
    face = _face(interfaces[0 if end == "A" else 1])
    return face if face[0] and face[1] in ("вилка", "розетка") else None


def _toward_item(side: str, reversed_: bool) -> str:
    """The end of a СИ fixture that faces the item: side 2 (Б) of a left fixture as measured, side 1 (А) of a right one
    (both turned when `reversed` — its side 2 faces VNA port 1)."""
    return "B" if (side == "left") != bool(reversed_) else "A"


def _turn_mark(port: int) -> str:
    """The tick «turned» of a fixture on this port, by the side it brings to the VNA: as measured, side 1 is at port 1 and
    side 2 at port 2."""
    return f"сторона {kc.cable_side(port, True)} к ВАЦ"


def _stand_turns(uow, row) -> dict:
    """`vna_stand_api.declared_turns` of the session; nothing is read while the stand holds no link."""
    if not any(stand_api.selectable_links(row.snapshot).values()):
        return {}
    return stand_api.declared_turns(row.snapshot, RfRepository(uow.session).list())


def _standing(uow, row, port: int, fixtures) -> list[bool]:
    """How the fixtures one request names on a port stand, from the port toward the item (a СИ, a pair, a measure). An adapter
    that mates what is before it by one end only stands so, whatever anybody says; one that can stand either way — as said on the
    stand, else as the request says, else as measured. The one rule of what a sweep is corrected by, what a repeat of it is
    compared with and what the plan answers."""
    if not fixtures:
        return []
    details, side = RfRepository(uow.session).list(), ("left", "right")[port - 1]
    turns, planes = stand_api.declared_turns(row.snapshot, details), _planes(row, details)
    before, stood = _plane_face(planes[port - 1]) if len(planes) >= port else None, []
    for one in fixtures:
        inner = {way: _end_face(details.get(one.instrument_id), _toward_item(side, way)) for way in (False, True)}
        fits = [way for way in (False, True) if _mates(before, inner[not way])]
        turned = fits[0] if len(fits) == 1 else bool(turns.get((port, str(one.instrument_id)), one.reversed))
        stood.append(turned)
        before = inner[turned]
    return stood


STAND_SIDE = "stand_side_differs"


def _refuse_other_side(uow, row, target: Target | None = None, capture: KitSubject | None = None, token: str | None = None) -> None:
    """A page that says an adapter stands the other way than the stand says of that very adapter on that port: it has missed a turn
    (another tab, a lost answer), and its sweep would be corrected from the wrong side (coordinator, 22.12.2026). It says so by
    the fixtures of a СИ, a pair or a measure, and by the `chain_token` of the plan it shows — a КБ and an own assembly have no
    other word. About the page, not the joint: asked before anything is written, no connection is counted or forgotten. A side
    not said is never refused, nor is one the connectors decide (the mating check has its own words)."""
    said = [(port, str(one.instrument_id), one.reversed) for port, side in ((1, "left"), (2, "right")) for one in _side_chain(target, side)
            ] if target is not None and target.kind == "instrument" else []
    said += [(port, str(one.instrument_id), one.reversed) for port, one in enumerate(capture.fixtures, start=1)] if capture is not None else []
    said += [(port, card_id, turned) for port, links in enumerate(_shown_links(token) or (), start=1) for card_id, turned, _mark in links
             ] if token is not None else []
    if all(turned is None for _port, _card_id, turned in said):
        return
    turns = _stand_turns(uow, row)
    for port, card_id, turned in said:
        stands = turns.get((port, card_id))
        if None not in (stands, turned) and stands != turned:
            card = uow.session.get(ProductionInstrumentRow, UUID(card_id))
            raise Refusal(STAND_SIDE, f"Переход {card.inventory_number} на стенде стоит стороной {kc.cable_side(port, stands)} к порту "
                                      f"{port}, а на странице — стороной {kc.cable_side(port, turned)}: обновите страницу")


def _sides_on_stand(uow, row, target: Target) -> dict[str, list[Fixture]]:
    """The fixtures of a СИ or a pair per side, each with the side it stands by (`_standing`)."""
    return {side: [one.model_copy(update=dict(reversed=turned)) for one, turned in zip(chain, _standing(uow, row, port, chain))]
            for port, side in ((1, "left"), (2, "right")) for chain in (_side_chain(target, side),)}


def _named_sides(uow, row, port: int, fixtures) -> list[tuple[str, bool]]:
    """(card id, turned) of the fixtures a request names on a port, in its order (`_standing`)."""
    return [(str(one.instrument_id), turned) for one, turned in zip(fixtures, _standing(uow, row, port, fixtures))]


def _measure_sides(uow, row, fixtures) -> list[tuple[str, bool]]:
    """The same for the fixtures of a measure: one a port, in the order of the ports."""
    return [one for port, fixture in enumerate(fixtures, start=1) for one in _named_sides(uow, row, port, [fixture])]


def _side_chain(target: Target, side: str) -> list[Fixture]:
    """The fixtures of one side of a СИ, from the VNA port toward the item: an old client's single object or the list."""
    value = getattr(target, side)
    return [] if value is None else [value] if isinstance(value, Fixture) else list(value)




def _adapter_file_problem(uow, card, rf, file, today: date, top_hz: float | None, model: str, points) -> str:
    """СТО ред. 3 п. 12.5.2 — `adapter_file_problem`, shared with the КБ plan; `points` — the session's. '' — it holds."""
    return adapter_file_problem(uow, card, rf, file.id, today, top_hz, model, points)


# ---- the mating resource of a stand link (owner; 22.12.2026) --------------------------------------------------------------
# No measurement is picked or accepted through a stand link over its mating resource, corrected by its file or not
# (`matings.resource_problem`, the very words of the stand view). The object under measurement is never asked — a СИ, its
# pair partner, an F–F captured for the measures: an exhausted adapter must stay measurable for its extraordinary control
# (СТО 10.6.2, 15.3). Neither are the permanent port adapters, the port cables and the ACM: they are inside the calibration.

def _worn(uow, ids=None) -> dict[str, str]:
    """{card id: «ресурс исчерпан: 500 из 500»} — the exhausted ones among `ids` (None: every adapter of the registry), in
    a constant number of statements."""
    if ids is not None and not ids:
        return {}
    details = RfRepository(uow.session).list()
    asked = [i for i, rf in details.items() if rf.role == "adapter"] if ids is None else [UUID(str(i)) for i in ids]
    usage = MatingRepository(uow.session).usage(asked, details=details)
    return {str(i): text for i, (used, limit) in usage.items() if (text := resource_problem(used, limit))}


def _worn_refusal(links, worn: dict[str, str], why: str = "") -> str:
    """«ВО.056: ресурс исчерпан: 500 из 500; ВО.057: … — нужен внеочередной контроль …» — every exhausted one among the
    links by its number, `why` first (what to do now, or that nothing else fits), then what brings it back
    (`matings.resource_refusal`); '' — none is."""
    return resource_refusal("; ".join(dict.fromkeys(
        f"{a.get('number') or a['inventory_number']}: {worn[str(a['instrument_id'])]}"
        for a in links if str(a["instrument_id"]) in worn)), why)


def _refuse_worn(uow, links) -> None:
    """Before a connection through links chosen earlier (a КБ sweep, a repeat): none is over its mating resource now."""
    if refusal := _worn_refusal(links, _worn(uow, [a["instrument_id"] for a in links])):
        raise Refusal("adapter_uncharacterized", refusal)


def _adapter_chain(uow, row, ends: list[tuple[str, str]], rows, today: date | None = None,
                   top_hz: float | None = None, chosen: dict | None = None,
                   choices: dict | None = None, mounted: dict | None = None,
                   files: dict | None = None, declared: dict | None = None, worn: dict[str, str] | None = None,
                   hand: dict | None = None, sides: dict | None = None) -> tuple[list[dict], str | None, dict | None]:
    """Per side of the item (А → кабель порта 1, Б → кабель порта 2): the registry adapter between the cable end and the
    item connector, with its characterization file — the operator's (`chosen` by side) when given, else the first with
    a valid file. `choices` (when passed) receives the fitting adapters per side for the port pickers; `mounted` — the
    session's adapters on the ports, taken when they fit (else the plan's own pick).
    With a permanent port adapter on the port (owner 03.12.2026) the plane is its outer 3.5 mm end, the item never mates
    it directly: a 3.5 mm F–F stand adapter comes first, then — when the item connector still does not mate — a simple
    SMA adapter (`order` 0, 1). SMA female–female adapters, the permanent adapters and «Не используется» cards are never
    candidates. `declared` (T4b) — {side: ids} the stand's mounted links that still fit (`vna_stand_api.kept_ids`), taken
    per stage after the operator's choice and before the session's single `mounted` one. `worn` — the adapters over their
    mating resource (`_worn`; None — not asked): never picked (`choose`). `hand` — {side: ids} the ports whose chain the
    person sets himself: nobody uses what is picked for them here, so it is not judged; what he listed stands there.
    → (chain, refusal text, the adapter the refusal is about: to measure first, or — in `worn` — over its resource)."""
    chosen, mounted, hand = chosen or {}, mounted or {}, hand or {}
    rf = RfRepository(uow.session)
    details = rf.list()
    permanent_ids = _snapshot_permanent(row.snapshot)
    cards = {card.id: card for card in uow.session.scalars(select(ProductionInstrumentRow).where(
        ProductionInstrumentRow.id.in_([i for i, d in details.items() if d.role == "adapter"])))}
    points, turns = stand_api.session_points(row.snapshot), stand_api.declared_turns(row.snapshot, details)
    chain = []
    far = {}   # the face of a candidate that looks away from the plane, by instrument id
    skipped: list = []   # the fitting cards of the last stage left out as «Не используется» / quantity 0 (T4b)

    def stage(index, face_in, wanted_face, order, strict_35=False):
        """Candidates putting `face_in` onto `wanted_face` (None: any onward face), orientation as measured; a like-ended one
        declared on this port — as declared."""
        found = []
        skipped.clear()
        for instrument_id, card in sorted(cards.items(), key=lambda pair: pair[1].inventory_number):
            if str(instrument_id) in permanent_ids or _is_sma_ff(details[instrument_id]):
                continue
            if strict_35 and not _is_35_ff(details[instrument_id]):
                continue
            faces = [_face(p) for p in details[instrument_id].interfaces]
            if len(faces) != 2:
                continue
            # Port 1: the adapter's side 1 faces the cable; port 2: its side 2 does («сторона 1 — к порту 1»).
            toward = faces[0] if index == 0 else faces[1]
            away = faces[1] if index == 0 else faces[0]
            if _mates(face_in, toward) and (wanted_face is None or _mates(away, wanted_face)):
                reversed_ = False
            elif _mates(face_in, away) and (wanted_face is None or _mates(toward, wanted_face)):
                reversed_ = True
            else:
                continue
            reversed_ = turns.get((index + 1, str(instrument_id)), reversed_)
            if sides is not None:
                sides[(index + 1, str(instrument_id))] = reversed_
            if not _offered(card):
                skipped.append(card)
                continue
            cached = files.get(str(instrument_id)) if files is not None and today is not None else None
            if cached is None:
                file = _latest_file(uow, instrument_id)
                problem = ("" if file is None or today is None
                           else _adapter_file_problem(uow, card, details[instrument_id], file, today, top_hz,
                                                      row.snapshot.get("vna_model") or bench.VNA_MODEL, points))
                if files is not None and today is not None:
                    files[str(instrument_id)] = (file, problem)
            else:
                file, problem = cached
            found.append(dict(problem=problem, side="left" if index == 0 else "right", end=ends[index][0],
                              instrument_id=str(instrument_id), number=card.inventory_number, name=card.name,
                              **_ident(card),
                              # СТО ФРАК-002 (#1151): maker data not confirmed — the «Годно» is held for the controller.
                              unconfirmed=rf_data_unconfirmed(details[instrument_id]),
                              reversed=reversed_, order=order, text=" – ".join(_face_text(f) for f in faces),
                              file_id=str(file.id) if file else None, file_name=file.file_name if file else None,
                              sha256=hashlib.sha256(file.content).hexdigest() if file else None,
                              **(_split_mark_of(file.content) if file else {})))
            far[str(instrument_id)] = away if not reversed_ else toward
        return found

    def best(free):
        """The first with a valid file, else with any file, else the first."""
        return (next((c for c in free if c["file_id"] and not c["problem"]), None)
                or next((c for c in free if c["file_id"]), free[0]))

    def pick(candidates, port_side, staged=False):
        """staged: a port with two adapters (3,5 F–F, then SMA) — the operator's one choice per port applies to the
        stage that offers it; the other stage picks by itself."""
        wanted = chosen.get(port_side)
        if staged and wanted is not None and all(c["instrument_id"] != str(wanted) for c in candidates):
            wanted = None
        # The session's mounted adapter — unless it already stands on the other port (review #1480: ВО.003 mounted on
        # port 2 while port 1 picked it too gave one adapter on both ports).
        taken = {c["instrument_id"] for c in chain if c["side"] != port_side}
        if wanted is None and declared:   # T4b: what the stand says is mounted and still fits, stage by stage
            here = {c["instrument_id"] for c in chain}
            wanted = next((i for i in declared.get(port_side) or () if i not in here
                           and any(c["instrument_id"] == i for c in candidates)), None)
        if (wanted is None and str(mounted.get(port_side)) not in taken
                and any(c["instrument_id"] == str(mounted.get(port_side)) for c in candidates)):
            wanted = mounted.get(port_side)
        if wanted is not None:
            return next((c for c in candidates if c["instrument_id"] == str(wanted)), None), True
        # One adapter cannot sit on both ports: port 2 picks among the others first.
        used = {c["instrument_id"] for c in chain}
        # T4b: a link the stand has on the other port is not taken here either (as `_fixture_suggestion`).
        used |= {i for side, ids in (declared or {}).items() if side != port_side for i in ids}
        return best([c for c in candidates if c["instrument_id"] not in used] or candidates), False

    def choose(candidates, index, staged=False):
        """`pick`, asked for its mating resource: the operator's own choice (for this item or, by `/ports`, for the session)
        over it is refused by name; the program's own pick gives way to another adapter — with none left the exhausted
        ones are named. → (the pick, the refusal or '')."""
        port_side = "left" if index == 0 else "right"
        over = worn if worn and port_side not in hand else {}
        picked, own = pick(candidates, port_side, staged)
        if picked is None or picked["instrument_id"] not in over:
            return picked, ""
        if own:
            return picked, _worn_refusal([picked], over, stand_api.ANOTHER_OF_THE_KIND)
        # What is really taken: a port set by hand holds what the person listed, not the pick nobody uses (review #1580).
        used = {c["instrument_id"] for c in chain if c["side"] not in hand}
        used |= {i for side, ids in {**(declared or {}), **hand}.items() if side != port_side for i in ids}
        free = [c for c in candidates if c["instrument_id"] not in used]
        if rest := [c for c in free if c["instrument_id"] not in over]:
            return best(rest), ""
        return picked, _worn_refusal([picked, *free], over, f"свободного перехода для порта {index + 1} в реестре нет")

    planes = _planes(row, details)
    for index, (side, article) in enumerate(ends[:2]):
        plane, port_adapter = planes[index], row.snapshot["cables"][index].get("port_adapter")
        item = _coax_interface(rows, article)
        port_side = "left" if index == 0 else "right"
        if plane.interface is None:
            return chain, (f"У постоянного перехода порта {plane.number} не описан внешний разъём 3,5 мм в реестре СИ — "
                           "заполните его карточку" if port_adapter else
                           f"У кабеля стенда {plane.number} не описан ВЧ-разъём конца {plane.end} в реестре СИ — переход не "
                           "определить; заполните разъёмы кабеля в его карточке"), None
        cable_end = _face(plane.interface)
        if item is None:
            return chain, (f"У разъёма {article} в БД.КОАКС не читается «Тип/Серия» (серия и пол) — переход не определить; "
                           "исправьте запись разъёма"), None
        if not port_adapter and _mates(cable_end, item):
            continue
        item_plug = _Face(item[0], "розетка" if item[1] == "вилка" else "вилка", getattr(item, "shown", item[0]))
        if port_adapter:
            # The item never mates the 3.5 mm plane directly: a 3.5 mm F–F first, then (if needed) a simple SMA adapter.
            first = stage(index, cable_end, None, 0, strict_35=True)
            if not first:
                if skipped:
                    return chain, _not_offered_text(skipped, index + 1), None
                return chain, (f"В реестре нет перехода 3,5 мм розетка – розетка для порта {index + 1} "
                               f"({port_adapter['inventory_number']} → сторона {'А' if side == 'A' else 'Б'}, {article})"), None
            if choices is not None:
                choices[port_side] = [dict(instrument_id=c["instrument_id"], number=c["number"], name=c["name"],
                                           **{key: c[key] for key in _IDENT}, text=c["text"]) for c in first]
            picked, refusal = choose(first, index, staged=True)
            if refusal:
                return [*chain, picked], refusal, picked
            if picked is None:
                return chain, (f"Выбранный переход не подходит к порту {index + 1}: нужен переход 3,5 мм розетка – "
                               "розетка"), None
            picks = [picked]
            # A plain SMA item never mates the precision 3,5 мм F–F directly — a simple SMA adapter always follows
            # (faces key 3,5 мм as SMA, so a 3,5 мм item also gets one: conservative for «сборка из базы»).
            if item[0] == "SMA" or not _mates(far[picked["instrument_id"]], item):
                second = stage(index, far[picked["instrument_id"]], item, 1)
                if not second:
                    if skipped:
                        return chain, _not_offered_text(skipped, index + 1), None
                    return chain, (f"В реестре нет простого SMA-перехода {_face_text(far[picked['instrument_id']])} – "
                                   f"{_face_text(item_plug)} для стороны {'А' if side == 'A' else 'Б'} ({article})"), None
                if choices is not None:
                    choices[port_side] += [dict(instrument_id=c["instrument_id"], number=c["number"], name=c["name"],
                                                **{key: c[key] for key in _IDENT}, text=c["text"]) for c in second]
                chain.append(picked)
                second_pick, refusal = choose(second, index, staged=True)
                chain.pop()
                if refusal:
                    return [*chain, picked, second_pick], refusal, second_pick
                if second_pick is None:
                    return chain, f"Выбранный переход не подходит к порту {index + 1}", None
                picks.append(second_pick)
            wanted = chosen.get(port_side)
            if wanted is not None and all(one["instrument_id"] != str(wanted) for one in picks):
                return chain, (f"Выбранный переход не подходит к порту {index + 1}: нужен переход 3,5 мм розетка – "
                               "розетка или простой SMA-переход к разъёму изделия"), None
            for one in picks:
                chain.append(one)
                if not one["file_id"]:
                    return chain, f"Сначала померьте переход {one['number']} ({one['text']}) — без его файла поправку не учесть", one
                if one["problem"]:
                    return chain, f"Сначала померьте переход {one['number']} ({one['text']}) заново: {one['problem']}", one
            continue
        candidates = stage(index, cable_end, item, 0)
        if not candidates:
            if skipped:
                return chain, _not_offered_text(skipped, index + 1), None
            return chain, (f"В реестре нет перехода {_face_text(cable_end)} – {_face_text(item_plug)} "
                           f"для стороны {'А' if side == 'A' else 'Б'} ({article})"), None
        if choices is not None:
            choices[port_side] = [dict(instrument_id=c["instrument_id"], number=c["number"], name=c["name"], **{key: c[key] for key in _IDENT}, text=c["text"])
                                  for c in candidates]
        picked, refusal = choose(candidates, index)
        if refusal:
            return [*chain, picked], refusal, picked
        if picked is None:
            return chain, (f"Выбранный переход не подходит к порту {index + 1}: нужен переход "
                           f"{_face_text(cable_end)} – {_face_text(item_plug)}"), None
        chain.append(picked)
        if not picked["file_id"]:
            return chain, f"Сначала померьте переход {picked['number']} ({picked['text']}) — без его файла поправку не учесть", picked
        if picked["problem"]:
            return chain, f"Сначала померьте переход {picked['number']} ({picked['text']}) заново: {picked['problem']}", picked
    left = {c["instrument_id"] for c in chain if c["side"] == "left"}
    right = {c["instrument_id"] for c in chain if c["side"] == "right"}
    if left & right:
        number = next(c["number"] for c in chain if c["instrument_id"] in left & right)
        return chain, (f"Переход {number} выбран и для порта 1, и для порта 2 — один переход не может стоять на "
                       "обоих портах; выберите для одного из них другой"), None
    return chain, None, None


# ---- the manual chain of an own assembly (owner 17.12.2026: «нужна функция ручной смены и исключения») ------------------
# The person sets the adapters of each port himself, down to a direct connection. Refused only what cannot be: ends that
# do not mate, one adapter twice or on both ports, a written-off one, one below the measured band, a permanent port adapter
# (it is inside the calibration). The 03.12 rule (a plain SMA item never on a precision 3,5 мм end) and an adapter without
# a usable file become warnings the person confirms. Correction (T-matrices) is valid only for the adapters from the port
# up to the first uncorrected one: T_meas = T_1·T_2·…·T_item, so T_k⁻¹ can be taken off only once T_1 … T_k-1 are off.

PRECISION = "3.5mm"


_active_adapter = in_use


def _offered(card) -> bool:
    """T4b: a «Не используется» card or one with an explicit quantity 0 is never offered by the selection; an empty
    quantity counts as in stock (review #1548), and a plain record without those fields (the oracle of `vna_stand` tests)
    is offered."""
    status = getattr(card, "status", None)
    quantity = getattr(card, "quantity", None)
    return str(getattr(status, "value", status)) != "Не используется" and (quantity is None or quantity >= 1)


def _not_offered_why(card, whole: bool = False) -> str:
    """Why `_offered` leaves the card out, after its number in a sentence; `whole` — the sentence itself. '' — it does not."""
    if _offered(card):
        return ""
    status = getattr(card, "status", None)
    if str(getattr(status, "value", status)) == "Не используется":
        return f"{card.inventory_number} отмечен «Не используется»" if whole else "отмечен «Не используется»"
    return f"У {card.inventory_number} количество 0" if whole else "его количество 0"


def _not_offered_text(cards, port: int | None = None) -> str:
    """The real reason when the only fitting adapters are left out (review #1548), not «В реестре нет перехода»."""
    where = f" к порту {port}" if port else ""
    return "; ".join(f"Переход {card.inventory_number} подходит{where}, но {_not_offered_why(card)}" for card in cards)


def _chain_option(card, rf, file_ok: bool, has_file: bool) -> dict:
    faces = [_face(p) for p in rf.interfaces] if rf is not None else []
    return dict(instrument_id=str(card.id), number=card.inventory_number, name=card.name, **_ident(card),
                text=" – ".join(_face_text(f) for f in faces), characterized=has_file, usable=file_ok)


def _manual_chain(uow, row, ends: list[tuple[str, str]], rows, today: date, top_hz: float,
                  lists: list[list[str]], manual: list[bool], files: dict | None = None,
                  auto_refused: bool = False, worn: dict[str, str] | None = None,
                  stuck: tuple[int, str] | None = None) -> dict:
    """Walk each port: the plane (the permanent adapter's outer end or the cable end) → the listed adapters in order →
    the item end. → {chain (entries like `_adapter_chain`, with `correction`), problem (hard refusal) or None, warnings
    (to confirm), ports (the view for the editor: plane, adapters with «Сменить…» options, add options)}. `worn` — the
    adapters over their mating resource (`_worn`): never offered, and a listed one is refused by name when nothing else
    already refuses the chain (`worn` in the answer: the refusal is this one). `stuck` — (port index, refusal) of a port
    left to the program whose pick stopped at an exhausted adapter: its chain is unfinished, so the reason is that one and
    not «не стыкуется» of the half that was picked."""
    worn = worn or {}
    rf_repo = RfRepository(uow.session)
    details = rf_repo.list()
    permanent_ids = _snapshot_permanent(row.snapshot)
    model = row.snapshot.get("vna_model") or bench.VNA_MODEL
    cards = {str(card.id): card for card in uow.session.scalars(select(ProductionInstrumentRow).where(
        ProductionInstrumentRow.id.in_([i for i, d in details.items() if d.role == "adapter"])))}
    files, points = files if files is not None else {}, stand_api.session_points(row.snapshot)
    turns = stand_api.declared_turns(row.snapshot, details)

    def file_of(instrument_id: str):
        if instrument_id not in files:
            card = cards.get(instrument_id)
            file = _latest_file(uow, UUID(instrument_id)) if card else None
            problem = (_adapter_file_problem(uow, card, details[UUID(instrument_id)], file, today, top_hz, model, points)
                       if file is not None else "")
            files[instrument_id] = (file, problem)
        return files[instrument_id]

    # SMA розетка – розетка на стенде не используются (03.12.2026): ни в списках, ни в ручной цепочке.
    pool = [(i, c) for i, c in sorted(cards.items(), key=lambda pair: pair[1].inventory_number)
            if i not in permanent_ids and _active_adapter(c) and len(details[UUID(i)].interfaces) == 2
            and not _is_sma_ff(details[UUID(i)]) and i not in worn]
    # «Сменить…» без чтения файлов (ревью #1480: план читал файлы всех переходов): есть ли файл — одним запросом;
    # годен ли он — скажет план, когда переход поставят.
    measured = {str(i) for i, _file in rf_repo.latest_characterization_file_ids([UUID(i) for i, _card in pool])}

    def option(i, card, fits=True):
        known = files.get(i)
        has = i in measured
        usable = (bool(known[0]) and not known[1]) if known is not None else has
        return {**_chain_option(card, details[UUID(i)], usable, has), "fits": fits}

    def mating(face_in, face_next=None):
        """Adapters whose one end takes `face_in`; `fits` — the other end also takes `face_next` (None: anything)."""
        found = []
        for i, card in pool:
            a, b = (_face(p) for p in details[UUID(i)].interfaces)
            for toward, away in ((a, b), (b, a)):
                if _mates(face_in, toward):
                    found.append(option(i, card, face_next is None or _mates(away, face_next)))
                    break
        return sorted(found, key=lambda o: (not o["fits"], o["number"]))

    chain, warnings, ports, problem = [], [], [], None
    seen: dict[str, int] = {}
    planes = _planes(row, details)
    for index, (side, article) in enumerate(ends[:2]):
        port, port_side = index + 1, ("left" if index == 0 else "right")
        at = planes[index]
        if at.interface is None:
            return dict(chain=chain, problem=(
                f"У постоянного перехода порта {at.number} не описан внешний разъём 3,5 мм в реестре СИ — заполните его "
                "карточку" if row.snapshot["cables"][index].get("port_adapter") else
                f"У кабеля стенда {at.number} не описан ВЧ-разъём конца {at.end} в реестре СИ"), warnings=warnings, ports=ports)
        face, precise, plane = _face(at.interface), at.interface.series == PRECISION, at.number or f"кабель порта {port}"
        item = _coax_interface(rows, article)
        if item is None:
            return dict(chain=chain, problem=(f"У разъёма {article} в БД.КОАКС не читается «Тип/Серия» (серия и пол) — "
                                              "исправьте запись разъёма"), warnings=warnings, ports=ports)
        view = dict(port=port, side=port_side, end=side, manual=manual[index], plane=plane,
                    item=f"сторона {'А' if side == 'A' else 'Б'} · {article} {item[1]}", adapters=[])
        last_precise, last_name, corrected = precise, plane, True
        start_face = face
        for order, instrument_id in enumerate(lists[index]):
            card = cards.get(instrument_id)
            if card is None or instrument_id in permanent_ids:
                number = card.inventory_number if card else instrument_id
                problem = problem or (f"{number} стоит на порту постоянно и входит в калибровку — его в цепочку не ставят"
                                      if card else "Переход не найден в реестре СИ")
                continue
            rf = details[UUID(instrument_id)]
            options = mating(face)
            if instrument_id in seen:
                problem = problem or (f"Переход {card.inventory_number} стоит в цепочке дважды"
                                      if seen[instrument_id] == port else
                                      f"Переход {card.inventory_number} выбран и для порта 1, и для порта 2 — один переход "
                                      "не может стоять на обоих портах")
            seen[instrument_id] = port
            if not _active_adapter(card):
                problem = problem or f"Переход {card.inventory_number} не используется (списан или нет в наличии)"
            if _is_sma_ff(rf):
                problem = problem or (f"Переход {card.inventory_number} — SMA розетка – розетка: на стенде такие не "
                                      "используются")
            if len(rf.interfaces) != 2:
                problem = problem or f"У перехода {card.inventory_number} в реестре не описаны два разъёма"
                continue
            caps = [p.f_max_ghz for p in rf.interfaces if p.f_max_ghz] + (
                [cap] if (cap := series_cap_ghz(tuple(p.series for p in rf.interfaces))) else [])
            if caps and min(caps) * 1e9 < top_hz * (1 - 1e-9):
                problem = problem or (f"Переход {card.inventory_number} — до {number_text(min(caps), 1)} ГГц, а сборку меряют "
                                      f"до {number_text(top_hz / 1e9, 1)} ГГц")
            faces = [_face(p) for p in rf.interfaces]
            toward, away = (faces[0], faces[1]) if index == 0 else (faces[1], faces[0])
            if _mates(face, toward):
                reversed_, onward, onward_if = False, away, rf.interfaces[1 if index == 0 else 0]
            elif _mates(face, away):
                reversed_, onward, onward_if = True, toward, rf.interfaces[0 if index == 0 else 1]
            else:
                problem = problem or (f"Переход {card.inventory_number} ({' – '.join(_face_text(f) for f in faces)}) не "
                                      f"стыкуется с {last_name} ({_face_text(face)})")
                reversed_, onward, onward_if = False, away, rf.interfaces[1 if index == 0 else 0]
            if (said := turns.get((port, instrument_id))) is not None:   # it can stand either way: as said on the stand
                reversed_ = said
                onward, onward_if = ((toward, rf.interfaces[0 if index == 0 else 1]) if said else
                                     (away, rf.interfaces[1 if index == 0 else 0]))
            file, file_problem = file_of(instrument_id)
            usable = file is not None and not file_problem
            correction = corrected and usable
            if not usable:
                why = f": {file_problem}" if file_problem else " — у него нет файла замера"
                warnings.append(f"Поправка на {card.inventory_number} не учтена{why}; его отражение войдёт в результат")
            elif not correction:
                warnings.append(f"Поправка на {card.inventory_number} не учтена: ближе к порту стоит переход без поправки — "
                                "его отражение войдёт в результат")
            corrected = correction
            entry = dict(problem=file_problem, side=port_side, end=side, instrument_id=instrument_id,
                         number=card.inventory_number, name=card.name, **_ident(card),
                         unconfirmed=rf_data_unconfirmed(rf),
                         reversed=reversed_, order=order, text=" – ".join(_face_text(f) for f in faces),
                         file_id=str(file.id) if file else None, file_name=file.file_name if file else None,
                         sha256=hashlib.sha256(file.content).hexdigest() if file else None,
                         correction=correction, manual=manual[index],
                         **(_split_mark_of(file.content) if file and correction else {}))
            chain.append(entry)
            view["adapters"].append({**_chain_option(card, rf, usable, file is not None), "corrected": correction,
                                     "reversed": reversed_, "options": options})
            face, last_precise, last_name = onward, onward_if.series == PRECISION, card.inventory_number
        view["add_options"] = mating(face, item)

        def reaches(start, ids) -> bool:
            """The listed adapters from the plane `start` mate one another and the item end."""
            at = start
            for one in ids:
                details_ = details.get(UUID(one)) if one in cards else None
                if details_ is None or len(details_.interfaces) != 2:
                    return False
                a, b = (_face(f) for f in details_.interfaces)
                at = b if _mates(at, a) else a if _mates(at, b) else None
                if at is None:
                    return False
            return _mates(at, item)
        # «Исключить» (ревью #1480): без этого перехода цепочка должна стыковаться — переходы между ним и изделием,
        # которые тогда не стыкуются, уходят тоже (вплоть до «напрямую»); не выходит — остаётся просто без него.
        for at_index, adapter_view in enumerate(view["adapters"]):
            ids = [one for k, one in enumerate(lists[index]) if k != at_index]
            while ids and not reaches(start_face, ids):
                ids.pop()
            adapter_view["exclude"] = ids if reaches(start_face, ids) else [
                one for k, one in enumerate(lists[index]) if k != at_index]
        # Автоподбор остановился: порт без переходов не «напрямую», а «не подобрано» (ревью #1480).
        view["unresolved"] = auto_refused and not manual[index] and not lists[index]
        if stuck is not None and stuck[0] == index:
            pass   # the pick stopped half way: what the port would end with is not known
        elif not _mates(face, item):
            problem = problem or (f"Сторона {'А' if side == 'A' else 'Б'} ({article}, {item[1]}) не стыкуется с "
                                  f"{last_name} ({_face_text(face)}) — смените или добавьте переход")
        elif item[0] == "SMA" and last_precise:
            warnings.append(f"Обычный SMA на прецизионный {last_name}: износ перехода")
        ports.append(view)
    over = ("" if problem else stuck[1] if stuck is not None
            else _worn_refusal(chain, worn, stand_api.ANOTHER_OF_THE_KIND))
    return dict(chain=chain, problem=problem or over or None, warnings=warnings, ports=ports, worn=bool(over))


def _recheck_adapters(uow, row, desc: dict, now) -> None:
    """Before a re-measure: each adapter of the item, corrected or not, is within its mating resource; each corrected one
    still has the same file, and it still holds (СТО 12.5.3)."""
    _refuse_worn(uow, desc.get("adapters") or [])
    today = as_utc(now).astimezone(SHOP_TZ).date()
    model = row.snapshot.get("vna_model") or bench.VNA_MODEL
    for adapter in desc.get("adapters") or []:
        if not adapter.get("correction", True):   # ручная цепочка: переход без поправки файлом не проверяется
            continue
        card, rf = _card(uow, UUID(adapter["instrument_id"]))
        file = _latest_file(uow, card.id)
        if file is None or str(file.id) != adapter["file_id"]:
            raise Refusal("adapter_uncharacterized", f"Файл перехода {card.inventory_number} сменился — начните замер "
                                                     "сборки заново")
        problem = _adapter_file_problem(uow, card, rf, file, today, desc["band_mhz"][1] * 1e6, model,
                                        stand_api.session_points(row.snapshot))
        if problem:
            raise Refusal("adapter_uncharacterized", f"Сначала померьте переход {card.inventory_number} заново: {problem}")


def _chain_view(chain: list[dict]) -> list[dict]:
    return [dict(end=c["end"], instrument_id=c["instrument_id"], number=c["number"], name=c["name"], **{key: c[key] for key in _IDENT}, text=c["text"],
                 characterized=bool(c["file_id"]), corrected=c.get("correction", True)) for c in chain]


def _uncorrected_hold(chain) -> str:
    """Решение координатора 17.12.2026: переход без поправки может и занизить КСВН — «Годно» через него ждёт
    подтверждения контролёра, как переход без подтверждённых данных; "" — все переходы с поправкой."""
    numbers = _uncorrected(chain or [])
    if not numbers:
        return ""
    return (f"замер через {'переход' if len(numbers) == 1 else 'переходы'} {', '.join(numbers)} без поправки — их "
            "отражение могло как завысить, так и занизить КСВН")


def _uncorrected_note(chain) -> str | None:
    """«без поправки на переход ВО.047» — в журнал и паспорт; прямое подключение и полная поправка — без пометки."""
    numbers = _uncorrected(chain or [])
    if not numbers:
        return None
    return f"без поправки на {'переход' if len(numbers) == 1 else 'переходы'} {', '.join(numbers)}"


def _uncorrected(chain: list[dict]) -> list[str]:
    """Переходы цепочки, чьё отражение вошло в результат (ручная цепочка): без файла или после такого."""
    return [c["number"] for c in chain or () if not c.get("correction", True)]


def _remove_adapters(uow, chain: list[dict], measured: TwoPort, top: float) -> TwoPort:
    """The assembly without its corrected adapters, each port from the port toward the item (`order`); an uncorrected one
    (manual chain) and everything behind it stay in the result — `_manual_chain` marks only the valid prefix."""
    sides = {"left": [], "right": []}
    for adapter in sorted(chain, key=lambda a: (a["side"], a.get("order", 0))):
        if not adapter.get("correction", True):
            continue
        data = _file_data(uow, adapter["file_id"], adapter["sha256"], f"перехода {adapter['number']}")
        if adapter["reversed"]:
            data = bench.reversed_two_port(data)
        # СТО 12.5.3, изм. 1: the file's own points, phase-safe interpolation, the first point held down to 1 МГц.
        sides[adapter["side"]].append(resample(data, measured.frequencies, f"Переход {adapter['number']}").data)
    if len(sides["left"]) > 1 or len(sides["right"]) > 1:
        # A permanent port adapter ahead: 3.5 mm F–F + a simple SMA adapter on one side, removed in order from the port.
        return bench.assembly_without_adapters(select_band(measured, top), sides["left"], sides["right"])
    return bench.adapter_data(measured, top, sides["left"][0] if sides["left"] else None,
                              sides["right"][0] if sides["right"] else None)


def _manual_hint(desc: dict, ports: list[dict]) -> str:
    """«Сборка …: сторона А — к ВО.050 → ВО.003 на порту 1, сторона Б — напрямую к ВО.002 на порту 2» по ручной цепочке."""
    def via(view):
        names = [a["number"] for a in reversed(view["adapters"])]
        return (f"к {' → '.join(names)} на порту {view['port']}" if names
                else f"напрямую к {view['plane']} на порту {view['port']}")
    parts = [f"сторона {'А' if v['end'] == 'A' else 'Б'} ({desc['connector_a' if v['end'] == 'A' else 'connector_b']}) — {via(v)}"
             for v in ports]
    return f"{desc['name']}: {', '.join(parts)}"


def _adhoc_limit(norm: dict) -> float | None:
    """The КСВН norm of an ad-hoc assembly, or None when it is not defined (the controller then judges the sweep)."""
    value = norm.get("vswrMax")
    return float(value) if norm.get("status") == "ok" and value is not None else None


NO_NORM_REASON = "Норма КСВН не определена — решает контролёр"
ADHOC_CONNECTIONS = 2   # старые серии «на границе» (до 04.12.2026): подключение и один перемер; дальше — контролёр


class _Decision:
    """The controller's decision on an ad-hoc assembly, kept on its last bench row (`result.decision`)."""

    def __init__(self, data: dict):
        self.verdict, self.verdict_reason = data["verdict"], data["reason"]


class _Confirmation:
    """The controller's confirmation of an ad-hoc assembly's held pass (`result.confirmation`), shaped like the КБ's
    confirmed attempt for the view."""

    def __init__(self, data: dict):
        self.inspector_name, self.verdict_reason = data["by"], data["reason"]


def _adhoc_decision(decided):
    data = decided.result.get("decision") if decided.kind == "adhoc" else None
    return _Decision(data) if data else None


def _adhoc_target(desc: dict, number: str | None = None) -> dict:
    return dict(kind="adhoc", connector_a=desc["connector_a"], connector_b=desc["connector_b"], cable=desc["cable"],
                length_mm=desc["length_mm"], name=desc["name"], factory_number=number, **(desc.get("ports") or {}))


def adhoc_number(value: str | None) -> str | None:
    """«Заводской №» своей сборки как набран: края обрезаны, пусто — без номера; формат не угадывается, латиница и
    кириллица не меняются. Невидимые знаки (C1, U+2028/2029, метки направления) убираются; перевод строки и табуляция не
    принимаются."""
    text = INVISIBLE.sub("", value or "").strip()
    if not text:
        return None
    if len(text) > ADHOC_NUMBER_MAX:
        raise ValueError(f"Заводской № — не длиннее {ADHOC_NUMBER_MAX} знаков")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ValueError("Заводской № — одной строкой, без переводов строки и табуляции")
    return text


INVISIBLE = re.compile("[\u0080-\u009f\u2028\u2029\u200e\u200f\u202a-\u202e\u2066-\u2069\u061c]")


def _number_key(value: str | None) -> str:
    """Ключ сравнения номеров для предупреждения о повторе: без регистра и лишних пробелов (буквы не переводятся)."""
    return " ".join((value or "").split()).casefold()


def _run_number(run: dict, rows) -> str | None:
    """Текущий заводской № сборки: с её последней строки замера (исправление пишется во все строки), до замера — из прогона."""
    if rows:
        return (rows[-1].adhoc or {}).get("factory_number")
    return (run.get("adhoc") or {}).get("factory_number")


def _passport_issued(rows) -> dict | None:
    """Паспорт сборки выдан (первое открытие для печати, `POST …/passport`): кто и когда; после этого номер не меняется."""
    return next((it.result["passport"] for it in rows if (it.result or {}).get("passport")), None)


SAME_NUMBER_SHOWN = 3


def _same_number(uow, number: str | None, run_id: str) -> list[dict]:
    """Тот же заводской № у других замеров (своих сборок и изделий КБ) — предупреждение, не отказ: перемер той же сборки —
    обычное дело. Сравнение в SQL без регистра (как умеет база) и с пределом; новые сверху, не больше SAME_NUMBER_SHOWN.
    Считается при записи замера и при смене номера и хранится в строке замера — опрос состояния его не считает."""
    if not number:
        return []
    key = number.strip().lower()
    field = VnaBenchItemRow.adhoc["factory_number"].as_string()
    found: dict[str, dict] = {}
    for r in uow.session.execute(
            select(VnaBenchItemRow.run_id, VnaBenchItemRow.created_at, VnaBenchItemRow.adhoc)
            .where(VnaBenchItemRow.kind == "adhoc", VnaBenchItemRow.run_id != UUID(run_id),
                   func.lower(func.trim(field)) == key)
            .order_by(VnaBenchItemRow.created_at.desc()).limit(SAME_NUMBER_SHOWN * 4)).all():
        found.setdefault(str(r.run_id), dict(kind="adhoc", measured_at=as_utc(r.created_at).isoformat(),
                                             name=(r.adhoc or {}).get("name") or ""))
    others = list(found.values())[:SAME_NUMBER_SHOWN]
    if len(others) < SAME_NUMBER_SHOWN:
        serials = uow.session.execute(
            select(ProductionSerialRow.position, ProductionTaskRow.name, ProductionTaskRow.number)
            .join(ProductionTaskRow, ProductionTaskRow.id == ProductionSerialRow.task_id)
            .where(func.lower(func.trim(ProductionSerialRow.factory_number)) == key)
            .limit(SAME_NUMBER_SHOWN - len(others))).all()
        others += [dict(kind="assembly", measured_at=None, name=r.name or "", task_number=r.number, position=r.position)
                   for r in serials]
    return others


def _store_same_number(uow, rows, run_id: str) -> None:
    """Предупреждение о повторе номера — в последнюю строку замера сборки (её читает экран)."""
    if rows:
        last = rows[-1]
        last.result = {**last.result, "same_number": _same_number(uow, (last.adhoc or {}).get("factory_number"), run_id)}



def _ports(target) -> dict:
    """The stand adapters the operator chose per port (target `port1` / `port2`) — kept in the run for its view."""
    return {key: str(value) for key in ("port1", "port2") if (value := getattr(target, key, None)) is not None}


def _mounted(row) -> dict:
    """The stand adapters the operator set for the session (`/ports`) by side: every new item takes them by default."""
    if stand_api.read_stand_stored(row.snapshot):
        return {}   # #1548 r5: a session with a stand of its own (empty or not) follows the stand only; `/ports` → 409
    ports = row.snapshot.get("ports") or {}
    return {side: UUID(ports[key]) for side, key in (("left", "port1"), ("right", "port2")) if ports.get(key)}


def _unit_name(target: dict) -> str:
    """Изделие словами владельца: заводской номер; без него — «изделие № N» (номер задания «ПЗ-…» не показываем)."""
    if target.get("kind") == "adhoc":
        return target["name"]
    return str(target.get("serial") or f"изделие № {target.get('position')}")


def _target_view(uow, run: dict, rows=()) -> dict:
    """The object of a run in the form the screen sends back (`Target`)."""
    if run["kind"] == "instrument":
        target = dict(kind="instrument", instrument_id=run["instrument_id"], number=run["number"], name=run["name"],
                      serial_number=run["serial"] or None,
                      ports=ports_text(rows[-1].result.get("ports") if rows else bench_ports(run)))
        if pair := run.get("pair"):   # T6: the partner B of a split pair
            target.update(pair_with=pair["instrument_id"], pair_number=pair["number"])
        return target
    if run["kind"] == "adhoc":
        return _adhoc_target(run["adhoc"], _run_number(run, rows))
    return dict(kind="assembly", task_id=run["task_id"], task_number=run["task_number"], position=run["product_position"],
                serial=_factory_numbers(uow, UUID(run["task_id"])).get(run["product_position"]) if run.get("task_id") else None,
                name=run.get("task_name", ""), item=run.get("task_item", ""), **(run.get("ports") or {}))


def _item_view(uow, repository, row, run, all_runs, items, commands, label_jobs, now):
    run_rows = [it for it in items if str(it.run_id) == run["run_id"]]
    # СИ: the latest series (a recalibration starts a new one); КБ: every attempt, linked by the VSWR rule.
    rows = _last_group(run_rows) if run["kind"] in ("instrument", "adhoc") else run_rows
    target_card = None   # the СИ's own identity for the screen (its own key: `target` is echoed back by clients)
    busy = any(c.status in ("pending", "claimed") for c in commands if c.expected_step < len(row.steps)   # a stop: its step is after the last one
               and (row.steps[c.expected_step].get("item") or {}).get("run_id") == run["run_id"])
    last, target = rows[-1] if rows else None, _target_view(uow, run, rows)
    if run["kind"] == "instrument":
        card_ = uow.session.get(ProductionInstrumentRow, UUID(str(run["instrument_id"])))
        target_card = _ident(card_)
        border = bool(rows) and rows[0].verdict == "border"
        total = bench.REPEATS if border else 1
    elif run["kind"] == "adhoc":
        # Решает один замер (владелец 04.12.2026); старая серия «на границе» — один перемер, дальше решает контролёр.
        total = len(rows) + (1 if rows and rows[-1].verdict == "border" and len(rows) < ADHOC_CONNECTIONS else 0)
        total = max(1, total)
    else:
        # Решает один замер (record_vswr); старый замер «на границе» (до 04.12.2026) — перемер, он решает сам.
        total = max(1, len(rows) + (1 if rows and rows[-1].verdict == "border" else 0))
    connections = [dict(no=n, status="failed" if it.verdict == "fail" else "passed",
                        max_vswr=it.result.get("worst_vswr", it.result.get("max_vswr")),
                        max_mhz=it.result.get("worst_mhz", it.result.get("max_vswr_mhz")), measured_at=it.created_at)
                   for n, it in enumerate(rows, start=1)]
    for n in range(len(rows) + 1, total + 1):
        connections.append(dict(no=n, status="running" if busy and n == len(rows) + 1 else "pending", max_vswr=None,
                                max_mhz=None, measured_at=None))
    if busy and not rows:
        connections = [dict(no=1, status="running", max_vswr=None, max_mhz=None, measured_at=None)]
    verdict, trace = None, []
    judged = [it for it in rows if it.verdict is not None]
    if judged:
        worst = max(judged, key=lambda it: it.result.get("worst_vswr") or it.result.get("max_vswr") or 0)
        decided = judged[-1]
        final = (len(judged) >= total) if run["kind"] == "instrument" else decided.verdict not in ("border", "not_judged") \
            or (decided.verdict == "not_judged" and not decided.result.get("no_norm"))
        plan = run.get("plan") or {}
        decision = (_controller_decision(uow, decided) if run["kind"] == "assembly"
                    else _adhoc_decision(decided) if run["kind"] == "adhoc" else None)
        unjudged = run["kind"] == "adhoc" and decided.verdict == "not_judged" and decided.result.get("no_norm")
        confirmation = (_pass_confirmation(uow, decided) if run["kind"] == "assembly"
                        else _Confirmation(decided.result["confirmation"]) if run["kind"] == "adhoc"
                        and decided.result.get("confirmation") else None)
        held = (run["kind"] in ("assembly", "adhoc") and decided.verdict == "pass" and confirmation is None
                and bool(decided.result.get("confirmation_required")))
        needed = (decision is None and decided.verdict == "border"
                  and (decided.result.get("repeat_of") is not None if run["kind"] == "assembly"
                       else run["kind"] == "adhoc" and len(rows) >= ADHOC_CONNECTIONS)) or (decision is None and bool(unjudged))
        verdict = dict(code=VERDICT_CODES[decision.verdict if decision else decided.verdict],
                       worst_vswr=worst.result.get("worst_vswr", worst.result.get("max_vswr")),
                       worst_mhz=worst.result.get("worst_mhz", worst.result.get("max_vswr_mhz")),
                       norm_vswr=plan.get("norm_vswr"),
                       uncertainty=decided.result.get("vswr_uncertainty", decided.result.get("uncertainty")),
                       reason=(decision.verdict_reason if decision else
                               decided.result.get("range_line") or decided.result.get("reason") or None),
                       final=final or decision is not None,
                       # Старая КБ «на границе» и после перемера: решает контролёр — «Принять» или «Брак».
                       decision_needed=needed,
                       # «Годно» через переход без подтверждённых данных (СТО ФРАК-002, #1151): совещательное — паспорт и
                       # приёмка только после подтверждения контролёра с причиной.
                       confirmation_needed=held,
                       confirmation_text=decided.result.get("confirmation_required") if held else None,
                       confirmed_by=(dict(name=confirmation.inspector_name, reason=confirmation.verdict_reason)
                                     if confirmation is not None else None),
                       # Сверка поправки S2VNA на переходы с расчётом ERP по последнему подключению (владелец 02.12.2026).
                       instrument_check=_instrument_check_view(decided.result.get("instrument_check")))
        if run.get("pair"):   # T6: each half's own verdict and widened U (the run's verdict is the worse half)
            verdict.update(halves=decided.result.get("halves"), pair_series=run["pair"]["series"])
        if decision or verdict["decision_needed"]:
            # Решено контролёром или ждёт его решения: следующего подключения серии не будет.
            total = len(rows)
            connections = connections[:total]
            if not decision:
                verdict["reason"] = NO_NORM_REASON if unjudged else None
        try:
            artifact = repository.artifact(worst.command_id)
            data = read_touchstone(bytes(artifact.content), artifact.file_name)
            data = (_instrument_data(uow, run, data)[0] if run["kind"] == "instrument"
                    else _remove_adapters(uow, run["adhoc"].get("adapters") or [], select_band(data, run["plan"]["band_mhz"][1] * 1e6),
                                          run["plan"]["band_mhz"][1] * 1e6) if run["kind"] == "adhoc"
                    else select_band(_assembly_data(uow, _run_assembly(row, run).get("adapters"), data,
                                                    _run_assembly(row, run).get("band_mhz")), _profile(row).stop_hz))
            trace = _trace(data)
            if run["kind"] == "adhoc" and (over := _adhoc_loss_over(run["adhoc"], data, run["plan"]["band_mhz"][1])):
                # Координатор 17.12.2026: итог — худшее из КСВН и затухания; паспорта нет, окно говорит почему.
                verdict["loss_fail"] = over
        except JUDGE_ERRORS:
            trace = []
    recorded = [it.recorded_at for it in run_rows if it.recorded_at is not None]
    unfinished = not verdict or not verdict["final"]
    refusal = _refusal(row, run, all_runs) if unfinished and not busy else None
    if refusal is None and not run_rows and not busy and row.state == "ready":
        # Swept, and nothing was recorded of it; the reason went with a later step, the screen of another item. It has no next connection.
        refusal = dict(code="refused", message="Замер не записан — подключите изделие и измерьте его ещё раз")
    pair = run.get("pair") if run["kind"] == "instrument" else None
    labels = ([run["instrument_id"]] + ([pair["instrument_id"]] if pair else [])
              if recorded and run["kind"] == "instrument" else None)
    # The automatic print after the record (owner 04.12.2026): queued / waiting / offline / failed / record_failed.
    label = _label_now(next((it.result["label"] for it in reversed(rows) if (it.result or {}).get("label")), None), label_jobs, now)
    extra = {}
    if run["kind"] == "adhoc":
        issued = _passport_issued(run_rows)
        # Заводской № своей сборки (17.12.2026): паспорт выдан — номер закреплён; тот же номер у других замеров — предупреждение.
        extra = dict(passport_issued=dict(at=issued["at"], by=issued["by"], printed=issued.get("printed")) if issued else None,
                     same_number=(run_rows[-1].result or {}).get("same_number") or [] if run_rows else [])
    return dict(**extra, id=run["run_id"], version=row.version, target=target, target_card=target_card, plan=run.get("plan"), connections_total=total,
                connections=connections, trace=trace, verdict=verdict, refusal=refusal,
                # «Измерить заново» (12.4.1, 0258): причина контролёра, с которой этот объект измерен повторно.
                remeasure_reason=run.get("remeasure_reason") or None,
                recorded_at=max(recorded) if recorded else None,
                recorded_to=(f"карточки {run['number']} и {pair['number']}" if pair
                             else f"карточка {run['number']}" if run["kind"] == "instrument"
                             else _unit_name(target)) if recorded else None,
                # «Печать этикетки» after recording: POST /api/production/instruments/{id}/label {copies}.
                label_instrument_id=run["instrument_id"] if recorded and run["kind"] == "instrument" else None,
                # T6: a split pair is labelled on both cards.
                label_instrument_ids=labels,
                label_status=label["status"] if label else None, label_message=label["message"] if label else None)


LABEL_TEXTS = {   # one label, a pair's two
    "printed": ("Этикетка напечатана", "Этикетки напечатаны"),
    "queue": ("Этикетка в очереди принтера", "Этикетки в очереди принтера"),
    "failed": ("Этикетка не напечатана: ", "Этикетки не напечатаны: "),
    "expired": ("устарела — напечатайте заново", "устарели — напечатайте заново"),
    "removed": ("снята с очереди — по СИ был новый замер или новая печать",
                "сняты с очереди — по СИ был новый замер или новая печать"),
}


def _label_text(count: int, key: str) -> str:
    return LABEL_TEXTS[key][count > 1]


def _label_now(label: dict | None, jobs: dict, now) -> dict | None:
    """The stored print outcome as its jobs stand now (`instrument_job_states`). «Напечатана» only when the agent said
    so. A finished job stays KEEP_FINISHED, so a younger label without its job left the queue unprinted: past
    WAITING_MAX it expired, earlier a newer label replaced it or a newer measurement withdrew it."""
    if not label or label["status"] not in ("queued", "waiting") or not label.get("job_ids"):
        return label
    count = len(label["job_ids"])

    def failed(reason: str) -> dict:
        return {**label, "status": "failed", "message": _label_text(count, "failed") + reason}
    states = [jobs.get(job, (None, None)) for job in label["job_ids"]]
    if error := next((error for status, error in states if status == FAILED), None):
        return failed(error)
    age = as_utc(now) - as_utc(datetime.fromisoformat(label["at"])) if label.get("at") else KEEP_FINISHED
    if any(status == EXPIRED or (status is None and age < KEEP_FINISHED) for status, _ in states):
        return failed(_label_text(count, "expired" if age >= WAITING_MAX else "removed"))
    if any(status in OPEN_STATUSES for status, _ in states):
        return label if label["status"] == "waiting" else {**label, "status": "waiting", "message": _label_text(count, "queue")}
    return {**label, "status": "queued", "message": _label_text(count, "printed")}


def _instrument_check_view(check: dict | None) -> dict | None:
    return dict(status=check["status"], line=check["line"]) if check else None


def _state(uow, principal, now, vna=None, row=None):
    if row is None:
        vna = vna or _station(uow)
        row = _session_row(uow, vna.id if vna else None)
    else:
        vna = uow.session.get(ProductionInstrumentRow, row.instrument_id)
    if vna is not None and vna.vna_app == "Arinst VL":
        return _arinst_state(uow, principal, now, vna, row)
    from .vna_bench_checks import _check_view, hold_text, holding, on_the_cables   # the checks import this module
    commands = _commands(uow, row) if row else []
    session = None
    bench_cables = _bench_cables(uow, row) if row is not None else None
    if row is not None:
        repository = VnaSessionRepository(uow.session)
        items = repository.items(row.id)
        runs = _runs(row)
        # Every queued label of the session in one read: the state is asked every 2 s.
        label_jobs = instrument_job_states(uow.session, {job for it in items if it.kind == "instrument" for job in (
            ((it.result or {}).get("label") or {}).get("job_ids") or [])}, now)
        status = "open" if row.state not in TERMINAL else "closed" if row.state == "recorded" else "aborted"
        can_retry = bench.retryable(row) and (row.operator_id == principal.actor.id or _admin(principal))
        failure = _failure(uow, row, commands, now, can_retry)
        mounted = on_the_cables(uow, row) if status == "open" and not bench.calibration_refusal(row.calibrated_at, now) else None
        holder = holding(row, items, commands, mounted.stated) if mounted else None
        session = dict(id=str(row.id), version=row.version, status=status, state=row.state, started_at=row.created_at,
                       operator=row.snapshot["operator"]["name"], owned=row.operator_id == principal.actor.id,
                       can_recover=row.operator_id == principal.actor.id or _admin(principal),
                       can_release_unrestored=_admin(principal) and row.state == "recovery_required",
                       **_close_without_vna_view(uow, principal, row, commands, now),
                       vna_wait=_vna_wait(uow, row, commands, now),
                       # Owner 01.12.2026: a lost answer of a harmless step keeps the calibration — «Повторить».
                       can_retry=can_retry, failure=failure, screen_note=_screen_note(row),
                       error=failure["text"] if failure else row.error or None, steps=_steps_view(uow, row, commands, items),
                       view_screen_id=_view_screen_id(row),
                       profile=_profile_view(row), ports=row.snapshot.get("ports") or {}, cables=bench_cables,
                       command=_command_view(row, commands),
                       items=[_item_view(uow, repository, row, r, runs, items, commands, label_jobs, now) for r in runs if r["kind"] in ITEMS],
                       checks=[_check_view(uow, row, r, runs, items, commands, holds=hold_text(r) if holder and holder["run_id"] == r["run_id"] else None,
                                           on_cables=mounted.view if mounted and mounted.press["run_id"] == r["run_id"] else None)
                               for r in runs if r["kind"] in CHECK_NAMES],
                       characterization=_kit_view(uow, row, commands)
                       if row.snapshot.get("profile_kind") == "characterization" else None)
    return dict(device=_device(uow, vna, row, commands, now,
                             can_transfer=principal.full_access and not principal.service and principal.viewer is None),
                calibration=_calibration(row, now),
                due=_due(uow, vna, row, now), session=session, restore_fence=_restore_fence(uow, principal, vna),
                # T1's cable skeleton (`source`, `ports`) + T4b's mounted links (`links`, `mode`, `version`, …).
                stand={**_stand(uow, vna, row, bench_cables), **stand_api.stand_state(uow, row, now)})


def _vna_wait(uow, row, commands, now) -> str | None:
    """What a stop («Прервать») or a close («Закрыть сеанс») queued for an absent VNA waits for (03.12 and 07.12.2026: the
    Planar was off, the banner said only «ждёт агента»). From the agent's own report of the session's PC: the agent itself
    or the s2vna device with the session's serial is not live. None — nothing waits for the VNA (the agent took the command,
    or the VNA is on line and the command goes out on its next poll)."""
    if row.purpose != "bench" or row.state not in ("aborting", "releasing") or protocol(row) == 3:
        return None
    open_commands = [c for c in commands if c.status in ("pending", "claimed")]
    if not open_commands or any(c.status == "claimed" for c in open_commands):
        return None
    live = lambda moment: moment is not None and as_utc(bench.aware(moment, now)) >= as_utc(now) - LIVE_FOR  # noqa: E731
    what = "Прерывание" if row.state == "aborting" else "Закрытие сеанса"
    agent = uow.session.get(ScanAgentRow, row.machine_id)
    if not (agent and not agent.legacy and live(agent.last_seen)):
        pc = (agent.pc_name or agent.machine_id) if agent else row.machine_id
        return f"{what} ждёт ВАЦ {row.instrument_serial}: агент на ПК {pc} не на связи"
    device = uow.session.get(DeviceRow, (row.machine_id, "s2vna", row.instrument_serial))
    if device and device.present and live(device.last_seen):
        return None
    return f"{what} ждёт ВАЦ {row.instrument_serial}: прибор не подключён"


def _close_without_vna_view(uow, principal, row, commands, now) -> dict:
    """«Закрыть без ВАЦ» on the stopped-session banner: allowed, or why not (admins only; others see neither)."""
    if row.state != "aborting" or not _admin(principal):
        return dict(can_close_without_vna=False, close_without_vna_reason=None)
    refusal = _close_without_vna_refusal(uow, principal, row, commands, now)
    return dict(can_close_without_vna=refusal is None, close_without_vna_reason=refusal.message if refusal else None)


def _profile_view(row) -> dict:
    """The calibration grid of the session for the operator: «на сетке 1–18 000 МГц, 2001 точка, −5 дБм»."""
    profile = _profile(row)
    return dict(kind=row.snapshot.get("profile_kind"), start_mhz=profile.start_hz / 1e6, stop_mhz=profile.stop_hz / 1e6,
                points=profile.points, power_dbm=profile.power_dbm, ifbw_hz=profile.if_bandwidth_hz)


def _view_screen_id(row) -> str | None:
    """The saved screen the operator put on S2VNA, while it is still there (the next item, check or calibration replaces it)."""
    applied = [s for s in row.steps if s["op"] == "apply_screen" and not s.get("left")]
    item = (applied[-1].get("item") or {}) if applied and bench.shown_screen_hash(row.steps) else {}
    return item.get("screen_id") if item.get("kind") == "view" else None


EXPIRY_WARNING_EVERY_S = 600
_expiry_warned: dict[UUID, float] = {}


def _expiry_warning_due(session_id: UUID) -> bool:
    """The /state expiry warning of a session at most once per 10 minutes (the screen polls every 2 s)."""
    clock = monotonic()
    for key in [k for k, at in _expiry_warned.items() if clock - at >= EXPIRY_WARNING_EVERY_S]:
        del _expiry_warned[key]
    if session_id in _expiry_warned:
        return False
    _expiry_warned[session_id] = clock
    return True


@router.get(PREFIX + "/state")
def bench_state(principal: Person, now: Now, factory: ReadFactory, recovery: RecoveryFactory,
                instrument_id: UUID | None = None):
    with _refusals():
        with factory() as uow:
            vna = _station(uow, instrument_id)
            row = _session_row(uow, vna.id if vna else None)
            session_id = row.id if row else None
            due = bool(session_id) and VnaSessionRepository(uow.session).expiry_due(now, session_id=session_id)
        if due:   # the writer (and its lock) only when a recovery is really due, not on every 2 s poll
            try:
                _expire(recovery, now, session_id=session_id)
            except (ResourcesBusy, SessionConflict) as error:
                # Safety net: a busy lock or a concurrent change — the next poll retries; the screen still gets its
                # state instead of a 409/503 on every poll. Logged once per session per 10 minutes.
                if _expiry_warning_due(session_id):
                    LOG.warning("ВАЦ: просроченную сессию %s не перевели в восстановление: %s", session_id, error)
        with factory() as uow:
            return _state(uow, principal, now, vna=_station(uow, instrument_id))


HISTORY_LIMIT = 500


@router.get(PREFIX + "/history")
def history(_principal: Person, factory: ReadFactory, instrument_id: UUID | None = None,
            date_from: date | None = None, date_to: date | None = None):
    """«Журнал замеров»: изделия, замеренные этим прибором (КСВН изделий), новые сверху. Дни — по времени цеха."""
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, "Дата «с» позже даты «по»")
    with _refusals(), factory() as uow:
        vna = _station(uow, instrument_id)
        if vna is None:
            return {"rows": [], "truncated": False}
        m, s, t = ProductionVswrMeasurementRow, ProductionSerialRow, ProductionTaskRow
        # Only the journal's columns: no curve (`trace`, `traces`) or file bodies of up to 500 measurements.
        query = (select(m.id, m.measured_at, m.attempt, m.verdict, m.loss_verdict, m.verdict_manual, m.file_meta, m.max_vswr,
                        m.max_vswr_mhz, m.norm_vswr_max, m.inspector_name, m.remeasure_reason,
                        s.factory_number, s.serial_number, s.position, t.name, t.item, t.project, t.number)
                 .join(s, s.id == m.serial_id).join(t, t.id == s.task_id)
                 .where(m.instrument_id == vna.id).order_by(m.measured_at.desc(), m.attempt.desc()).limit(HISTORY_LIMIT + 1))
        if date_from:
            query = query.where(m.measured_at >= as_utc(datetime.combine(date_from, time.min, SHOP_TZ)))
        if date_to:
            query = query.where(m.measured_at < as_utc(datetime.combine(date_to + timedelta(days=1), time.min, SHOP_TZ)))
        found = uow.session.execute(query).all()
        rows = [dict(id=str(r.id), measured_at=as_utc(r.measured_at), factory_number=r.factory_number,
                     serial_number=r.serial_number, product=r.name, item=r.item, project=r.project,
                     task_number=r.number, position=r.position, attempt=r.attempt,
                     # «held» — «Годно», ждущее подтверждения контролёра (`vswr.readiness`).
                     verdict=readiness(r.verdict, r.loss_verdict, r.verdict_manual, r.file_meta),
                     # The sweep did not cover the band or an end: not a reject of the item, a new one is needed.
                     **({"incomplete": True} if r.loss_verdict != "fail" and is_incomplete(
                         r.verdict, r.max_vswr, r.norm_vswr_max, manual=r.verdict_manual) else {}),
                     max_vswr=float(r.max_vswr), max_vswr_mhz=float(r.max_vswr_mhz),
                     norm_vswr_max=float(r.norm_vswr_max) if r.norm_vswr_max is not None else None,
                     operator=r.inspector_name, remeasure_reason=r.remeasure_reason) for r in found[:HISTORY_LIMIT]]
        own = _adhoc_history(uow, vna.id, date_from, date_to)
        rows = sorted(rows + own, key=lambda r: r["measured_at"], reverse=True)
        return {"rows": rows[:HISTORY_LIMIT], "truncated": len(found) > HISTORY_LIMIT or len(rows) > HISTORY_LIMIT}


def _adhoc_history(uow, vna_id, date_from, date_to) -> list[dict]:
    """Свои сборки в «Журнале замеров» (17.12.2026): каждое подключение — строка с заводским № сборки (нет — пусто), без
    задания и проекта; итог — решение контролёра, если было, иначе вердикт замера."""
    b, v = VnaBenchItemRow, VnaSessionRow
    query = (select(b.id, b.run_id, b.created_at, b.connection_no, b.verdict, b.result, b.adhoc, v.snapshot)
             .join(v, v.id == b.session_id).where(v.instrument_id == vna_id, b.kind == "adhoc")
             .order_by(b.created_at.desc()).limit(HISTORY_LIMIT + 1))
    if date_from:
        query = query.where(b.created_at >= as_utc(datetime.combine(date_from, time.min, SHOP_TZ)))
    if date_to:
        query = query.where(b.created_at < as_utc(datetime.combine(date_to + timedelta(days=1), time.min, SHOP_TZ)))
    rows = []
    for r in uow.session.execute(query).all():
        result, desc = r.result or {}, r.adhoc or {}
        if result.get("worst_vswr") is None:
            continue
        decision = result.get("decision") or {}
        verdict = decision.get("verdict") or r.verdict
        if verdict == "pass" and result.get("confirmation_required") and not result.get("confirmation"):
            verdict = "held"
        rows.append(dict(id=str(r.id), kind="adhoc", run_id=str(r.run_id), measured_at=as_utc(r.created_at),
                         factory_number=desc.get("factory_number"), serial_number="", product=desc.get("name") or "",
                         item="", project="", task_number="", position=0, attempt=r.connection_no,
                         # «not_judged» (нет нормы, ждёт контролёра) — словом старых экранов «ждёт контролёра».
                         verdict="held" if verdict == "not_judged" else verdict,
                         max_vswr=float(result["worst_vswr"]),
                         max_vswr_mhz=float(result.get("worst_mhz") or 0),
                         norm_vswr_max=(desc.get("norm") or {}).get("vswrMax"),
                         operator=((r.snapshot or {}).get("operator") or {}).get("name") or "", remeasure_reason=None,
                         adapter_note=_uncorrected_note(desc.get("adapters"))))
    return rows


def _version(row, version):
    if row.version != version:
        raise Refusal("stale", "Состояние уже изменилось — экран обновлён, повторите действие")


RECOVERY_TEXT = (f"ВАЦ не выполнил шаг — нажмите «Повторить», а если его нет — {failures.STOP_BUTTON}: прибор остановится и "
                 "вернёт настройки оператора")


def _act(factory, session_id, principal, now, action, *, recovery=False, admin_ok=False, automatic=False,
         again: Callable[[VnaSessionRow, dict], bool] | None = None, disconnects: bool = False,
         press: _Press | Callable[[object, VnaSessionRow], _Press] | None = None, keeps: Collection[str] = (),
         sides: Callable[[object, VnaSessionRow], None] | None = None):
    """Run one session change under the session lock and answer the full state.
    A session whose device answer was lost accepts only recovery (the abort endpoint) until it is restored.
    `admin_ok`: an administrator may act on someone else's session too (journaled under his name).
    `automatic`: the page does it by itself (`/preview` after every plan), nobody has decided to go on: a connection whose
    sweep has no result stays as it is, not counted, not left. Counted here, a used-up adapter would be replaced behind a plan
    that still shows it, and the next sweep corrected by the file of one that is not on the port (review #1587).
    `again`: is the request about the item (of a lost connection) once more, through the same adapters? Its next sweep is of the
    same connection.
    `press`: the operator has connected something and says so («Измерить», «Снять»): refused for its joints or for the calibration, it
    was a connection all the same (`_book_refused`). A function — asked of the session as it is at the press.
    `keeps`: nothing is begun, so a failed step of an object of these kinds is not left behind.
    `disconnects`: whatever is on the cables comes off — the ACM of a calibration, the measure of a check, another adapter on
    a port.
    `sides`: does the page say of the adapters what the stand says (`_refuse_other_side`)? Asked first: a page that is behind is refused
    with nothing written, whatever is on the cables stays there and stays as counted. The stand never changes without the version
    of the session, which the action checks under the lock."""
    leaving, version, start = False, 0, 0
    with _refusals():
        with factory() as uow:
            row = _owned(uow, session_id, principal, admin_ok=recovery or admin_ok)
            if sides is not None:
                sides(uow, row)
            press = press(uow, row) if callable(press) else press
        try:
            _expire(factory, now, session_id=session_id)
            if again is not None or disconnects:
                _another_on_the_cables(factory, session_id, again or _never)
            with factory() as uow:
                row = _owned(uow, session_id, principal, admin_ok=recovery or admin_ok)
                repository = VnaSessionRepository(uow.session)
                repository.lock(row)
                lost, over, version, start = None, False, row.version, len(row.steps)
                if row.state == "recovery_required" and not recovery and (_lost_object(row) or {}).get("kind") not in keeps:
                    lost = _lost_connection(uow, row)
                    if automatic and lost is not None:
                        return _state(uow, principal, now, row=row)
                    if not bench.leavable(row):
                        raise Refusal("recovery_required", RECOVERY_TEXT)
                    # 22.12.2026: a failed screen, sweep or reading stands in nobody's way — the operator goes on, the
                    # calibration stays. Part of the action below: under the version he saw, undone with it when refused.
                    # Not swept and pressed again: its next sweep counts it. Else counted before the next plan is made (#1580).
                    over = lost is not None and _is_over(row, lost)
                    if lost is not None and (lost.swept or over or again is None or not _inheritable(lost.item)
                                             or not again(row, lost.item)):
                        _count_connection(uow, row, lost, now)
                    repository.leave(row, now, own_version=False)
                    leaving, start = True, len(row.steps)
                before = (None if over else lost) or (None if recovery else _pending_connection(row))
                action(uow, repository, row)
                if lost is not None or before is not None:
                    at = _next_sweep(row, start)
                    if before is not None and at is not None and _same_connection(row, before.item, row.steps[at].get("item") or {}):
                        _repeated(uow, row, before, at)
                    elif lost is not None:   # another one after all (another adapter on the port), or no sweep at all
                        _count_connection(uow, row, lost, now)
                    # A new sweep carries the key itself, or is of another connection; without one this stays on the cables.
                    row.snapshot = _with_pending(row.snapshot, before if at is None and not disconnects else None)
                    uow.session.flush()
                if REFUSED_BOOKED in row.snapshot and not automatic:
                    row.snapshot = {k: v for k, v in row.snapshot.items() if k != REFUSED_BOOKED}
                    uow.session.flush()
                state = _state(uow, principal, now, row=row)
                uow.commit()
                return state
        except Exception as refusal:   # refused, whatever it was: nothing has been queued
            code = getattr(refusal, "code", "")
            if press is not None and code in OFF_THE_CABLES:
                with _after_a_refusal(session_id, "the wear is not on record"):
                    _book_refused(factory, session_id, press, again or _never, version, start, now)
            if leaving and code == "chain_changed":
                _leave_the_old_chain(factory, session_id, press, again or _never, now)
            if again is not None or disconnects:
                with _after_a_refusal(session_id, "kit fixtures not taken off"):
                    _nothing_is_mounted(factory, session_id, again or _never)
            raise


@contextmanager
def _after_a_refusal(session_id, what: str):
    """Somebody has acted meanwhile, the database is gone: the refusal of this request is the answer all the same."""
    try:
        yield
    except Exception:
        LOG.exception("VNA: after a refusal %s, session %s", what, session_id)


class _Press(NamedTuple):
    """What the operator has connected before he pressed: who it is, and the matings its accepted sweep would count."""
    subject: str
    matings: Callable[[object, VnaSessionRow], list[dict]]


def _never(_row, _item) -> bool:
    return False   # an ACM, the measure of a check, another adapter: not the object that was on the cables


def _leave_the_old_chain(factory, session_id, press: _Press | None, again, now) -> None:
    """A new start after a failed step was refused because the adapters have changed («замените переход на порту»): the failed
    step ran through the old ones, so it is over for good — «Повторить» would correct the sweep by an adapter that is no
    longer on the port — and a lost sweep stays counted, else the plan would go on showing the adapter it used up (#1580).
    The press was about that very connection: the mark of `_book_refused`, or pressed again it would be counted once more."""
    with factory() as uow:
        repository = VnaSessionRepository(uow.session)
        row = repository.get(session_id)
        repository.lock(row)
        if row.state != "recovery_required" or not bench.leavable(row):
            return   # somebody else has acted meanwhile
        if (lost := _lost_connection(uow, row)) is not None:
            if press is not None and _on_record(uow, row, again):
                row.snapshot = {**row.snapshot, REFUSED_BOOKED: press.subject}
            _count_connection(uow, row, lost, now)
        repository.leave(row, now)
        uow.commit()


# ---- session ---------------------------------------------------------------------------------------------------------


class ArinstProfileInput(Version):
    profile: ArinstProfile


class ArinstCalibrationInput(Version):
    kit_id: UUID
    orientation: Literal["forward", "reverse"] = "forward"
    transmission: bool = True
    reference_plane: str = Field(min_length=1, max_length=300)
    fixture_ids: list[UUID] = Field(default_factory=list, max_length=10)
    # A characterized SMA-MF06: the gender of the standards mating the measurement plane (female for male cable ends)
    # and which THRU end faces port 1.
    standard_gender: Literal["male", "female"] | None = None
    thru_orientation: Literal["forward", "reverse"] = "forward"


class ArinstCaptureInput(Version):
    orientation: Literal["forward", "reverse"]
    target: Target | None = None


def _arinst_state(uow, principal, now, vna, row):
    identity = instrument_identity(uow.session, vna.id)
    serial = identity.serial if identity else ""
    binding = uow.session.get(VnaBindingRow, serial) if serial else None
    pc = uow.session.get(ScanAgentRow, binding.machine_id) if binding else None
    # Connecting/closing refreshes an expired observation; only the persisted owner must be online.
    connection_ready = bool(identity and identity.source == "arinst" and pc and not pc.legacy
                            and pc.last_seen is not None
                            and as_utc(bench.aware(pc.last_seen, now)) >= as_utc(now) - LIVE_FOR)
    control = uow.session.get(VnaControlRow, (binding.machine_id, serial)) if binding else None
    license_view = bench.arinst_license(control.license_state if control else None)
    repository = VnaSessionRepository(uow.session)
    view = repository.view(row) if row else None
    # Anchor receipts at dispatch, conservatively before the device observation.
    # HTTP delivery can be delayed; its arrival must never replace a newer heartbeat
    # observation with an older cached receipt.
    receipts = [c for c in _commands(uow, row) if c.status == "done" and c.result.get("license")] if row else []
    if receipts:
        latest = receipts[-1]
        observed = latest.claimed_at
        if control is None or as_utc(bench.aware(observed, now)) >= as_utc(bench.aware(control.reported_at, now)):
            license_view = bench.arinst_license(latest.result["license"]["license_state"])
    readiness = None
    ops = set()
    if identity:
        try:
            # Read-only state lookup: capability/presence, never the binding mutation lock.
            from app.modules.warehouse.devices import control_ops
            ops = control_ops(uow.session, binding.machine_id if binding else "", now, serial=serial, source="arinst")
            device = uow.session.get(DeviceRow, (binding.machine_id, "arinst", serial)) if binding else None
            ready = bool(ops and pc and device and device.present and not pc.legacy
                         and as_utc(bench.aware(pc.last_seen, now)) >= as_utc(now) - LIVE_FOR
                         and as_utc(bench.aware(device.last_seen, now)) >= as_utc(now) - LIVE_FOR
                         and license_view["state"] == "not_required")
            if not ready:
                readiness = "Прибор или агент недоступен; проверьте подключение"
        except ScanJobClosed as error:
            ready, readiness = False, str(error)
    else:
        ready, readiness = False, "Подтвердите аппаратный UID Arinst в карточке СИ"
    if view:
        view.update(owned=row.operator_id == principal.actor.id,
                    operator=row.snapshot["operator"]["name"],
                    status="closed" if row.state in TERMINAL else "open",
                    command=next((c for c in view["commands"] if c["status"] in ("pending", "claimed")), None))
    acquisitions = [c for c in receipts if c.result.get("acquisition")]
    latest_trace = None
    if acquisitions:
        last = acquisitions[-1]
        artifact = next(a for a in view["artifacts"] if a["command_id"] == str(last.id)
                        and a["file_name"] == "arinst-receipt.json")
        latest_trace = dict(command_id=str(last.id), artifact_id=artifact["id"], sha256=artifact["sha256"],
                            acquisition=last.result["acquisition"], profile=last.result["profile"],
                            acceptance_eligible=False)
    return dict(source="arinst", device=dict(instrument_id=str(vna.id), inventory_number=vna.inventory_number,
        serial=serial, printed_serial=vna.serial_number, hardware_uid=identity.hardware_uid if identity else None,
        firmware=row.snapshot.get("firmware") if row else identity.firmware if identity else None,
        options=row.snapshot.get("options") if row else None,
        machine_id=binding.machine_id if binding else None, connection_ready=connection_ready,
        control_ready=ready, reason=readiness,
        license=license_view, supported_ops=sorted(ops or ()), power_dbm=None, temperature_c=None, rf_stopped=None),
        calibration=_arinst_calibration_view(uow, row),
        kits=_arinst_kits(uow), calibration_kit=_arinst_setup_view(row),
        profile=row.snapshot.get("profile") if row else None, session=view,
        acceptance=dict(eligible=False, code="commissioning_required", message=bench.ARINST_COMMISSIONING),
        due=[], supported_channels=["S11", "S21"], latest_trace=latest_trace)


def _arinst_audit(uow, row, action, now, data):
    uow.audit.add(AuditEvent(id=uuid4(), occurred_at=now, actor=_actor(row.snapshot),
        event_type="production." + action, aggregate_id=row.id, details=data))


def _open_arinst(payload, principal, now, factory):
    if payload.acm_id or payload.cables or payload.assembly or payload.without_port_adapter:
        raise ValueError("Для Arinst задайте профиль; оснастку и набор выбирают в шаге SOL/THRU")
    instrument = capture_instrument(factory(), payload.instrument_id, direct=True)
    with factory() as uow:
        stale = _session_row(uow, payload.instrument_id)
        stale_id = stale.id if stale else None
    if stale_id:
        _expire(factory, now, session_id=stale_id)
    with factory() as uow:
        owner = arinst_station(uow.session, payload.instrument_id, instrument["serial"], now,
                               machine_id=payload.agent_id)
        if payload.arinst_profile is not None:
            arinst_station(uow.session, payload.instrument_id, instrument["serial"], now,
                           machine_id=owner, op="apply_profile")
        vna_jobs.refuse_open_capture(uow.session, payload.instrument_id, instrument["serial"])
        repository = VnaSessionRepository(uow.session)
        if repository.active(payload.instrument_id, instrument["serial"]):
            raise Refusal("device_busy", "Прибор занят активной сессией ВАЦ")
        snapshot = dict(source="arinst", protocol_version=3, hardware_uid=instrument["hardware_uid"],
            firmware=instrument["firmware"], printed_serial=instrument["printed_serial"],
            profile=None, requested_profile=payload.arinst_profile.model_dump(mode="json") if payload.arinst_profile else None,
            operator=dict(id=str(principal.actor.id), name=principal.actor.name, department=principal.actor.department),
            kit_definitions={}, connection_id=str(uuid4()), calibration=dict(valid=False, status="required"))
        try:
            with uow.session.begin_nested():
                row = repository.create(now=now, operator_id=principal.actor.id, machine_id=owner, purpose="bench",
                    instrument_id=payload.instrument_id, instrument_serial=instrument["serial"], task_id=None,
                    operation_id=None, product_position=None, snapshot=snapshot,
                    steps=[bench.arinst_step("prepare")])
        except IntegrityError:
            if repository.active(payload.instrument_id, instrument["serial"]):
                raise Refusal("device_busy", "Прибор занят активной сессией ВАЦ") from None
            raise
        repository.act(row, "plan", row.version, row.step, now)
        repository.act(row, "start", row.version, row.step, now)
        _arinst_audit(uow, row, "vna_arinst_session_opened", now, dict(serial=row.instrument_serial))
        state = _state(uow, principal, now, row=row)
        uow.commit()
        return state


def _arinst_ready(uow, row, version, now, op):
    _version(row, version)
    if row.snapshot.get("source") != "arinst":
        raise ValueError("Операция доступна только для Arinst")
    if row.state != "ready":
        raise Refusal("device_busy", "Дождитесь завершения текущего шага")
    arinst_station(uow.session, row.instrument_id, row.instrument_serial, now, machine_id=row.machine_id, op=op)


@router.post(PREFIX + "/sessions/{session_id}/arinst/connect")
def arinst_connect(session_id: UUID, payload: Version, principal: Person, now: Now, factory: Factory):
    def action(uow, repository, row):
        _arinst_ready(uow, row, payload.version, now, "connect")
        snapshot = bench.arinst_invalidated(row.snapshot, "Повторное подключение требует новой калибровки")
        snapshot["connection_id"] = str(uuid4())
        repository.append(row, [bench.arinst_step("prepare")], now, snapshot=snapshot)
    return _act(factory, session_id, principal, now, action)


@router.post(PREFIX + "/sessions/{session_id}/arinst/profile")
def arinst_profile(session_id: UUID, payload: ArinstProfileInput, principal: Person, now: Now, factory: Factory):
    def action(uow, repository, row):
        _arinst_ready(uow, row, payload.version, now, "apply_profile")
        if row.snapshot.get("options"):
            ArinstOptions.model_validate(row.snapshot["options"]).validate_profile(payload.profile)
        snapshot = bench.arinst_invalidated(row.snapshot, "Профиль изменён; требуется новая калибровка")
        repository.append(row, [bench.arinst_step("apply_profile", dict(profile=payload.profile.model_dump(mode="json")))],
                          now, snapshot=snapshot)
        _arinst_audit(uow, row, "vna_arinst_profile_requested", now, dict(profile=payload.profile.model_dump(mode="json")))
    return _act(factory, session_id, principal, now, action)


@router.post(PREFIX + "/sessions/{session_id}/arinst/calibration")
def arinst_calibrate(session_id: UUID, payload: ArinstCalibrationInput, principal: Person, now: Now, factory: Factory):
    def action(uow, repository, row):
        _arinst_ready(uow, row, payload.version, now, "measure_standard")
        if row.snapshot.get("profile") is None:
            raise ValueError("Сначала задайте профиль измерения Arinst")
        kit = uow.instruments.get(payload.kit_id)
        rf = RfRepository(uow.session)
        if kit is not None and rf.get(payload.kit_id).kit_definition == LOADS_DEFINITION:
            raise ValueError("Набор SMA-MF06 ещё не охарактеризован: снимите меры на Planar («Характеристика мер») "
                             "и активируйте набор")
        if kit is None or rf.get(payload.kit_id).role != "solt_kit":
            raise ValueError("Выберите зарегистрированный калибровочный набор")
        # Loads-only SMA-MF06 is not promoted to characterized SOL standards.
        fixtures = []
        if len(set(payload.fixture_ids)) != len(payload.fixture_ids):
            raise ValueError("Оснастка повторяется")
        for identity in payload.fixture_ids:
            card = uow.instruments.get(identity)
            if card is None or rf.get(identity).role not in ("test_cable", "adapter"):
                raise ValueError("Оснастка не найдена в реестре")
            fixtures.append(dict(id=str(identity), definition=asdict(rf.get(identity))))
        snapshot = bench.arinst_invalidated(row.snapshot, "Начата калибровка SOL/THRU")
        run_id = str(uuid4())
        snapshot["calibration_setup"] = dict(run_id=run_id, kit_id=str(payload.kit_id),
            kit_definition=asdict(rf.get(payload.kit_id)), fixture_fingerprint=bench.fingerprint(fixtures),
            fixtures=fixtures, reference_plane=payload.reference_plane, orientation=payload.orientation,
            transmission=payload.transmission)
        labels = None
        if rf.get(payload.kit_id).kit_definition == CHARACTERIZED_DEFINITION:
            labels = _arinst_characterized(uow, snapshot, kit, payload)
        snapshot["calibration"] = dict(valid=False, status="acquiring", run_id=run_id)
        repository.append(row, bench.arinst_calibration_steps(snapshot, orientation=payload.orientation,
                          transmission=payload.transmission, run_id=run_id, labels=labels), now, snapshot=snapshot)
        _arinst_audit(uow, row, "vna_arinst_calibration_started", now, snapshot["calibration_setup"])
    return _act(factory, session_id, principal, now, action)


@router.post(PREFIX + "/sessions/{session_id}/arinst/confirm")
def arinst_confirm(session_id: UUID, payload: Version, principal: Person, now: Now, factory: Factory):
    def action(uow, repository, row):
        _version(row, payload.version)
        if row.snapshot.get("source") != "arinst" or row.state not in ("awaiting_standard", "awaiting_dut"):
            raise Refusal("conflict", "Нет шага, ожидающего подключения")
        current = row.steps[row.step]
        arinst_station(uow.session, row.instrument_id, row.instrument_serial, now, machine_id=row.machine_id,
                       op=current["op"])
        if current["op"] == "measure_standard" and (stale := _arinst_kit_stale(uow, row.snapshot)):
            raise Refusal("stale", stale)
        repository.act(row, "confirm", row.version, row.step, now)
    return _act(factory, session_id, principal, now, action)


@router.post(PREFIX + "/sessions/{session_id}/arinst/capture")
def arinst_capture(session_id: UUID, payload: ArinstCaptureInput, principal: Person, now: Now, factory: Factory):
    def action(uow, repository, row):
        _arinst_ready(uow, row, payload.version, now, "capture")
        if row.snapshot.get("profile") is None:
            raise ValueError("Сначала задайте профиль измерения Arinst")
        # A diagnostic acquisition never consumes a successful connection number or writes a quality decision.
        if payload.target is not None:
            raise Refusal("commissioning_required", bench.ARINST_COMMISSIONING)
        args = dict(profile=ArinstProfile.model_validate(row.snapshot["profile"]).model_dump(mode="json"),
                    orientation=payload.orientation)
        snapshot = row.snapshot
        if stale := _arinst_kit_stale(uow, snapshot):
            snapshot = bench.arinst_invalidated(snapshot, stale)
        setup = snapshot.get("calibration_setup", {})
        if setup.get("orientation") != payload.orientation:
            snapshot = bench.arinst_invalidated(snapshot, "Ориентация изменена; требуется отдельная калибровка")
        repository.append(row, [bench.arinst_step("capture", args, human=True,
            label="Подключите изделие" if payload.orientation == "forward" else "Переверните кабель: конец Б к порту 1",
            item=dict(kind="arinst_diagnostic", orientation=payload.orientation))], now, snapshot=snapshot)
    return _act(factory, session_id, principal, now, action)


def _complete_arinst(uow, repository, row, command_id, payload, now):
    if payload.backup_saved is not None:
        raise ValueError("Arinst не сохраняет резервную копию настроек Planar")
    arinst_station(uow.session, row.instrument_id, row.instrument_serial, now, machine_id=row.machine_id, op="close")
    previous_version = row.version
    command = repository.complete(row, command_id, payload.expected_version, payload.expected_step,
                                  payload.result, payload.error, now, advance=False)
    if command is None:
        if row.version != previous_version:
            _arinst_audit(uow, row, "vna_arinst_command_completed", now,
                dict(command_id=str(command_id), error=payload.error, state=row.state, acceptance_eligible=False))
        return
    result = command.result
    snapshot, tail, message = dict(row.snapshot), None, ""
    snapshot["options"] = result["options"]
    if result["firmware"] != snapshot["firmware"]:
        snapshot = bench.arinst_invalidated(snapshot, "Прошивка прибора изменилась")
        snapshot["firmware"] = result["firmware"]
    if result["profile"] is not None or command.op == "device_status":
        if snapshot["profile"] != result["profile"]:
            snapshot = bench.arinst_invalidated(snapshot, "Фактический профиль изменился")
        snapshot["profile"] = result["profile"]
    if command.op == "prepare":
        snapshot = bench.arinst_invalidated(snapshot, "Подключение требует новой калибровки")
        if snapshot.get("requested_profile"):
            tail = [bench.arinst_step("apply_profile", dict(profile=snapshot.pop("requested_profile")))]
        else:
            tail = [bench.arinst_step("device_status")]
    if command.op == "measure_standard":
        run_id = row.steps[row.step]["item"]["run_id"]
        steps = [s for s in row.steps if (s.get("item") or {}).get("run_id") == run_id]
        if result["standard"] == steps[-1]["args"]["standard"]:
            standards = []
            for receipt in repository.receipts(row, "measure_standard"):
                if (row.steps[receipt.expected_step].get("item") or {}).get("run_id") == run_id:
                    artifact = repository.artifact(receipt.id, "arinst-receipt.json")
                    standards.append((receipt.result, str(artifact.id), artifact.sha256))
            try:
                if stale := _arinst_kit_stale(uow, snapshot):
                    snapshot = bench.arinst_invalidated(snapshot, stale)
                    raise ValueError(stale)
                coefficients = bench.arinst_solve(snapshot, standards)
                artifact = repository.store_artifact(row, command, "arinst-calibration.json", coefficients,
                    dict(source="arinst", kind="coefficients", acceptance_eligible=False), now)
                snapshot["calibration"] = dict(valid=False, status="verification_required",
                    coefficient_artifact_id=str(artifact.id), sha256=artifact.sha256)
            except ValueError as error:
                message = str(error)
                snapshot["calibration"] = dict(valid=False, status="blocked", reason=message, run_id=run_id)
    _arinst_audit(uow, row, "vna_arinst_command_completed", now,
                  dict(command_id=str(command.id), op=result["op"], acceptance_eligible=False))
    if command.op == "release":
        repository._change(row, now, snapshot=bench.arinst_invalidated(snapshot, "Сеанс закрыт"))
        repository.finish(row, now)
    else:
        repository.proceed(row, now, tail=tail, snapshot=snapshot, error=message)

def _measured_before(uow, repository, row, meta: dict) -> bool:
    """«Измерить заново» (12.4.1): у КБ — у изделия уже есть замер; у СИ и сборки из базы — этот объект уже измерен в
    сеансе: прогон с принятым замером (строкой объекта). Отказанная развёртка (температура, калибровка) строки не
    оставляет — после неё «Измерить» причины не просит."""
    if meta["kind"] == "assembly":
        serial = uow.serials.by_position(UUID(meta["task_id"]), meta["product_position"])
        return serial is not None and uow.vswr.latest_for_serial(serial.id) is not None
    if meta["kind"] not in ("instrument", "adhoc"):
        return False
    measured = {str(item.run_id) for item in repository.items(row.id)}
    key = "instrument_id" if meta["kind"] == "instrument" else "adhoc"

    def same(value):   # своя сборка — та же по составу; переходы стенда и норма другой её не делают (ревью #1580)
        return [value.get(part) for part in ADHOC_PARTS] if isinstance(value, dict) else value
    number = _number_key((meta.get("adhoc") or {}).get("factory_number")) if meta["kind"] == "adhoc" else ""

    def other_piece(run) -> bool:
        """Тот же состав с ДРУГИМ непустым заводским № (17.12.2026) — другая сборка, не перемер. Тот же номер или оба
        пустые — перемер, как раньше."""
        if not number:
            return False
        theirs = _number_key(_run_number(run, repository.items(row.id, run["run_id"])))
        return bool(theirs) and theirs != number
    return any(run["kind"] == meta["kind"] and same(run.get(key)) == same(meta.get(key)) and run["run_id"] in measured
               and not other_piece(run) for run in _runs(row))


def _journal_remeasure(uow, repository, row, item: dict, now) -> None:
    """The journal of a re-measure (12.4.1): once, when the run's first result is stored — not when «Измерить» is pressed."""
    if not item.get("remeasure_reason") or sum(str(it.run_id) == item["run_id"] for it in repository.items(row.id)) != 1:
        return
    uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=row.id, event_type="production.vna_bench_remeasure",
                             actor=_actor(row.snapshot), occurred_at=now,
                             details={"session_id": str(row.id), "operator": row.snapshot["operator"]["name"],
                                      "reason": item["remeasure_reason"], "run_id": item["run_id"],
                                      "target": item.get("number") or item.get("task_number") or item["kind"],
                                      "position": item.get("product_position")}))


def _vswr_operation(task):
    for operation in task.operations:
        text = f"{operation.code} {operation.description}".upper()
        if "VSWR" in text or "КСВН" in text:
            return operation.id
    return None


@router.post(PREFIX + "/sessions")
def open_session(principal: Person, now: Now, factory: Factory, techcards_factory: Techcards, refs_factory: Refs,
                 payload: SessionInput | None = None):
    payload = payload or SessionInput()
    with _refusals():
        with factory() as uow:
            selected = _station(uow, payload.instrument_id)
            is_arinst = selected is not None and selected.vna_app == "Arinst VL"
        if is_arinst:
            return _open_arinst(payload, principal, now, factory)
        if payload.arinst_profile is not None:
            raise ValueError("Профиль Arinst допустим только для Arinst")
        if payload.characterization is not None and payload.assembly is not None:
            raise ValueError("Характеристика мер — отдельный сеанс, без задания КБ")
        with factory() as uow:
            vna = _station(uow, payload.instrument_id)
            stale = _session_row(uow, vna.id if vna else None)
            stale_id = stale.id if stale else None
        if stale_id:
            _expire(factory, now, session_id=stale_id)   # a session idle 12 h must not block a new one
        setup = _session_setup(payload, principal, now, factory, techcards_factory, refs_factory)
        with factory() as uow:
            snapshot = _session_snapshot(uow, setup, principal, now)
            vna_id, serial = setup.vna_id, setup.serial
            owner = _free_station(uow, setup, payload.agent_id, now)
            if PortCablesRepository(uow.session).version(vna_id) != setup.cables_version:   # stated anew since this setup was read
                raise Refusal("cables_changed", SEEN_OLD)
            repository = VnaSessionRepository(uow.session)
            try:
                with uow.session.begin_nested():
                    row = repository.create(now=now, operator_id=principal.actor.id, machine_id=owner, purpose="bench",
                                            instrument_id=vna_id, instrument_serial=serial, task_id=None,
                                            operation_id=None, product_position=None, snapshot=snapshot,
                                            steps=bench.session_steps(snapshot))
            except IntegrityError:
                if repository.active(vna_id, serial):
                    raise Refusal("device_busy", "Прибор занят активной сессией ВАЦ") from None
                raise
            # The operator opened the session to work: prepare and the profile run at once. The ACM calibration starts
            # only on the explicit «Калибровать АКМ» click (`run_step`) — never by itself: the ACM may not be on USB yet.
            repository.act(row, "plan", row.version, row.step, now)
            repository.act(row, "start", row.version, row.step, now)
            state = _state(uow, principal, now, row=row)
            uow.commit()
            return state


class _Setup(NamedTuple):
    """What a session is opened with, read and checked: `open_session` writes it down, a plan before the session reads by it."""
    vna_id: UUID
    serial: str
    acm_id: UUID
    cable_ids: list[UUID]
    cables_version: int        # of the statement of their order, as it was read for this setup
    ends: list[str]
    without: tuple[int, ...]   # the ports whose permanent adapter is off
    profile: Profile
    assembly: dict | None           # the КБ of a session on its own band
    characterization: dict | None
    chains: dict | None             # of the КБ plan: its permanent adapters must be the ones of the cables


def _session_setup(payload: SessionInput, principal, now, factory, techcards_factory, refs_factory) -> _Setup:
    """The station, the grid and — for a КБ on its own band — its plan. Reads only."""
    with factory() as uow:
        vna = _station(uow, payload.instrument_id)
        if vna is None:
            raise Refusal("station_setup", "В реестре нет карточки ВАЦ S2VNA с заводским номером")
        vna_id = vna.id
        cables_version = PortCablesRepository(uow.session).version(vna_id)
        if payload.cables_version not in (None, cables_version):
            raise Refusal("cables_changed", SEEN_OLD)
        acms = [uow.session.get(ProductionInstrumentRow, payload.acm_id)] if payload.acm_id else _accessories(uow, vna_id, "auto_calibration")
        cables = ([uow.session.get(ProductionInstrumentRow, c.instrument_id) for c in payload.cables] if payload.cables
                  else _port_cables(uow, vna_id))
        ends = [c.end for c in payload.cables] if payload.cables else ["B", "B"]
        if len(acms) != 1 or acms[0] is None:
            raise Refusal("station_setup", "Укажите АКМ рабочего места: в карточке ВАЦ должна быть ровно одна "
                                           "принадлежность с ролью «АКМ»")
        if not payload.cables and (problem := _cables_problem(_accessories(uow, vna_id, "test_cable"))):
            raise Refusal("station_setup", problem)
        if len(cables) != 2 or any(c is None for c in cables):
            raise Refusal("station_setup", "В карточке ВАЦ должно быть два тестовых кабеля — по одному на порт")
        if unused := [c.inventory_number for c in cables if not _active_adapter(c)]:
            raise Refusal("station_setup", f"Тестовый кабель {', '.join(unused)} отмечен «Не используется»")
        acm_id, cable_ids = acms[0].id, [c.id for c in cables]
        if payload.without_port_adapter:   # said before a КБ is planned for a setup that cannot be
            _find_port_adapters(uow, vna_id, cable_ids, payload.without_port_adapter)
        task = uow.production.get(payload.assembly.task_id) if payload.assembly else None
        operation_id = None
        if payload.assembly:
            if task is None:
                raise KeyError("Задание не найдено")
            operation_id = payload.assembly.operation_id or _vswr_operation(task)
            if operation_id is None:
                raise Refusal("no_band", "В задании нет операции «Контроль КСВН»")
    instrument = capture_instrument(factory(), vna_id)
    if instrument["source"] != "s2vna" or not instrument["serial"]:
        raise Refusal("station_setup", "Рабочее место ВАЦ — только для S2VNA с серийным номером")
    assembly, characterization, chains_for_check = None, None, None
    if payload.characterization is not None:
        with factory() as uow:
            kit, _ = _kit_card(uow, payload.characterization.kit_id)
            characterization = dict(kit_id=str(kit.id), kit_number=kit.inventory_number, kit_name=kit.name,
                                    band="low", captures=[])
        profile = kc.band_profile("low")
    elif payload.assembly is None:
        points = bench.points_for_step(payload.step_mhz)
        if points > bench.FULL_GRID_MAX_POINTS:
            raise Refusal("points_over_limit", f"Сетке 1 МГц – 18 ГГц с таким шагом нужно {points} точек, больше "
                                               f"{bench.FULL_GRID_MAX_POINTS} — откройте сеанс для КБ на полосе её ЭТК")
        profile = bench.adapter_profile(points)
    else:
        plan = vna_plan(payload.assembly.task_id, operation_id, vna_id, principal, now, factory, techcards_factory,
                        refs_factory, frozenset(payload.without_port_adapter))
        chains = plan["chains"]
        if plan["profile"]["status"] != "ready":
            raise Refusal("no_band", "План замера КБ не готов: " + "; ".join(plan["profile"]["problems"]))
        _refuse_plan_adapters(chains)
        # 6.3, 12.5: a КБ connector that does not mate the cable end goes through a stand adapter after the ACM
        # calibration; ERP removes it by its file — the plan is «qualified» only for that reason.
        through_adapters = (plan["status"] == "qualified" and chains.get("status") == "qualified"
                            and not chains.get("problems") and chains.get("mode") == "two_port"
                            and any(c.get("after_calibration") for c in chains.get("measurement_connections") or ()))
        if not through_adapters and (plan["status"] != "ready" or chains.get("status") != "ready"
                                     or not chains.get("automatic_acceptance")):
            raise Refusal("other_calibration", "План замера КБ требует согласования метода — используйте сессию ОТК")
        calibration = chains["calibration_connections"]
        if (chains.get("mode") == "one_port_reversal" or isinstance(calibration, list)
                or not all(s["kind"] == "АКМ" for s in calibration["standards"])):
            raise Refusal("other_calibration", "На рабочем месте — двухпортовый замер КБ с калибровкой АКМ")
        profile = resolved_profile(plan, [])
        chains_for_check = chains
        adapters = []
        if through_adapters:
            with factory() as uow:
                station = uow.instruments.get(vna_id)
                model = vna_model(f"{station.name} {station.doc_designation or ''}") or bench.VNA_MODEL
                adapters = _stand_adapters(uow, chains, profile, plan["profile"]["band_mhz"], now, model)
        assembly = dict(task_id=str(payload.assembly.task_id), operation_id=str(operation_id), adapters=adapters,
                        task_number=task.number, norm=plan["profile"]["norm"], band_mhz=plan["profile"]["band_mhz"],
                        vswr_max=plan["profile"]["limit_line"]["vswr_max"], **_stand_limit(plan["profile"]),
                        norm_source=(plan["profile"]["norm"].get("source") or plan["profile"]["norm"].get("label")
                                     or "норма ЭТК"))
    return _Setup(vna_id=vna_id, serial=instrument["serial"], acm_id=acm_id, cable_ids=cable_ids, cables_version=cables_version, ends=ends,
                  without=tuple(payload.without_port_adapter), profile=profile, assembly=assembly,
                  characterization=characterization, chains=chains_for_check)


def _free_station(uow, setup: _Setup, agent_id: str | None, now, *, lock: bool = True) -> str:
    """The PC of the bench, with the VNA on it and free for a new session. `lock=False` — it is only asked (a plan before the
    session): the binding is not taken, and what the opening does first — it closes a session idle for 12 h and puts one whose
    command is lost into recovery (`_expire`) — is reckoned with, not done."""
    if agent_id is not None and uow.session.get(ScanAgentRow, agent_id) is None:
        raise Refusal("agent_offline", "ПК агента не найден")
    owner = vna_jobs.control_station(uow.session, setup.serial, now, machine_id=agent_id, methods={"acm"},
                                     ops=set(bench.SESSION_OPS), lock=lock)
    vna_jobs.refuse_open_capture(uow.session, setup.vna_id, setup.serial)
    repository = VnaSessionRepository(uow.session)
    if repository.active(setup.vna_id, setup.serial):
        active = _session_row(uow, setup.vna_id)
        overdue = not lock and active is not None and repository.expiry_due(now, session_id=active.id)
        if active is not None and (active.state == "recovery_required" or overdue and active.state != "ready"):
            raise Refusal("recovery_required", RECOVERY_TEXT)
        if not overdue:
            raise Refusal("device_busy", "Прибор занят активной сессией ВАЦ — закройте её или прервите")
    if not lock:   # an opening is asked by `create`, the one fence of every session
        repository.refuse_unrestored(setup.vna_id, setup.serial)
    return owner


def _session_snapshot(uow, setup: _Setup, principal, now) -> dict:
    """The snapshot of the session of this setup: the capacity of the VNA, the АКМ, the cables with what stays on them, the last
    stand carried over. Reads only."""
    vna_id, acm_id, cable_ids = setup.vna_id, setup.acm_id, setup.cable_ids
    assembly, characterization = setup.assembly, setup.characterization
    rf = RfRepository(uow.session)
    vna = uow.instruments.get(vna_id)
    if setup.profile.points > (capacity := rf.get(vna_id).max_points or 0):
        raise Refusal("points_over_limit", f"Сетке калибровки нужно {setup.profile.points} точек, а в карточке ВАЦ "
                                           f"подтверждено {capacity} — число точек превышает ёмкость ВАЦ")
    acm = uow.instruments.get(acm_id)
    if acm is None or rf.get(acm_id).role != "auto_calibration" or not (acm.serial_number or "").strip():
        raise Refusal("station_setup", "АКМ не найден в реестре или без серийного номера (роль «АКМ» в карточке)")
    if len(set(cable_ids)) != 2 or acm_id in cable_ids:
        raise Refusal("station_setup", "Кабели портов 1 и 2 и АКМ — разные экземпляры")
    permanent, cable_view = _session_cables(uow, vna_id, cable_ids, setup.ends, setup.without)
    if assembly and (mismatch := _port_adapter_mismatch(
            dict(cables=cable_view), setup.chains["measurement_connections"])):
        raise Refusal("station_setup", mismatch)
    definition = {**asdict(rf.get(acm_id)), "serial_number": acm.serial_number.strip()}
    # T4b (coordinator 21.12.2026): the adapters stay mounted until changed — the last stand of this VNA, marked
    # «из прошлого раза» until the operator confirms it.
    carried = stand_api.carried_stand(uow.session, vna_id, {p["instrument_id"] for p in permanent if p}, now)
    return dict(**({"stand": carried} if carried else {}), profile=setup.profile.model_dump(mode="json"),
                profile_kind="assembly" if assembly else "characterization" if characterization else "adapter",
                assembly=assembly, **({"characterization": characterization} if characterization else {}), vna_model=vna_model(f"{vna.name} {vna.doc_designation or ''}") or bench.VNA_MODEL,
                cables=cable_view, calibrated_part_hash=calibrated_part_hash(cable_view),
                acm=dict(id=str(acm.id), serial=acm.serial_number.strip(), inventory_number=acm.inventory_number,
                         definition=definition),
                kit_definitions={str(acm.id): definition},
                operator=dict(id=str(principal.actor.id), name=principal.actor.name,
                              department=principal.actor.department))


def _session_cables(uow, vna_id, cable_ids, ends, without=()) -> tuple[list, list[dict]]:
    """(the permanent port adapters, the snapshot's `cables`) exactly as `open_session` writes them (`without` — its
    `without_port_adapter`); read-only — the T4b rehearsal script (outside the repository) judges old records with today's
    session shape through it."""
    rf = RfRepository(uow.session)
    permanent, taken_off = _find_port_adapters(uow, vna_id, cable_ids, without)
    cable_view = []
    for cable_id, end, port_adapter, off in zip(cable_ids, ends, permanent, taken_off):
        card = uow.instruments.get(cable_id)
        if card is None or rf.get(cable_id).role != "test_cable":
            raise Refusal("station_setup", "Кабель порта не найден в реестре с ролью «Тестовый кабель»")
        # Owner 03.12.2026: СИ.006/СИ.007 stay on the cables inside the calibration; no key — the old plane.
        cable_view.append(dict(instrument_id=str(card.id), inventory_number=card.inventory_number, end=end,
                               **({"port_adapter": port_adapter} if port_adapter else {}),
                               **({"port_adapter_off": off} if off else {})))
    # What the АКМ will sit on, kept with the session: other lanes compare it (a kept calibration, a reference curve).
    planes = port_planes(cable_view, rf.get(vna_id).interfaces, lambda key: rf.get(UUID(key)))
    for cable, plane in zip(cable_view, planes):
        cable["plane"] = plane_record(plane)
    return permanent, cable_view


def _refuse_plan_adapters(chains: dict) -> None:
    """The КБ plan found no two-port chain because of its stand adapters: they are over their mating resource
    (`vna_plan_api._plan_within_resource`; the bench has no one-port method, so a one-port plan is refused by them too),
    or — the plan judged them by the bench's own rule (`adapter_band`) — nothing bounds their contribution."""
    refusals = [chains["resource_refusal"]] if chains.get("resource_refusal") else []
    if chains.get("status") == "blocked":
        refusals += chains.get("band_refusals") or ()
    if refusals:
        raise Refusal("adapter_uncharacterized", "; ".join(refusals))


def _adapter_note(adapter: dict) -> str:
    return f"поправка на переход {adapter['inventory_number']} не внесена: {adapter['reason']}"


def _stand_adapters(uow, chains: dict, profile: Profile, band_mhz, now: datetime, model: str) -> list[dict]:
    """СТО 6.3, 12.5 (изм. 1 к ред. 2): the stand adapters the КБ plan puts after the ACM calibration, each identified
    by its registry card. A КБ is never refused because of an adapter file (coordinator 01.12.2026): an adapter whose
    newest «Замер ВАЦ …» file is valid (15.3: 12 months / 100 matings), applicable to the top of the КБ band (13.1) and
    fits the session points (12.5.3: own points, phase-safe interpolation, the first point held down to 1 МГц) is
    removed; otherwise the КБ is measured with it and the record says «поправка на переход … не внесена: <причина>» —
    conservative, its mismatch counts against the КБ. Only an adapter that cannot be identified is refused. A chain is
    corrected from the VNA port outward up to its first adapter that cannot be (the ones behind it stay in the КБ).
    → adapters in order from each VNA port toward the КБ, with file, SHA-256, `correction` and the reason or evidence."""
    high_hz = float(band_mhz[1]) * 1e6
    grid = bench.session_grid(profile)
    today = as_utc(now).astimezone(SHOP_TZ).date()
    adapters = []
    for connection in chains["measurement_connections"]:
        side = "left" if connection["port"] == 1 else "right"
        before = connection["steps"][:len(connection["steps"]) - len(connection["after_calibration"])]
        permanent = (connection.get("port_adapter") or {}).get("instrument_id")
        # The permanent port adapter sits inside the calibration (owner 03.12.2026): the plane is its outer end, and it
        # is neither listed among the stand adapters nor corrected.
        if any(s.get("role") != "test_cable" and s.get("instrument_id") != permanent for s in before):
            raise Refusal("other_calibration", "Плоскость калибровки — концы кабелей стенда (или постоянных переходов "
                                               "портов): до неё только они (СТО п. 10.5)")
        blocked = None
        for order, step in enumerate(connection["after_calibration"]):
            instrument_id = UUID(step["instrument_id"])
            if step["instrument_id"] == permanent:
                continue   # never corrected, never a stand adapter
            card, rf = _card(uow, instrument_id)   # an adapter that cannot be identified is refused
            what = f"Переход стенда {card.inventory_number}"
            if step.get("role") != "adapter" or rf.role != "adapter":
                raise Refusal("other_calibration", f"{what}: после калибровки ставят только переходы стенда (СТО п. 12.5)")
            # The plan's entry is the adapter side toward the VNA port; as measured, the file's side 1 faced VNA port 1.
            adapter = dict(side=side, order=order, instrument_id=str(instrument_id),
                           inventory_number=card.inventory_number, reversed=step["entry"] == (2 if side == "left" else 1),
                           file_id=None, file_name=None, sha256=None, measured_on=None, correction=False, reason="",
                           evidence="")
            adapters.append(adapter)
            _judge_adapter(uow, adapter, card, rf, today, (float(band_mhz[0]) * 1e6, high_hz), grid, blocked, model)
            if not adapter["correction"]:
                blocked = card.inventory_number
                if adapter["gamma_bound"] is None:
                    raise Refusal("adapter_uncharacterized", f"{what}: {_unbounded_text(adapter)}")
    return adapters


def _gamma(vswr_value: float) -> float:
    return (vswr_value - 1) / (vswr_value + 1)


def _judge_adapter(uow, adapter: dict, card, rf, today: date, band_hz: tuple[float, float], grid, blocked,
                   model: str) -> None:
    """One stand adapter of a КБ (СТО 12.5): its newest file, the validity of #1076 (`_adapter_file_problem`: 12
    months / 100 matings, 15.3; applicability, 13.1), the session grid (12.5.3, изм. 1) — all its points or, by the switch
    of `vna_band_correction`, those inside the band of the КБ (`within_band`); a pooled registry card (quantity > 1) is
    never corrected — its file belongs to no single piece. Fills `correction` with the reason or the evidence, and the
    bound of its mismatch over the band (`gamma_bound`) — from its file, else from its norm — that widens U when it stays
    in the КБ. `model` — the session's VNA (its U judges the adapter's applicability, 13.1)."""
    low_hz, high_hz = band_hz
    what = f"Переход стенда {card.inventory_number}"
    file = _latest_file(uow, card.id)
    # СТО ФРАК-002 (#1151): an adapter without confirmed maker data makes the bench «Годно» advisory (`_assembly`).
    adapter.update(correction=False, reason="", evidence="", gamma_bound=None, gamma_source="",
                   unconfirmed=rf_data_unconfirmed(rf),
                   split_gamma=None, split_partner=None, file_id=str(file.id) if file else None, file_name=file.file_name if file else None,
                   sha256=hashlib.sha256(file.content).hexdigest() if file else None)
    data = None
    if file is not None:
        try:
            data = read_touchstone(file.content, file.file_name)
        except VnaDataError:
            data = None
    span = (data.frequencies[0], data.frequencies[-1]) if data is not None and data.frequencies else None
    # T6: a split half (an estimate) widens U by its junction residual whether it is corrected or not (main 04.12.2026).
    if file is not None:
        adapter.update(_split_mark_of(file.content))
    quantity = getattr(card, "quantity", 1) or 1
    file_problem = ""
    if quantity > 1 and file is not None:   # a pooled card without a file is judged as any card without one
        adapter["reason"] = pooled_file_text(quantity)
    elif rf_data_unconfirmed(rf):
        # Coordinator 03.12.2026: such an adapter is planned only as a last resort and never corrected; its norm (or
        # file) bound below still widens U.
        adapter["reason"] = "данные производителя не подтверждены — неопределённость расширена" + frequency_limit_note(rf)
    elif blocked is not None:
        adapter["reason"] = f"ближе к порту стоит {blocked}, поправка на который не внесена"
    elif file is None:
        adapter["reason"] = "нет файла .s2p «Замер ВАЦ …» в карточке (СТО п. 12.5.2)"
    elif problem := _adapter_file_problem(uow, card, rf, file, today, high_hz, model, grid):
        adapter["reason"] = file_problem = problem
    else:
        ways = [grid]
        if band_correction.enabled():   # it reaches none: the reason is of the last one, what the file has to reach at least
            ways = correction_sweeps(span, grid, band_hz) or correction_ways(grid, band_hz)[-1:]
        for points in ways:
            try:
                found = bench.oriented_adapter(data, False, points, what)
            except (ProductionValidationError, VnaDataError) as error:
                adapter["reason"] = str(error).removeprefix(f"{what}: ")
                continue
            adapter.update(correction=True, reason="", evidence=found.evidence)
            if len(points) < len(grid):
                adapter.update(within_band=True, evidence=f"{found.evidence}; в полосе изделия, точки "
                                                          f"{number_text(points[0] / 1e6, 3)}–{number_text(points[-1] / 1e6, 3)} МГц")
            break
    if adapter["correction"]:
        return
    # 12.5.3 (изм. 1): the adapter stays in the КБ — its worst |Γ| over the band widens U (conservative). A pooled
    # card's file belongs to no piece: it bounds nothing either (`adapter_band`).
    own = data if quantity <= 1 else None
    bounds = []
    if own is not None:
        inside = [max(abs(a), abs(b)) for f, a, b in zip(own.frequencies, own.s11, own.s22) if low_hz - 1 <= f <= high_hz + 1]
        if inside:
            bounds.append(("файл", max(inside)))
    norm = norm_for(card.name, card.doc_designation or "", rf)
    if norm is not None and (own is None or own.frequencies[-1] < high_hz - 1 or own.frequencies[0] > low_hz + 1):
        limits = [norm.limit(f / 1e9) for f in grid if low_hz - 1 <= f <= high_hz + 1]
        limits = [value for value in limits if value is not None]
        if limits:
            bounds.append(("норма", _gamma(max(limits))))
    # Review #1140: a point of the band that neither the file nor the norm covers (a norm stops at its to_ghz) leaves
    # the adapter's contribution unknown there — no bound at all rather than a bound over part of the band. The same
    # rule refuses the КБ plan (`vna_planner`).
    judged = adapter_band(band_hz, file_hz=span, norm=norm, quantity=quantity, points=grid, file_problem=file_problem)
    if not judged.covered:
        adapter.update(gamma_gap_ghz=round(judged.first_gap_hz / 1e9, 3), gamma_gap_text=judged.text)
    elif bounds:
        source, gamma = max(bounds, key=lambda pair: pair[1])
        adapter.update(gamma_bound=round(gamma, 6), gamma_source=source)


def _unbounded_text(adapter: dict) -> str:
    """Why an uncorrected adapter's contribution cannot be bounded (it is refused then, СТО 12.5.2)."""
    if text := adapter.get("gamma_gap_text"):
        return text   # `adapter_band`: the band, the file and the norm, and the stretch none of them covers
    gap = adapter.get("gamma_gap_ghz")
    head = ("ни файл, ни норма не покрывают полосу изделия (от " + number_text(gap, 3) + " ГГц)" if gap is not None
            else "нет ни файла, ни нормы")
    return f"{head} — вклад перехода в КСВН не оценить; охарактеризуйте переход (СТО п. 12.5.2)"


def _revalidate_adapters(uow, row, assembly: dict, now) -> dict:
    """Before every КБ capture and re-measure (as the ad-hoc `_recheck_adapters`): each stand adapter is judged again —
    one over its mating resource is refused, corrected or not; a file that expired (12 months / 100 matings) or was
    replaced meanwhile is no longer corrected, a still valid one keeps its file. → the КБ data with the adapters as they
    stand now."""
    adapters = assembly.get("adapters") or []
    if not adapters:
        return assembly
    _refuse_worn(uow, adapters)
    today = as_utc(now).astimezone(SHOP_TZ).date()
    band = assembly["band_mhz"]
    grid = bench.session_grid(_profile(row))
    fresh = []
    for side in ("left", "right"):
        blocked = None
        for adapter in sorted((a for a in adapters if a["side"] == side), key=lambda a: a["order"]):
            card, rf = _card(uow, UUID(adapter["instrument_id"]))
            entry = {key: adapter[key] for key in ("side", "order", "instrument_id", "inventory_number", "reversed")}
            _judge_adapter(uow, entry, card, rf, today, (float(band[0]) * 1e6, float(band[1]) * 1e6), grid, blocked,
                           row.snapshot.get("vna_model") or bench.VNA_MODEL)
            if adapter.get("correction", True) and entry["correction"] and entry["sha256"] != adapter.get("sha256"):
                entry.update(correction=False, reason=f"файл перехода {card.inventory_number} сменился во время "
                                                     "сеанса — начните замер КБ в новом сеансе")
            if not entry["correction"]:
                blocked = card.inventory_number
            fresh.append(entry)
    unbounded = [a for a in fresh if not a["correction"] and a.get("gamma_bound") is None]
    if unbounded:
        raise Refusal("adapter_uncharacterized", "; ".join(f"Переход {a['inventory_number']}: {_unbounded_text(a)}"
                                                           for a in unbounded))
    return {**assembly, "adapters": fresh}


def _adapter_widening(adapters, limit: float) -> tuple[Decimal, str]:
    """12.5.3 (изм. 1): the uncorrected adapters' |Γ| bounds add to the norm's Γ; the VSWR they reach above the norm is
    the widening of U (rounded up to 0,0001) and its reason for the record."""
    left = [a for a in adapters or () if not a.get("correction", True)]
    # T6: an adapter whose file is a split half adds its junction residual too, corrected or not (main 04.12.2026).
    split = [a for a in adapters or () if a.get("split_gamma")]
    if not left and not split:
        return Decimal("0"), ""
    gamma = (_gamma(limit) + sum(float(a["gamma_bound"]) for a in left)
             + sum(float(a["split_gamma"]) for a in split))
    if gamma >= 1:
        widened = Decimal("1000")
    else:
        widened = (Decimal(str((1 + gamma) / (1 - gamma) - limit))).quantize(Decimal("0.0001"), rounding=ROUND_CEILING)
    reasons = []
    if left:
        parts = [f"{a['inventory_number']} |Γ| ≤ {number_text(float(a['gamma_bound']), 4)} ({a['gamma_source']})"
                 for a in left]
        reasons.append(f"за переходы без поправки: {'; '.join(parts)}")
    if split:
        parts = [f"{a['inventory_number']} — с {a['split_partner']}, |Γ| стыка ≤ {number_text(float(a['split_gamma']), 4)}"
                 for a in split]
        reasons.append(f"за переходы по делению пары (оценка): {'; '.join(parts)}")
    return widened, f"U расширена на ±{number_text(float(widened), 4)} {'; '.join(reasons)}"


def _refuse_awaiting_controller(uow, task_id: UUID, position: int) -> None:
    """12.4.1: while the position's re-measure is again «на границе», only the controller's decision closes the series."""
    serial = uow.serials.by_position(task_id, position)
    if serial is not None and awaiting_controller(valid_now(uow.vswr.latest_for_serial(serial.id))):
        raise Refusal("awaiting_controller", AWAITING_CONTROLLER)


class _Lost(NamedTuple):
    """A connection made for a sweep that has no accepted result yet."""
    key: str       # its name in the mating ledger: one connection, one record, whichever attempt writes it
    swept: bool    # the instrument may have swept it
    item: dict


def _lost_connection(uow, row) -> _Lost | None:
    """The connection the session stands on whose sweep has no accepted result yet; None — nothing is on the cables for this step.

    «Измерить», «Снять» and «Дальше» are pressed with the object already screwed on (one count per real mating, 22.12.2026): the
    connection stands from the click, whichever step before its sweep, or the sweep itself, fails. Not yet — while a step waits
    for the operator to connect; never — for a calibration, a view, the opening of a session: no sweep of theirs is ahead.
    The key is the click for a kit, the command the session stands on for an item; a repeated sweep carries it (`connection`)."""
    if row.purpose != "bench" or row.snapshot.get("source") == "arinst":
        return None
    ahead = row.steps[row.step:]
    sweep = next((s for s in ahead if s["op"] == "capture"), None)
    if sweep is None:
        return None
    current, item = ahead[0], sweep.get("item") or {}
    about = current.get("item") or {}
    before_repeat = about.get("kind") == "retry_check"
    if sweep is not current and (sweep.get("human") or not before_repeat and about.get("run_id") != item.get("run_id")):
        return None   # what that sweep needs is still to be connected (an old calibration with its LOAD ahead)
    command = uow.session.scalar(select(VnaCommandRow).where(
        VnaCommandRow.session_id == row.id, VnaCommandRow.expected_step == row.step, VnaCommandRow.op == current["op"])
        .order_by(VnaCommandRow.expected_version.desc()).limit(1))   # of the very step: a stop sent since then is not it
    if command is None:
        return None   # waits for the operator
    swept = about.get("retry_op") == "capture" if before_repeat else (
        current is sweep and command.claimed_at is not None
        and failures.outcome((command.result or {}).get("error")) != failures.UNSENT)
    return _Lost(sweep.get("connection") or (item["run_id"] if item.get("kind") == "kit_characterization" else str(command.id)),
                 swept, item)


def _count_connection(uow, row, lost: _Lost, now) -> None:
    """10.7: a real mating is counted once — not zero times because its sweep was lost, not twice because it was repeated."""
    kind, entries = _capture_entries(row, lost.item, stand_api.declared_orientation(uow, row.snapshot))
    _count(uow, f"vna-{kind}-{lost.key}", entries, row, now)
    row.snapshot = _still_mounted(row.snapshot, lost.item)
    uow.session.flush()


def _count(uow, source: str, entries: list[dict], row, now) -> None:
    if uow.session.get(MatingBatchRow, source) is None:   # else another attempt of the same connection has counted it
        with uow.session.begin_nested():
            _matings(uow, source, entries, row, now)


def _count_at_the_end(uow, row, now) -> None:
    """The connection of a sweep the session will not come back to: stopped, closed, or cut off by the reading before it. The
    end is never held up by the counter — what could not be written is named in the audit, to be entered by hand."""
    if (lost := _lost_connection(uow, row)) is None:
        return
    entries: list[dict] = []
    try:
        entries = _capture_entries(row, lost.item, stand_api.declared_orientation(uow, row.snapshot))[1]
        _count_connection(uow, row, lost, now)
    except (*JUDGE_ERRORS, SQLAlchemyError) as error:
        _name_uncounted(uow, row, lost.key, entries, error, now)


def _name_uncounted(uow, row, connection: str, entries: list[dict], error: Exception, now) -> None:
    LOG.error("VNA matings not counted, session %s", row.id, exc_info=error)
    uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=row.id, event_type="production.vna_bench_matings_not_counted",
                             actor=_actor(row.snapshot), occurred_at=now,
                             details={"session_id": str(row.id), "connection": connection, "error": str(error)[:500], "matings": [
                                 {"instrument_id": str(e["instrument_id"]), "end": e["end"], "delta": e["delta"]} for e in entries]}))


def _repeated(uow, row, lost: _Lost, at: int) -> None:
    """The sweep of step `at` is of the lost connection: they share its key."""
    row.steps = [{**s, "connection": lost.key} if i == at else s for i, s in enumerate(row.steps)]
    uow.session.flush()


def _next_sweep(row, start: int) -> int | None:
    return next((i for i, s in enumerate(row.steps[start:], start) if s["op"] == "capture"), None)


def _inheritable(item: dict) -> bool:
    """May the next press on this object be of the very connection it had? In doubt the ledger counts more, never less: hidden wear
    is the worst outcome. Not a repeated connection of a series — its prompt says «отключите, поверните, подключите снова» — and
    not an own assembly without a number: the next one of the batch looks just the same. «Повторить» asks nothing of this."""
    return (item.get("connection_no") or 1) == 1 and (
        item.get("kind") != "adhoc" or bool((item.get("adhoc") or {}).get("factory_number")))


def _same_connection(row, lost: dict, new: dict) -> bool:
    """The next press is about the very same object, connected the same way: nobody has unscrewed anything as far as ERP can see.
    The same parts in another place or turned are another connection: port, order and direction of every stand link count, and
    which faces of a pair look at the cables."""
    if not _inheritable(lost):
        return False
    about = ("kind", "instrument_id", "standard_id", "task_id", "product_position", "standard", "target", "connection_no")
    if any(lost.get(key) != new.get(key) for key in about):
        return False
    if lost["kind"] == "kit_characterization":
        return _kit_fixtures(lost.get("fixtures")) == _kit_fixtures(new.get("fixtures"))
    if lost["kind"] == "adhoc" and _adhoc_target(lost["adhoc"], lost["adhoc"].get("factory_number")) != _adhoc_target(
            new["adhoc"], new["adhoc"].get("factory_number")):
        return False
    return _how_connected(row, lost) == _how_connected(row, new)


def _how_connected(row, item: dict) -> tuple:
    """What stands where between the cables: which faces of a pair look at them, and the stand links port by port."""
    pair, links = item.get("pair") or {}, _chain_links(row, item) if item["kind"] in ITEMS else []   # a check has none
    return ([pair.get(key) for key in ("instrument_id", "reversed_a", "reversed_b")],
            [(one["port"], one["order"], one["instrument_id"], one["reversed"]) for one in links])


# 2. a connection the session has left, but nobody has taken apart
PENDING_CONNECTION = "pending_connection"   # the snapshot: {key, item} of a counted connection still on the cables;
# {key, item: None} — the lost connection of the failed step is over: another object has been on the cables since


def _pending_connection(row) -> _Lost | None:
    """Counted already, its sweep never accepted, and since then nothing has touched the cables: the view on the instrument, a
    label, a number, a decision do not. The next «Измерить» of the same object is of this very connection."""
    kept = row.snapshot.get(PENDING_CONNECTION)
    return _Lost(kept["key"], True, kept["item"]) if kept and kept["item"] else None


def _is_over(row, lost: _Lost) -> bool:
    kept = row.snapshot.get(PENDING_CONNECTION)
    return kept is not None and kept["item"] is None and kept["key"] == lost.key


def _another_on_the_cables(factory, session_id, again) -> None:
    """The operator has turned to another object — its screen (`/preview`), its measurement, also one refused then: the first one is
    off the cables. A write of its own, like `_leave_the_old_chain`: taken back with the refusal, the next sweep of the first
    object would pass for its old connection and be counted zero times. A counted connection is forgotten; a lost one is only
    marked: it is counted when the operator decides (`_act`), or by «Повторить», which is then another connection too."""
    with factory() as uow:
        repository = VnaSessionRepository(uow.session)
        row = repository.get(session_id)
        if row.step >= len(row.steps) and PENDING_CONNECTION not in row.snapshot:
            return
        repository.lock(row)
        kept = _pending_connection(row)
        lost = _lost_connection(uow, row) if kept is None else None   # its sweep may still be running: asked from an old page
        if (kept or lost) is None or again(row, (kept or lost).item) or lost is not None and _is_over(row, lost):
            return
        row.snapshot = _with_pending(row.snapshot, lost and lost._replace(item=None))
        uow.commit()


def _nothing_is_mounted(factory, session_id, again) -> None:
    """«Характеристика мер»: a refused «Снять» for another subject (a refused calibration too) — what the last one had left on the
    cables is not known to be there any more, and nothing says what is. The next connection counts every joint of its own; a write
    of its own, the refusal has taken back the rest. A lost piece takes note of it in its own step (`taken_off`): counted later, it
    must not put its fixtures back (`_still_mounted`), and «Повторить» screws them on again (`_mated_anew`)."""
    with factory() as uow:
        repository = VnaSessionRepository(uow.session)
        row = repository.get(session_id)
        last = next((item for s in reversed(row.steps) if (item := s.get("item") or {}).get("kind") == "kit_characterization"), None)
        if last is None or again(row, last):
            return
        repository.lock(row)
        lost = _next_sweep(row, row.step)   # lost, or still running (asked from an old page)
        if lost is not None:
            row.steps = [{**s, "item": {**s["item"], "taken_off": True}} if i == lost else s for i, s in enumerate(row.steps)]
        row.snapshot = {**row.snapshot, "characterization": {**row.snapshot["characterization"], "mounted": None}}
        uow.commit()


def _mated_anew(row, at: int) -> None:
    """«Повторить» for a piece whose fixtures were taken off since: also the ones that stood on the cables before its first press
    come on again — their joints with the cables join the matings of the repeated sweep, and they stay mounted after it."""
    item = {k: v for k, v in (row.steps[at].get("item") or {}).items() if k != "taken_off"}
    if item.get("kind") != "kit_characterization":
        return
    matings = list(item.get("matings") or ())
    for index, fixture in ((item.get("mounted") or {}).get("cables") or {}).items():
        if fixture not in matings:
            matings += [_plane_end(row.snapshot["cables"][int(index)]), fixture]
    row.steps = [{**s, "item": {**item, "matings": matings}} if i == at else s for i, s in enumerate(row.steps)]


# 3. a connection whose press was refused
REFUSED_BOOKED = "refused_booked"   # the snapshot: whom the last such mating was booked for, until anything is accepted
# After these the object comes off the cables or is screwed on anew: another adapter, side or fixture; the ACM of a new calibration;
# the piece of a check first; the controller decides. Its press said that it was connected, and no sweep will ever count it. Any other refusal
# books nothing: it is about the request (an old page, busy, no reason given) — the object stays, its sweep counts it. «Кор», the
# temperatures — an answer of the instrument, not of a press: its sweep is dropped and counted at once (`_count_at_the_end`).
OFF_THE_CABLES = {
    "chain_changed", "no_adapter", "not_mating", "adapter_uncharacterized", "no_fixture_file", "station_setup", "pair_invalid",
    "calibration_expired", "profile_changed", "other_calibration", "control_failed", "check_piece", "no_band", "awaiting_controller"}


def _on_record(uow, row, again) -> bool:
    """Is the object of this press, through the very same adapters, on record already — by its lost or its pending connection?"""
    known = _pending_connection(row) or _lost_connection(uow, row)
    return known is not None and not _is_over(row, known) and _inheritable(known.item) and again(row, known.item)


def _book_refused(factory, session_id, press: _Press, again, version: int, start: int, now) -> None:
    """The ends of the cables the refused press has worn: what the accepted one would have counted, by the same functions. A write of
    its own, before any other of this refusal, and once for the same object until something is accepted. `version`, `start` — the
    session at the refusal and its next step. What could not be written is named in the audit, to be entered by hand."""
    worn = []
    try:
        with factory() as uow:
            row = VnaSessionRepository(uow.session).hold(session_id)   # two tabs, a request sent again: one after the other
            if (row.purpose != "bench" or row.snapshot.get("source") == "arinst" or row.snapshot.get(REFUSED_BOOKED) == press.subject
                    or _on_record(uow, row, again)):
                return
            accepted = row.version != version   # something, since the refusal
            if accepted and any(s["op"] == "capture" and again(row, s.get("item") or {}) for s in row.steps[start:]):
                return   # this very object: its sweep counts the joint
            planes = [_plane_end(cable) for cable in row.snapshot["cables"]]
            worn = [dict(**plane, delta=1, kind="measurement") for entry in press.matings(uow, row)
                    if (plane := dict(instrument_id=entry["instrument_id"], end=entry["end"])) in planes]
            if worn:   # a piece on a fixture that stands already wears neither cable; pressed again it still does not
                _count(uow, f"vna-refused-{uuid4()}", worn, row, now)
            if not accepted:
                row.snapshot = {**row.snapshot, REFUSED_BOOKED: press.subject}
            uow.commit()
    except (*JUDGE_ERRORS, SQLAlchemyError) as error:
        with factory() as uow:
            _name_uncounted(uow, VnaSessionRepository(uow.session).get(session_id), f"refused: {press.subject}", worn, error, now)
            uow.commit()


def _with_pending(snapshot: dict, lost: _Lost | None) -> dict:
    """The snapshot that remembers the connection, or — None — no longer does. The same object when nothing changes."""
    if lost is None:
        return {k: v for k, v in snapshot.items() if k != PENDING_CONNECTION} if PENDING_CONNECTION in snapshot else snapshot
    return {**snapshot, PENDING_CONNECTION: dict(key=lost.key, item=lost.item)}


def _still_mounted(snapshot: dict, item: dict) -> dict:
    """«Характеристика мер»: what stays on the cables after this connection (`_kit_connections`) — known to the session only
    once the connection is counted, else the next «Снять» would take the fixture for mounted and count it zero times."""
    if item.get("kind") != "kit_characterization" or item.get("mounted") is None or item.get("taken_off"):
        return snapshot   # queued before 22.12.2026: kept already; or something else has been on the cables since
    return {**snapshot, "characterization": {**snapshot["characterization"], "mounted": item["mounted"]}}


def _adapter_chains(uow, adapters, frequencies) -> tuple[list[TwoPort], list[TwoPort]]:
    """The corrected stand adapters of a КБ session on these points, each from the very file fixed at session opening
    (12.5.4); the uncorrected ones stay in the КБ."""
    chains = {"left": [], "right": []}
    for adapter in sorted(adapters or (), key=lambda a: (a["side"], a["order"])):
        if not adapter.get("correction", True):
            continue
        data = _file_data(uow, adapter["file_id"], adapter["sha256"], f"перехода {adapter['inventory_number']}")
        chains[adapter["side"]].append(bench.oriented_adapter(data, adapter["reversed"], frequencies,
                                                              f"Переход стенда {adapter['inventory_number']}").data)
    return chains["left"], chains["right"]


def _assembly_data(uow, adapters, raw: TwoPort, band_mhz=None) -> TwoPort:
    """The КБ without the corrected stand adapters (СТО 12.5.4); without them — as swept. One of them corrected inside the band
    of the КБ only (`_judge_adapter`, `within_band`): the points of `band_mhz`, the rest of the sweep is left out."""
    if band_mhz is not None and any(a.get("within_band") for a in adapters or () if a.get("correction", True)):
        raw = on_frequencies(raw, band_points(raw.frequencies, (float(band_mhz[0]) * 1e6, float(band_mhz[1]) * 1e6)), "КБ")
    left, right = _adapter_chains(uow, adapters, raw.frequencies)
    return bench.assembly_without_adapters(raw, left, right) if left or right else raw


def _item_band(clean: TwoPort, raw: TwoPort, band_mhz) -> dict:
    """The settings of a record whose file keeps the points of the band of the КБ only (`_assembly_data`); {} — the whole sweep."""
    if len(clean.frequencies) == len(raw.frequencies):
        return {}
    return {ITEM_BAND: dict(band_mhz=[float(v) for v in band_mhz], points=len(clean.frequencies),
                            from_hz=clean.frequencies[0], to_hz=clean.frequencies[-1])}


# ---- the stand adapters removed by S2VNA too (owner 02.12.2026; agent 2.14.0) -------------------------------------------

def _item_adapters(row, meta: dict) -> list[dict]:
    """The adapters ERP removes from this item, uniformly: side, order from the VNA port, file and orientation —
    СИ fixtures, ad-hoc adapters and the corrected КБ stand adapters (an uncorrected one stays in the КБ)."""
    kind = meta.get("kind")
    if kind == "instrument":
        found = list(meta.get("fixtures") or ())   # their own `order` (an old run has none: 0)
    elif kind == "adhoc":
        found = [dict(a, order=a.get("order", 0)) for a in (meta.get("adhoc") or {}).get("adapters") or ()
                 if a.get("correction", True)]
    elif kind == "assembly":
        found = [a for a in _run_assembly(row, meta).get("adapters") or () if a.get("correction", True)]
    else:
        found = []
    return sorted((dict(side=a["side"], order=a.get("order", 0), instrument_id=str(a["instrument_id"]),
                        file_id=a["file_id"], sha256=a["sha256"], reversed=bool(a["reversed"]))
                   for a in found if a.get("file_id")), key=lambda a: (a["side"], a["order"]))


def _port_networks(uow, row, adapters: list[dict], top_hz: float) -> dict[int, TwoPort]:
    """The per-port networks for S2VNA on the session points the adapter files cover (all of them, else up to the
    item's upper frequency — the band ERP itself judges), oriented and cascaded (vna_deembed.port_networks)."""
    grid = bench.session_grid(_profile(row))
    files = {a["file_id"]: _file_data(uow, a["file_id"], a["sha256"], "перехода стенда") for a in adapters}
    cover = min(data.frequencies[-1] for data in files.values())
    for limit in (cover, min(cover, top_hz)):
        points = [f for f in grid if f <= limit or same_frequency(f, limit)]
        try:
            chains = {"left": [], "right": []}
            for adapter in adapters:
                chains[adapter["side"]].append(bench.oriented_adapter(files[adapter["file_id"]], adapter["reversed"], points,
                                                                      "Переход стенда").data)
            return port_networks(chains["left"], chains["right"])
        except VnaDataError:
            if limit <= top_hz:
                raise
    raise VnaDataError("Поправку на переходы для S2VNA не построить")


def _item_top_hz(row, meta: dict) -> float:
    band = (meta.get("plan") or {}).get("band_mhz")
    return float(meta.get("fmax_hz") or (band[1] * 1e6 if band else _profile(row).stop_hz))


# The first agent that loads the adapter networks into S2VNA; an older one keeps ERP-only correction (review #1112).
DEEMBED_AGENT = (2, 14, 0)


def _agent_deembeds(uow, row) -> bool:
    agent = uow.session.get(ScanAgentRow, row.machine_id) if row.machine_id else None
    try:
        return tuple(int(part) for part in (agent.version if agent else "").split(".")[:3]) >= DEEMBED_AGENT
    except ValueError:
        return False


def _held_deembed(uow, row) -> dict | None:
    """The de-embedding S2VNA holds now, by the agent's receipts (bench.held_deembed)."""
    commands = uow.session.scalars(select(VnaCommandRow).where(VnaCommandRow.session_id == row.id)
                                   .order_by(VnaCommandRow.created_at, VnaCommandRow.expected_version)).all()
    return bench.held_deembed(dict(op=c.op, args=c.args, status=c.status, result=c.result) for c in commands)


def _deembed_spec(uow, row, meta: dict) -> dict:
    """What S2VNA removes for this item (vna_bench_protocol.Deembed): one network per port with adapters; none — off.
    A network ERP cannot build for the instrument, or an agent before 2.14.0, leaves S2VNA uncorrected: ERP's own
    result is unaffected."""
    profile, adapters = _profile(row), _item_adapters(row, meta)
    top = min(_item_top_hz(row, meta), profile.stop_hz)
    if not adapters or not _agent_deembeds(uow, row):
        return bench.deembed_off(profile)
    try:
        networks = _port_networks(uow, row, adapters, top)
    except (VnaDataError, ProductionValidationError):
        return bench.deembed_off(profile)
    ports = []
    for port, network in sorted(networks.items()):
        side = [a for a in adapters if a["side"] == ("left" if port == 1 else "right")]
        content = network_file(network, port, [a["instrument_id"] for a in side])
        if len(content) > ARTIFACT_LIMIT:
            return bench.deembed_off(profile)
        ports.append(dict(port=port, sha256=hashlib.sha256(content).hexdigest(), size=len(content),
                          adapters=[{k: a[k] for k in ("instrument_id", "file_id", "sha256", "reversed")} for a in side]))
    return dict(ports=ports, hash=deembed_hash(ports), top_hz=top)


def _spec_networks(uow, row, spec: dict) -> dict[int, TwoPort]:
    adapters = [dict(a, side="left" if p["port"] == 1 else "right") for p in spec["ports"] for a in p["adapters"]]
    return _port_networks(uow, row, adapters, spec["top_hz"])


def deembed_file(uow, row, sha256: str) -> bytes:
    """GET …/deembed/{sha256} for the agent: the network file an apply_screen of this session named, rebuilt from the
    very adapter files (their SHA-256 is checked) — the bytes must hash to the name, else the agent refuses."""
    for found in reversed(row.steps):
        spec = found["args"].get("deembed") if found["op"] == "apply_screen" else None
        port = next((p for p in (spec or {}).get("ports") or () if p["sha256"] == sha256), None)
        if port is None:
            continue
        network = _spec_networks(uow, row, spec)[port["port"]]
        content = network_file(network, port["port"], [a["instrument_id"] for a in port["adapters"]])
        if hashlib.sha256(content).hexdigest() != sha256:
            raise ProductionValidationError("Файл перехода стенда сменился — начните замер изделия заново")
        return content
    raise KeyError("Файл поправки не найден в сеансе")


def _instrument_check(uow, repository, row, command) -> dict | None:
    """The cross-check of a sweep (owner 02.12.2026): ERP's own de-embedding of the raw sweep vs S2VNA's; the item is
    judged by ERP's either way. None — nothing was removed on the instrument (or an agent before 2.14.0)."""
    spec = command.args.get("deembed")
    if not spec or not spec["ports"]:
        return None
    if not (command.result or {}).get("deembedded"):
        reason = (command.result or {}).get("deembed_warning") or "поправка в S2VNA не включена"
        return dict(status="error", line=f"Сверка с поправкой ВАЦ не выполнена: {reason}")
    try:
        raw = repository.artifact(command.id)
        stored = repository.artifact(command.id, DEEMBED_FILE)
        reference = erp_reference(read_touchstone(bytes(raw.content), raw.file_name), _spec_networks(uow, row, spec))
        check = cross_check(reference, read_touchstone(bytes(stored.content), stored.file_name), spec["top_hz"])
    except JUDGE_ERRORS as error:
        return dict(status="error", line=f"Сверка с поправкой ВАЦ не выполнена: {error}")
    return {**check, "deembed_hash": spec["hash"], "sha256": stored.sha256}



@router.post(PREFIX + "/sessions/{session_id}/steps/{key}")
def run_step(session_id: UUID, key: Literal["calibration"], payload: Version, principal: Person, now: Now,
             factory: Factory):
    """«Калибровать АКМ» — the only trigger of an ACM calibration (11.2): the operator connected the ACM to the cables
    and to the VNA PC by USB, so the calibration steps are appended now (also to redo it, 11.5). A session opened before
    this rule may still wait at its own calibration step: the click confirms it. An old session still waiting for its
    LOAD (dropped 26.11.2026) drops that step and calibrates anew. An ACM missing from USB is reported by the agent at
    the calibration step itself (2.13.6: «АКМ не подключён к USB ПК ВАЦ …»); the server does not refuse ahead of it."""
    def action(uow, repository, row):
        _planar_only(row)
        _version(row, payload.version)
        current = row.steps[row.step] if row.step < len(row.steps) else {}
        waiting = row.state in ("awaiting_standard", "awaiting_dut")
        if waiting and current.get("op") == "acm_calibrate":
            repository.act(row, "confirm", row.version, row.step, now)
            return
        if waiting and (current.get("item") or {}).get("kind") == "load":
            repository.act(row, "cancel_item", row.version, row.step, now)
        if row.state != "ready":
            raise Refusal("device_busy", "Калибровку сейчас начать нельзя — дождитесь окончания команды")
        # 11.5: redo the calibration in the same session; the operator has connected the ACM. The one in force ends when
        # the instrument begins the new one (`_judge`): a refusal before that («АКМ не подключён») must not cost it.
        repository.append(row, bench.calibration_steps(row.snapshot, acm_connected=True, done=row.steps), now, error="")
    return _act(factory, session_id, principal, now, action, disconnects=True)


def _session_journal(uow, principal, row, now, event_type, **details):
    uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=row.id, event_type=event_type,
                             actor=Actor(id=principal.actor.id, name=principal.actor.name,
                                         department=principal.actor.department), occurred_at=now,
                             details={"session_id": str(row.id), "state": row.state,
                                      "operator": row.snapshot["operator"]["name"], **details}))


@router.post(PREFIX + "/sessions/{session_id}/abort")
def abort(session_id: UUID, payload: StopInput, principal: Person, now: Now, factory: Factory):
    """Stop the running command, or recover a session whose device answer was lost (abort, then restore the
    operator's backup). The opener or an administrator (journaled when it is someone else's session).
    `restore` puts back the calibration of before the session: a valid one is given up only knowingly (22.12.2026)."""
    def action(uow, repository, row):
        _version(row, payload.version)
        failed = bench.failed_command(row)
        if (not payload.drop_calibration and not bench.calibration_refusal(row.calibrated_at, now)
                and (failed is None or failed.op not in failures.STOPPING)):   # a stop that failed was confirmed already
            raise Refusal("calibration_loss", "Калибровка сеанса ещё действует. Если прервать сеанс, она будет стёрта, а прибор "
                                              "вернётся к калибровке, которая была до сеанса, — мерить по ней нельзя. Обновите "
                                              "страницу и подтвердите, что сеанс нужно прервать")
        if row.operator_id != principal.actor.id:
            _session_journal(uow, principal, row, now, "production.vna_bench_session_stopped_by_admin")
        _count_at_the_end(uow, row, now)
        if row.state in ("recovery_required",):
            repository.act(row, "recover", row.version, row.step, now)
        else:
            repository.act(row, "abort", row.version, row.step, now)
    return _act(factory, session_id, principal, now, action, recovery=True)


@router.post(PREFIX + "/sessions/{session_id}/retry")
def retry(session_id: UUID, payload: RetryInput, principal: Person, now: Now, factory: Factory):
    """«Повторить» (owner 01.12.2026): the answer of a harmless step (screen, sweep, device reading, memory) was lost —
    re-read the device and, with the calibration intact, run the step again in the same session, keeping the
    calibration. A step that never reached the instrument runs again as it is, whatever it was (22.12.2026). A lost
    calibration step or settings write leaves only the stop. Only for the object on the screen. The opener or an admin."""
    from .vna_bench_checks import note_the_press, refuse_a_piece, refuse_weekly_sweep   # the checks import this module

    def action(uow, repository, row):
        _version(row, payload.version)
        if row.operator_id != principal.actor.id and not _admin(principal):
            raise Refusal("forbidden", "Повторить шаг может оператор сеанса или администратор", 403)
        if not bench.retryable(row):
            raise Refusal("stale", f"Повторить этот шаг нельзя — нажмите {failures.STOP_BUTTON}")
        # The step runs again for its own object and with its own chain: the operator must be looking at these. The reading
        # before a repeated step (`retry_check`) has none of its own: the steps after it have.
        lost = _lost_object(row)
        # Not with a calibration that has run out: then nothing is recorded whatever is on the cables (`_judge`), the step only finds that
        # out and gives the session back to «Откалибровать» — and no window offers another way there, nor «Снято».
        in_force = not bench.calibration_refusal(row.calibrated_at, now)
        if lost is not None and lost["kind"] in MEASURING and in_force:
            refuse_a_piece(uow, row)
        if lost is not None:
            _refuse_another_object(uow, row, lost, payload)
        if lost is not None and lost["kind"] in ITEMS:
            _refuse_changed_chain(uow, row, lost, payload.chain_token, retry=True)
        if lost is not None and lost["kind"] == "control_standard" and in_force:
            refuse_weekly_sweep(uow, row, lost, payload.mode)
        # The same connection is swept again — ERP cannot see whether it was re-screwed: one key, counted once.
        if (connection := _lost_connection(uow, row)) is not None:
            if connection.swept or _is_over(row, connection):
                _count_connection(uow, row, connection, now)
            if _is_over(row, connection):   # another object was on the cables since: this is another connection
                connection = connection._replace(key=str(uuid4()))
                row.snapshot = _with_pending(row.snapshot, None)
                _mated_anew(row, _next_sweep(row, row.step))
            _repeated(uow, row, connection, _next_sweep(row, row.step))
        repository.act(row, "retry", row.version, row.step, now)
    note_the_press(factory, session_id, principal, payload.check_id, admin_ok=True)
    return _act(factory, session_id, principal, now, action, recovery=True,
                sides=lambda uow, row: _refuse_other_side(uow, row, payload.target, payload.capture, payload.chain_token))


def _refuse_another_object(uow, row, lost: dict, chosen: RetryInput) -> None:
    """A sweep measures what is between the cables now, and a step keeps the object it was queued for. Repeated while another one
    is on the stand, it would record the curve of that one as the lost one's: a verdict and a passport of an item nobody has
    measured (review, 22.12.2026). So the screen names its object — the pair partner, the fixtures of a piece too — and any
    other, or none, is refused here, whatever the screen has let the operator press."""
    name = _object_name(uow, lost)
    if chosen.target is None and chosen.capture is None and chosen.check_id is None:
        raise Refusal("page_outdated", f"Обновите страницу (F5): «Повторить» относится к {name}, а эта страница открыта до обновления "
                                       "ERP и не сообщает, что на ней выбрано")
    single = sum(one is not None for one in (chosen.target, chosen.capture, chosen.check_id)) == 1   # two answers are none
    if lost["kind"] in ITEMS:
        same = single and chosen.target is not None and _same_target(lost, chosen.target)
        # The plan's own token says the whole chain with its files (`_refuse_changed_chain`, below); a СИ says it in full anyway.
        if same and (lost["kind"] == "instrument" or chosen.chain_token is None) and not _same_links(row, lost, chosen.target):
            raise Refusal("other_target", f"«Повторить» относится к {name} {_links_text(uow, _chain_links(row, lost))}, а на экране "
                                          f"выбрано {name} {_chosen_links_text(uow, row, chosen.target)} — верните прежние переходы или "
                                          "измерьте выбранное заново")
    elif lost["kind"] == "kit_characterization":
        same = single and chosen.capture is not None and _same_capture(uow, row, lost, chosen.capture)
    else:
        same = single and chosen.check_id == lost["run_id"]
    if not same and lost["kind"] in CHECK_NAMES:
        raise Refusal("other_target", f"«Повторить» относится к проверке «{name}», а на экране выбрано {_chosen_name(uow, row, chosen)} "
                                      "— вернитесь к проверке или начните её заново")
    if not same:
        raise Refusal("other_target", f"«Повторить» относится к {name}, а на экране выбрано {_chosen_name(uow, row, chosen)} — вернитесь "
                                      f"к {name} или измерьте выбранное заново")


def _same_links(row, lost: dict, target: Target) -> bool:
    """The adapters the screen shows are those of the lost step: its sweep is corrected by their files, whatever stands on the
    ports now. A СИ names its whole chain; nothing named is «напрямую». For an own assembly and a КБ the program picks, and the
    request carries only what a person has set for this object — the chain of a port by hand, the adapter of a port: what the
    screen says must be what the step has, and what was set by hand for the step the screen must say. The adapters of the session
    (`/ports`, the stand) it does not: every object takes them, and changing them leaves the failed step behind."""
    links = {port: [one for one in _chain_links(row, lost) if one["port"] == port] for port in (1, 2)}
    if target.kind == "instrument":
        return all([(one["instrument_id"], one["reversed"]) for one in links[port]] == _named_sides(
            _unit_of(row), row, port, _side_chain(target, side)) for port, side in ((1, "left"), (2, "right")))
    own = lost.get("adhoc") or lost
    session = {str(i) for i in _mounted(row).values()} | {
        one.instrument_id for found in stand_api.selectable_links(row.snapshot).values() for one in found}
    picked = {port: [a.get("manual") is False for a in own.get("adapters") or () if (a["side"] == "left") == (port == 1)] for port in (1, 2)}
    for port, listed, named in ((1, target.chain1, target.port1), (2, target.chain2, target.port2)):
        ids = [one["instrument_id"] for one in links[port]]
        if listed is not None:
            if [str(one) for one in listed] != ids:
                return False
        elif own.get("chain_manual") and not (picked[port] and all(picked[port])):
            return False   # listed by hand then; an empty list leaves no trace of who has made it
        elif named is not None and str(named) not in ids:   # it may be the second one of the port (3,5 F–F, then SMA)
            return False
        elif named is None and (was := (own.get("ports") or {}).get(f"port{port}")) is not None and was not in session:
            return False   # named for this very object then, and the screen does not say so
    return True


def _chosen_links_text(uow, row, target: Target) -> str:
    if target.kind == "instrument":
        return _links_text(uow, [dict(port=port, instrument_id=key, reversed=turned) for port, side in ((1, "left"), (2, "right"))
                                 for key, turned in _named_sides(uow, row, port, _side_chain(target, side))])
    if target.chain1 is None and target.chain2 is None and target.port1 is None and target.port2 is None:
        return "через переходы автоподбора"
    listed = ((1, target.chain1 if target.chain1 is not None else [target.port1]),
              (2, target.chain2 if target.chain2 is not None else [target.port2]))
    return _links_text(uow, [dict(port=port, instrument_id=str(one)) for port, ids in listed for one in ids if one is not None])


def _chosen_name(uow, row, chosen: RetryInput) -> str:
    """The object the screen has chosen — in the words of the registry, not of the request."""
    number = lambda card_id: getattr(uow.instruments.get(card_id), "inventory_number", None) or "СИ не из реестра"  # noqa: E731
    if (target := chosen.target) is not None:
        if target.kind == "instrument" and target.instrument_id is not None:
            return " + ".join(number(one) for one in (target.instrument_id, target.pair_with) if one is not None)
        if target.kind == "assembly" and target.task_id is not None:
            task = uow.session.get(ProductionTaskRow, target.task_id)
            return _object_name(uow, dict(kind="assembly", task_id=str(target.task_id), product_position=target.position,
                                          task_item=task.item if task else ""))
        return target.factory_number or f"сборка {target.connector_a} – {target.connector_b}, {target.cable}"
    if (capture := chosen.capture) is not None and (capture.standard_id or capture.fixture_id):
        piece = uow.session.get(RfKitStandardRow, capture.standard_id) if capture.standard_id else None
        return _object_name(uow, dict(
            kind="kit_characterization", standard_id=capture.standard_id, piece_label=piece.piece_label if piece else "мера не из набора",
            number=number(capture.fixture_id) if capture.fixture_id else "",
            fixtures=[dict(number=number(UUID(key)), reversed=turned) for key, turned in _measure_sides(uow, row, capture.fixtures)]))
    return "другое"


@router.post(PREFIX + "/sessions/{session_id}/release-unrestored")
def release_unrestored(session_id: UUID, payload: Version, principal: Person, now: Now, factory: Factory):
    """Admin escape: restoring the operator's backup keeps failing, the bench must not stay unusable. The agent
    releases the VNA without loading the backup — S2VNA settings are then checked by hand. Journaled."""
    def action(uow, repository, row):
        if not _admin(principal):
            raise Refusal("forbidden", "Закрыть без восстановления может только администратор", status=403)
        _version(row, payload.version)
        if row.state != "recovery_required":
            raise Refusal("stale", "Сеанс уже не ждёт восстановления — экран обновлён")
        _session_journal(uow, principal, row, now, "production.vna_bench_closed_unrestored", error=row.error or "")
        _count_at_the_end(uow, row, now)
        repository.act(row, "release_unrestored", row.version, row.step, now)
    return _act(factory, session_id, principal, now, action, recovery=True)


def _instrument_state(uow, principal, now, row):
    """The bench of the session's instrument after the session itself ended (no open session, maybe the fence)."""
    return _state(uow, principal, now, vna=uow.session.get(ProductionInstrumentRow, row.instrument_id))


@router.post(PREFIX + "/sessions/{session_id}/close-without-vna")
def close_without_vna(session_id: UUID, payload: Version, principal: Person, now: Now, factory: Factory):
    """Admin escape when a stopped session waits for a VNA that is gone (the stop never reached the agent): the session
    ends `aborted` without the operator's backup. The agent (≥ 2.15.0) keeps its owner.json and loads the backup when
    the VNA is back; until then no new session opens on the instrument. Journaled."""
    with _refusals():
        with factory() as uow:
            _owned(uow, session_id, principal, admin_ok=True)
        _expire(factory, now, session_id=session_id)
        with factory() as uow:
            row = _owned(uow, session_id, principal, admin_ok=True)
            repository = VnaSessionRepository(uow.session)
            repository.lock(row)
            if not _admin(principal):
                raise Refusal("forbidden", "Закрыть без ВАЦ может только администратор", 403)
            _version(row, payload.version)
            refusal = _close_without_vna_refusal(uow, principal, row, _commands(uow, row), now)
            if refusal is not None:
                raise refusal
            _session_journal(uow, principal, row, now, "production.vna_bench_closed_without_vna", error=row.error or "")
            repository.act(row, "close_without_vna", row.version, row.step, now, by=principal.actor.name)
            state = _instrument_state(uow, principal, now, row)
            uow.commit()
            return state


@router.post(PREFIX + "/sessions/{session_id}/waive-restore")
def waive_restore(session_id: UUID, payload: Version, principal: Person, now: Now, factory: Factory):
    """Admin: the backup of a session closed without its VNA is lost — lift the fence; S2VNA settings are checked by hand."""
    with _refusals(), factory() as uow:
        if not _admin(principal):
            raise Refusal("forbidden", "Снять блокировку может только администратор", 403)
        repository = VnaSessionRepository(uow.session)
        row = repository.get(session_id)
        if row.purpose != "bench":
            raise KeyError("Сеанс рабочего места ВАЦ не найден")
        repository.lock(row)
        _version(row, payload.version)
        if not closed_unrestored(row.state, row.snapshot):
            raise Refusal("stale", "Сеанс уже не ждёт восстановления настроек — экран обновлён")
        _session_journal(uow, principal, row, now, "production.vna_bench_restore_waived")
        repository.waive_restore(row, now, by=principal.actor.name)
        state = _instrument_state(uow, principal, now, row)
        uow.commit()
        return state


@router.post(PREFIX + "/sessions/{session_id}/close")
def close(session_id: UUID, payload: Version, principal: Person, now: Now, factory: Factory):
    def action(uow, repository, row):
        _version(row, payload.version)
        if row.state != "ready":
            raise Refusal("device_busy", "Закрыть сеанс можно, когда прибор не выполняет команду")
        repository.act(row, "close", row.version, row.step, now)
    return _act(factory, session_id, principal, now, action)


# ---- objects ---------------------------------------------------------------------------------------------------------

@router.get(PREFIX + "/targets")
def targets(_principal: Person, factory: ReadFactory):
    """Registry RF targets; connection/band readiness remains the existing plan's decision."""
    with _refusals(), factory() as uow:
        repository = RfRepository(uow.session)
        details = repository.list()
        result = []
        for card in uow.session.scalars(select(ProductionInstrumentRow).order_by(ProductionInstrumentRow.inventory_number)):
            rf = details.get(card.id, RfDetails())
            # Reuse registry RF roles and the same name parser as connector_line/planner.
            ports = rf.interfaces or parse_interfaces(card.name)
            if card.vna_app or rf.role in ("vna", "auto_calibration"):
                continue
            if not ports and rf.role == "unknown":
                continue
            # Owner 02.12.2026: the list groups adapters by their connector series, measuring kits and the rest after.
            result.append(dict(kind="instrument", instrument_id=str(card.id), number=card.inventory_number,
                               name=card.name, serial_number=card.serial_number or None, role=rf.role,
                               series=" / ".join(sorted({p.series for p in ports if getattr(p, "series", "")})),
                               interfaces_text=connector_line(card.name, card.serial_number or "", rf), last_measured_at=None))
        ids = [UUID(entry["instrument_id"]) for entry in result]
        item = VnaBenchItemRow
        last = {instrument_id: measured.isoformat() for instrument_id, measured in uow.session.execute(
            select(item.instrument_id, func.max(item.created_at)).where(
                item.instrument_id.in_(ids), item.kind == "instrument", item.target == "dut").group_by(item.instrument_id))}
        # Rank metadata by filename date to retain backfilled curves; undated names use upload order.
        # Header-only dates may differ: cap validation at three candidates, never scan all historical bodies.
        file_row = ProductionInstrumentFileRow
        files = select(file_row.instrument_id, file_row.id, file_row.file_name, file_row.uploaded_at).where(
                                       file_row.instrument_id.in_(ids), func.lower(file_row.file_name).like("%.s2p"),
                                       func.length(file_row.content) <= 2 * 1024 * 1024).execution_options(yield_per=1)
        candidates = {}
        for row in uow.session.execute(files):
            if not is_characterization_file(row.file_name):
                continue
            ranked = candidates.setdefault(row.instrument_id, [])
            ranked.append(((_measurement_date_hint(row.file_name) or row.uploaded_at.date(), row.uploaded_at, row.id), row.id))
            candidates[row.instrument_id] = nlargest(3, ranked)
        for instrument_id, ranked in candidates.items():
            for _, file_id in ranked:
                measured = characterization(uow.instrument_files.get(instrument_id, file_id))
                if measured:
                    if measured.measured_on.isoformat() > last.get(instrument_id, "")[:10]:
                        last[instrument_id] = measured.measured_on.isoformat()
                    break
        for entry in result:
            entry["last_measured_at"] = last.get(UUID(entry["instrument_id"]))
        return {"targets": result}


def _instrument_by_number(uow, query: str):
    """«СИ.035» / «во.7» / «CИ.035» — that card (a previous number, 0241, finds the renumbered card); a bare «35» —
    whichever of СИ.035, ИО.035, ВО.035 exists (each category numbers its own sequence since 0240). Taken silently only
    when exactly one live number and no previous number match: until the labels are reprinted «35» may be the old
    СИ.035 (now ВО.001) as well as the live ВО.035, so any previous-number match — a refusal naming every meaning, the
    operator types the prefix."""
    if numbers := bare_number_candidates(query):
        live, previous = {}, {}
        for number in numbers:
            card = uow.instruments.by_inventory_number(number)
            if card is None:
                continue
            if instrument_number_key(card.inventory_number) == instrument_number_key(number):
                live[card.id] = number
            else:
                previous.setdefault(card.id, (number, card.inventory_number))
        previous = {card_id: entry for card_id, entry in previous.items() if card_id not in live}
        if len(live) == 1 and not previous:
            return uow.instruments.get(next(iter(live)))
        if live or previous:
            meanings = [*live.values(), *(f"прежний {old} (теперь {now})" for old, now in previous.values())]
            raise Refusal("ambiguous_number", f"{query.strip()}: {' или '.join(meanings)} — уточните номер с префиксом",
                          409)
        return None
    # A non-standard stored number («СИ.0035», «СИ.002.1») is still found as typed.
    for number in dict.fromkeys((normalize_instrument_number(query), query.upper())):
        if number and (card := uow.instruments.by_inventory_number(number)) is not None:
            return card
    return None


@router.post(PREFIX + "/resolve")
def resolve(payload: ResolveInput, principal: Person, factory: Factory):
    """A scan or a number: «СИ.035», «ВО.001» (or a bare 35 — any category; two matches refuse), a task «ПЗ-0001/3»,
    a product serial number «ПЗ-0001-0003» or its factory number «FRX.831К.КБ1.3», «FRX.831К.34.226.3»,
    «FRX.708К.120907/AA.12» (0222; case, spaces, «K/К», «KB/КБ» and zeros in k as scanned). An assembly candidate
    carries the factory number in `serial` once the label is printed."""
    query = payload.query.strip()
    with _refusals(), factory() as uow:
        candidates = []
        card = _instrument_by_number(uow, query)
        # Owner 02.12.2026: the maker's serial on the adapter body («N8B140») finds its card (СИ.009) as well.
        cards = [card] if card is not None else list(uow.session.scalars(select(ProductionInstrumentRow).where(
            func.upper(func.trim(ProductionInstrumentRow.serial_number)) == query.upper()).order_by(
            ProductionInstrumentRow.inventory_number)))
        for card in cards:
            rf = RfRepository(uow.session).get(card.id)
            kit = "SMA-MF06" if rf.kit_definition in (LOADS_DEFINITION, CHARACTERIZED_DEFINITION) else None
            candidates.append(dict(kind="instrument", instrument_id=str(card.id), number=card.inventory_number,
                                   name=card.name, serial_number=card.serial_number or None, kit=kit))
        task_number, position = query, None
        if match := re.fullmatch(r"(.+?)\s*/\s*(\d+)", query):
            task_number, position = match[1], int(match[2])
        serials = list(uow.session.scalars(select(ProductionSerialRow).where(ProductionSerialRow.serial_number == query)))
        if not serials and (key := factory_number_key(query)) is not None:
            # Factory numbers ending in this k, compared by the scan key: dots and «/» of the designation are kept.
            # A Latin keyboard has no «Б»: typed «KB1» also tries «КБ1» — only for Latin input, so a stored «КВ1»
            # still differs from «КБ1».
            keys = {key} | ({factory_number_key(re.sub(r"KB(?=\d)", "КБ", query, flags=re.IGNORECASE))}
                            if re.search(r"KB(?=\d)", query, re.IGNORECASE) else set())
            serials = [row for row in uow.session.scalars(select(ProductionSerialRow).where(
                ProductionSerialRow.item_serial == key[1], ProductionSerialRow.factory_number.is_not(None)))
                if factory_number_key(row.factory_number) in keys]
        if serials:
            task_number = None
            found = {row.task_id: row.position for row in serials}
            task_rows = [uow.session.get(ProductionTaskRow, task_id) for task_id in found]
        else:
            task_rows = list(uow.session.scalars(select(ProductionTaskRow).where(ProductionTaskRow.number == task_number)))
        for task_row in task_rows:
            task = uow.production.get(task_row.id)
            if serials:
                position = found[task.id]
            positions = [position] if position else list(range(1, min(task.quantity, 50) + 1))
            numbers = _factory_numbers(uow, task.id)
            for p in positions:
                if 1 <= p <= task.quantity:
                    candidates.append(dict(kind="assembly", task_id=str(task.id), task_number=task.number, position=p,
                                           serial=numbers.get(p), name=task.name, item=task.item,
                                           operation_id=str(op) if (op := _vswr_operation(task)) else None))
        return {"candidates": candidates}


def _factory_numbers(uow, task_id) -> dict[int, str]:
    """Заводские номера изделий задания по позиции (0222): выдаются при запуске (01.12), раньше — при печати этикетки."""
    return dict(uow.session.execute(select(ProductionSerialRow.position, ProductionSerialRow.factory_number).where(
        ProductionSerialRow.task_id == task_id, ProductionSerialRow.factory_number.is_not(None))).all())


def _grid(profile: Profile, top_hz: float) -> tuple[float, ...]:
    step = (profile.stop_hz - profile.start_hz) / (profile.points - 1)
    return tuple(f for f in (profile.start_hz + step * i for i in range(profile.points)) if f <= top_hz)


def _check_grid(data: TwoPort, profile: Profile, top_hz: float, what: str, *, hold: bool = True):
    """The file fits the session points up to `top_hz` (СТО 12.5.3, изм. 1 к ред. 2): its own points, phase-safe
    interpolation, the first point held down to 1 МГц (`hold`; a reference curve is compared only where measured)."""
    expected = _grid(profile, top_hz)
    if not hold:
        expected = tuple(f for f in expected if f >= data.frequencies[0] - max(1.0, f * 1e-9))
    resample(data, expected, what)


def _latest_file(uow, instrument_id):
    """The fixture's own `.s2p`: its newest named measurement (12.2.2 — without its file no measurement)."""
    for _, file_id in RfRepository(uow.session).latest_characterization_file_ids([instrument_id]):
        return uow.session.get(ProductionInstrumentFileRow, file_id)
    return None


def _card(uow, instrument_id):
    card = uow.instruments.get(instrument_id)
    if card is None:
        raise KeyError("СИ не найдено")
    return card, RfRepository(uow.session).get(instrument_id)


def _scale_text(trace) -> str:
    if trace.scale == "auto":
        return "авто"
    s = trace.scale
    if s.rlev is None:
        return f"{number_text(s.pdiv * 10)} полная шкала"
    low, high = s.rlev - s.rpos * s.pdiv, s.rlev + (10 - s.rpos) * s.pdiv
    unit = "" if trace.format == "SWR" else " дБ" if trace.format == "MLOG" else ""
    return f"{number_text(low, 3)}…{number_text(high, 3)}{unit}"


TRACE_NAMES = {"SWR": "КСВН", "MLOG": "Модуль", "PHAS": "Фаза", "GDEL": "ГВЗ", "SMIT": "Вольперт-Смит"}


def _instrument_fixtures(uow, row, item, item_rf: RfDetails, sides: dict, *, today: date, top: float,
                         model: str, ends: dict | None = None) -> list[dict] | tuple[str, str]:
    """The fixtures of a СИ (12.2), per side from the VNA port toward the item, as the run keeps them — or the refusal
    (code, text). СИ.006/007 sit inside the calibration: never the item, never a fixture; SMA F–F is never used; one
    instance once; neighbouring faces mate where the registry knows both; each fixture's newest file covers the
    session points up to `top` and still holds by СТО 15.3 / 12.5.2 (`_adapter_file_problem`); none is over its mating
    resource (`_worn`: the item and its pair partner are not asked). A ValueError is a refusal too (`_plan`). `ends` —
    {side: (number, face)} the chains end on instead of the item's own sides (a pair, T6).
    A fixture whose file is a split half (T6) carries its |Γ| residual (`split_gamma`): the item's norm is narrowed."""
    permanent = _snapshot_permanent(row.snapshot)
    planes = _planes(row, RfRepository(uow.session).list())
    cards: dict[str, tuple] = {}
    for chain in sides.values():
        for fixture in chain:
            key = str(fixture.instrument_id)
            if key == str(item.id):
                raise ValueError("Изделие и оснастка должны быть разными экземплярами")
            fixture_card, fixture_rf = _card(uow, fixture.instrument_id)
            number = fixture_card.inventory_number
            if key in cards:
                raise ValueError(f"Оснастка {number} указана дважды — один экземпляр стоит в цепочке один раз")
            if key in permanent:
                raise ValueError(f"{number} стоит на порту постоянно и входит в калибровку — оснасткой его не указывают")
            if _is_sma_ff(fixture_rf):
                raise _NotMating(f"{number}: переходы SMA розетка – розетка на стенде не применяют — возьмите 3,5 мм "
                                 "розетка – розетка")
            cards[key] = (fixture_card, fixture_rf)
    mismatch = "{} не стыкуется с {} — проверьте порядок или «{}»"
    for index, side in enumerate(("left", "right")):
        if not sides[side]:
            continue
        previous = (planes[index].number or f"портом {index + 1}", _plane_face(planes[index]))
        for fixture in sides[side]:
            fixture_card, fixture_rf = cards[str(fixture.instrument_id)]
            inner = _toward_item(side, fixture.reversed)
            outer = _end_face(fixture_rf, "A" if inner == "B" else "B")
            if previous[1] and outer and not _mates(previous[1], outer):
                raise _NotMating(mismatch.format(fixture_card.inventory_number, previous[0], _turn_mark(index + 1)))
            previous = (fixture_card.inventory_number, _end_face(fixture_rf, inner))
        number, face = (ends or {}).get(side) or (item.inventory_number, _end_face(item_rf, "A" if side == "left" else "B"))
        if previous[1] and face and not _mates(previous[1], face):
            raise _NotMating(mismatch.format(previous[0], number, _turn_mark(index + 1)))
    if refusal := _worn_refusal([dict(instrument_id=key, number=one.inventory_number) for key, (one, _) in cards.items()],
                                _worn(uow, list(cards)), stand_api.ANOTHER_OF_THE_KIND):
        return "adapter_uncharacterized", refusal
    profile, fixtures = _profile(row), []
    for side in ("left", "right"):
        for order, fixture in enumerate(sides[side]):
            fixture_card, fixture_rf = cards[str(fixture.instrument_id)]
            file = _latest_file(uow, fixture.instrument_id)
            if file is None:
                return ("no_fixture_file", f"У оснастки {fixture_card.inventory_number} нет своего файла .s2p "
                                           "— замер с ней не выполняют (СТО п. 12.2.2)")
            _check_grid(read_touchstone(file.content, file.file_name), profile, top,
                        f"Оснастка {fixture_card.inventory_number}")
            if problem := _adapter_file_problem(uow, fixture_card, fixture_rf, file, today, top, model,
                                                bench.session_grid(profile)):
                return ("adapter_uncharacterized",
                        f"Сначала померьте переход {fixture_card.inventory_number} заново: {problem}")
            fixtures.append(dict(side=side, order=order, instrument_id=str(fixture.instrument_id),
                                 inventory_number=fixture_card.inventory_number, file_id=str(file.id),
                                 file_name=file.file_name, sha256=hashlib.sha256(file.content).hexdigest(),
                                 reversed=fixture.reversed, **_split_mark_of(file.content)))
    return fixtures


def _fixture_lines(uow, sides: dict) -> list[dict]:
    """`adapters` in the plan of a СИ or a pair, for the window: the fixtures it names, `reversed` — how each stands
    (`_standing`), never the word of the request. `characterized` False: a refused plan corrects nothing."""
    registry, lines = RfRepository(uow.session), []
    for side, end in (("left", "A"), ("right", "B")):
        for one in sides[side]:
            if (card := uow.session.get(ProductionInstrumentRow, one.instrument_id)) is None:
                continue   # refused by what follows
            faces = [_face(p) for p in (registry.get(card.id) or RfDetails()).interfaces]
            lines.append(dict(end=end, instrument_id=str(card.id), number=card.inventory_number, name=card.name, **_ident(card),
                              text=" – ".join(_face_text(f) for f in faces if f[0]), characterized=False, reversed=one.reversed))
    return lines


def _instrument_chain_text(row, fixtures: list[dict]) -> tuple[str, str]:
    """(the run's chain, the connection hint) — as the operator sees the bench left to right: «слева СИ.008 → СИ.041
    (обратно); справа СИ.042 → СИ.009». With the permanent port adapters the hint walks port 1 → item → port 2."""
    def named(fixture):
        return fixture["inventory_number"] + (" (обратно)" if fixture["reversed"] else "")
    left = sorted((f for f in fixtures if f["side"] == "left"), key=lambda f: f.get("order", 0))
    right = sorted((f for f in fixtures if f["side"] == "right"), key=lambda f: f.get("order", 0), reverse=True)
    parts = ([f"слева {' → '.join(named(f) for f in left)}"] if left else []) + (
        [f"справа {' → '.join(named(f) for f in right)}"] if right else [])
    # One fixture per side keeps the old «слева X, справа Y» (its runs rebuild byte-identical files).
    chain_text = ("; " if len(left) > 1 or len(right) > 1 else ", ").join(parts) or "напрямую"
    numbers = _port_adapter_numbers(row.snapshot)
    if len(numbers) == 2 and any(numbers):   # a port opened without its adapter ends in its cable
        ends = [number or f"кабель {cable['inventory_number']}" for number, cable in zip(numbers, row.snapshot["cables"])]
        return chain_text, (f"порт 1 ({ends[0]}) → " + "".join(f"{named(f)} → " for f in left) + "сторона 1 изделия; "
                            "сторона 2 → " + "".join(f"{named(f)} → " for f in right) + f"порт 2 ({ends[1]})")
    return chain_text, f"Цепочка «{chain_text}»: сторона 1 — к порту 1 ВАЦ, сторона 2 — к порту 2"


# ---- an adapter of another series measured as a back-to-back pair (T6, main 04.12.2026) -------------------------------
# No standards of the other series (BNC …) are bought yet: the item A (SMA → BNC) is screwed to a partner B (BNC → SMA)
# by their foreign faces, the pair is measured SMA to SMA through the usual chains and split into halves by
# `vna_pair_split` (matched junction — an estimate with a widened U); each half goes to its own card.

class _NotMating(ValueError):
    """The chain of a СИ that does not screw together as it was put: the plan's refusal `not_mating` (a КБ has it too, for a SMA end on
    the precision plane: `_turned_as_declared`)."""


class _PairRefusal(ValueError):
    """A pair that cannot be measured as one: the plan's refusal `pair_invalid`."""


PAIR_SPLIT_REFUSAL = "pair_split"   # the sweep of a pair could not be split (vna_pair_split.SplitRefusal)


def _comment_lines(content: bytes) -> list[str]:
    return [line[1:].strip() for line in bytes(content).decode("utf-8", "replace").splitlines() if line.startswith("!")]


def _split_mark_of(content: bytes) -> dict:
    """{split_gamma, split_partner} of a file that is a split half (T6), else {} — a direct file adds no key."""
    info = split_info(_comment_lines(content))
    return dict(split_gamma=info.gamma_res, split_partner=info.partner_number) if info else {}


def _sma_and_foreign(rf: RfDetails | None) -> tuple[int, tuple[str, str]] | None:
    """(index of the SMA / 3,5 мм face, the face of the other series) of a two-face card with exactly one SMA / 3,5 мм
    face and one face of another series; None for any other card."""
    interfaces = rf.interfaces if rf is not None else ()
    if len(interfaces) != 2:
        return None
    faces = [_face(p) for p in interfaces]
    sma = [index for index, face in enumerate(faces) if face[0] == "SMA"]
    if len(sma) != 1:
        return None
    foreign = faces[1 - sma[0]]
    return (sma[0], foreign) if foreign[0] and foreign[1] in ("вилка", "розетка") else None


def _sma_face(rf: RfDetails) -> tuple[str, str]:
    """The SMA / 3,5 мм face of a card that has exactly one (`_sma_and_foreign`)."""
    return _face(rf.interfaces[_sma_and_foreign(rf)[0]])


def _pair_choices(uow, row, item, rf: RfDetails) -> list[dict] | None:
    """«Парный переход (деление пары)»: the registry adapters in use (`_offered`) whose foreign face mates the item's and
    whose other face is SMA / 3,5 мм. None — the item has no face of another series (its plan stays as before)."""
    own = _sma_and_foreign(rf)
    if own is None:
        return None
    permanent = _snapshot_permanent(row.snapshot)
    details = RfRepository(uow.session).list()
    ids = [i for i, d in details.items() if d.role == "adapter" and i != item.id and str(i) not in permanent
           and (other := _sma_and_foreign(d)) is not None and _mates(own[1], other[1])]
    if not ids:
        return []
    cards = uow.session.scalars(select(ProductionInstrumentRow).where(ProductionInstrumentRow.id.in_(ids))
                                .order_by(ProductionInstrumentRow.inventory_number))
    return [dict(instrument_id=str(c.id), number=c.inventory_number, name=c.name, **_ident(c),
                 text=" – ".join(_face_text(_face(p)) for p in details[c.id].interfaces)) for c in cards if _offered(c)]


def _pair_target(uow, row, item, rf: RfDetails, partner_id: UUID, sides: dict):
    """The partner B of the item A validated (T6) → (the run's `pair`, the chain `ends`, B's card, B's details). Both are
    different instances, neither sits on a port nor in a chain, neither is SMA F–F; each has one SMA / 3,5 мм face and one
    face of the same other series, and those faces mate. `reversed_a` / `reversed_b`: the SMA face is A's side 2 / B's
    side 1 (each SMA end looks toward its VNA port)."""
    if partner_id == item.id:
        raise _PairRefusal(f"Пару составляют два разных перехода — {item.inventory_number} выбран дважды")
    partner, partner_rf = _card(uow, partner_id)
    if why := _not_offered_why(partner):
        raise _PairRefusal(f"{partner.inventory_number} — {why}: в пару его не ставят, выберите другой переход")
    if str(partner.id) in _snapshot_permanent(row.snapshot):
        raise _PairRefusal(f"{partner.inventory_number} стоит на порту постоянно и входит в калибровку — в пару его не "
                           "ставят")
    chained = {str(f.instrument_id) for chain in sides.values() for f in chain}
    shapes = {}
    for card_, details in ((item, rf), (partner, partner_rf)):
        if str(card_.id) in chained:
            raise _PairRefusal(f"{card_.inventory_number} входит в пару — оснасткой его не указывают")
        if _is_sma_ff(details):
            raise _PairRefusal(f"{card_.inventory_number}: переходы SMA розетка – розетка на стенде не применяют")
        shape = _sma_and_foreign(details)
        if shape is None:
            raise _PairRefusal(f"{card_.inventory_number}: делят только пару переходов «SMA / 3,5 мм – другая серия» — "
                               "у этого нет такой пары сторон")
        shapes[card_.id] = shape
    (a_sma, a_face), (b_sma, b_face) = shapes[item.id], shapes[partner.id]
    if a_face[0] != b_face[0]:
        raise _PairRefusal(f"Стороны пары разных серий: {item.inventory_number} — {_face_text(a_face)}, "
                           f"{partner.inventory_number} — {_face_text(b_face)}")
    if not _mates(a_face, b_face):
        raise _PairRefusal(f"{item.inventory_number} и {partner.inventory_number} не свинчиваются: у обоих {_face_text(a_face)} "
                           "— нужны вилка и розетка одной серии")
    pair = dict(instrument_id=str(partner.id), number=partner.inventory_number, name=partner.name,
                serial=partner.serial_number or "", reversed_a=a_sma == 1, reversed_b=b_sma == 0,
                norm_id=partner_rf.norm_id, series=a_face[0])
    ends = {"left": (item.inventory_number, _face(rf.interfaces[a_sma])),
            "right": (partner.inventory_number, _face(partner_rf.interfaces[b_sma]))}
    return pair, ends, partner, partner_rf


def _split_fixture_notes(fixtures: list[dict]) -> str:
    """«оснастка СИ.050 — по делению пары с СИ.051 (оценка): допуск изделия сужен на |Γ| 0,0123» per split fixture."""
    return "; ".join(f"оснастка {f['inventory_number']} — по делению пары с {f['split_partner']} (оценка): допуск "
                     f"изделия сужен на |Γ| {number_text(float(f['split_gamma']), 4)}" for f in fixtures if f.get("split_gamma"))


def _guarded_vswr(limit: float, guard: float) -> float:
    """The VSWR whose |Γ| is the limit's less `guard` (a guard band, СТО 12.5.3 by main 04.12.2026)."""
    gamma = max(_gamma(limit) - guard, 0.0)
    return (1 + gamma) / (1 - gamma)


@dataclass(frozen=True)
class _GuardedNorm(Norm):
    """The item's norm narrowed by the |Γ| residuals of split-half fixtures (Γ_norm − ΣΓ_res): the bench verdict only."""
    guard_gamma: float = 0.0

    def limit(self, ghz: float) -> float | None:
        value = super().limit(ghz)
        return None if value is None else _guarded_vswr(value, self.guard_gamma)


def _guarded(norm: Norm | None, fixtures) -> Norm | None:
    guard = sum(float(f.get("split_gamma") or 0) for f in fixtures or ())
    if norm is None or not guard:
        return norm
    return _GuardedNorm(**{field.name: getattr(norm, field.name) for field in fields(norm)}, guard_gamma=guard)


def _pair_hint(row, fixtures: list[dict], pair: dict, number: str) -> str:
    """«Пара СИ.050 (SMA→BNC) + СИ.051 (BNC→SMA), свинчена по BNC; SMA СИ.050 — к порту 1 через СИ.008 → СИ.006, …»."""
    numbers = _port_adapter_numbers(row.snapshot)

    def via(side, index):
        chain = sorted((f for f in fixtures if f["side"] == side), key=lambda f: f.get("order", 0))
        names = ([numbers[index]] if len(numbers) == 2 and numbers[index] else []) + [
            f["inventory_number"] + (" (обратно)" if f["reversed"] else "") for f in chain]
        return f" через {' → '.join(reversed(names))}" if names else ""
    series = pair["series"]
    return (f"Пара {number} (SMA→{series}) + {pair['number']} ({series}→SMA), свинчена по {series}; SMA {number} — к "
            f"порту 1{via('left', 0)}, SMA {pair['number']} — к порту 2{via('right', 1)}")


def _plan(uow, row, target: Target, refs: Callable | None = None, now: datetime | None = None,
          kb_plan: dict | None = None, judge_again: bool = False) -> tuple[dict, dict | None]:
    _planar_only(row)
    """The plan card and the run metadata; a refusal is reported in the plan, not raised. `judge_again` (`/plan` only) — a
    КБ card shows its stand adapters as the next sweep will take them (`_revalidate_adapters`, what `measure` does
    itself before it starts), not as they were judged when the session opened: the card and its `chain_token` agree."""
    profile, model = _profile(row), row.snapshot.get("vna_model") or bench.VNA_MODEL
    u_table = uncertainty_for(model)

    def card(screen_name, screen, band, norm_vswr, source, hint):
        fitted = bench.fit_screen(screen, profile)
        traces = [dict(label=f"{TRACE_NAMES[t.format]} {t.param}", scale=_scale_text(t)) for t in fitted.traces if not t.hidden]
        u = u_table.for_value(band[1] / 1e9, norm_vswr) if u_table and norm_vswr else None
        return dict(screen_name=screen_name, band_mhz=[band[0] / 1e6, band[1] / 1e6], points=len(_grid(profile, band[1])),
                    ifbw_hz=profile.if_bandwidth_hz, power_dbm=profile.power_dbm, traces=traces, norm_vswr=norm_vswr,
                    norm_source=source, uncertainty=u, connection_hint=hint, refusal=None), fitted

    known = {}   # #1548: the norm already known when a plan is refused — the window's top line keeps it

    def refused(code, message):
        return dict(screen_name="", band_mhz=[profile.start_hz / 1e6, profile.stop_hz / 1e6], points=profile.points,
                    ifbw_hz=profile.if_bandwidth_hz, power_dbm=profile.power_dbm, traces=[],
                    norm_vswr=known.get("vswr"), norm_source=known.get("source"), uncertainty=None, connection_hint=None,
                    refusal=dict(code=code, message=message),
                    **{key: known[key] for key in ("stand", "adapters") if known.get(key)}), None

    try:
        if target.kind == "adhoc":
            if row.snapshot["profile_kind"] != "adapter":
                return refused("other_calibration", "Сборку из базы меряют на сетке «ОТК — переход» — откройте сеанс без КБ")
            desc = _adhoc_description(target, refs)
            norm = desc["norm"]
            # Норма не определена (нет КСВ у разъёма и т. п.): замер разрешён без допуска, вердикт ставит контролёр (01.12.2026).
            limit = _adhoc_limit(norm)
            known.update(vswr=limit, source=ADHOC_BASIS if limit is not None else None)
            top = min(norm["bandMhz"][1] * 1e6 if norm["bandMhz"][1] else profile.stop_hz, profile.stop_hz)
            if top <= profile.start_hz:
                return refused("no_band", "Полоса сборки ниже начала сетки «ОТК — переход»")
            desc["band_mhz"] = [profile.start_hz / 1e6, top / 1e6]
            choices: dict = {}
            said = dict(choice_sides={}) if judge_again else {}   # the answer of `/plan` (`_with_sides`)
            ends = [("A", desc["connector_a"]), ("B", desc["connector_b"])]
            today = as_utc(now or datetime.now(SHOP_TZ)).astimezone(SHOP_TZ).date()
            files: dict = {}
            # T4b: the stand's mounted links that still fit this assembly's sides, preferred by the selection below.
            declared = (stand_api.kept_ids(uow, row, [stand_api.item_face(_coax_interface(coax_rows, article))
                                                      for coax_rows in (refs()[0],) for _, article in ends],
                                           today=today, top_hz=top)
                        if any(stand_api.selectable_links(row.snapshot).values()) else {})
            manual = [target.chain1 is not None, target.chain2 is not None]
            worn = _worn(uow)
            # A port whose chain the person sets himself is judged below, by its own list — not by the automatic pick.
            hand = {side: [str(i) for i in listed] for side, listed in (("left", target.chain1), ("right", target.chain2))
                    if listed is not None}
            chain, problem, first = _adapter_chain(uow, row, ends, refs()[0], today, top,
                                                   chosen={"left": target.port1, "right": target.port2}, choices=choices,
                                                   mounted=_mounted(row), files=files, declared=declared,
                                                   worn=worn, hand=hand, sides=said.get("choice_sides"))
            # Ручная цепочка (17.12.2026): порт без своего списка берёт то, что подобрал автоподбор; редактор видит обе.
            lists = [hand[side] if side in hand else [c["instrument_id"] for c in chain if c["side"] == side]
                     for side in ("left", "right")]
            # Refused by the resource: there is nothing to measure first.
            over = first is not None and first["side"] not in hand and first["instrument_id"] in worn
            walked = _manual_chain(uow, row, ends, refs()[0], today, top, lists, manual, files,
                                   auto_refused=bool(problem) and not any(manual), worn=worn,
                                   stuck=(0 if first["side"] == "left" else 1, problem) if over else None)
            if any(manual):
                chain, problem, first, over = walked["chain"], walked["problem"], None, walked.get("worn", False)
                desc["chain_warnings"] = walked["warnings"]
            port_choices = _port_choices_view(choices, worn, chain)
            if problem:
                card_, _ = refused("adapter_uncharacterized" if first or over else "no_adapter", problem)
                # An exhausted one corrects nothing: not «Поправка … учтена» beside its own refusal (review #1580).
                standing = [{**one, "characterized": one["characterized"] and one["instrument_id"] not in worn,
                             "reversed": link["reversed"]} for one, link in zip(_chain_view(chain), chain)]
                return {**card_, **said, "adapters": standing, "adapter_choices": port_choices,
                        "adapter_to_measure": {**_chain_view([first])[0], "reversed": first["reversed"]} if first and not over else None,
                        "chain": dict(ports=walked["ports"], manual=any(manual), warnings=walked["warnings"])}, None
            for adapter in chain:
                if not adapter.get("correction", True):
                    continue
                file = uow.session.get(ProductionInstrumentFileRow, UUID(adapter["file_id"]))
                _check_grid(read_touchstone(file.content, file.file_name), profile, top, f"Переход {adapter['number']}")
            desc["adapters"] = chain
            # Main 04.12.2026 (Q1): an adapter that is a split half narrows the norm by its residual (guard band).
            if guard := sum(float(c.get("split_gamma") or 0) for c in chain if c.get("correction", True)):
                desc["guard_gamma"] = guard
                if limit is not None:
                    limit = _guarded_vswr(limit, guard)
            if ports := _ports(target):
                desc["ports"] = ports
            if any(manual):
                desc["chain_manual"] = True
            if number := adhoc_number(target.factory_number):
                desc["factory_number"] = number
            spec = _screen(uow, "assembly")
            plan, screen = card(spec.name, bench_screen(spec, band_hz=(profile.start_hz, top), assembly_vswr=limit,
                                                assembly_loss_db=_screen_loss_db(norm, top)),
                                (profile.start_hz, top), limit, ADHOC_BASIS,
                                f"{desc['name']}: сторона А ({desc['connector_a']}) — к порту 1, "
                                f"сторона Б ({desc['connector_b']}) — к порту 2")
            if limit is None:
                plan["no_norm_reason"] = (f"Норма КСВН не определена: {norm['reason'] or 'нет данных'}. "
                                          "Замер без допуска — вердикт ставит контролёр.")
            plan["adapters"] = _chain_view(chain)
            plan["adapter_choices"] = port_choices
            plan["chain"] = dict(ports=walked["ports"], manual=any(manual), warnings=desc.get("chain_warnings") or [])
            if any(manual):
                plan["connection_hint"] = _manual_hint(desc, walked["ports"])
            if notes := _split_fixture_notes([dict(c, inventory_number=c["number"]) for c in chain if c.get("correction", True)]):
                plan["adapter_note"] = notes.replace("допуск изделия", "допуск сборки")
            meta = bench.run("adhoc", adhoc=desc, plan=plan, screen=screen.model_dump(mode="json"))
            return {**plan, **said}, meta
        if target.kind == "instrument":
            if target.instrument_id is None:
                raise ValueError("Укажите СИ")
            if row.snapshot["profile_kind"] != "adapter":
                return refused("other_calibration", "Переход измеряют на сетке «ОТК — переход» — откройте сеанс без КБ")
            item, rf = _card(uow, target.instrument_id)
            choices = _pair_choices(uow, row, item, rf)

            def instrument():
                if str(item.id) in _snapshot_permanent(row.snapshot):
                    raise ValueError(f"{item.inventory_number} стоит на порту постоянно и входит в калибровку — в этом "
                                     "сеансе его не измеряют")
                stood = _sides_on_stand(uow, row, target)
                known["adapters"] = lines = _fixture_lines(uow, stood)
                _refuse_other_side(uow, row, target)
                # A word against the connectors stays: the mating check below refuses it.
                sides = {side: [stands if named.reversed is None else named for named, stands in zip(_side_chain(target, side), stood[side])]
                         for side in stood}
                pair = ends = None
                norm = norm_for(item.name, item.doc_designation or "", rf)
                if target.pair_with is None:
                    top = bench.fmax_hz(item.name, series_cap_ghz(tuple(p.series for p in rf.interfaces)), norm, profile,
                                        target.fmax_ghz)
                    swr = item_limits(item.inventory_number, item.name, rf, stop_hz=top).swr
                    known.update(vswr=max((max(line.start_value, line.stop_value) for line in swr), default=None),
                                 source=getattr(norm, "reference", None) if norm else None)
                else:
                    pair, ends, partner, partner_rf = _pair_target(uow, row, item, rf, target.pair_with, sides)

                    def fmax(one, details, requested=None):
                        return bench.fmax_hz(one.name, series_cap_ghz(tuple(p.series for p in details.interfaces)),
                                             norm_for(one.name, one.doc_designation or "", details), profile, requested)
                    # The band of the pair: up to the lower of both halves' upper frequencies (the operator may lower it).
                    low = min(((item, rf), (partner, partner_rf)), key=lambda one: fmax(*one))
                    top = fmax(*low, target.fmax_ghz)
                known["stand"] = stand = _item_stand(uow, row, item, rf, sides, ends)
                fixtures = _instrument_fixtures(uow, row, item, rf, sides, today=as_utc(now or datetime.now(SHOP_TZ))
                                                .astimezone(SHOP_TZ).date(), top=top, model=model, ends=ends)
                if isinstance(fixtures, tuple):
                    return refused(*fixtures)
                # A side without a fixture is on the port itself: it must fit there as well (owner's bench 22.12.2026).
                if stand["can_build"] is False:
                    return refused("no_adapter", stand["reason"])
                chain_text, hint = _instrument_chain_text(row, fixtures)
                if pair is not None:
                    hint = _pair_hint(row, fixtures, pair, item.inventory_number)
                limits = item_limits(item.inventory_number, item.name, rf, stop_hz=top)
                norm_vswr = max((max(line.start_value, line.stop_value) for line in limits.swr), default=None)
                spec = _screen(uow, "adapter")
                plan, screen = card(spec.name, bench_screen(spec, item=limits), (profile.start_hz, top), norm_vswr,
                                    getattr(norm, "reference", None) if norm else None, hint)
                # Main 04.12.2026 (Q1): a fixture that is itself a split half narrows the item's norm by its residual.
                if notes := _split_fixture_notes(fixtures):
                    plan["adapter_note"] = notes
                meta = bench.run("instrument", instrument_id=str(item.id), number=item.inventory_number, name=item.name,
                                 serial=item.serial_number or "", fmax_hz=top, norm_id=rf.norm_id, fixtures=fixtures,
                                 chain=chain_text, plan=plan, screen=screen.model_dump(mode="json"),
                                 **({"pair": pair} if pair is not None else {}))
                # Said by the answer, not kept in the stored plan of the run.
                return {**plan, "stand": stand, **({"adapters": [{**one, "characterized": True} for one in lines]} if lines else {})}, meta
            try:
                plan, meta = instrument()
            except _PairRefusal as error:
                plan, meta = refused("pair_invalid", str(error))
            except _NotMating as error:
                plan, meta = refused("not_mating", str(error))
            except Refusal as error:
                if error.code != STAND_SIDE:
                    raise
                plan, meta = refused(error.code, error.message)
            except (ProductionValidationError, VnaDataError, ValueError) as error:
                plan, meta = refused(bench.refusal_code(str(error), "invalid"), str(error))
            if choices is not None:   # only an item with a face of another series: the plan of others stays as it was
                # «оценка: U расширена — меры серии BNC ещё не закуплены»: the series of the pair's joint.
                plan = {**plan, "pair_choices": choices, "pair_series": _sma_and_foreign(rf)[1][0]}
            return plan, meta
        assembly = row.snapshot.get("assembly")
        if assembly and target.task_id is not None and str(target.task_id) == assembly.get("task_id"):
            known.update(vswr=assembly.get("vswr_max"), source=assembly.get("norm_source"))
        elif kb_plan is not None:
            source_norm = (kb_plan.get("profile") or {}).get("norm") or {}
            known.update(vswr=((kb_plan.get("profile") or {}).get("limit_line") or {}).get("vswr_max"),
                         source=source_norm.get("source") or source_norm.get("label") or "норма ЭТК")
        if not assembly and kb_plan is not None:
            # Изм. 1 к ред. 2: a КБ in a session already calibrated on the СИ grid, when that grid serves it.
            try:
                assembly = _grid_assembly(uow, row, target, kb_plan, now)
            except _GridMismatch as error:
                # Another calibration serves it (owner 02.12.2026): the bench offers the grid with the step it needs.
                card_, _ = refused("other_calibration", str(error))
                return {**card_, "grid_step_mhz": error.step_mhz}, None
        if not assembly:
            return refused("other_calibration", "Сеанс откалиброван на сетке перехода — для КБ откройте сеанс с заданием")
        if target.task_id is None or str(target.task_id) != assembly["task_id"] or target.position is None:
            return refused("other_calibration", "Сеанс откалиброван по ЭТК другого задания — откройте новый сеанс")
        task = uow.production.get(target.task_id)
        if task is None or target.position > task.quantity:
            raise ValueError("Позиция изделия выходит за количество задания")
        numbers = _port_adapter_numbers(row.snapshot)
        numbers = numbers if len(numbers) == 2 else [None, None]
        planned_links = assembly.get("adapters") or []
        port_choices = _assembly_port_choices(uow, planned_links, _snapshot_permanent(row.snapshot))
        # The operator's choice for this item, else the session's mounted adapters where they fit this КБ's ports.
        mounted = _mounted(row)
        # T4b: the stand's one mounted link of the plan's kind, when it differs from the planner's pick.
        stand = (stand_api.assembly_wanted(uow, row, assembly, now)
                 if any(stand_api.selectable_links(row.snapshot).values()) else {})
        mounted = ({side: value for side, value in mounted.items() if side not in stand}
                   | {side: UUID(i) for side, i in stand.items() if i})
        wanted = {key: getattr(target, key) or (mounted.get(side) if any(
            c["instrument_id"] == str(mounted.get(side)) for c in port_choices.get(side, ())) else None)
            for side, key in (("left", "port1"), ("right", "port2"))}
        ports = {key: str(value) for key, value in wanted.items() if value is not None}
        if ports:
            assembly = _choose_ports(uow, row, assembly, wanted, port_choices, now)
        turned, wrong_end = _turned_as_declared(uow, row, assembly)
        assembly = turned or assembly
        said = dict(choice_sides=_choice_sides(uow, row, planned_links, port_choices)) if judge_again else {}   # the answer of `/plan`

        def shown(adapters, applied: bool = True) -> list[dict]:
            # The adapter line of the screen (#1076): which stand adapters, corrected or why not (СТО 12.5, изм. 1). A
            # refused plan corrects nothing (`applied` False): no «Поправка … учтена» beside the refusal (review #1580).
            return [dict(end="A" if a["side"] == "left" else "B", instrument_id=a["instrument_id"],
                         number=a["inventory_number"], name="",
                         **_ident(uow.session.get(ProductionInstrumentRow, UUID(str(a["instrument_id"])))),
                         text=a.get("file_name") or "", characterized=applied and bool(a.get("correction", True)))
                    for a in adapters]
        # The chain as it will be connected — the plan's own links and the chosen ones alike — is within its mating
        # resource; a КБ session keeps the plan it opened with, so another adapter is the operator's choice here.
        adapters = assembly.get("adapters") or []
        offered = [choice for side in port_choices.values() for choice in side]
        worn = _worn(uow, [one["instrument_id"] for one in (*adapters, *offered)])
        # A КБ session keeps its plan: the one adapter of a port is replaced, a chain of two takes a new session.
        sides = [a["side"] for a in adapters]
        chained = row.snapshot.get("assembly") and any(
            sides.count(a["side"]) > 1 for a in adapters if a["instrument_id"] in worn)
        problem = wrong_end or _worn_refusal(adapters, worn, stand_api.ANOTHER_SESSION if chained else stand_api.ANOTHER_OF_THE_KIND)
        if judge_again and not problem:
            try:
                assembly = _revalidate_adapters(uow, row, assembly, now)
            except Refusal as refusal:
                problem = refusal.message
        if problem:
            card_, _ = refused("not_mating" if wrong_end else "adapter_uncharacterized", problem)
            return {**card_, **said, "adapters": [{**one, "reversed": a["reversed"]} for one, a in zip(
                shown(adapters, applied=False), adapters)],
                "adapter_choices": _port_choices_view(port_choices, worn, adapters)}, None
        low, high = (float(v) * 1e6 for v in assembly["band_mhz"])
        spec = _screen(uow, "assembly")
        plan, screen = card(spec.name, bench_screen(spec, band_hz=(low, high), assembly_vswr=assembly["vswr_max"],
                                                assembly_loss_db=_screen_loss_db(assembly.get("norm"), high)),
                            (low, high), assembly["vswr_max"], assembly.get("norm_source"),
                            f"Изделие {_factory_numbers(uow, task.id).get(target.position) or f'№ {target.position}'}: "
                            f"сторона А — к {_through(assembly, 'left', 1, numbers[0])}, "
                            f"сторона Б — к {_through(assembly, 'right', 2, numbers[1])}")
        if assembly.get("band_note"):
            plan["connection_hint"] += ". " + assembly["band_note"]
        adapters = assembly.get("adapters") or []
        plan["adapters"] = shown(adapters)
        notes = [_adapter_note(a) for a in adapters if not a.get("correction", True)]
        plan["adapter_note"] = "; ".join(notes) or None
        plan["adapter_choices"] = _port_choices_view(port_choices, worn, adapters)
        meta = bench.run("assembly", task_id=assembly["task_id"], product_position=target.position, task_number=task.number,
                         task_name=task.name, task_item=task.item, plan=plan, screen=screen.model_dump(mode="json"),
                         **({"assembly": assembly} if not row.snapshot.get("assembly") or ports or turned or judge_again else {}),
                         **({"ports": ports} if ports else {}))
        return {**plan, **said}, meta
    except (ProductionValidationError, VnaDataError, ValueError) as error:
        return refused(bench.refusal_code(str(error), "invalid"), str(error))


def _kb_plan(factory, session_id, principal, now, target, techcards_factory, refs_factory) -> dict | None:
    """The КБ plan (ETK norm, А.2 step, adapters) for a КБ target in a session calibrated on the СИ grid; None
    otherwise. Read before the session's own unit of work: the planner opens its own."""
    if target.kind != "assembly" or target.task_id is None:
        return None
    with factory() as uow:
        row = uow.session.get(VnaSessionRow, session_id)
        if row is None or row.snapshot.get("profile_kind") != "adapter" or row.snapshot.get("assembly"):
            return None
        vna_id, without, grid = row.instrument_id, _opened_without(row.snapshot), bench.session_grid(_profile(row))
    return _grid_kb_plan(factory, vna_id, without, grid, principal, now, target, techcards_factory, refs_factory)


def _grid_kb_plan(factory, vna_id, without, grid, principal, now, target, techcards_factory, refs_factory) -> dict:
    """The КБ plan of a session on the instrument grid: the ports without their permanent adapter, the frequencies it sweeps."""
    with factory() as uow:
        task = uow.production.get(target.task_id)
        if task is None:
            raise KeyError("Задание не найдено")
        operation_id = target.operation_id or _vswr_operation(task)
    if operation_id is None:
        raise Refusal("no_band", "В задании нет операции «Контроль КСВН»")
    return dict(vna_plan(target.task_id, operation_id, vna_id, principal, now, factory, techcards_factory, refs_factory,
                         without, grid), operation_id=str(operation_id))


class _GridMismatch(ValueError):
    """The session's calibration grid does not serve this КБ (band or прил. А.2 step); `step_mhz` — the step it needs."""

    def __init__(self, message: str, step_mhz: float | None = None):
        super().__init__(message)
        self.step_mhz = step_mhz


def _port_choices_view(choices: dict, worn: dict[str, str], chain) -> dict:
    """{port1, port2}: the adapters the operator may put on each port (the plan's pick among them is the default). One over
    its mating resource is not offered; the one a refused plan names stays in the list of its own port — the screen shows
    it as what stands there now, beside what may replace it."""
    standing = {str(one["instrument_id"]) for one in chain}

    def offered(side):
        return [c for c in choices.get(side) or [] if c["instrument_id"] not in worn or c["instrument_id"] in standing]
    return {"port1": offered("left"), "port2": offered("right")}


def _adapter_faces(details, instrument_id) -> list[tuple[str, str]]:
    return [_face(p) for p in details.get(instrument_id, RfDetails()).interfaces]


def _assembly_port_choices(uow, adapters: list[dict], permanent: set | frozenset = frozenset()) -> dict:
    """Per port of a КБ with one stand adapter on it: every registry adapter of the same kind (the same two interfaces
    in either order) — what the operator may have put there instead of the planner's pick."""
    details = RfRepository(uow.session).list()
    cards = {card.id: card for card in uow.session.scalars(select(ProductionInstrumentRow).where(
        ProductionInstrumentRow.id.in_([i for i, d in details.items() if d.role == "adapter"])))}
    result = {}
    for side in ("left", "right"):
        planned = [a for a in adapters if a["side"] == side]
        if len(planned) != 1:
            continue
        kind = sorted(_adapter_faces(details, UUID(planned[0]["instrument_id"])))
        if len(kind) != 2:
            continue
        result[side] = [dict(instrument_id=str(i), number=card.inventory_number, name=card.name,
                             **_ident(card),
                             text=" – ".join(_face_text(f) for f in _adapter_faces(details, i)))
                        for i, card in sorted(cards.items(), key=lambda pair: pair[1].inventory_number)
                        if sorted(_adapter_faces(details, i)) == kind and str(i) not in permanent
                        and not _is_sma_ff(details[i]) and (_offered(card) or str(i) == planned[0]["instrument_id"])]
    return result


def _replacement_turned(details: dict, planned: dict, wanted: UUID) -> bool:
    """How an adapter put in place of the plan's own one stands: with the end toward the port that the planner has put there. By
    mating 3,5 мм and SMA of one gender take each other's place, so the very connector decides, first the one toward the port: a
    SMA end does not get onto the precision plane because of a replacement. Nothing to tell its ends by — in the order of its
    interfaces, as the plan's."""
    own, new = (details[key].interfaces for key in (UUID(planned["instrument_id"]), wanted))
    at = kc.cable_side(1 if planned["side"] == "left" else 2, planned["reversed"]) - 1

    def likeness(way: bool) -> tuple[bool, bool, bool]:
        toward, away = (new[at], new[1 - at]) if way == planned["reversed"] else (new[1 - at], new[at])
        return (_face(toward) == _face(own[at]) and _face(away) == _face(own[1 - at]),
                toward.series == own[at].series, away.series == own[1 - at].series)
    return max((planned["reversed"], not planned["reversed"]), key=likeness)   # alike — the first one


def _choice_sides(uow, row, planned: list[dict], choices: dict) -> dict[tuple[int, str], bool]:
    """{(port, card id): turned} — how each adapter offered for a port of a КБ would stand (`_choose_ports`, then the stand)."""
    if not any(choices.values()):
        return {}
    details, turns, sides = RfRepository(uow.session).list(), _stand_turns(uow, row), {}
    for port, side in ((1, "left"), (2, "right")):
        for one in choices.get(side) or ():
            own = next(a for a in planned if a["side"] == side)
            key = (port, one["instrument_id"])
            sides[key] = turns.get(key, _replacement_turned(details, own, UUID(one["instrument_id"])))
    return sides


def _choose_ports(uow, row, assembly: dict, wanted_ports: dict, choices: dict, now) -> dict:
    """The operator's stand adapters per port instead of the planner's (owner 02.12.2026: «N8B140 стоял на порту 1»):
    each must be an adapter of the same kind as the plan's on that port; its orientation follows its interface order,
    and it is judged (file, 12 months / 100 matings, applicability, grid) like the planner's own."""
    adapters = [dict(a) for a in assembly.get("adapters") or []]
    details = RfRepository(uow.session).list()
    today = as_utc(now).astimezone(SHOP_TZ).date()
    band = assembly["band_mhz"]
    grid = bench.session_grid(_profile(row))
    for side, key in (("left", "port1"), ("right", "port2")):
        wanted = wanted_ports.get(key)
        if wanted is None:
            continue
        port = 1 if side == "left" else 2
        planned = [a for a in adapters if a["side"] == side]
        if not planned:
            raise ValueError(f"К порту {port} переход не ставится — изделие подключается к кабелю напрямую")
        if len(planned) != 1 or side not in choices:
            raise ValueError(f"У порта {port} цепочка из переходов — выбрать один нельзя")
        if str(wanted) not in {c["instrument_id"] for c in choices[side]}:
            raise ValueError(f"Выбранный переход не подходит к порту {port}: нужен переход того же вида, что "
                             f"{planned[0]['inventory_number']}")
        if str(wanted) == planned[0]["instrument_id"]:
            continue
        card, rf = _card(uow, wanted)
        entry = dict(side=side, order=planned[0]["order"], instrument_id=str(wanted), inventory_number=card.inventory_number,
                     reversed=_replacement_turned(details, planned[0], wanted))
        _judge_adapter(uow, entry, card, rf, today, (float(band[0]) * 1e6, float(band[1]) * 1e6), grid, None,
                       row.snapshot.get("vna_model") or bench.VNA_MODEL)
        if not entry["correction"] and entry.get("gamma_bound") is None:
            raise Refusal("adapter_uncharacterized", f"Переход {card.inventory_number}: {_unbounded_text(entry)}")
        adapters[adapters.index(planned[0])] = entry
    used = [a["instrument_id"] for a in adapters]
    if len(used) != len(set(used)):
        raise ValueError("Один и тот же переход не может стоять на обоих портах — выберите для другого порта другой")
    return {**assembly, "adapters": adapters}


def _turned_as_declared(uow, row, assembly: dict) -> tuple[dict | None, str]:
    """(the КБ data with each adapter that can stand either way by the side said on the stand, why a КБ is not measured so or '').
    The plan's own adapter and the chosen one alike; the judgement does not depend on the side: the bounds take the worse end.
    None — there is nothing to turn: the run keeps what it kept. Refused: an adapter 3,5 мм – SMA that the stand has turned with
    its SMA end onto the permanent adapter of the port — the planner never puts it there (`vna_planner._paths`, strict; owner
    03.12.2026). The bare end of a port cable takes a SMA end by the plan as well (`_cable_routes`), and an adapter the stand has
    not turned stands as planned."""
    adapters = assembly.get("adapters") or []
    turns = _stand_turns(uow, row) if adapters else {}
    turned = [{**a, "reversed": turns.get((1 if a["side"] == "left" else 2, a["instrument_id"]), a["reversed"])}
              for a in adapters]
    if turned == adapters:
        return None, ""
    details, permanent, problems = RfRepository(uow.session).list(), _snapshot_permanent(row.snapshot), []
    planes = _planes(row, details)
    for planned, one in zip(adapters, turned):
        port = 1 if one["side"] == "left" else 2
        plane, first = planes[port - 1], min(a["order"] for a in turned if a["side"] == one["side"])
        if (one["reversed"] == planned["reversed"] or one["order"] != first or plane.instrument_id not in permanent
                or plane.interface is None or plane.interface.series != PRECISION):
            continue
        facing = kc.cable_side(port, one["reversed"])
        end = details[UUID(one["instrument_id"])].interfaces[facing - 1]
        if end.series != PRECISION:
            problems.append(f"{one['inventory_number']} на стенде стоит стороной {facing} ({_face_text(_face(end))}) к порту {port} "
                            f"({plane.number}, {_face_text(_face(plane.interface))}) — обычный SMA на прецизионный разъём не ставят: "
                            "разверните переход и отметьте это на стенде")
    return {**assembly, "adapters": turned}, "; ".join(problems)


def _grid_assembly(uow, row, target: Target, kb_plan: dict, now) -> dict:
    """СТО ФРАК-002-2026 ред. 3 (12.3.1, прил. А.2): a КБ is measured in a session already calibrated on the СИ grid
    («ОТК — переход», 1 МГц – 18 ГГц) when that grid covers the whole norm band of the КБ and its step is no coarser than
    the А.2 step of this КБ — no «от 10 МГц» floor (owner 03.12.2026, Р-3): a grid that starts above the band start does
    not serve the КБ. Stand adapters are removed on the very same grid (their files are on it). Otherwise a КБ needs its
    own session on its ETK band (ValueError with the reason), measured on the VNA's maximum if А.2 asks for more (Р-4)."""
    profile = _profile(row)
    source = kb_plan["profile"]
    chains = kb_plan["chains"]
    band = source.get("band_mhz") or [None, None]
    if band[0] is None or band[1] is None or source.get("limit_line", {}).get("vswr_max") is None:
        raise ValueError("План замера КБ не готов: " + "; ".join(source.get("problems") or ["нет нормы КСВН"]))
    low, high = float(band[0]) * 1e6, float(band[1]) * 1e6
    if source.get("target_step_mhz") is None:
        raise ValueError("Шаг сетки по прил. А.2 не вычислить: в ЭТК нет длины или коэффициента укорочения кабеля — "
                         "откройте сеанс для КБ")
    step = (profile.stop_hz - profile.start_hz) / (profile.points - 1)
    tolerance = 1.0
    if profile.stop_hz < high - tolerance or profile.start_hz > low + tolerance:
        raise _GridMismatch(f"Калибровка сеанса {number_text(profile.start_hz / 1e6, 3)}–"
                            f"{number_text(profile.stop_hz / 1e6, 3)} МГц не покрывает полосу нормы КБ от "
                            f"{number_text(low / 1e6, 3)} до {number_text(high / 1e6, 3)} МГц — "
                            "нужна калибровка на полосе этой КБ")
    if step / 1e6 > float(source["target_step_mhz"]) + 1e-9:
        need = float(source["target_step_mhz"])
        text = (f"Шаг калибровки сеанса {number_text(step / 1e6, 4)} МГц крупнее шага по прил. А.2 для этой КБ "
                f"{number_text(need, 4)} МГц")
        # Review #1093: the full grid stops at 4001 points; a finer step than that — the КБ's own session on its ETK band
        # (прил. А.2, Р-4: on the VNA's maximum when А.2 asks for more).
        if bench.points_for_step(need) > bench.FULL_GRID_MAX_POINTS:
            raise _GridMismatch(f"{text}; на полной сетке это больше {bench.FULL_GRID_MAX_POINTS} точек — нужна "
                                "калибровка на полосе этой КБ")
        raise _GridMismatch(f"{text} — нужна калибровка на более частой сетке", need)
    _refuse_plan_adapters(chains)
    through = (kb_plan["status"] == "qualified" and chains.get("status") == "qualified" and not chains.get("problems")
               and chains.get("mode") == "two_port"
               and any(c.get("after_calibration") for c in chains.get("measurement_connections") or ()))
    if not through and (kb_plan["status"] != "ready" or chains.get("status") != "ready"
                        or not chains.get("automatic_acceptance")):
        raise ValueError("План замера КБ требует согласования метода — используйте сессию ОТК")
    calibration = chains.get("calibration_connections")
    if (isinstance(calibration, list) or not calibration
            or not all(s["kind"] == "АКМ" for s in calibration["standards"])):
        raise ValueError("На рабочем месте — двухпортовый замер КБ с калибровкой АКМ")
    norm = dict(kb_plan["profile"]["norm"])
    measured_band = [float(band[0]), float(band[1])]
    # The norm keeps its own band; above the stand's top (03.12.2026) only the sweep and the judged band stop there.
    norm.update(bandMhz=[float(v) for v in source.get("norm_band_mhz") or measured_band])
    if mismatch := _port_adapter_mismatch(row.snapshot, chains.get("measurement_connections")):
        raise ValueError(mismatch)
    adapters = (_stand_adapters(uow, chains, profile, measured_band, now, row.snapshot.get("vna_model") or bench.VNA_MODEL)
                if through else [])
    task = uow.production.get(target.task_id)
    return dict(task_id=str(target.task_id), operation_id=kb_plan["operation_id"], task_number=task.number, norm=norm,
                band_mhz=measured_band, vswr_max=source["limit_line"]["vswr_max"],
                norm_source=(source["norm"].get("source") or source["norm"].get("label") or "норма ЭТК"),
                adapters=adapters, grid="СИ", **_stand_limit(source))


def _stand_limit(profile: dict) -> dict:
    """Owner 03.12.2026 (70К.26.20): a КБ band above the stand's top is measured up to it — the top and the note go with
    the assembly into the plan hint and the record (`vna_profiles.derive_profile`)."""
    top = profile.get("stand_top_mhz")
    return dict(stand_top_mhz=float(top), band_note=stand_limit_note(float(top))) if top else {}


def _run_assembly(row, item: dict) -> dict:
    """The КБ data of a run: its own (a КБ in a СИ-grid session) or the session's (a session opened for the КБ)."""
    return item.get("assembly") or row.snapshot.get("assembly") or {}


# ---- the chain the screen showed (coordinator 22.12.2026) ----------------------------------------------------------------
# `/plan` and «Измерить» are two requests and the second one plans again. In between a mating posted on a card may exhaust an
# adapter, its file may reach the control limit or be replaced — and the sweep would be corrected by the file of an adapter
# that is not on the port. The plan answer carries a token of the chain its correction will use; a screen that sends it
# back is refused (`chain_changed`) before anything is queued when the chain is another one by then.

CHAIN_CHANGED = "Состав переходов изменился после показа плана: {} — обновите план и проверьте, что стоит на портах"
# «Повторить» runs the lost step with its own stored chain: a plan read again shows today's one, and no plan brings the
# stored one back — so it says what does work (review #1580).
RETRY_CHANGED = ("Прерванный замер шёл через другие переходы, чем показывает план: {} — повторить его нельзя: начните "
                 "новый замер")
# Without a token (`_refuse_worn_replacement`): the plan is read again when the page is, and then shows the new chain.
WORN_REPLACED = ("Состав переходов изменился после прошлого замера: {} — замените переход на порту и обновите страницу: план "
                 "покажет новый состав")
WORN_NOTE = "После прошлого замера состав переходов другой: {} — поставьте на порты то, что показывает план"
_SHOWN_LINK = re.compile(r"([0-9a-f]{32})([nr])([0-9a-f]{8})?")


def _chain_links(row, meta: dict) -> list[dict]:
    """The stand links of an item as its correction will use them, from each port toward the item: the card, whether it is
    turned, and the file that corrects it (None — it stays in the result uncorrected)."""
    kind = meta.get("kind")
    found = (meta.get("fixtures") if kind == "instrument" else (meta.get("adhoc") or {}).get("adapters") if kind == "adhoc"
             else _run_assembly(row, meta).get("adapters")) or ()
    links = []
    for a in found:
        corrected = bool(a.get("correction", True))
        links.append(dict(port=1 if a["side"] == "left" else 2, order=a.get("order", 0),
                          instrument_id=str(a["instrument_id"]), reversed=bool(a["reversed"]),
                          file_id=a["file_id"] if corrected else None, sha256=a["sha256"] if corrected else None))
    return sorted(links, key=lambda one: (one["port"], one["order"]))


def _chain_token(row, meta: dict) -> str:
    """One string the screen gives back as it is. It decides by its first part — the SHA-256 over the calibration plane and
    the links of each port in order; the same links in short follow only to say in words what had been shown."""
    planes = [_plane_end(cable) for cable in row.snapshot.get("cables") or ()]
    ports = [[one for one in _chain_links(row, meta) if one["port"] == port] for port in (1, 2)]
    body = [[[plane["instrument_id"], plane["end"]] for plane in planes],
            [[[one["instrument_id"], one["reversed"], one["file_id"], one["sha256"]] for one in links] for links in ports]]
    short = ["-".join(f"{UUID(one['instrument_id']).hex}{'r' if one['reversed'] else 'n'}{(one['sha256'] or '')[:8]}"
                      for one in links) for links in ports]
    return ".".join([hashlib.sha256(json.dumps(body).encode()).hexdigest(), *short])


def _shown_links(token: str) -> list[list[tuple[str, bool, str]]] | None:
    """The links of both ports as a token says them: (card id, turned, file mark or '' — uncorrected); None — not a token."""
    ports = []
    for port in token.split(".")[1:]:
        found = [_SHOWN_LINK.fullmatch(one) for one in port.split("-")] if port else []
        if not all(found):
            return None
        ports.append([(str(UUID(one[1])), one[2] == "r", one[3] or "") for one in found])
    return ports if len(ports) == 2 else None


def _chain_difference(uow, shown: str, current: str, pair: str = "порт {port}: {shown} → {current}") -> str:
    """«порт 1: ВО.050 (ресурс исчерпан: 500 из 500) → ВО.055» — what the plan showed and what would be used now, by the
    numbers, for every port that differs (`pair`); an adapter over its mating resource says so."""
    before, after = _shown_links(shown), _shown_links(current)
    asked = {one[0] for ports in (before or (), after) for links in ports for one in links}
    numbers = {str(card.id): card.inventory_number for card in uow.session.scalars(select(ProductionInstrumentRow).where(
        ProductionInstrumentRow.id.in_([UUID(i) for i in asked])))} if asked else {}
    over = _worn(uow, list(asked))

    def words(links, earlier=()) -> str:
        """`earlier` — the shown links of the same port: a link that only got another file is told from it."""
        named = []
        for card_id, turned, mark in links:
            text = numbers.get(card_id, "переход не из реестра СИ") + (" (обратно)" if turned else "")
            if not mark:
                text += " без поправки"
            elif any(old[0] == card_id and old[2] and old[2] != mark for old in earlier):
                text += " с другим файлом замера"
            named.append(text + (f" ({over[card_id]})" if card_id in over else ""))
        return " + ".join(named) or "напрямую"
    if before is None:
        now = "; ".join(f"порт {k}: {words(links)}" for k, links in enumerate(after, 1))
        return f"показанный состав не прочитан → {now}"
    return "; ".join(pair.format(port=k, shown=words(was), current=words(now, was))
                     for k, (was, now) in enumerate(zip(before, after), 1) if was != now) or "другая плоскость калибровки"


def _refuse_changed_chain(uow, row, meta: dict, token: str | None, *, retry: bool = False) -> None:
    """`token` — the `chain_token` of the plan the operator saw; None — the screen sent none, nothing is compared. Called
    where a sweep is about to be queued, on the very chain it will be corrected by (`retry` — the stored one)."""
    if token is None:
        return
    current = _chain_token(row, meta)
    if token.split(".")[0] == current.split(".")[0]:
        return
    if retry:
        raise Refusal("chain_changed", RETRY_CHANGED.format(
            _chain_difference(uow, token, current, "порт {port}: {current}, в плане {shown}")))
    raise Refusal("chain_changed", CHAIN_CHANGED.format(_chain_difference(uow, token, current)))


def _worn_replacement(uow, row, target: Target, meta: dict) -> tuple[dict, list[list[str]]] | None:
    """The last sweep of the session, of whatever item, went through an adapter that has used up its mating resource since:
    it is still on the port, and the program's pick for this item takes another one: (that run, the new chain — the card
    ids per port). None — it did not, or the operator named the new adapter himself (for the item, by `/ports`, on the
    stand, by hand). Only for the two kinds whose chain is picked anew at every start: an own assembly and a КБ on the
    instrument grid; the others refuse by name."""
    if meta["kind"] == "instrument" or row.snapshot.get("assembly"):
        return None
    runs = [run for run in _runs(row) if run["kind"] in ITEMS]
    if not runs:
        return None
    was, now = ([[one["instrument_id"] for one in _chain_links(row, run) if one["port"] == port] for port in (1, 2)]
                for run in (runs[-1], meta))
    named = {str(i) for i in (target.port1, target.port2, *_mounted(row).values()) if i is not None} | {
        one.instrument_id for links in stand_api.selectable_links(row.snapshot).values() for one in links}
    gone = []
    for before, after, listed in zip(was, now, (target.chain1, target.chain2)):
        added = set(after) - set(before)
        if listed is None and not (added and added <= named):
            gone += [i for i in before if i not in after]
    return (runs[-1], now) if _worn(uow, gone) else None


def _chain_was_shown(row, run: dict, chain: list[list[str]]) -> bool:
    """The plan with this chain was on a screen after the run: every screen follows a good plan with `/preview`, unless the
    bench is busy. Which screen it was is not known: only the token tells one page from another (#1578)."""
    return any((step.get("item") or {}).get("shown_chain") == chain for step in row.steps[run["first_step"]:])


def _refuse_worn_replacement(uow, row, target: Target, meta: dict) -> None:
    """A screen without the token (every one before the stand window) starts a sweep on a plan it read earlier: it repeats
    an assembly («Перемерить») without a new plan, or read the plan of the next one while the last sweep was running. When
    that sweep used up the resource of an adapter, the adapter is still on the port while the pick has taken another one,
    whose file would correct the new sweep (review #1580). Refused until the new chain has been shown."""
    if (replaced := _worn_replacement(uow, row, target, meta)) and not _chain_was_shown(row, *replaced):
        raise Refusal("chain_changed", WORN_REPLACED.format(
            _chain_difference(uow, _chain_token(row, replaced[0]), _chain_token(row, meta))))


def _resource_warnings(uow, links) -> list[dict]:
    """The links of the shown chain whose mating resource wants attention, by `status_for`: `warning` — 80 % or more is used
    («ВО.050: ресурс: осталось 60 из 500»), `unknown` — no limit is set, so nothing judges the link («ВО.009: ресурс: предел
    не задан», for the technical department). Neither stops a measurement. For the `/plan` answer only — a stored run
    never carries them."""
    usage = MatingRepository(uow.session).usage([UUID(one["instrument_id"]) for one in links])
    found = []
    for one in links:
        used, limit = usage[UUID(one["instrument_id"])]
        status = status_for(used, limit)
        if status in ("warning", "unknown"):
            number = uow.session.get(ProductionInstrumentRow, UUID(one["instrument_id"])).inventory_number
            found.append(dict(instrument_id=one["instrument_id"], number=number, port=one["port"], used=used, limit=limit,
                              status=status, text=f"{number}: {resource_text(used, limit)}"))
    return found


@router.post(PREFIX + "/sessions/{session_id}/plan")
def plan(session_id: UUID, payload: PlanInput, principal: Person, now: Now, factory: Factory,
         techcards_factory: Techcards, refs_factory: Refs):
    with _refusals():
        kb_plan = _kb_plan(factory, session_id, principal, now, payload.target, techcards_factory, refs_factory)
        with factory() as uow:
            return _plan_answer(uow, _owned(uow, session_id, principal), payload.target, refs_factory, now, kb_plan)


class PlanBeforeInput(SessionInput):
    """The fields `POST /sessions` would open a session with, and the object to plan in it."""
    target: Target


@router.post(PREFIX + "/plan")
def plan_before_session(payload: PlanBeforeInput, principal: Person, now: Now, factory: ReadFactory, techcards_factory: Techcards,
                        refs_factory: Refs):
    """The plan of an object before there is a session (coordinator, 23.12.2026): what `POST …/plan` would answer in the session
    `POST /sessions` opens with the same fields — the window advises «с переходами порта» or «без» before anybody calibrates.
    Read only: the unit of work refuses any write; nothing is asked of the agent or the device.

    What an opening or a session refuses with 409 or 422 is a value of the answer here:
    `target_refusal` — why the object is not measured on this set of port adapters: the station by its cards, a КБ whose plan is
    not ready, the plan itself. The window compares the sets by it;
    `refusal` — why it is not measured now: the same, and, when the station is described, first of all what keeps the session
    from being opened — the agent is silent, the VNA is not connected, taken or not restored (`_free_station`).
    Still errors: what ERP does not have (404), a request that is no plan of an object (422)."""
    with _refusals():
        if payload.characterization is not None or payload.arinst_profile is not None:
            raise ValueError("План до сеанса — для СИ, КБ и своей сборки: набор мер и Arinst планируются в своём сеансе")
        target, row = payload.target, None
        try:
            with _refusals():
                with factory() as uow:
                    if getattr(_station(uow, payload.instrument_id), "vna_app", None) == "Arinst VL":
                        raise Refusal("commissioning_required", bench.ARINST_COMMISSIONING)
                setup = _session_setup(payload, principal, now, factory, techcards_factory, refs_factory)
                with factory() as uow:   # the session itself, but no row of the database
                    row = VnaSessionRow(id=uuid4(), operator_id=principal.actor.id, instrument_id=setup.vna_id, instrument_serial=setup.serial,
                                        purpose="bench", state="ready", version=1, step=0, steps=[], error="",
                                        snapshot=_session_snapshot(uow, setup, principal, now), created_at=now, updated_at=now)
                kb_plan = None
                if setup.assembly is None and target.kind == "assembly" and target.task_id is not None:   # a КБ on the instrument grid
                    kb_plan = _grid_kb_plan(factory, setup.vna_id, _opened_without(row.snapshot), bench.session_grid(setup.profile),
                                            principal, now, target, techcards_factory, refs_factory)
                with factory() as uow:
                    answer = _plan_answer(uow, row, target, refs_factory, now, kb_plan)
        except HTTPException as error:
            answer = dict(screen_name="", band_mhz=None, points=None, ifbw_hz=None, power_dbm=None, traces=[], norm_vswr=None,
                          norm_source=None, uncertainty=None, connection_hint=None, refusal=_refusal_value(factory, error))
        answer["target_refusal"] = answer["refusal"]
        if row is not None:
            try:
                with _refusals(), factory() as uow:
                    _free_station(uow, setup, payload.agent_id, now, lock=False)
            except HTTPException as error:
                answer["refusal"] = _refusal_value(factory, error)
        return answer


def _refusal_value(factory, error: HTTPException) -> dict:
    """A refusal as a plan carries it. What ERP does not have is not a refusal: 404 goes on."""
    if error.status_code not in (409, 422):
        raise error
    # The one refusal without a code is `vna_plan`'s: the ЭТК cannot be read.
    said = error.detail if isinstance(error.detail, dict) else dict(code="etk_unread", message=str(error.detail))
    with factory() as uow:
        return dict(code=said["code"], message=said["message"],
                    problems=stand_api.refusal_problems(uow, None, said["code"], said["message"]))


def _plan_answer(uow, row, target: Target, refs_factory, now, kb_plan) -> dict:
    """The plan of `target` in this session as the window reads it: `_plan`, its refusal one reason at a time, the suggestion of a
    СИ, the token of the chain, the sides, the warnings. Only in the answer, never in the run: the stored plan of a measurement
    stays as it was."""
    card_, meta = _plan(uow, row, target, lambda: _coax_refs(refs_factory), now, kb_plan, judge_again=True)
    if card_.get("refusal"):   # #1548: the refusal one reason at a time, with the adapter and the port it names
        card_["refusal"] = {**card_["refusal"], "problems": stand_api.refusal_problems(
            uow, row, card_["refusal"]["code"], card_["refusal"]["message"], card_)}
    suggestion = _fixture_suggestion(uow, row, target, now)
    answer, links = dict(card_), []
    if meta is not None:
        answer["chain_token"], links = _chain_token(row, meta), _chain_links(row, meta)
        if replaced := _worn_replacement(uow, row, target, meta):   # said by the plan, not only by refusals
            note = WORN_NOTE.format(_chain_difference(uow, _chain_token(row, replaced[0]), answer["chain_token"]))
            answer["adapter_note"] = "; ".join(filter(None, (note, answer.get("adapter_note"))))
    if unknown := [one["reason"] for one in (answer.get("stand") or {}).get("ports") or ()
                   if one["fits"] is None and one["reason"]]:
        answer["adapter_note"] = "; ".join(filter(None, (answer.get("adapter_note"), *dict.fromkeys(unknown))))
    if partners := answer.get("pair_choices"):   # the partner's card on the stand reads as a stand link's (#1578)
        lines = stand_api.card_lines(uow, [one["instrument_id"] for one in partners])
        answer["pair_choices"] = [{**one, **lines[one["instrument_id"]]} for one in partners]
    if suggestion is not None:
        answer["fixture_suggestion"] = suggestion
        links += [dict(one, port=port) for port, side in ((1, "left"), (2, "right")) for one in suggestion[side]]
    if warnings := _resource_warnings(uow, links):
        answer["resource_warnings"] = warnings
    return _with_sides(uow, row, answer, _chain_links(row, meta) if meta is not None else [])


def _with_sides(uow, row, answer: dict, links: list[dict]) -> dict:
    """How the adapters of the plan stand, for the window, wherever the answer names one on a port: `reversed` — the side the
    correction takes, whoever has decided it (the stand, the mating, the engine's default) and never the word of the request;
    `side_to_port` and `turnable` say the same for a person (`vna_stand_api.side_view`). In a choice — the side it would be
    corrected by. A window that puts such an adapter on the stand sends this value back or none, never a default `false`: the КБ
    planner turns a like-ended adapter on port 2. `links` — the chain of an accepted plan; a refused one says the sides itself."""
    details = RfRepository(uow.session).list()
    at = {one["instrument_id"]: one for one in links}
    counted = answer.pop("choice_sides", {})

    def said(one: dict, port: int, turned: bool | None) -> dict:
        return {**one, "reversed": turned, **stand_api.side_view(details.get(UUID(one["instrument_id"])), port, turned)}
    if answer.get("adapters"):
        answer["adapters"] = [said(one, 1 if one["end"] == "A" else 2, at.get(one["instrument_id"], one)["reversed"])
                              for one in answer["adapters"]]
    if first := answer.get("adapter_to_measure"):
        answer["adapter_to_measure"] = said(first, 1 if first["end"] == "A" else 2, first["reversed"])
    if choices := answer.get("adapter_choices"):
        answer["adapter_choices"] = {f"port{port}": [said(one, port, counted.get((port, one["instrument_id"]))) for one in choices[
            f"port{port}"]] for port in (1, 2)}
    for key in ("chain", "stand"):   # an own assembly; a СИ
        if (found := answer.get(key)) and "ports" in found:
            answer[key] = {**found, "ports": [{**port, "adapters": [said(one, port["port"], one["reversed"]) for one in port["adapters"]]}
                                              for port in found["ports"]]}
    if suggestion := answer.get("fixture_suggestion"):
        answer["fixture_suggestion"] = {**suggestion, "choices": {side: [said(one, port, one["reversed"]) for one in suggestion[
            "choices"][side]] for port, side in ((1, "left"), (2, "right"))}}
    return answer


def _item_top(item, item_rf, row, target: Target) -> float:
    """The СИ's own top, as its plan judges it (`bench.fmax_hz`), for the stand links of the suggestion (review #1548 r2:
    not the grid's 18 ГГц); 0 — not stated: the frequency is not judged."""
    if item_rf is None:
        return 0.0
    try:
        return bench.fmax_hz(item.name, series_cap_ghz(tuple(p.series for p in item_rf.interfaces)),
                             norm_for(item.name, item.doc_designation or "", item_rf), _profile(row), target.fmax_ghz)
    except (ProductionValidationError, VnaDataError, ValueError):
        return 0.0


def _closing_adapters(uow, row, details: dict, taken: set[str]) -> Callable[[str, tuple, tuple], tuple[list, list]]:
    """The search for one stand adapter between a port and an item: (side, what is on the port, the item's face) → the
    active adapters that take both, the measured first, then by number; and [(number, why)] of those that would, but are
    not in use or over their mating resource. Never one of `taken` (the item itself, what stands on the ports), a permanent
    port adapter or SMA F–F. The registry is read once for both sides."""
    permanent, turns = _snapshot_permanent(row.snapshot), stand_api.declared_turns(row.snapshot, details)
    ids = [i for i, d in details.items() if d.role == "adapter" and str(i) not in taken and str(i) not in permanent
           and len(d.interfaces) == 2 and not _is_sma_ff(d)]
    cards = {c.id: c for c in uow.session.scalars(select(ProductionInstrumentRow).where(
        ProductionInstrumentRow.id.in_(ids)))} if ids else {}
    measured = {i for i, _ in RfRepository(uow.session).latest_characterization_file_ids(ids)} if ids else set()
    worn = _worn(uow, ids)

    def closing(side: str, plane, face) -> tuple[list[dict], list[tuple[str, str]]]:
        found, unfit = [], []
        for instrument_id, card_ in cards.items():
            faces = [_face(p) for p in details[instrument_id].interfaces]
            # Not reversed: the left fixture's side 1 (А) faces port 1, the right one's side 2 (Б) faces port 2.
            outer, inner = (faces[0], faces[1]) if side == "left" else (faces[1], faces[0])
            if _mates(plane, outer) and _mates(inner, face):
                reversed_ = False
            elif _mates(plane, inner) and _mates(outer, face):
                reversed_ = True
            else:
                continue
            reversed_ = turns.get((1 if side == "left" else 2, str(instrument_id)), reversed_)
            if why := _not_offered_why(card_) or worn.get(str(instrument_id)):   # T4b, the mating resource
                unfit.append((card_.inventory_number, why))
                continue
            found.append(dict(instrument_id=str(instrument_id), number=card_.inventory_number, name=card_.name,
                              **_ident(card_),
                              text=" – ".join(_face_text(f) for f in faces), reversed=reversed_,
                              measured=instrument_id in measured))
        return sorted(found, key=lambda c: (not c["measured"], c["number"])), sorted(unfit)
    return closing


CONNECTOR_UNKNOWN = "{}: тип разъёма не указан — проверьте сами, что он стыкуется"
ONE_CONNECTOR = "У карточки {} указан один разъём из двух — проверьте сами, что изделие стыкуется"


def _plug_of(face) -> str:
    """The connector a face needs opposite it, in words: «TNC вилка» → «TNC розетка»."""
    return f"{getattr(face, 'shown', face[0])} {'розетка' if face[1] == 'вилка' else 'вилка'}"


def _gap_way(plane, face, found: list[dict], unfit: list[tuple[str, str]], partners: list[dict],
             others: list[dict] = ()) -> str:
    """What to do about a side that does not fit its port: put a measured adapter there; else measure a fitting one first —
    in a pair with the item, when that is how such an adapter is measured (T6); else why the fitting ones may not stand
    there, or what the registry lacks, with the partners of a pair. `others` — the side is a chosen partner's: the partners
    that sit on the port as it stands, the second way out."""
    def named(links):
        kinds: dict[str, list[str]] = {}
        for one in links:
            kinds.setdefault(one["text"], []).append(one["number"])
        return " или ".join(f"{text} ({', '.join(numbers)})" for text, numbers in kinds.items())
    instead = f" или возьмите в пару переход {named(others)}" if others else ""
    if measured := [one for one in found if one["measured"]]:
        return f"поставьте переход {named(measured)}{instead}"
    if found:
        together = {one["instrument_id"] for one in found} <= {one["instrument_id"] for one in partners}
        return (f"подходит переход {named(found)}, но файла замера у него нет: "
                + ("измерьте изделие в паре с ним" if together else "сначала померьте его") + instead)
    return ((f"годного перехода нет: {', '.join(f'{number} — {why}' for number, why in unfit)}" if unfit
             else f"в реестре нет перехода {_plug_of(plane)} – {_plug_of(face)}")
            + (f"; изделие можно измерить в паре с переходом {named(partners)}" if partners else "")
            + (f"; возьмите в пару переход {named(others)}" if others else ""))


def _item_ports(uow, row, item, item_rf: RfDetails, sides: dict, ends: dict | None = None) -> list[dict]:
    """How each side of a СИ (or of a pair: `ends`, as in `_instrument_fixtures`) meets its port — {port, item_face,
    port_face, on_port, fits, reason, adapters}. The port shows its calibration plane, or the free end of the last fixture
    the operator put there; both must be the same series (SMA, 3,5 мм and 2,92 мм are one) and a plug against a socket.
    `fits`: False — it cannot be put together: `reason` says why and what closes the gap (`_gap_way`), `adapters` — the
    active adapters that do (the same search as the suggestion); None — a card does not state the connector: warned, never
    refused (owner: warn while the shop tests)."""
    details = RfRepository(uow.session).list()
    planes = _planes(row, details)
    standing = {str(fixture.instrument_id) for chain in sides.values() for fixture in chain}
    names = {str(c.id): c.inventory_number for c in uow.session.scalars(select(ProductionInstrumentRow).where(
        ProductionInstrumentRow.id.in_([UUID(i) for i in standing])))} if standing else {}
    out, closing = [], None
    for port, side in ((1, "left"), (2, "right")):
        plane, chain = planes[port - 1] if len(planes) >= port else None, sides[side]
        on_port, meets = plane.number if plane else "", _plane_face(plane)
        if chain:
            last = chain[-1]
            on_port = names.get(str(last.instrument_id), "")
            meets = _end_face(details.get(last.instrument_id), _toward_item(side, last.reversed))
        who, face = (ends or {}).get(side) or ("", _end_face(item_rf, "A" if side == "left" else "B"))
        what = who or f"Сторона {port} изделия"
        view = dict(port=port, item_face=_face_text(face) if face else None, port_face=_face_text(meets) if meets else None,
                    on_port=on_port, fits=_mates(meets, face) if meets and face else None, reason="", adapters=[])
        out.append(view)
        if view["fits"] is None:
            if len(item_rf.interfaces) != 1:
                view["reason"] = CONNECTOR_UNKNOWN.format(
                    what if face is None else f"На порту {port}" + (f" ({on_port})" if on_port else ""))
            elif item_rf.role != "load":   # a load has one connector and nothing to state for the other side
                view["reason"] = ONE_CONNECTOR.format(item.inventory_number)
            continue
        if view["fits"]:
            continue
        closing = closing or _closing_adapters(uow, row, details, {str(item.id), *standing})
        view["adapters"], unfit = closing(side, meets, face)
        # A pair is screwed together and split at its joint of another series: it never measures the SMA side.
        partners = [] if who or face[0] == "SMA" else _pair_choices(uow, row, item, item_rf) or []
        # The partner's SMA does not reach port 2 (owner's bench 22.12.2026: «SMA вилка – TNC розетка» against a вилка):
        # besides an adapter, another partner whose SMA sits there as it is.
        others = [one for one in _pair_choices(uow, row, item, item_rf) or [] if _mates(meets, _sma_face(
            details[UUID(one["instrument_id"])]))] if who and side == "right" else []
        view["reason"] = (f"{what} ({_face_text(face)}) не стыкуется с портом {port} ({on_port}, {_face_text(meets)}) — "
                          + _gap_way(meets, face, view["adapters"], unfit, partners, others))
    return out


def _item_stand(uow, row, item, item_rf: RfDetails, sides: dict, ends: dict | None) -> dict:
    """`stand` in the plan of a СИ, for the window: {can_build, reason, ports} over `_item_ports`. can_build: False —
    «нельзя собрать», `reason` says why and with what it can be; None — a connector is not stated, nobody checked it."""
    ports = _item_ports(uow, row, item, item_rf, sides, ends)
    gaps = [one["reason"] for one in ports if one["fits"] is False]
    return dict(can_build=False if gaps else True if all(one["fits"] for one in ports) else None, reason="; ".join(gaps),
                ports=ports)


def _fixture_suggestion(uow, row, target: Target, now: datetime | None = None) -> dict | None:
    """Read-only (owner 04.12.2026): the stand adapters a СИ may sit on, per side, between the calibration plane (the
    cable end or the permanent port adapter) and the item's face — measured ones first — and the planner's pick
    (the first measured, one adapter per side, never the same on both). A side whose faces mate gets []. None — not a
    plain СИ in an «ОТК — переход» session with no chain chosen (the operator's chain or a pair stays as given).
    T4b: a side whose declared stand links all fit and reach the item is suggested as mounted; «Не используется»
    cards and those over their mating resource are never listed."""
    if (target.kind != "instrument" or target.instrument_id is None or target.pair_with is not None
            or row.snapshot.get("profile_kind") != "adapter" or any(_side_chain(target, s) for s in ("left", "right"))):
        return None
    item = uow.instruments.get(target.instrument_id)
    if item is None:
        return None
    details = RfRepository(uow.session).list()
    item_rf = details.get(item.id)
    closing = _closing_adapters(uow, row, details, {str(item.id)})
    choices: dict[str, list[dict]] = {}
    chain: dict[str, list[dict]] = {}
    mounted = (stand_api.reaching(uow, row, [stand_api.face_of(p) if p else None for p in (
                   item_rf.interfaces if item_rf is not None and len(item_rf.interfaces) == 2 else (None, None))],
                                  today=as_utc(now or datetime.now(SHOP_TZ)).astimezone(SHOP_TZ).date(),
                                  top_hz=_item_top(item, item_rf, row, target))
               if any(stand_api.selectable_links(row.snapshot).values()) else {})
    planes = _planes(row, details)
    for index, side in enumerate(("left", "right")):
        plane = _plane_face(planes[index]) if len(planes) > index else None
        face = _end_face(item_rf, "A" if side == "left" else "B")
        found = closing(side, plane, face)[0] if plane and face and not _mates(plane, face) else []
        choices[side] = found
        if side in mounted:
            chain[side] = mounted[side]
            continue
        taken = {c["instrument_id"] for picked in chain.values() for c in picked} | {
            c["instrument_id"] for picked in mounted.values() for c in picked}
        pick = next((c for c in found if c["measured"] and c["instrument_id"] not in taken), None)
        chain[side] = [dict(instrument_id=pick["instrument_id"], reversed=pick["reversed"])] if pick else []
    return dict(left=chain["left"], right=chain["right"], choices=choices)


def _stand_view(uow, registry, instrument_id, number=None, details=None):
    """One stand block as the screen draws it: number, name, real faces, article, factory number and ГРН. `details`: the
    card's RF data when the caller already holds it (the poll must not ask the registry again)."""
    if not instrument_id:
        return None
    card_ = uow.session.get(ProductionInstrumentRow, UUID(str(instrument_id)))
    if details is None:
        details = (registry.get(card_.id) if card_ else None) or RfDetails()
    faces = [_face(p) for p in details.interfaces]
    return dict(number=(card_.inventory_number if card_ else number) or "", name=card_.name if card_ else "",
                **_ident(card_),
                text=" – ".join(_face_text(f) for f in faces if f[0]))


def _bench_cables(uow, row) -> list[dict]:
    """The stand as the screen draws it (owner 04.12.2026): per port its cable and the permanent port adapter, with
    the registry faces; read-only."""
    registry = RfRepository(uow.session)
    out = []
    for index, cable in enumerate(row.snapshot.get("cables") or ()):
        adapter = cable.get("port_adapter") or {}
        out.append(dict(port=index + 1, cable=_stand_view(uow, registry, cable.get("instrument_id"), cable.get("inventory_number")),
                        adapter=_stand_view(uow, registry, adapter.get("instrument_id"), adapter.get("inventory_number"))))
    return out


def _rf_of(uow, ids) -> dict:
    """RF data of a few cards in two statements (`RfRepository.get` is two per card and the window polls every 2 s)."""
    ids = list(ids)
    if not ids:
        return {}
    ports = {}
    for p in uow.session.scalars(select(RfInterfaceRow).where(RfInterfaceRow.instrument_id.in_(ids)).order_by(RfInterfaceRow.position)):
        ports.setdefault(p.instrument_id, []).append(RfInterface(**{key: getattr(p, key) for key in RfInterface.__dataclass_fields__}))
    return {row.instrument_id: RfDetails(interfaces=tuple(ports.get(row.instrument_id, ())), **{
        key: getattr(row, key) for key in RfDetails.__dataclass_fields__ if key != "interfaces"})
        for row in uow.session.scalars(select(RfDetailsRow).where(RfDetailsRow.instrument_id.in_(ids)))}


# The stated order is of other cards: the ports are by number again. (cables, adapters) — whose order is void.
PORTS_VOID = {(True, False): "Состав кабелей на портах изменился — порты снова взяты по номерам, проверьте",
              (False, True): "Состав переходов на портах изменился — переходы снова взяты по номерам, проверьте",
              (True, True): "Состав кабелей и переходов на портах изменился — порты снова взяты по номерам, проверьте"}


def _card_stand(uow, vna) -> dict:
    """The stand a new session would open with, from the VNA card: the same choice as `_port_cables` and `_find_port_adapters`,
    made from five statements instead of a dozen. `port_cables` — the order of the ports and who stated it."""
    children = list(uow.session.scalars(select(ProductionInstrumentRow).where(ProductionInstrumentRow.parent_id == vna.id)
                                        .order_by(ProductionInstrumentRow.inventory_number)))
    grandchildren = list(uow.session.scalars(select(ProductionInstrumentRow).where(
        ProductionInstrumentRow.parent_id.in_([c.id for c in children])).order_by(ProductionInstrumentRow.inventory_number))) if children else []
    details = _rf_of(uow, [c.id for c in (*children, *grandchildren)])
    role = lambda card_: details.get(card_.id, RfDetails()).role  # noqa: E731
    every = [c for c in children if role(c) == "test_cable"]
    if problem := _cables_problem(every):
        return dict(source="card", ports=[], cables_problem=problem)
    cables = [c for c in every if _active_adapter(c)]
    cable_ids = {c.id for c in cables}
    accessories = sorted((c for c in (*children, *grandchildren) if (c.parent_id == vna.id or c.parent_id in cable_ids)
                          and c.id not in cable_ids), key=lambda c: c.inventory_number)
    known = [(c, c.inventory_number, details.get(c.id, RfDetails())) for c in accessories]
    everyone, statement = [(*one, _active_adapter(one[0])) for one in known], PortCablesRepository(uow.session)
    row, stated, cards = statement.row(vna.id), statement.stated(vna.id), {c.id: c for c in cables}
    order, cables_void = cables_in_order(cards, stated)
    turned, adapters_void = adapters_turned([(c.id, *rest) for c, *rest in everyone], stated)
    chosen, problem = select_in_order([one for one in known if _active_adapter(one[0])], turned=turned)
    permanent = [None, None] if problem or not chosen else list(chosen)   # a half-set refuses the session: cables only
    places = port_adapter_places(everyone)[::-1 if turned else 1]
    registry = RfRepository(uow.session)

    def view(card_):
        return _stand_view(uow, registry, card_.id, details=details.get(card_.id, RfDetails())) if card_ else None
    cables, named = [cards[key] for key in order], lambda c: dict(instrument_id=str(c.id), **view(c))
    said = dict(version=row.version if row else 0, stated_at=row.stated_at if row else None, stated_by=row.stated_by_name if row else None,
                notice=PORTS_VOID.get((cables_void, adapters_void)), cables=[named(c) for c in cables],
                adapters=[named(a) for a in permanent] if None not in permanent else None)
    return dict(source="card", port_adapter_problem=problem, port_cables=said, ports=[
        dict(port=index + 1, cables=[view(cable)], permanent=[view(adapter)] if adapter else [],
             port_adapter=_port_adapter_option(place, view(place)))
        for index, (cable, adapter, place) in enumerate(zip(cables, permanent, places))])


NO_PORT_ADAPTER = "у ВАЦ в реестре нет постоянного перехода порта"
PORT_ADAPTER_FIXED = "сеанс уже открыт так — для другой настройки порта откройте новый сеанс и откалибруйте заново"


def _port_adapter_card(instrument_id, view: dict | None) -> dict:
    """The permanent adapter of a port as a stand link is read — number, name, article, factory number, ГРН, faces: the
    window shows it even where it is not drawn (`permanent` is empty). No such card — null in every field."""
    return dict(instrument_id=str(instrument_id) if view else None,
                **(view or dict.fromkeys(("number", "name", *_IDENT, "text"))))


def _port_adapter_option(card_, view: dict | None) -> dict:
    """`stand.ports[i].port_adapter` before a session: the permanent adapter that belongs to the port (`port_adapter_places`)
    and whether a session may be opened with it and without it (`POST /sessions` `without_port_adapter`)."""
    why = NO_PORT_ADAPTER if card_ is None else _not_offered_why(card_, whole=True)
    return {**_port_adapter_card(card_ and card_.id, view),
            "with": dict(ok=not why, reason=why), "without": dict(ok=True, reason=""), "now": None}


def _port_adapter_now(uow, cables: list[dict], drawn: list[dict]) -> list[dict]:
    """The same of an open session, port by port: what each was opened with (`now`), which the session never changes.
    `drawn` — `_bench_cables`; only a taken-off adapter is read here."""
    off = [one.get("port_adapter_off") or {} for one in cables]
    details = _rf_of(uow, [UUID(one["instrument_id"]) for one in off if one.get("instrument_id")])
    shut, out = dict(ok=False, reason=PORT_ADAPTER_FIXED), []
    for cable, taken, view in zip(cables, off, drawn):
        held, key = cable.get("port_adapter"), taken.get("instrument_id")
        card_ = view["adapter"] if held else _stand_view(uow, None, key, taken.get("inventory_number"), details=details.get(
            UUID(key), RfDetails()) if key else None)
        out.append({**_port_adapter_card(held["instrument_id"] if held else key, card_),
                    "with": shut, "without": shut, "now": "with" if held else "without"})
    return out


def _stand(uow, vna, row, bench_cables=None) -> dict:
    """`state.stand` (VNA-T1): the cable skeleton of the stand — per port the cables and the permanent adapters that stay
    inside the calibration. An open session: its snapshot («session», from the list `_state` already built); none: what the
    VNA card holds, the very choice a new session would make («card»). Links (the changeable adapters) are not here: they
    belong to the plan. `ports[i].port_adapter` (22.12.2026) — whether the port may work with its permanent adapter and
    without it, and how an open session works; `port_adapter_problem` — why no session opens with nothing taken off."""
    if row is not None:
        cables = bench_cables if bench_cables is not None else _bench_cables(uow, row)
        return dict(source="session", port_adapter_problem=None, ports=[
            dict(port=c["port"], cables=[c["cable"]] if c["cable"] else [], permanent=[c["adapter"]] if c["adapter"] else [],
                 port_adapter=adapter)
            for c, adapter in zip(cables, _port_adapter_now(uow, row.snapshot.get("cables") or [], cables))])
    if vna is None:
        return dict(source="card", ports=[])
    return _card_stand(uow, vna)


def _gates(uow, row, now, kind):
    """СТО п. 11.5 and разд. 14 before an item; the device itself is read again by the item's first step."""
    _planar_only(row)
    if row.state != "ready":   # first: while the ACM is on the cables there is no calibration, and nothing else is on them
        raise Refusal("device_busy", "Прибор выполняет команду — дождитесь её окончания")
    if refusal := bench.calibration_refusal(row.calibrated_at, now):
        raise Refusal(bench.refusal_code(refusal), refusal)
    check = uow.session.get(VnaCheckRow, row.calibration_check_id)
    if check is None or not check.passed or check.kind != "session":
        raise Refusal("calibration_expired", "Проверка калибровки не пройдена — откалибруйте заново")
    if row.profile_hash != bench.profile_hash(row.snapshot["profile"]):
        raise Refusal("profile_changed", "Профиль сессии изменён после калибровки — откалибруйте заново")
    if kind in MEASURING:
        failed = [d for d in VnaCheckRepository(uow.session).due(row.instrument_id, now) if d["status"] == "failed"]
        if failed:
            raise Refusal("control_failed", f"Последняя проверка «{failed[0]['label']}» не пройдена — замеры остановлены: пройдите проверку "
                                            "заново или аннулируйте её в карточке ВАЦ → «Журнал проверок ВАЦ» (суперадминистратор)")
        from .vna_bench_checks import refuse_a_piece   # the checks import this module
        refuse_a_piece(uow, row)


def _view_context(uow, row) -> tuple[ItemLimits | None, tuple[float, float], float | None, float | None]:
    """What a view draws its lines from: the ETK band and VSWR norm of an assembly session, else the norm of the СИ
    measured last (cut at its upper frequency); without either a view has no norm lines."""
    profile = _profile(row)
    if assembly := row.snapshot.get("assembly"):
        low, high = (float(v) * 1e6 for v in assembly["band_mhz"])
        return None, (low, high), assembly["vswr_max"], _screen_loss_db(assembly.get("norm"), high)
    run = _latest_run(row, (*ITEMS, *CHECK_NAMES))
    item = None
    if run is not None and run["kind"] == "instrument":
        card, rf = _card(uow, UUID(run["instrument_id"]))
        item = item_limits(card.inventory_number, card.name, rf, stop_hz=run["fmax_hz"])
    return item, (profile.start_hz, profile.stop_hz), None, None


@router.post(PREFIX + "/sessions/{session_id}/ports")
def set_ports(session_id: UUID, payload: PortsInput, principal: Person, now: Now, factory: Factory):
    """Owner 02.12.2026 (review #1093): the stand adapters the operator mounted on the cables of port 1 / 2 stay for the
    whole session — every next item and «Измерить следующее» take them where they fit its ports (the plan checks the
    kind per item). Only registry adapters, two different ones."""
    def action(uow, repository, row):
        _version(row, payload.version)
        if stand_api.read_stand_stored(row.snapshot):
            # Review #1548 r3: the stand window owns this session's stand; the old pickers touch nothing.
            raise Refusal("stand_owned", stand_api.PORTS_REFUSED)
        if row.state != "ready":
            raise Refusal("device_busy", "Дождитесь окончания команды")
        ports = {}
        for key in ("port1", "port2"):
            instrument_id = getattr(payload, key)
            if instrument_id is None:
                continue
            card, rf = _card(uow, instrument_id)
            if rf.role != "adapter":
                raise ValueError(f"{card.inventory_number} — не переход стенда: на порт ставят только переходы из реестра")
            ports[key] = str(instrument_id)
        if ports.get("port1") and ports.get("port1") == ports.get("port2"):
            raise ValueError("Один переход не может стоять на обоих портах — выберите для одного из них другой")
        repository.set_ports(row, ports, now)
    return _act(factory, session_id, principal, now, action, disconnects=True)


@router.post(PREFIX + "/sessions/{session_id}/stand")
def set_stand(session_id: UUID, payload: StandInput, principal: Person, now: Now, factory: Factory):
    """T4b (21.12.2026): the operator says what is mounted on one port (from the plane toward the item) or sets the mode.
    The stand stays for the session and the next one of this VNA; every item takes the links that still fit
    (`vna_stand_api`). Refused while a command runs; a stale `version` is refused (409)."""
    def action(uow, repository, row):
        _version(row, payload.version)
        if row.state != "ready":
            raise Refusal("device_busy", "Дождитесь окончания команды")
        links = None if payload.links is None else [one.model_dump(mode="json") for one in payload.links]
        repository.set_stand(row, stand_api.declare(uow, row, payload.port, links, payload.mode, now), now)
    return _act(factory, session_id, principal, now, action, disconnects=True)


@router.post(PREFIX + "/sessions/{session_id}/preview")
def preview(session_id: UUID, payload: PreviewInput, principal: Person, now: Now, factory: Factory,
            techcards_factory: Techcards, refs_factory: Refs):
    """Owner 01.12.2026: the item's own screen goes onto S2VNA as soon as the operator selects it — a КБ its norm line
    and 1,00…norm + 0,30, a СИ its adapter screen — so while connecting and tightening on the continuous sweep he
    already sees the right lines. apply_screen only, no sweep; the agent holds the sweep for the write and gives the
    operator's trigger back (2.13.6). Nothing is queued when the session is not ready or calibrated, the item is
    refused by its plan, or that screen is already on S2VNA — the answer is the state as it is. A page that has missed a
    turn of an adapter is told so (`_refuse_other_side`)."""
    with _refusals():
        kb_plan = _kb_plan(factory, session_id, principal, now, payload.target, techcards_factory, refs_factory)

    def action(uow, repository, row):
        _version(row, payload.version)
        try:
            _gates(uow, row, now, "view")
        except Refusal:
            return
        plan_card, meta = _plan(uow, row, payload.target, lambda: _coax_refs(refs_factory), now, kb_plan)
        if plan_card["refusal"] or meta is None or "screen" not in meta:
            return
        screen = bench.fit_screen(Screen.model_validate(meta["screen"]), _profile(row))
        # The item's adapters come off on S2VNA already while it is being connected (owner 02.12.2026).
        deembed = _deembed_spec(uow, row, meta)
        # The operator has just read a plan with another adapter in place of a used-up one: its step says so, and a start
        # without the token goes on (`_refuse_worn_replacement`). Nothing of it in any other session.
        replaced = _worn_replacement(uow, row, payload.target, meta)
        shown = {} if replaced is None or _chain_was_shown(row, *replaced) else {"shown_chain": replaced[1]}
        if (not shown and screen_hash(screen) == bench.shown_screen_hash(row.steps)
                and (_held_deembed(uow, row) or {}).get("hash") == (deembed["hash"] if deembed["ports"] else None)):
            return
        what = (payload.target.number or payload.target.task_number or payload.target.kind)
        view = dict(kind="view", preview=True, name=f"{plan_card['screen_name']} — {what}", **shown)
        repository.append(row, [bench.screen_step(screen, view, deembed)], now)
    return _act(factory, session_id, principal, now, action, automatic=True, again=_about(payload.target),
                sides=lambda uow, row: _refuse_other_side(uow, row, payload.target))


@router.post(PREFIX + "/sessions/{session_id}/screen")
def show_screen(session_id: UUID, payload: ShowScreenInput, principal: Person, now: Now, factory: Factory):
    """«Показать на ВАЦ»: a saved screen goes onto S2VNA in the operator's calibrated session — apply_screen only, no
    sweep; the calibration («Кор») stays. Without a valid calibration it is refused (calibration is never touched)."""
    def action(uow, repository, row):
        _version(row, payload.version)
        _gates(uow, row, now, "view")
        stored = VnaScreenRepository(uow.session).get(payload.screen_id)
        if not stored.active:
            raise Refusal("invalid", f"Экран «{stored.name}» отключён — включите его в «Экраны»", 422)
        item, band, vswr, loss = _view_context(uow, row)
        screen = bench.fit_screen(bench_screen(definition_of(stored), item=item, band_hz=band, assembly_vswr=vswr,
                                                  assembly_loss_db=loss),
                                  _profile(row))
        view = dict(kind="view", screen_id=str(stored.id), name=stored.name, screen_version=stored.version)
        repository.append(row, [bench.screen_step(screen, view)], now)
        uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=stored.id, event_type="production.vna_screen_shown",
                                 actor=Actor(id=principal.actor.id, name=principal.actor.name,
                                             department=principal.actor.department), occurred_at=now,
                                 details={"session_id": str(row.id), "name": stored.name, "version": stored.version,
                                          "screen_hash": screen_hash(screen)}))
    return _act(factory, session_id, principal, now, action)


@router.post(PREFIX + "/sessions/{session_id}/items")
def measure(session_id: UUID, payload: ItemInput, principal: Person, now: Now, factory: Factory,
            techcards_factory: Techcards, refs_factory: Refs):
    """«Измерить»: the item is connected — read the device, put its screen and sweep (connection 1)."""
    with _refusals():
        kb_plan = _kb_plan(factory, session_id, principal, now, payload.target, techcards_factory, refs_factory)

    def action(uow, repository, row):
        _version(row, payload.version)
        _gates(uow, row, now, payload.target.kind)
        plan_card, meta = _plan(uow, row, payload.target, lambda: _coax_refs(refs_factory), now, kb_plan)
        if plan_card["refusal"]:
            raise Refusal(plan_card["refusal"]["code"], plan_card["refusal"]["message"])
        if meta["kind"] == "assembly" and row.snapshot.get("assembly"):
            assembly = row.snapshot["assembly"]
            task = uow.production.get(UUID(assembly["task_id"]))
            read = read_task_etk(techcards_factory, task, reader=_task_etk)   # QC-ETK-UNREAD: одно правило ЭТК
            if read.unread:
                raise Refusal("etk_unread", ETK_UNREAD_REFUSAL)
            document, etk, current = read.document, read.etk, read.current
            if task_norm(document, current, etk["current_revision"], CoaxRefs(refs_factory), row.created_at) != assembly["norm"]:
                raise Refusal("other_calibration", "Норма КСВН изменилась после начала сеанса — откройте новый сеанс")
        if meta["kind"] == "assembly":
            _refuse_awaiting_controller(uow, UUID(meta["task_id"]), meta["product_position"])
            # 12.5: the stand adapters are judged again before every КБ sweep, not only at session opening.
            meta["assembly"] = _revalidate_adapters(uow, row, _run_assembly(row, meta), now)
        _refuse_changed_chain(uow, row, meta, payload.chain_token)
        if payload.chain_token is None:
            _refuse_worn_replacement(uow, row, payload.target, meta)
        # СТО ФРАК-002 п. 12.4.1 (0258): a target measured before is measured again only with the controller's reason —
        # refused here, before the sweep. A КБ record can still refuse later (a parallel session or an upload measured the
        # item meanwhile): a clean refusal through JUDGE_ERRORS, the sweep is kept. The journal event is written when the
        # result is stored (`_journal_remeasure`), not here — a sweep refused afterwards leaves none.
        reason = remeasure_reason(payload.reason)
        if _measured_before(uow, repository, row, meta):
            if not reason:
                raise Refusal("remeasure_reason", REMEASURE_REQUIRED)
            meta["remeasure_reason"] = reason
        if meta["kind"] == "adhoc" and meta["adhoc"].get("chain_manual"):
            # Ручная цепочка (17.12.2026): предупреждения подтверждает человек; кто её задал — в замер.
            if meta["adhoc"].get("chain_warnings") and not payload.target.chain_confirmed:
                raise Refusal("chain_confirm", ". ".join(meta["adhoc"]["chain_warnings"]) + ". Подключить всё равно?")
            meta["adhoc"]["chain_set_by"] = principal.actor.name
        screen = Screen.model_validate(meta.pop("screen"))
        # A new КБ item is a new decision: its first sweep never continues an older «на границе» series.
        extra = (dict(task_id=meta["task_id"], product_position=meta["product_position"], fresh_series=True)
                 if meta["kind"] == "assembly" else {})
        label = ("Развёртка: " + plan_card["connection_hint"]) if plan_card["connection_hint"] else "Развёртка"
        repository.append(row, bench.item_steps(_profile(row), screen, label, meta, deembed=_deembed_spec(uow, row, meta),
                                                **extra), now, error="")
    return _act(factory, session_id, principal, now, action, sides=lambda uow, row: _refuse_other_side(uow, row, payload.target, token=payload.chain_token),
                again=_about(payload.target), press=_item_press(payload.target))


def _unit_of(row) -> SimpleNamespace:
    """The unit of work of a loaded session row, for a reading rule that is asked with the row alone (`again` of `_act`)."""
    return SimpleNamespace(session=object_session(row))


def _about(target: Target) -> Callable[[VnaSessionRow, dict], bool]:
    """`again` of `_act`: is the request about this item once more, through the same adapters?"""
    return lambda row, item: _same_target(item, target) and _same_links(row, item, target)


def _first_connection(kind: str) -> dict:
    """The item of a refused «Измерить», which has no plan: whatever adapters it wanted, a first connection mates both cables."""
    return dict(kind=kind, instrument_id="", connection_no=1, fixtures=[], assembly=dict(adapters=[]), adhoc={})


def _item_press(target: Target) -> Callable[[object, VnaSessionRow], _Press]:
    """«Измерить» of this object through its adapters as they stand (`_standing`): one joint is one subject, whether the page says
    their sides, says them after it has read the plan, or leaves them to the server. A turned one is another joint."""
    def of(uow, row) -> _Press:
        stood = {side: found if isinstance(getattr(target, side), list) else next(iter(found), None)
                 for side, found in _sides_on_stand(uow, row, target).items()}
        return _Press(_target_subject(target.model_copy(update=stood)),
                      lambda _uow, row: _capture_entries(row, _first_connection(target.kind))[1])
    return of


def _target_subject(target: Target) -> str:
    return json.dumps(target.model_dump(mode="json", include={
        "kind", "instrument_id", "pair_with", "task_id", "position", "connector_a", "connector_b", "cable", "length_mm",
        "factory_number", "left", "right", "port1", "port2", "chain1", "chain2"}), ensure_ascii=False, sort_keys=True)


def _same_target(item: dict, target: Target) -> bool:
    if item.get("kind") != target.kind:
        return False
    if target.kind == "instrument":   # a pair is its two halves in this order: the first one stands on port 1
        return [item.get("instrument_id"), (item.get("pair") or {}).get("instrument_id")] == [
            str(target.instrument_id), str(target.pair_with) if target.pair_with else None]
    if target.kind == "assembly":
        return (item.get("task_id"), item.get("product_position")) == (str(target.task_id), target.position)
    described = item.get("adhoc") or {}   # an own assembly is what it is made of and its number, when it has one
    return all(described.get(key) == getattr(target, key) for key in ("connector_a", "connector_b", "cable", "length_mm")) and (
        described.get("factory_number") or None) == (target.factory_number or None)


@router.post(PREFIX + "/sessions/{session_id}/items/{item_id}/connections")
def next_connection(session_id: UUID, item_id: str, payload: ChainInput, principal: Person, now: Now, factory: Factory):
    """Legacy 12.4 (rows stored «на границе» before 04.12.2026): the next connection after turning the connector by ~120°
    (the cables stay put). New measurements are never «на границе» — one measurement decides (СТО п. 13.3)."""
    def action(uow, repository, row):
        _version(row, payload.version)
        run = next((r for r in _runs(row) if r["run_id"] == item_id and r["kind"] in ITEMS), None)
        if run is None:
            raise KeyError("Объект сеанса не найден")
        _gates(uow, row, now, run["kind"])
        rows = _last_group(repository.items(row.id, item_id))
        if not rows:
            raise Refusal("stale", "Первое подключение ещё не оценено")
        last, head = rows[-1], {k: v for k, v in run.items() if k != "first_step"}
        restarted = _restarted(row, last)
        if run["kind"] == "instrument":
            if rows[0].verdict != "border" or len(rows) >= bench.REPEATS:
                raise Refusal("stale", "Повтор не нужен: решение уже окончательное")
            _refuse_worn(uow, run.get("fixtures") or ())
            group, number = (str(uuid4()), 1) if restarted else (str(last.group_id), len(rows) + 1)
            meta = {**head, "target": "dut", "group_id": group, "connection_no": number}
            what = (f"пару {run['number']} + {run['pair']['number']} от кабелей (стык {run['pair']['series']} не "
                    "разбирайте)" if run.get("pair") else run["number"])
        elif run["kind"] == "adhoc":
            if last.verdict != "border" or (len(rows) >= ADHOC_CONNECTIONS and not restarted):
                raise Refusal("stale", "Перемер не нужен: решение уже окончательное или ждёт контролёра")
            _recheck_adapters(uow, row, run["adhoc"], now)
            group, number = (str(uuid4()), 1) if restarted else (str(last.group_id), len(rows) + 1)
            meta = {**head, "target": "dut", "group_id": group, "connection_no": number}
            # Заводской № мог быть указан или исправлен после первого подключения — перемер несёт текущий.
            meta["adhoc"] = {k: v for k, v in run["adhoc"].items() if k != "factory_number"}
            if current := _run_number(run, repository.items(row.id, item_id)):
                meta["adhoc"]["factory_number"] = current
            what = "сборку"
        else:
            if last.verdict != "border":
                raise Refusal("stale", "Повтор не нужен: решение уже окончательное")
            if last.result.get("repeat_of") is not None:   # even after a recalibration: the controller decides
                raise Refusal("awaiting_controller", "Перемер тоже на границе допуска — решает контролёр ОТК: «Принять» или «Брак» "
                                       "(СТО п. 12.4)")
            origin = restarted
            number = 1 if origin else last.connection_no + 1
            meta = {**head, "target": "dut", "group_id": str(uuid4()) if origin else str(last.group_id),
                    "connection_no": number, "task_id": run["task_id"], "product_position": run["product_position"],
                    "fresh_series": restarted,
                    "assembly": _revalidate_adapters(uow, row, _run_assembly(row, head), now)}
            what = (_factory_numbers(uow, UUID(run["task_id"])).get(run["product_position"]) if run.get("task_id") else None
                    ) or f"изделие № {run['product_position']}"
        _refuse_changed_chain(uow, row, meta, payload.chain_token)
        label = bench.repeat_label(number, what) if run["kind"] == "instrument" else bench.assembly_repeat_label(what)
        if restarted:
            label = ("Калибровка сменилась — серия повтора начата заново с подключения 1 (одна калибровка на решение). "
                     + label)
        # The screen on S2VNA now: the item's own or a view the operator put there meanwhile (every bench screen is
        # fitted to the session profile, so any of them carries the captured traces).
        hash_ = bench.last_screen_hash(row.steps)
        steps = [bench.step("device_status", item=head)]
        # The item's de-embedding on S2VNA again when a calibration (or another item's view) switched it off meanwhile.
        deembed, holding = _deembed_spec(uow, row, meta), _held_deembed(uow, row)
        if bench.last_screen(row.steps) and (bench.shown_screen_hash(row.steps) != hash_ or (holding or {}).get("hash") != (
                deembed["hash"] if deembed["ports"] else None)):
            steps.append(bench.screen_step(bench.last_screen(row.steps), head, deembed))
            holding = deembed if deembed["ports"] else None
        steps.append(bench.capture_step(_profile(row), hash_, label, meta, human=False, deembed=holding))
        repository.append(row, steps, now, error="")
    return _act(factory, session_id, principal, now, action, again=lambda _row, item: item.get("run_id") == item_id,
                press=_Press(f"run {item_id}", lambda uow, row: _next_connection_matings(uow, row, item_id)))


def _restarted(row, last) -> bool:
    """One calibration per decision: after a new one the series begins again with connection 1."""
    return last.result.get("calibration", {}).get("check_id") != str(row.calibration_check_id)


def _next_connection_matings(uow, row, item_id: str) -> list[dict]:
    """«Дальше»: the adapters have stayed on the cables since the first connection of the series, the object alone was turned."""
    run = next((r for r in _runs(row) if r["run_id"] == item_id and r["kind"] in ITEMS), None)
    rows = VnaSessionRepository(uow.session).items(row.id, item_id)
    number = 2 if rows and not _restarted(row, rows[-1]) else 1
    return [] if run is None else _capture_entries(row, {**run, "target": "dut", "connection_no": number})[1]


def _last_group(rows):
    return [r for r in rows if r.group_id == rows[-1].group_id] if rows else []


def _instrument_data(uow, run, raw: TwoPort):
    """The item itself: the sweep up to its upper frequency without its fixtures (T-matrices on the same grid)."""
    top = run["fmax_hz"]
    measured = select_band(raw, top)
    sides = {"left": [], "right": []}   # each from the VNA port toward the item (vna_dsp.remove_fixture_chains)
    for fixture in sorted(run["fixtures"], key=lambda f: f.get("order", 0)):
        data = _file_data(uow, fixture["file_id"], fixture["sha256"], f"оснастки {fixture['inventory_number']}")
        if fixture["reversed"]:
            data = bench.reversed_two_port(data)
        # СТО 12.5.3, изм. 1: the file's own points, phase-safe interpolation, the first point held down to 1 МГц.
        sides[fixture["side"]].append(resample(data, measured.frequencies, f"Оснастка {fixture['inventory_number']}").data)
    return bench.assembly_without_adapters(measured, sides["left"], sides["right"]), top


def _instrument_file(uow, row, run, item_row_or_none, raw, command, when, temperatures, calibration):
    """15.1: «Замер ВАЦ S50180, АКМ, <дата>, <СИ.…>.s2p» — rebuilt identically from the stored sweep."""
    data, top = _instrument_data(uow, run, raw)
    model = row.snapshot.get("vna_model") or bench.VNA_MODEL
    connection_no = item_row_or_none.connection_no if item_row_or_none is not None else command["connection_no"]
    file_name = f"Замер ВАЦ {model}, АКМ, {when:%d.%m.%Y}, {run['number']}.s2p"
    comments = _file_comments(uow, row, run, data, top, command, when, temperatures, calibration, connection_no,
                              f"{run['number']} {run['name']}; serial={run['serial']}",
                              f"Chain: {run['chain']}; stored port 1 faces VNA port 1")
    return file_name, write_touchstone(data, comments).encode(), data


def header_reason(text: str) -> str:
    """The controller's free text as one line of a СИ's .s2p header (ревью #1273): the header is read back by key tokens —
    `captured=`, `calibration=`, `ACM serial=` and «… at <ISO>» (`instrument_characterization`, `instrument_passport_sheet`)
    — so the reason keeps no «=» and no standalone «at»: a reason can never pose as the calibration date or the ACM."""
    flat = " ".join(str(text or "").split()).replace("=", ":")
    return re.sub(r"(?i)(?<![\w])at(?![\w])", "@", flat)


def _file_comments(uow, row, run, data, top, command, when, temperatures, calibration, connection_no, head: str,
                   chain: str) -> list[str]:
    """The comment lines of a СИ's bench file (15.1): who/what, the station, temperatures, the chain, the calibration,
    the raw sweep, the U rule and how each fixture file met the sweep points."""
    snapshot = row.snapshot
    comments = [head,
                f"VNA serial={row.instrument_serial}; ACM serial={snapshot['acm']['serial']}",
                f"Temperatures VNA={'/'.join(str(t) for t in temperatures['vna_c'])}; ACM={temperatures['acm_c']} degC",
                chain,
                f"Operator={snapshot['operator']['name']}; tool=ERP bench session {row.id}; "
                f"calibration={calibration['calibrated_at'] or ''}; check={calibration['check_id'] or ''}; "
                f"load_check={calibration['load_check']}",
                f"Raw=ERP command {command['id']}; captured={as_utc(when).isoformat()}; deembedding=T-matrix; "
                f"fmax_Hz={top:g}; connection={connection_no}",
                U_RED2_MARK]   # review #1082: the U rule this file is judged by, for ever
    if run.get("remeasure_reason"):   # СТО ФРАК-002 п. 12.4.1 (0258): the controller's reason stays with the СИ's record
        comments.append(f"Remeasure reason={header_reason(run['remeasure_reason'])}")
    per_side = {side: sum(f["side"] == side for f in run["fixtures"]) for side in ("left", "right")}
    for fixture in run["fixtures"]:   # 12.5.3, изм. 1: how each fixture file met the sweep points
        found = resample(_file_data(uow, fixture["file_id"], fixture["sha256"], f"оснастки {fixture['inventory_number']}"),
                         data.frequencies, f"Оснастка {fixture['inventory_number']}")
        # The place in a chain of several (a single fixture's line stays as before: byte-identical rebuilds).
        order = f"order={fixture.get('order', 0)}; " if per_side[fixture["side"]] > 1 else ""
        comments.append(f"Fixture {fixture['inventory_number']}: {order}file={fixture['file_name']}; "
                        f"sha256={fixture['sha256']}; {found.evidence}")
    return comments


def _pair_files(uow, row, run, item_row_or_none, raw, command, when, temperatures, calibration,
                file_ids: tuple = (None, None)):
    """T6: the pair's sweep without its chains, split into halves (`split_pair` on the pair's band, the lower of both
    upper frequencies) → (split, [(name, content, data) of A, of B]). Each half's ports follow its card's sides (side 1 —
    port 1 of the file): A's SMA end is port 1 of the split, B's — port 2; the inner face is 0, «не измерена отдельно».
    `file_ids` — the files' own ids when they are written (each half's mark names its partner's file), else «-»."""
    data, top = _instrument_data(uow, run, raw)
    pair = run["pair"]
    split = split_pair(data)
    halves = (bench.reversed_two_port(split.a) if pair["reversed_a"] else split.a,
              bench.reversed_two_port(split.b) if pair["reversed_b"] else split.b)
    model = row.snapshot.get("vna_model") or bench.VNA_MODEL
    connection_no = item_row_or_none.connection_no if item_row_or_none is not None else command["connection_no"]
    own = ((run["number"], run["name"], run["serial"], pair["reversed_a"], 2),
           (pair["number"], pair["name"], pair["serial"], pair["reversed_b"], 1))
    partners = ((pair["number"], pair["instrument_id"], file_ids[1]), (run["number"], run["instrument_id"], file_ids[0]))
    files = []
    for half, (number, name, serial, reversed_, inner_side), partner in zip(halves, own, partners):
        # The inner (other-series) face: side 2 of A / side 1 of B as split, the other way round when turned.
        inner = 3 - inner_side if reversed_ else inner_side
        comments = _file_comments(uow, row, run, half, top, command, when, temperatures, calibration, connection_no,
                                  f"{number} {name}; serial={serial}",
                                  f"Chain: {run['chain']}; pair {run['number']} + {pair['number']} joined by "
                                  f"{pair['series']}; stored port 1 is side 1 of {number}")
        comments.append(f"Сторона {inner} ({pair['series']}): {INNER_FACE_NOTE}")
        comments += split_mark(*partner, split)
        file_name = split_file_name(f"Замер ВАЦ {model}, АКМ, {when:%d.%m.%Y}, {number}.s2p", partner[0])
        files.append((file_name, write_touchstone(half, comments).encode(), half))
    return split, files


@router.post(PREFIX + "/sessions/{session_id}/items/{item_id}/record")
def record(session_id: UUID, item_id: str, payload: Version, principal: Person, now: Now, factory: Factory):
    """«Записать в карточку» (15.1): every connection of the deciding series goes to the СИ card as its `.s2p`, so the
    passport and the label decide by the same files. A КБ is recorded in «Замеры КСВН» at its sweep already. Since
    04.12.2026 the bench records an СИ by itself at its final sweep (`_auto_record`); by hand only if that failed."""
    def action(uow, repository, row):
        _planar_only(row)
        _version(row, payload.version)
        run = next((r for r in _runs(row) if r["run_id"] == item_id and r["kind"] in ITEMS), None)
        if run is None:
            raise KeyError("Объект сеанса не найден")
        if run["kind"] in ("assembly", "adhoc"):
            return
        rows = _record_series(uow, repository, row, run, repository.items(row.id, item_id), principal.actor, now)
        if not (rows[-1].result or {}).get("label") or rows[-1].result["label"]["status"] == "record_failed":
            _print_labels(uow, repository, run, rows[-1], principal.actor, now)
    return _act(factory, session_id, principal, now, action)


@router.post(PREFIX + "/sessions/{session_id}/items/{item_id}/label")
def print_label(session_id: UUID, item_id: str, payload: Version, principal: Person, now: Now, factory: Factory):
    """«Напечатать этикетку» / «Напечатать ещё раз»: the recorded СИ's label (both cards of a pair) into the printer queue
    again; the outcome replaces the stored one, so the screen stops showing «не напечатана» after a good retry."""
    def action(uow, repository, row):
        _planar_only(row)
        _version(row, payload.version)
        run = next((r for r in _runs(row) if r["run_id"] == item_id and r["kind"] == "instrument"), None)
        if run is None:
            raise KeyError("Объект сеанса не найден")
        rows = _last_group(repository.items(row.id, item_id))
        if not rows or rows[-1].recorded_at is None:
            raise Refusal("not_recorded", "Этикетка — после записи замера в карточку")
        _print_labels(uow, repository, run, rows[-1], principal.actor, now, press=True)
    return _act(factory, session_id, principal, now, action)


def _auto_record(uow, repository, row, command, item: dict, now) -> None:
    """Owner 04.12.2026: a finished measurement of an СИ goes to its card (both cards of a pair) and a new label prints
    by itself — no «Сохранить» / «Печать этикетки». The same `_record_series` as «Записать в карточку» (a file already
    on the card is kept), once — at the sweep that made the series final; then the label queue in this unit of work.
    A failed record or print never undoes the measurement: the outcome stays on the series' last row (`result.label`)."""
    run = next((r for r in _runs(row) if r["run_id"] == item.get("run_id") and r["kind"] == "instrument"), None)
    if run is None:
        return
    rows = _last_group(repository.items(row.id, run["run_id"]))
    if (not rows or rows[-1].command_id != command.id or (rows[-1].result or {}).get("label")
            or (rows[0].verdict == "border" and len(rows) < bench.REPEATS)):
        return   # this sweep judged nothing new, the series goes on (12.4), or it is recorded already
    actor = _actor(row.snapshot)
    try:
        with uow.session.begin_nested():
            _record_series(uow, repository, row, run, rows, actor, now)
    except Exception as error:   # noqa: BLE001 — the verdict stays; «Записать в карточку» by hand
        LOG.exception("VNA bench auto-record failed for command %s", command.id)
        reason = getattr(error, "message", "") or str(error) or type(error).__name__
        withdraw_instrument_labels_in(uow.session, _label_cards(run), now)   # an earlier verdict must not print later
        _store_label(repository, rows[-1], "record_failed", [], f"Замер не записан в карточку: {reason}", now)
        return
    _print_labels(uow, repository, run, rows[-1], actor, now)


def _label_cards(run) -> list[UUID]:
    return [UUID(run["instrument_id"])] + ([UUID(run["pair"]["instrument_id"])] if run.get("pair") else [])


def _print_labels(uow, repository, run, last, actor: Actor, now, *, press: bool = False) -> None:
    """The СИ's new label (a pair — both cards) into the warehouse printer queue; an off-line printer keeps the job
    until it returns («waiting»). No label agent at all or a failed print is stored on `last` (`result.label`), never
    raised: the record stands either way. Only a `press` during the print itself is refused."""
    ids = _label_cards(run)
    try:
        with uow.session.begin_nested():
            queued = queue_instrument_labels_in(uow.session, ids, 1, actor, now,
                                                today=as_utc(now).astimezone(SHOP_TZ).date(), wait_for_printer=True, press=press)
    except LabelPrinting as error:
        raise Refusal("label_printing", str(error)) from error
    except LabelAgentOffline as error:
        _store_label(repository, last, "offline", [], f"{error} — этикетка не напечатана", now)
        return
    except Exception as error:   # noqa: BLE001 — a label that cannot be drawn must not undo the record
        LOG.exception("VNA bench label print failed for run %s", run["run_id"])
        withdraw_instrument_labels_in(uow.session, ids, now)   # an earlier verdict must not print later
        _store_label(repository, last, "failed", [], f"Этикетка не напечатана: {str(error) or type(error).__name__}", now)
        return
    if queued["status"] == "waiting":
        # A second press adds no second label — the answer says so.
        already = "уже " if ((last.result or {}).get("label") or {}).get("job_ids") == queued["job_ids"] else ""
        what = (f"Этикетки {already}в очереди — напечатаются" if len(ids) > 1
                else f"Этикетка {already}в очереди — напечатается")
        _store_label(repository, last, "waiting", queued["job_ids"], f"{what}, когда принтер выйдет на связь", now)
        return
    _store_label(repository, last, "queued", queued["job_ids"], _label_text(len(ids), "queue"), now)


def _store_label(repository, last, status: str, job_ids: list, message: str, now) -> None:
    last.result = {**(last.result or {}),
                   "label": dict(status=status, job_ids=job_ids, message=message, at=as_utc(now).isoformat())}
    repository.session.flush()


def _record_series(uow, repository, row, run, items, actor_now: Actor, now):
    """The deciding series of an СИ run goes to its card as `.s2p` files (15.1); already recorded ones are kept."""
    rows = _last_group(items)
    if not rows or (rows[0].verdict == "border" and len(rows) < bench.REPEATS):
        raise Refusal("not_final", "Решение ещё не окончательное — выполните все подключения")
    card, _ = _card(uow, UUID(run["instrument_id"]))
    if run.get("pair"):
        return _record_pair(uow, repository, row, run, rows, card, actor_now, now)
    for it in rows:
        if it.recorded_file_id is not None:
            continue
        artifact = repository.artifact(it.command_id)
        raw = read_touchstone(bytes(artifact.content), artifact.file_name)
        name, content, _ = _instrument_file(uow, row, run, it, raw, dict(id=str(it.command_id)), it.created_at,
                                            it.result["temperatures"], it.result["calibration"])
        file_id = _card_file(uow, row, card, uuid4(), name, content, actor_now, now, f"vna-bench:{it.command_id}")
        repository.record_file(it, file_id, now)
    return rows


def _card_file(uow, row, card, file_id: UUID, name: str, content: bytes, actor_now: Actor, now, source: str) -> UUID:
    """One bench file on a СИ card with its audit event (15.1)."""
    actor = _actor(row.snapshot)
    file = InstrumentFile(id=file_id, instrument_id=card.id, kind=InstrumentFileKind.OTHER, file_name=name,
                          size=len(content), content=content, uploaded_at=as_utc(now), uploaded_by=actor.id,
                          uploaded_by_name=actor.name)
    uow.instrument_files.add(file)
    uow.session.flush()
    uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=card.id, event_type="production.instrument_file_uploaded",
                             actor=Actor(id=actor_now.id, name=actor_now.name, department=actor_now.department),
                             occurred_at=now,
                             details={"file_id": str(file.id), "kind": file.kind.value, "file_name": name,
                                      "size": file.size, "source": source}))
    return file.id


def _record_pair(uow, repository, row, run, rows, card, actor_now: Actor, now):
    """T6: each connection of the deciding series writes both halves in one unit of work — A's file to A's card
    (`recorded_file_id`), B's to B's card (`result.pair_file_id`), each marked with its partner's file; a half already
    written is kept (idempotent)."""
    partner, _ = _card(uow, UUID(run["pair"]["instrument_id"]))
    for it in rows:
        own, other = it.recorded_file_id, (it.result or {}).get("pair_file_id")
        if own is not None and other:
            continue
        ids = (own or uuid4(), UUID(other) if other else uuid4())
        artifact = repository.artifact(it.command_id)
        raw = read_touchstone(bytes(artifact.content), artifact.file_name)
        _, files = _pair_files(uow, row, run, it, raw, dict(id=str(it.command_id)), it.created_at,
                               it.result["temperatures"], it.result["calibration"], ids)
        if own is None:
            _card_file(uow, row, card, ids[0], files[0][0], files[0][1], actor_now, now, f"vna-bench:{it.command_id}")
            repository.record_file(it, ids[0], now)
        if not other:
            _card_file(uow, row, partner, ids[1], files[1][0], files[1][1], actor_now, now,
                       f"vna-bench:{it.command_id}:pair")
            repository.record_pair_file(it, ids[1], now)
    return rows


def record_instrument_measurement(uow, session_id: UUID, instrument_id: UUID, actor: Actor, now) -> list:
    """The СИ's last judged series of a bench session, written to its card if it is not yet (the same «Записать в
    карточку»). For a decision on that measurement (a concession) — the session may already be closed."""
    repository = VnaSessionRepository(uow.session)
    row = repository.get(session_id)
    if row.purpose != "bench":
        raise KeyError("Сеанс рабочего места ВАЦ не найден")
    repository.lock(row)
    for run in reversed(_runs(row)):
        partner = (run.get("pair") or {}).get("instrument_id")
        if run["kind"] == "instrument" and str(instrument_id) in (run["instrument_id"], partner):
            items = repository.items(row.id, run["run_id"])
            if items:
                try:
                    rows = _record_series(uow, repository, row, run, items, actor, now)
                except Refusal as refusal:
                    raise ProductionValidationError(refusal.message) from refusal
                if run["instrument_id"] == str(instrument_id):
                    return rows
                # The partner B of a pair (T6): its half's files, as `recorded_file_id` reads for the concession.
                return [SimpleNamespace(id=it.id, recorded_file_id=UUID(it.result["pair_file_id"])) for it in rows]
    raise ProductionValidationError("В этом сеансе нет замера этого СИ")


class DecisionInput(Version):
    decision: Literal["accept", "reject"]


@router.post(PREFIX + "/sessions/{session_id}/items/{item_id}/decision")
def decide(session_id: UUID, item_id: str, payload: DecisionInput, principal: Person, now: Now, factory: Factory):
    """«Принять» / «Брак» (владелец 01.12.2026): КБ «на границе» и после перемера — решает контролёр; решение — попытка
    изделия в «Замерах КСВН» с вердиктом рукой контролёра и причиной (`border_decision`). С 04.12.2026 «на границе»
    новых замеров нет (решает один замер) — остаются старые открытые серии и сборки из базы без нормы."""
    def action(uow, repository, row):
        _planar_only(row)
        _version(row, payload.version)
        run = next((r for r in _runs(row) if r["run_id"] == item_id and r["kind"] in ("assembly", "adhoc")), None)
        if run is None:
            raise KeyError("Изделие сеанса не найдено")
        rows = repository.items(row.id, item_id)
        last = rows[-1] if rows else None
        if run["kind"] == "adhoc":
            no_norm = last is not None and last.verdict == "not_judged" and bool(last.result.get("no_norm"))
            if last is None or (not no_norm and (last.verdict != "border" or len(_last_group(rows)) < ADHOC_CONNECTIONS)):
                raise Refusal("not_final", "Решение контролёра — когда и перемер «на границе»: сначала перемерьте сборку")
            if last.result.get("decision"):
                raise Refusal("stale", "Решение по этой сборке уже принято")
            accept = payload.decision == "accept"
            peak = f"КСВН {number_text(last.result['worst_vswr'], 3)} на {number_text(last.result['worst_mhz'], 0)} МГц"
            why = (f"норма КСВН не определена ({peak})" if no_norm else
                   f"перемер тоже на границе допуска ({peak}, норма {number_text(last.result['norm_vswr'], 3)})")
            last.result = {**last.result, "decision": dict(
                verdict="pass" if accept else "fail", by=principal.actor.name, at=as_utc(now).isoformat(),
                reason=f"Решение контролёра: {'принято' if accept else 'брак'} — {why}")}
            uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=row.id, event_type="production.vna_adhoc_border_decided",
                                     actor=Actor(id=principal.actor.id, name=principal.actor.name,
                                                 department=principal.actor.department), occurred_at=now,
                                     details={"run_id": item_id, "item_id": str(last.id), "decision": payload.decision}))
            uow.session.flush()
            return
        if last is None or last.verdict != "border" or last.result.get("repeat_of") is None:
            raise Refusal("not_final", "Решение контролёра — когда и перемер «на границе»: сначала перемерьте изделие")
        if _controller_decision(uow, last) is not None:
            raise Refusal("stale", "Решение по этому изделию уже принято")
        border_decision(UUID(run["task_id"]), run["product_position"], payload.decision == "accept",
                        Actor(id=principal.actor.id, name=principal.actor.name, department=principal.actor.department),
                        now, uow, expected_id=last.vswr_measurement_id)
    return _act(factory, session_id, principal, now, action)


class ConfirmInput(Version):
    # The same reason text as the ОТК session's method agreement (`vna_measurement_api.StartInput.qualification_reason`).
    reason: str = Field(default="", max_length=CONFIRMATION_REASON_MAX)


@router.post(PREFIX + "/sessions/{session_id}/items/{item_id}/confirm")
def confirm(session_id: UUID, item_id: str, payload: ConfirmInput, principal: Person, now: Now, factory: Factory):
    """«Подтвердить годность» (СТО ФРАК-002, #1151): КБ через простой переход без подтверждённых данных — «Годно» стенда
    совещательное; контролёр ОТК (право правки ОТК, как у сессии ОТК) подтверждает его с причиной — попытка изделия с
    вердиктом рукой контролёра (`confirm_pass`), запись в журнал; только тогда приёмка по замеру и паспорт."""
    def action(uow, repository, row):
        _planar_only(row)
        _version(row, payload.version)
        run = next((r for r in _runs(row) if r["run_id"] == item_id and r["kind"] in ("assembly", "adhoc")), None)
        if run is None:
            raise KeyError("Изделие сеанса не найдено")
        rows = repository.items(row.id, item_id)
        last = rows[-1] if rows else None
        if last is None or last.verdict != "pass" or not last.result.get("confirmation_required"):
            raise Refusal("not_final", "Подтверждать нечего: замер изделия не ждёт подтверждения контролёра")
        actor = Actor(id=principal.actor.id, name=principal.actor.name, department=principal.actor.department)
        if run["kind"] == "adhoc":
            # Сборка из базы — без задания и без попытки в «Замерах КСВН»: подтверждение хранится на её строке, как решение.
            if last.result.get("confirmation"):
                raise Refusal("stale", "Годность этой сборки уже подтверждена")
            text = confirmation_reason(payload.reason)
            reason = f"Подтверждение контролёра: {text} ({last.result['confirmation_required']})"
            last.result = {**last.result, "confirmation": dict(by=actor.name, at=as_utc(now).isoformat(), reason=reason)}
            uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=row.id, event_type="production.vswr_pass_confirmed",
                                     actor=actor, occurred_at=now,
                                     details={"run_id": item_id, "item_id": str(last.id), "reason": text,
                                              "held_because": last.result["confirmation_required"]}))
            uow.session.flush()
            return
        if _pass_confirmation(uow, last) is not None:
            raise Refusal("stale", "Годность этого изделия уже подтверждена")
        confirm_pass(UUID(run["task_id"]), run["product_position"], payload.reason, actor, now, uow,
                     expected_id=last.vswr_measurement_id)
    # Не только тот, кто мерил: подтверждает и администратор (как остановку чужого сеанса) — запись в журнале от его имени.
    return _act(factory, session_id, principal, now, action, admin_ok=True)


class FactoryNumberInput(Version):
    factory_number: str | None = Field(default=None, max_length=300)

    @field_validator("factory_number")
    @classmethod
    def _factory_number(cls, value: str | None) -> str | None:
        return adhoc_number(value)


@router.post(PREFIX + "/sessions/{session_id}/items/{item_id}/factory-number")
def set_factory_number(session_id: UUID, item_id: str, payload: FactoryNumberInput, principal: Person, now: Now,
                       factory: Factory):
    """«Заводской №» своей сборки после замера (владелец 17.12.2026: меряют сейчас, называют потом): указать, исправить
    или убрать — пока паспорт не выдан. Номер пишется во все строки замера сборки; в журнал — кто, когда, было → стало.
    Норма, вердикт и замер не меняются."""
    def action(uow, repository, row):
        _planar_only(row)
        _version(row, payload.version)
        run = next((r for r in _runs(row) if r["run_id"] == item_id and r["kind"] == "adhoc"), None)
        if run is None:
            raise KeyError("Сборка сеанса не найдена")
        rows = repository.items(row.id, item_id)
        if not rows:
            raise Refusal("not_measured", "Сборку ещё не измеряли — номер до замера вводится в строке «Что меряем»")
        busy = any(c.status in ("pending", "claimed") for c in _commands(uow, row)
                   if c.expected_step < len(row.steps)
                   and (row.steps[c.expected_step].get("item") or {}).get("run_id") == item_id)
        if busy:
            raise Refusal("busy", "Идёт замер этой сборки — номер можно поменять после него")
        if issued := _passport_issued(rows):
            raise Refusal("passport_issued", f"Паспорт сборки уже выдан ({issued['by']}, "
                                             f"{shop_moment(datetime.fromisoformat(issued['at'])):%d.%m.%Y %H:%M})"
                                             " — заводской № не меняется")
        old, new = _run_number(run, rows), payload.factory_number
        if old == new:
            return
        for it in rows:
            it.adhoc = {**{k: v for k, v in (it.adhoc or {}).items() if k != "factory_number"},
                        **({"factory_number": new} if new else {})}
        uow.session.flush()
        _store_same_number(uow, rows, item_id)
        uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=row.id, event_type="production.vna_adhoc_factory_number_set",
                                 actor=Actor(id=principal.actor.id, name=principal.actor.name,
                                             department=principal.actor.department), occurred_at=now,
                                 details={"run_id": item_id, "item_id": str(rows[-1].id), "assembly": run["adhoc"]["name"],
                                          "before": old, "after": new}))
        uow.session.flush()
    return _act(factory, session_id, principal, now, action, admin_ok=True)


ADHOC_VERDICT_NAMES = {"pass": "Годно", "fail": "Не годно"}


@router.get(PREFIX + "/sessions/{session_id}/items/{item_id}/passport")
def adhoc_passport(session_id: UUID, item_id: str, _principal: Person, now: Now, factory: ReadFactory):
    """«Паспорт качества» сборки из базы для просмотра — без выдачи (старые экраны открывали его так). Выдача —
    `POST` (`issue_adhoc_passport`): после неё заводской № не меняется."""
    with _refusals(), factory() as uow:
        row = uow.session.get(VnaSessionRow, session_id)
        run = next((r for r in _runs(row) if r["run_id"] == item_id and r["kind"] == "adhoc"), None) if row else None
        if run is None:
            raise KeyError("Сборка сеанса не найдена")
        body, _last, rows = _adhoc_passport(uow, row, run, now)
        # Не выдан — просмотр: лист помечен «ПРОСМОТР», номер не закрепляется.
        body["adhoc"]["preview"] = _passport_issued(rows) is None
        return body


@router.post(PREFIX + "/sessions/{session_id}/items/{item_id}/passport")
def issue_adhoc_passport(session_id: UUID, item_id: str, principal: Person, now: Now, factory: Factory):
    """«Паспорт» своей сборки — выдача (владелец 17.12.2026): первое открытие для печати записывает, кто и когда выдал
    и с каким заводским №, — дальше номер не меняется, повторная печать даёт тот же паспорт. Отказ — как у просмотра."""
    with _refusals(), factory() as uow:
        row = _owned(uow, session_id, principal, admin_ok=True)
        VnaSessionRepository(uow.session).lock(row)
        run = next((r for r in _runs(row) if r["run_id"] == item_id and r["kind"] == "adhoc"), None)
        if run is None:
            raise KeyError("Сборка сеанса не найдена")
        body, last, rows = _adhoc_passport(uow, row, run, now)
        if _passport_issued(rows) is None:
            _issue_passport(uow, row, run, body, last, principal, now)
            uow.commit()
        else:
            _keep_body(uow, rows, body)
            uow.commit()
        return body


def _keep_body(uow, rows, body: dict) -> None:
    """Паспорт, выданный до хранения тела: первое открытие или печать тем, кто вправе выдавать, сохраняет его лист."""
    holder = next((it for it in rows if (it.result or {}).get("passport")), None)
    if holder is not None and not holder.result["passport"].get("body"):
        holder.result = {**holder.result, "passport": {**holder.result["passport"], "body": _stored_body(body)}}


def _stored_body(body: dict) -> dict:
    """Тело листа для хранения в замере: всё, по чему строится паспорт, без пометок выдачи и просмотра."""
    kept = json.loads(json.dumps(body))
    kept["adhoc"] = {k: v for k, v in kept["adhoc"].items() if k not in ("issued", "preview")}
    return kept


def _issue_passport(uow, row, run, body: dict, last, principal, now) -> None:
    """Выдача паспорта своей сборки: кто, когда, номер паспорта и заводской № — в строку замера и в журнал; там же —
    полное тело листа (кривые, средство измерений, калибровка, кабель, норма затухания, итог): перепечатка — из него."""
    last.result = {**last.result, "passport": dict(
        at=as_utc(now).isoformat(), by=principal.actor.name, number=body["adhoc"]["number"],
        factory_number=body["product"]["factory_number"], body=_stored_body(body))}
    uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=row.id, event_type="production.vna_adhoc_passport_issued",
                             actor=Actor(id=principal.actor.id, name=principal.actor.name,
                                         department=principal.actor.department), occurred_at=now,
                             details={"run_id": run["run_id"], "item_id": str(last.id), "assembly": run["adhoc"]["name"],
                                      "number": body["adhoc"]["number"],
                                      "factory_number": body["product"]["factory_number"]}))
    body["adhoc"]["issued"] = dict(at=as_utc(now).isoformat(), by=principal.actor.name)
    body["adhoc"]["preview"] = False


# ---- PDF своей сборки и печать на принтер паспортов ОТК (владелец 17.12.2026: «один вид» с паспортом КБ, «напечатай») --
# Тот же построитель, что у КБ (`coax_passport_pdf`), и та же очередь документов (`document_print.enqueue_passport`), что
# у «Печать паспорта» ОТК. Просмотр до выдачи помечен «ПРОСМОТР — паспорт не выдан». Выдача и печать — разные
# транзакции: сбой печати выдачу не отменяет. Электронного паспорта (QR) нет — у своей сборки нет записи изделия.

# Тот же затвор, что у «Печать паспорта» КБ (контракт уровней доступа: `passports_print`).
AdhocPrinter = Annotated[Principal, Depends(passport_queue_principal)]
Warehouse = Annotated[Callable, Depends(warehouse_uow_factory)]


class AdhocPrintInput(StrictModel):
    idempotency_key: str = Field(min_length=8, max_length=100)
    # «Выдать и напечатать»: не выданный паспорт сначала выдаётся (своей транзакцией), затем печатается.
    issue: bool = False


def _refs_or_none(refs_factory):
    try:
        return load_coax_refs(refs_factory) if refs_factory is not None else None
    except Exception:   # noqa: BLE001 — справочники недоступны: раздел 2 — четырьмя строками, паспорт всё равно печатается
        LOG.exception("coax references for the own-assembly passport")
        return None


def _adhoc_run(row, item_id: str) -> dict:
    run = next((r for r in _runs(row) if r["run_id"] == item_id and r["kind"] == "adhoc"), None) if row else None
    if run is None:
        raise KeyError("Сборка сеанса не найдена")
    return run


def _may_issue(uow, session_id, principal) -> bool:
    """Вправе выдавать паспорт сборки этого сеанса: тот, кто его вёл, или администратор (как `POST …/passport`)."""
    try:
        _owned(uow, session_id, principal, admin_ok=True)
    except KeyError:
        return False
    return True


def _passport_file(body: dict) -> tuple[bytes, str]:
    from app.workflows.coax_passport_pdf import adhoc_factory, coax_passport_pdf, document_designation

    return coax_passport_pdf(body), f"Паспорт {document_designation(adhoc_factory(body))}.pdf"


@router.get(PREFIX + "/sessions/{session_id}/items/{item_id}/passport.pdf")
def adhoc_passport_pdf(session_id: UUID, item_id: str, _principal: Person, now: Now, factory: ReadFactory,
                       refs_factory: Refs, download: bool = False):
    """«Открыть PDF» / «Посмотреть»: паспорт своей сборки в виде паспорта КБ; не выдан — лист «ПРОСМОТР»; выдан — из
    тела, сохранённого при выдаче. GET ничего не пишет: тело паспорта, выданного до его хранения, сохраняет первая печать
    (`POST …/passport/print`) или `POST …/passport`; до того лист считается заново."""
    refs = _refs_or_none(refs_factory)
    with _refusals(), factory() as uow:
        row = uow.session.get(VnaSessionRow, session_id)
        run = _adhoc_run(row, item_id)
        body, _last, rows = _adhoc_passport(uow, row, run, now, refs)
        body["adhoc"]["preview"] = _passport_issued(rows) is None
    content, name = _passport_file(body)
    return file_response(content, name, download=download)


@router.post(PREFIX + "/sessions/{session_id}/items/{item_id}/passport/print")
def print_adhoc_passport(session_id: UUID, item_id: str, payload: AdhocPrintInput, principal: AdhocPrinter, now: Now,
                         factory: Factory, refs_factory: Refs, warehouse: Warehouse) -> dict:
    """«Выдать и напечатать» / «Напечатать» / «Напечатать ещё раз»: выданный паспорт — одним заданием на принтер
    паспортов ОТК (ключ повтора — одно задание на нажатие). Не выдан и `issue` — выдаётся (как `POST …/passport`,
    тем же правом сеанса), не выдан без `issue` — 409. Принтер не выбран — 422 очереди документов; выдача остаётся."""
    refs = _refs_or_none(refs_factory)
    with _refusals(), factory() as uow:
        row = uow.session.get(VnaSessionRow, session_id)
        if row is None:
            raise KeyError("Сеанс рабочего места ВАЦ не найден")
        # Замок сеанса — до чтения строк (ревью #1485): две вкладки не выдадут дважды и не перепишут друг друга.
        VnaSessionRepository(uow.session).lock(row)
        run = _adhoc_run(row, item_id)
        body, last, rows = _adhoc_passport(uow, row, run, now, refs)
        issued = _passport_issued(rows)
        if issued is None:
            if not payload.issue:
                raise Refusal("not_issued", "Паспорт ещё не выдан — «Выдать и напечатать»")
            _owned(uow, session_id, principal, admin_ok=True)
            _issue_passport(uow, row, run, body, last, principal, now)
        elif not issued.get("body") and _may_issue(uow, session_id, principal):
            _keep_body(uow, rows, body)
        uow.commit()
        last_id = next(it for it in rows if (it.result or {}).get("passport")).id
    content, name = _passport_file(body)
    try:
        job = document_print.enqueue_passport(warehouse, pdf=content, title=name, actor=principal.actor, now=now,
                                              key=f"adhoc-passport:{payload.idempotency_key}")
    except WarehouseValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except document_print.PrintJobClosed as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    with factory() as uow:   # последнее задание печати — у выдачи: окно покажет принтер и состояние, «ещё раз»
        item = uow.session.get(VnaBenchItemRow, last_id)
        passport = dict(item.result.get("passport") or {})
        passport["printed"] = dict(at=as_utc(now).isoformat(), by=principal.actor.name, job_id=job["id"],
                                   printer=job["printer"])
        item.result = {**item.result, "passport": passport}
        uow.commit()
    return {"job": job}


@router.get(PREFIX + "/sessions/{session_id}/items/{item_id}/passport/print")
def adhoc_passport_print_state(session_id: UUID, item_id: str, _principal: Person, now: Now, factory: ReadFactory,
                               request: Request) -> dict:
    """Последнее задание печати паспорта своей сборки: принтер и состояние; не печатался — `{"job": null}`."""
    with _refusals(), factory() as uow:
        row = uow.session.get(VnaSessionRow, session_id)
        run = _adhoc_run(row, item_id)
        issued = _passport_issued(VnaSessionRepository(uow.session).items(row.id, run["run_id"])) or {}
    printed = issued.get("printed")
    warehouse = getattr(request.app.state, "warehouse_uow_factory", None)
    if not printed or not callable(warehouse):   # склад не настроен — заданий печати не видно, это не ошибка
        return {"job": None, "printer": (printed or {}).get("printer")}
    try:
        return {"job": document_print.job(warehouse(), UUID(printed["job_id"]), now), "printer": printed.get("printer")}
    except KeyError:
        return {"job": None, "printer": printed.get("printer")}


def _adhoc_loss(desc: dict, data: TwoPort, top_mhz: float) -> tuple[float | None, float | None]:
    """(пик затухания S21/S12 сборки на полосе замера, дБ; норма затухания `assembly_loss_norm` на верхней частоте полосы
    плана — та же точка, что у листа паспорта, дБ — None: не определена); без трасс — (None, норма)."""
    found = assembly_loss_norm(desc["norm"], top_mhz)
    limit = float(found["lossMaxDb"]) if found.get("status") == STATUS_OK and found.get("lossMaxDb") is not None else None
    losses = [-20 * math.log10(abs(g)) for g in (*data.s21, *data.s12) if abs(g) > 0]
    return (max(losses) if losses else None), limit


def _adhoc_loss_over(desc: dict, data: TwoPort, top_mhz: float) -> str:
    """«затухание 21,3 дБ выше нормы 19,8 дБ» — когда затухание выше своей нормы; иначе (и без нормы) ""."""
    worst, limit = _adhoc_loss(desc, data, top_mhz)
    if worst is None or limit is None or worst <= limit + 1e-9:
        return ""
    return f"затухание {number_text(worst, 1)} дБ выше нормы {number_text(limit, 1)} дБ"


class LossAboveNorm(Exception):
    """Затухание своей сборки выше нормы: итог — худшее из КСВН и затухания, паспорта нет."""


def _adhoc_traces(uow, row, run, worst, check_loss: bool = True) -> tuple[list[dict], int | None]:
    """The worst sweep as the passport draws it (`coax_passport_pdf`): КСВН S11 / S22 and |S21| / |S12| on the measured
    band, with the corrected adapters removed exactly as the verdict did. `check_loss` (an assembly not issued yet):
    the file or an adapter file unreadable is a refusal (ревью #1485: иначе правило затухания молча пропускалось), loss
    above its norm — `LossAboveNorm`; an issued one without a stored body — no charts."""
    try:
        artifact = VnaSessionRepository(uow.session).artifact(worst.command_id)
        data = read_touchstone(bytes(artifact.content), artifact.file_name)
        top = run["plan"]["band_mhz"][1] * 1e6
        data = _remove_adapters(uow, run["adhoc"].get("adapters") or [], select_band(data, top), top)
    except JUDGE_ERRORS as error:
        if check_loss:
            raise Refusal("unreadable", f"Паспорт не выдаётся: замер не прочитать — {error}") from error
        return [], None
    if check_loss and (over := _adhoc_loss_over(run["adhoc"], data, run["plan"]["band_mhz"][1])):
        raise LossAboveNorm(over)
    mhz = [f / 1e6 for f in data.frequencies]

    def trace(name, quantity, values):
        return dict(name=name, quantity=quantity, points=len(mhz),
                    trace=[dict(mhz=m, value=v) for m, v in zip(mhz, values)])
    return [trace("S11", "vswr", [min(vswr(g), 1000.0) for g in data.s11]),
            trace("S22", "vswr", [min(vswr(g), 1000.0) for g in data.s22]),
            trace("S21", "magnitude", [abs(g) for g in data.s21]),
            trace("S12", "magnitude", [abs(g) for g in data.s12])], len(mhz)


def _adhoc_calibration(uow, row, measured=None) -> dict | None:
    """The ACM calibration of the measurement for «Средство измерений»: kit, its serial and the day of the calibration
    the measurement was judged under (`result.calibration.calibrated_at`), never the session's later one."""
    acm = row.snapshot.get("acm") or {}
    card = None
    try:
        card = uow.instruments.get(UUID(str(acm.get("id")))) if acm.get("id") else None
    except ValueError:
        card = None
    if card is None and not acm.get("serial"):
        return None
    return dict(kit=(card.name if card is not None else "") or "АКМ",
                serial_number=acm.get("serial") or (card.serial_number if card is not None else None),
                date=_calibration_day(row, measured))


def _calibration_day(row, measured) -> str | None:
    stamp = ((measured.result or {}).get("calibration") or {}).get("calibrated_at") if measured is not None else None
    when = datetime.fromisoformat(stamp) if stamp else row.calibrated_at
    return as_utc(when).astimezone(SHOP_TZ).date().isoformat() if when else None


def _adhoc_certificate_rows(desc: dict, length_m: float, refs) -> dict:
    """Section 2 from the cable card, as a КБ passport has it (`coax_passport_form`): connectors, length, cable with its
    construction and maker data; no references — the four plain rows."""
    from app.workflows.coax_passport_form import (climatic_rows, cable_row, electrical_rows, mechanical_rows,
                                                  parameter_rows)
    from app.modules.references.coax_vswr import cable_standard

    ends = [dict(side="A", article=desc["connector_a"]), dict(side="B", article=desc["connector_b"])]
    if refs is None:
        return dict(parameters=parameter_rows(None, ends, length_m, desc["cable"], "", None, {}), mechanical=[],
                    climatic=[], electrical=[])
    _rows, cards, wires = refs
    card = cable_card(cards, desc["cable"])
    wire = cable_row(wires, card, desc["cable"])
    standard = cable_standard(wires, desc["cable"])
    band_to = (desc.get("band_mhz") or [None, None])[1]
    return dict(parameters=parameter_rows(None, ends, length_m, desc["cable"], standard, card, wire),
                mechanical=mechanical_rows(card), climatic=climatic_rows(card, wire),
                electrical=electrical_rows(card, wire, band_to))


def _passport_dates(issued: dict | None, measured_at: datetime, item_id: UUID) -> tuple[str, str, date]:
    """Номер, момент решения и дата паспорта своей сборки — по дате замера. Паспорт, выданный по этому же замеру до
    хранения тела, строится заново: его номер и дата остаются выданными — замер около полуночи после смены пояса цеха
    приходится на другой день, а бумага уже у заказчика."""
    suffix = f"-{item_id.hex[:6].upper()}"
    number, day = f"{measured_at:%d.%m.%Y}{suffix}", measured_at.date()
    kept = str((issued or {}).get("number") or "")
    if kept != number and kept.endswith(suffix):
        try:
            day = datetime.strptime(kept.removesuffix(suffix), "%d.%m.%Y").date()
        except ValueError:
            return number, measured_at.isoformat(), measured_at.date()
        return kept, day.isoformat(), day
    return number, measured_at.isoformat(), day


def _adhoc_passport(uow, row, run, now, refs=None):
    """«Паспорт качества» сборки из базы — в форме паспорта КБ (`CableAssemblyPassport`, coaxPassportPrint.ts): номер
    «<дата>-<короткий id>», заводской № — тот, что дал человек (нет — прочерк), номера заказа нет (задания нет); только
    после окончательного решения. Возвращает и решающую строку замера, и все строки сборки (для выдачи)."""
    rows = VnaSessionRepository(uow.session).items(row.id, run["run_id"])
    group = _last_group(rows)
    if not group:
        raise Refusal("not_final", "Сборку ещё не измеряли")
    last = group[-1]
    issued = _passport_issued(rows)
    if issued and issued.get("body"):
        # Выданный паспорт не «плывёт» (ревью #1485): лист — из тела, сохранённого при выдаче, без пересчёта.
        body = json.loads(json.dumps(issued["body"]))
        body["adhoc"].update(issued=dict(at=issued["at"], by=issued["by"]), preview=False)
        return body, next(it for it in rows if (it.result or {}).get("passport")), rows
    decision = _adhoc_decision(last)
    verdict = decision.verdict if decision else last.verdict
    if verdict not in ADHOC_VERDICT_NAMES:
        raise Refusal("not_final", "Паспорт — после окончательного решения по сборке")
    if verdict != "pass":   # владелец: паспорта нет без годного замера или решения контролёра «годно»
        raise Refusal("not_passed", "Паспорт выдаётся только годной сборке")
    confirmation = last.result.get("confirmation")
    if not decision and last.result.get("confirmation_required") and not confirmation:
        raise Refusal("not_final", "Паспорт — после подтверждения контролёра: "
                                   + last.result["confirmation_required"])
    worst = max(group, key=lambda it: it.result["worst_vswr"])
    desc, measured_at = run["adhoc"], as_utc(last.created_at).astimezone(SHOP_TZ)
    passport_number, decided_at, issued_day = _passport_dates(issued, measured_at, last.id)
    norm = {**_norm_result(desc["norm"]), "basis": ADHOC_BASIS}
    if norm["vswr_max"] is None:   # no number — never «не более» with nothing after it
        norm = {**norm, "status": "undefined", "reason": norm["reason"] or "норма КСВН не определена"}
    ends = [dict(side=end["side"], article=end["article"], vswr_text=end["vswrText"], vswr=end["vswr"],
                 max_ghz=end["maxGhz"]) for end in desc["norm"]["ends"]]
    inspector = dict(id=row.snapshot["operator"]["id"], name=row.snapshot["operator"]["name"])
    # Подтверждение контролёра — внутренняя запись ОТК, на лист не идёт (как у КБ); решение контролёра — идёт.
    reason = decision.verdict_reason if decision else ""
    measurement = dict(id=str(worst.id), serial_number="", attempt=len(group), band_mhz=desc.get("band_mhz") or run["plan"]["band_mhz"],
                       max_vswr=worst.result["worst_vswr"], max_vswr_mhz=worst.result["worst_mhz"], norm=desc["norm"],
                       norm_vswr_max=desc["norm"]["vswrMax"], verdict=verdict, verdict_name=ADHOC_VERDICT_NAMES[verdict],
                       verdict_manual=decision is not None, verdict_reason=reason,
                       # СТО ФРАК-002-2026 изм. 1 к ред. 3, 12.4.3: разброс серии (первое подключение и перемер) — в паспорт.
                       vswr_spread=vswr_spread(it.result["worst_vswr"] for it in group))
    cable = desc["norm"].get("cable") or {}
    length_m = round(desc["length_mm"] / 1000, 4)
    rows_ = _adhoc_certificate_rows(desc, length_m, refs)
    # U ВАЦ, по которой решено (СТО 13.3: пик ≤ норма + U): паспорт пишет её рядом с пиком выше нормы (17.12.2026).
    allowance = worst.result.get("vswr_uncertainty", worst.result.get("uncertainty"))
    measurement["decision"] = {"uncertainty": allowance}
    if issued is None:
        try:
            measurement["traces"], points = _adhoc_traces(uow, row, run, worst)
        except LossAboveNorm as over:
            raise Refusal("not_passed", f"Паспорт не выдаётся: {over}") from over
    else:   # выданный до сохранения тела — открывается как был, без отказов
        measurement["traces"], points = _adhoc_traces(uow, row, run, worst, check_loss=False)
    if points:
        measurement["points"] = points
    found_loss = assembly_loss_norm(desc["norm"], float(run["plan"]["band_mhz"][1]))
    loss_norm = dict(status=found_loss["status"], reason=found_loss["reason"], loss_max_db=found_loss["lossMaxDb"],
                     top_mhz=found_loss.get("topMhz"))
    norm["loss"] = loss_norm
    number = issued.get("factory_number") if issued else _run_number(run, rows)
    return dict(
        product=dict(task_number="", project="", item="", name=desc["name"], serial_number=None, position=0,
                     factory_number=number, cable=dict(name=desc["cable"], loss_db_m=cable.get("lossDbM"), standard=None),
                     length_m=length_m, ends=ends),
        etk=dict(techcard_id=None, item_index="", product_name=desc["name"], revision=None),
        norm=norm,
        checks=[dict(kind="vswr", title="КСВН по ВАЦ", verdict=verdict, verdict_name=ADHOC_VERDICT_NAMES[verdict],
                     vswr_verdict=verdict, measurement=measurement,
                     instrument=_instrument_result(uow.instruments.get(row.instrument_id)),
                     calibration=_adhoc_calibration(uow, row, worst), power_dbm=_profile(row).power_dbm,
                     attempts=len(group), inspector=inspector, inspected_at=decided_at)],
        verdict=verdict, inspector=inspector, inspected_at=decided_at,
        # Дата паспорта — дата замера (как у КБ): перепечатка выданного даёт тот же лист.
        certificate=dict(issued_on=issued_day.isoformat(), made_on=None, made_on_source=None, customer=None,
                         order_number="", quantity=1, **rows_),
        # Сборка без задания: номер паспорта — дата замера и короткий номер записи; заводской № — данный человеком.
        adhoc=dict(number=passport_number,
                   # Ручная цепочка: переходы без поправки (их отражение вошло в результат) и кто задал цепочку.
                   note=_uncorrected_note((last.adhoc or desc).get("adapters")),
                   chain_set_by=(last.adhoc or desc).get("chain_set_by"),
                   issued=dict(at=issued["at"], by=issued["by"]) if issued else None, preview=False),
    ), last, rows


# ---- ad-hoc assembly: a cable assembly put together from the references, without a task (owner 01.12.2026) ----------
# The norm is the generator's (`vswr_norm`, variant (б)): the smallest over the band of Γ1 + Γкаб + Γ2 through the cable
# loss, the band — from 1 MHz to the lowest «Частота до» of the connectors and the cable. Recording such a measurement needs its own bench item kind.

class AdhocInput(StrictModel):
    connector_a: str = Field(min_length=1, max_length=120)
    connector_b: str = Field(min_length=1, max_length=120)
    cable: str = Field(min_length=1, max_length=120)
    length_mm: float = Field(gt=0, le=1_000_000)


def _coax_refs(refs_factory):
    if refs_factory is None:
        raise Refusal("no_refs", "Справочники разъёмов и кабелей недоступны")
    return load_coax_refs(refs_factory)


def _field(fields, *names) -> str:
    return next((str(fields.get(name) or "").strip() for name in names if str(fields.get(name) or "").strip()), "")


ADHOC_BASIS = ("по комплектующим: КСВ разъёмов БД.КОАКС, затухание и возвратные потери кабеля "
               "(правило генератора ЭТК)")


def _adhoc_description(target, refs) -> dict:
    """What an ad-hoc item is: its connectors, cable and length as picked, and the norm by the generator's rule."""
    if not (target.connector_a.strip() and target.connector_b.strip() and target.cable.strip()) or target.length_mm is None:
        raise ValueError("Укажите разъём стороны А, разъём стороны Б, кабель и длину сборки")
    if refs is None:
        raise Refusal("no_refs", "Справочники разъёмов и кабелей недоступны")
    rows, cards, wires = refs()
    a, b, cable = target.connector_a.strip(), target.connector_b.strip(), target.cable.strip()
    norm = vswr_norm([("A", a), ("B", b)], rows, cable_card(cards, cable), cable, target.length_mm, wires)
    length = number_text(target.length_mm, 1)
    return dict(connector_a=a, connector_b=b, cable=cable, length_mm=float(target.length_mm), norm=norm,
                name=f"Сборка {a} – {b}, {cable}, {length} мм")


@router.get(PREFIX + "/adhoc/choices")
def adhoc_choices(_principal: Person, refs_factory: Refs):
    """БД.КОАКС connectors (article, name, КСВ, «Частота до», the cables they are made for) and the coax cables of the
    references — what «Собрать сборку из базы» picks from."""
    with _refusals():
        rows, cards, _wires = _coax_refs(refs_factory)
        connectors: dict[str, dict] = {}
        cables: set[str] = {card.name for card in cards if card.name}
        for fields in rows:
            article = _field(fields, "coaxArticle", "Артикул")
            if not article:
                continue
            wire = _field(fields, "coaxWire", "Провод")
            entry = connectors.setdefault(article.casefold(), dict(article=article, name=_field(fields, "Наименование"),
                                                                   series=_field(fields, "coaxType", "Тип/Серия", "Серия"),
                                                                   maker=_field(fields, "coaxMfr", "Производитель"),
                                                                   wires=[]))
            if not entry["name"]:
                entry["name"] = _field(fields, "Наименование")
            if wire and wire not in entry["wires"]:
                entry["wires"].append(wire)
            if wire:
                cables.add(wire)
        result = []
        for entry in connectors.values():
            text, value, max_ghz = connector_cells(rows, entry["article"])
            # Owner 02.12.2026: the picker goes series → article with clear columns (вилка/розетка, прямой/угловой, на
            # кабель/на панель, изготовитель, под какой кабель); the cable types the connector is made for put the
            # connectors fitting the chosen cable first. «Общий стандарт» — the series' generic card, no maker.
            kinds = sorted({cable_type_name(cards, wire) for wire in entry["wires"]}, key=str.casefold)
            result.append({**entry, **connector_kind(entry["series"]), "wires": sorted(entry["wires"]),
                           "cable_types": kinds, "generic": entry["maker"] == GENERIC_MAKER,
                           "vswr_text": text, "vswr": value, "max_ghz": max_ghz})
        unify_series(result)   # «FAKRA» и «Fakra» — одна серия в списке
        result.sort(key=lambda entry: entry["article"].casefold())
        # Maker cards first in the picker (owner 02.12.2026: «RG-58 C/U, Baltic Signal BS1889» — the cable the shop buys).
        makers = sorted((card.name for card in cards if card.name and card.is_maker_card), key=str.casefold)
        return {"connectors": result, "cables": sorted(cables, key=str.casefold), "maker_cables": makers,
                "cable_types": cable_types(cards, cables)}


@router.post(PREFIX + "/adhoc/norm")
def adhoc_norm(payload: AdhocInput, _principal: Person, refs_factory: Refs):
    """The norm of the chosen assembly by the generator's rule — {status, reason, vswrMax, bandMhz, s21Db, lengthM,
    cable, ends}; an undefined norm says why (never a default)."""
    with _refusals():
        rows, cards, wires = _coax_refs(refs_factory)
        card = cable_card(cards, payload.cable)
        return vswr_norm([("A", payload.connector_a), ("B", payload.connector_b)], rows, card, payload.cable,
                         payload.length_mm, wires)


# ---- checks ----------------------------------------------------------------------------------------------------------

def _one(uow, rows, what):
    if len(rows) != 1:
        raise Refusal("station_setup", f"{what}: укажите карточку (найдено {len(rows)})")
    return rows[0]


# ---- receipts: judged on the server in the agent's result request ----------------------------------------------------

class UnreadSweep(VnaDataError):
    """The file of a sweep that cannot be read: it says nothing about what is on the cables."""


def complete_command(uow, row, command_id, payload, now):
    """The bench branch of POST /api/stock/vna/commands/{id}/result: store the receipt, judge it, continue — one UoW."""
    repository = VnaSessionRepository(uow.session)
    if row.snapshot.get("source") == "arinst":
        return _complete_arinst(uow, repository, row, command_id, payload, now)
    command = repository.complete(row, command_id, payload.expected_version, payload.expected_step, payload.result,
                                  payload.error, now, backup_saved=payload.backup_saved, advance=False)
    if command is None:
        _after_failure(repository, row, now)
        return
    if command.op == "release":
        if (row.steps[row.step].get("item") or {}).get("unrestored"):
            repository.abandon(row, now)
        else:
            repository.finish(row, now)
        return
    item, unread = row.steps[row.step].get("item") or {}, False
    try:
        with uow.session.begin_nested():
            decision = _judge(uow, repository, row, command, item, now)
    except JUDGE_ERRORS as error:
        message = str(error.args[0]) if isinstance(error, KeyError) and error.args else str(error)
        uncalibrated = bench.UNCALIBRATED if item.get("kind") in ("calibration", "load") else {}
        decision = dict(tail=[], error=message or "Замер не принят", **uncalibrated)
        unread = isinstance(error, UnreadSweep)
        if command.op == "capture":
            _refused(uow, row, command, item, decision["error"], now)
    if command.op == "capture":
        if note := _capture_matings(uow, row, command, item, now):
            decision["error"] = "; ".join(filter(None, (decision.get("error"), note)))
        elif item.get("mounted") is not None:
            decision["snapshot"] = _still_mounted(decision.get("snapshot") or row.snapshot, item)
        if unread and "calibrated_at" not in decision and not _is_over(row, _Lost(_connection_key(row, command, item), True, item)):
            # The file came broken: nothing is wrong between the cables, it stays there. Any other refusal is about what was
            # measured — «Пару нельзя разделить… Пересоберите пару», «Неустойчивое исключение оснастки» — and it is re-screwed.
            broken = _Lost(_connection_key(row, command, item), True, item)
            decision["snapshot"] = _with_pending(decision.get("snapshot") or row.snapshot, broken)
    elif command.op == "device_status" and decision.get("tail") == []:
        # The reading before a sweep refused and the sweep is dropped — also the reading of a «Повторить», whose own item is none.
        _count_at_the_end(uow, row, now)
    if row.calibration_check_id is not None and decision.get("calibration_check_id", row.calibration_check_id) != row.calibration_check_id:
        from .vna_bench_checks import tell_what_ends   # the checks import this module
        tell_what_ends(uow, repository, row, now)
    repository.proceed(row, now, **decision)


def _after_failure(repository, row, now) -> None:
    """A command failed with a known answer of the agent (`vna_failures.follow_up`): a refused calibration step leaves the
    session open for another try; an item whose screen S2VNA refused goes on with a plain one. Everything else waits for
    the operator — «Повторить» or any other action; nothing here ever stops the session."""
    failed = bench.failed_command(row)
    step = row.steps[row.step] if row.step < len(row.steps) else {}
    if failed is None or step.get("op") != failed.op:
        return
    item, tail = step.get("item") or {}, row.steps[row.step + 1:]
    error = failed.result.get("error")
    what = failures.follow_up(failed.op, error, reissued=failures.REISSUES, calibration=item.get("kind") == "calibration",
                              sweeps=item.get("kind") in SWEPT_ON_SCREEN and not item.get("plain_screen"))
    if what == failures.LEAVE:
        repository.leave(row, now, error=failures.reason(error))
    elif what == failures.PLAIN_SCREEN:
        repository.leave(row, now, instead=bench.on_plain_screen(_profile(row), step, tail))


def _judge(uow, repository, row, command, item, now) -> dict:
    op, result = command.op, command.result
    if op == "begin_calibration":
        return dict(**bench.UNCALIBRATED)
    if op == "acm_calibrate":
        # Refuse before anything is written: record_batch also queues audit events that a savepoint rollback would
        # not take back, so a refused calibration must not reach it.
        if row.snapshot["profile_kind"] == "characterization" and result.get("module_min_hz", 0) > _profile(row).start_hz:
            raise ProductionValidationError(f"АКМ калибрует от {result['module_min_hz'] / 1e6:g} МГц — сетка характеристики "
                                            f"начинается с {_profile(row).start_hz / 1e6:g} МГц")
        acm, cables = row.snapshot["acm"], row.snapshot["cables"]
        entries = [dict(instrument_id=acm["id"], end=end, delta=1, kind="calibration") for end in ("A", "B")]
        entries += [dict(**_plane_end(c), delta=1, kind="calibration") for c in cables]
        _matings(uow, f"vna-calibration-{command.id}", entries, row, now)
        return {}
    if op == "acm_confidence":
        return _confidence(uow, row, command, now)   # an old session's step (before 26.11.2026)
    if op == "device_status" and item.get("kind") == "calibration":
        return _calibrated(uow, repository, row, command, now)
    if op == "device_status" and item.get("kind") == "retry_check":
        # «Повторить»: the calibration is still active (time, «Кор», VNA temperature) — the lost step runs again.
        # Otherwise it is gone, as before any item: the session stays open and waits for a new one.
        refusal = (bench.calibration_refusal(row.calibrated_at, now)
                   or bench.device_refusal(result, row.snapshot["acm"]["serial"], _profile(row).traces)
                   or bench.temperature_refusal(row.calibration_temps, result["temperatures"], require_acm=False))
        return dict(tail=[], error=refusal, **bench.UNCALIBRATED) if refusal else {}
    if op == "device_status":
        refusal = (bench.device_refusal(result, row.snapshot["acm"]["serial"], _profile(row).traces)
                   or bench.temperature_refusal(row.calibration_temps, result["temperatures"], require_acm=False))
        return dict(tail=[], error=refusal, **bench.UNCALIBRATED) if refusal else {}
    from .vna_bench_checks import _control, _flex, _kit, kit_read   # the checks import this module
    if op == "read_kit":
        return kit_read(uow, row, item, result)
    if op != "capture":
        return {}
    artifact = repository.artifact(command.id)
    try:
        data = read_touchstone(bytes(artifact.content), artifact.file_name)
    except VnaDataError as error:
        raise UnreadSweep(str(error)) from error
    temperatures = result["temperatures"]
    kind = item["kind"]
    if kind == "load":
        return _load(uow, repository, row, command, artifact, item, data, now)
    refusal = (bench.calibration_refusal(row.calibrated_at, now)
               or bench.temperature_refusal(row.calibration_temps, temperatures, require_acm=False))
    if refusal:
        _refused(uow, row, command, item, refusal, now)
        return dict(tail=[], error=refusal, **bench.UNCALIBRATED)
    if kind in MEASURING:
        return _record_item(uow, repository, row, command, artifact, item, data, now)
    return {"flex": _flex, "control_standard": _control, "kit_standards": _kit}[kind](
        uow, repository, row, command, artifact, item, data, now)


def _record_item(uow, repository, row, command, artifact, item, data, now) -> dict:
    """The one way a measurement of an item gets into ERP: its row, the record of a КБ, the piece of a kit, the file on the card of a СИ.
    Every door ends here — «Измерить», the next connection, «Повторить», an answer that was on its way already — so it is asked here,
    under the lock of the session, what may stand between the cables (`on_the_cables`). The doors ask it as well, to say so before
    the sweep. Of a sweep that may be of the piece of a check nothing is recorded: the file stays with its command, why — in the audit."""
    from .vna_bench_checks import on_the_cables   # the checks import this module
    if (found := on_the_cables(uow, row)) is not None:
        _refused(uow, row, command, item, found.dropped, now)
        return dict(tail=[], error=found.dropped)
    outcome = {"instrument": _instrument, "assembly": _assembly, "adhoc": _adhoc, "kit_characterization": _kit_capture}[item["kind"]](
        uow, repository, row, command, artifact, item, data, now)
    if item["kind"] == "adhoc":   # заводской № своей сборки: повтор у других замеров — один раз, при записи
        rows = repository.items(row.id, item["run_id"])
        if rows and rows[-1].command_id == command.id:
            _store_same_number(uow, rows, item["run_id"])
    _journal_remeasure(uow, repository, row, item, now)   # 12.4.1: only once the result is stored
    if item["kind"] == "instrument":
        _auto_record(uow, repository, row, command, item, now)
    return outcome


def _calibration_ref(row) -> dict:
    """The calibration a sweep was judged under — kept with the row: the card file and a repeat series use this one,
    never whatever calibration the session holds later."""
    check = object_session(row).get(VnaCheckRow, row.calibration_check_id) if row.calibration_check_id else None
    return dict(check_id=str(row.calibration_check_id) if row.calibration_check_id else None,
                calibrated_at=as_utc(row.calibrated_at).isoformat() if row.calibrated_at else None,
                # «not_required»: the owner dropped LOAD after the ACM (26.11.2026); older calibrations passed it.
                load_check="pass" if check is None or check.load_p1_vswr is not None else "not_required")


def _add(repository, row, command, artifact_id, item, verdict, result, now, **values):
    if item["kind"] != "load":
        result = {**result, "calibration": _calibration_ref(row)}
    if command.op == "capture":
        # Only the adapter files are read (uow.session): `_add` has the session of the row, not the unit of work. The
        # cross-check never stands in the way of recording ERP's own verdict (review #1112).
        try:
            check = _instrument_check(SimpleNamespace(session=object_session(row)), repository, row, command)
        except Exception as error:   # noqa: BLE001 — anything: the verdict is recorded regardless
            LOG.exception("VNA cross-check failed for command %s", command.id)
            check = dict(status="error", line=f"Сверка с поправкой ВАЦ не выполнена: {type(error).__name__}")
        if check:
            result = {**result, "instrument_check": check}
    return repository.add_item(row, command, artifact_id, item, verdict, result, now, **values)


def _same_calibration(rows) -> list:
    """The rows of a series made under the calibration of its latest row."""
    if not rows:
        return []
    check = rows[-1].result.get("calibration", {}).get("check_id")
    return [r for r in rows if r.result.get("calibration", {}).get("check_id") == check]


def _open_series(rows, current_check, complete: bool) -> list:
    """A finished series stays as it is; an unfinished one continues only under the current calibration — after a
    recalibration it starts again (СТО п. 11.5, 12.4: the connections of one decision share one calibration)."""
    series = _same_calibration(rows)
    if complete or not series:
        return series
    check = series[-1].result.get("calibration", {}).get("check_id")
    return series if current_check is not None and check == str(current_check) else []


def _capture_entries(row, item, stand: dict[str, bool] | None = None) -> tuple[str, list[dict]]:
    """Every physical mating of a sweep (10.7), judged or refused: the connector was mated either way. `stand` — how the declared
    links with two like ends stand (`vna_stand_api.declared_orientation`): the plan of a КБ or an own assembly cannot tell."""
    cables = row.snapshot["cables"]
    kind, target = item["kind"], item.get("target")

    def cable(index, mating="measurement"):
        return dict(**_plane_end(cables[index]), delta=1, kind=mating)

    def card(instrument_id, *ends):
        return [dict(instrument_id=instrument_id, end=end, delta=1, kind="measurement") for end in ends]
    if kind == "load":
        return "calibration", [cable(0 if target == "port1" else 1, "calibration")]
    if kind == "instrument":
        return "measurement", _instrument_matings(row, item)
    if kind == "assembly":
        return "measurement", _assembly_matings(row, item, cable, stand)
    if kind == "adhoc":
        # Переход стенда стыкуется с кабелем и с изделием на каждой развёртке — его сочленения тоже считаются (10.7, 15.3).
        entries = [cable(0), cable(1)]
        for adapter in _as_declared((item.get("adhoc") or {}).get("adapters"), stand):
            # Как у оснастки СИ (10.7): сторона к изделию — каждое подключение, сторона на кабеле — раз на изделие.
            inner = "B" if (adapter["side"] == "left") != bool(adapter["reversed"]) else "A"
            entries.append(dict(instrument_id=adapter["instrument_id"], end=inner, delta=1, kind="measurement"))
            if item.get("connection_no") == 1:
                entries.append(dict(instrument_id=adapter["instrument_id"], end="A" if inner == "B" else "B", delta=1,
                                    kind="measurement"))
        return "measurement", entries
    if kind == "control_standard":
        return "measurement", card(item["instrument_id"], "A", "B") + [cable(0), cable(1)]
    if kind == "flex":
        if target in ("port1", "port2"):
            return "measurement", [cable(0 if target == "port1" else 1)]
        return "measurement", [cable(0), cable(1)] if target == "thru" else []   # the bent thru stays connected
    if kind == "kit_characterization":
        # Decided when the capture was requested (_kit_connections): only the connections that capture made.
        return "measurement", [dict(instrument_id=m["instrument_id"], end=m["end"], delta=1, kind="measurement")
                               for m in item.get("matings", [])]
    if kind == "kit_standards":
        if target == "thru":
            return "measurement", card(item["instrument_id"], "A", "B") + [cable(0), cable(1)]
        return "measurement", card(item["instrument_id"], "A") + [cable(0 if target == "port1" else 1)]
    return "measurement", []


def _through(assembly: dict, side: str, port: int, permanent: str | None = None) -> str:
    """«порту 1» or «порту 1 через переход СИ.020 (поправку вносит ERP)» — the connection hint of a КБ (12.5)."""
    chain = [a for a in sorted(assembly.get("adapters") or (), key=lambda a: a["order"]) if a["side"] == side]
    where = f"{permanent} на порту {port}" if permanent else f"порту {port}"   # permanent port adapter, owner 03.12.2026
    if not chain:
        return where
    parts = [a["inventory_number"] + (" — поправку вносит ERP" if a.get("correction", True)
                                      else f" — {_adapter_note(a)}") for a in chain]
    return f"{where} через {'переход' if len(chain) == 1 else 'переходы'} {'; '.join(parts)}"


def _as_declared(adapters, stand: dict[str, bool] | None) -> list[dict]:
    return [{**a, "reversed": (stand or {}).get(str(a["instrument_id"]), a["reversed"])} for a in adapters or ()]


def _assembly_matings(row, item, cable, stand: dict[str, bool] | None = None) -> list[dict]:
    """A КБ sweep (10.7): straight on the cable ends both mate each time; through stand adapters the КБ mates the
    adapter's outer end each time, and the cable–adapter joints are counted with the first connection of the item
    (the adapters stay on the cables — a margin, never a shortfall)."""
    adapters = _as_declared(_run_assembly(row, item).get("adapters"), stand)
    entries = []
    for index, side in enumerate(("left", "right")):
        chain = sorted((a for a in adapters if a["side"] == side), key=lambda a: a["order"])
        if not chain:
            entries.append(cable(index))
            continue

        def outer(adapter):   # the end toward the КБ: side 2 for a left adapter as measured, side 1 for a right one
            return ("B" if not adapter["reversed"] else "A") if side == "left" else ("A" if not adapter["reversed"] else "B")
        entries.append(dict(instrument_id=chain[-1]["instrument_id"], end=outer(chain[-1]), delta=1, kind="measurement"))
        if item.get("connection_no") == 1:
            entries.append(cable(index))
            for number, adapter in enumerate(chain):
                inner = "A" if outer(adapter) == "B" else "B"
                entries.append(dict(instrument_id=adapter["instrument_id"], end=inner, delta=1, kind="measurement"))
                if number:
                    previous = chain[number - 1]
                    entries.append(dict(instrument_id=previous["instrument_id"], end=outer(previous), delta=1,
                                        kind="measurement"))
    return entries


def _connection_key(row, command, item) -> str:
    return row.steps[command.expected_step].get("connection") or (
        item["run_id"] if item.get("kind") == "kit_characterization" else str(command.id))


def _capture_matings(uow, row, command, item, now) -> str:
    """The matings of a finished sweep, judged or refused, under the key of its connection (`_lost_connection`)."""
    kind, entries = _capture_entries(row, item, stand_api.declared_orientation(uow, row.snapshot))
    try:
        _count(uow, f"vna-{kind}-{_connection_key(row, command, item)}", entries, row, now)
    except JUDGE_ERRORS as error:
        return f"Сочленения не записаны: {error}"
    return ""


def _refused(uow, row, command, item, reason, now):
    """A refused sweep holds no connection number and decides nothing: it goes to the audit journal only, and the
    operator takes the same connection again."""
    uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=row.id, event_type="production.vna_bench_capture_refused",
                             actor=_actor(row.snapshot), occurred_at=now,
                             details={"command_id": str(command.id), "run_id": item.get("run_id"), "kind": item.get("kind"),
                                      "target": item.get("target"), "connection_no": item.get("connection_no"),
                                      "reason": reason}))


def _matings(uow, source, entries, row, now):
    """Only the sides a card has (a load or a one-port item has no side B) — as the bench program did."""
    kept = [e for e in entries if e["end"] in end_names(RfRepository(uow.session).get(UUID(e["instrument_id"])))]
    if kept:
        record_batch(uow, source, kept, _actor(row.snapshot), now)


def _profile_text(row) -> str:
    p = _profile(row)
    kind = {"adapter": "ОТК — переход", "characterization": "Характеристика мер"}.get(row.snapshot["profile_kind"], "КБ по ЭТК")
    return (f"{kind}; {p.start_hz / 1e6:g} МГц – {p.stop_hz / 1e9:g} ГГц, {p.points} т., ПЧ {p.if_bandwidth_hz:g} Гц, "
            f"{p.power_dbm:g} дБм")


def _celsius(value):
    return value if value is not None and -40 <= value <= 125 else None


def _journal(uow, repository, row, command, kind, values: dict, temperatures: dict, now, note="") -> VnaCheckRow:
    """Form В.1: one append-only row; its verdict comes from the numbers (CHECKs in the database agree)."""
    values = {name: (journal_number(value) if isinstance(value, float) else value) for name, value in values.items()}
    passed = expected_verdict(kind, values)
    calibration = repository.receipts(row, "acm_calibrate")
    payload = dict(kind=kind, session=str(row.id), command=str(command.id), values=values, note=note)
    record_row = VnaCheckRepository(uow.session).add(VnaCheckRow(
        id=uuid4(), instrument_id=row.instrument_id, kind=kind, passed=passed, performed_at=now, recorded_at=now,
        source=f"{BENCH_SOURCE}{command.id}", payload_hash=hashlib.sha256(
            json.dumps(payload, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest(),
        operator=row.snapshot["operator"]["name"], actor=row.snapshot["operator"]["name"],
        calibration_id=str(calibration[-1].id) if calibration else "", acm_serial=row.snapshot["acm"]["serial"],
        profile=_profile_text(row)[:300], vna_temperature_c=_celsius((temperatures.get("vna_c") or [None])[0]),
        acm_temperature_c=_celsius(temperatures.get("acm_c")),
        **{name: values.get(name) for name in VALUE_FIELDS if name != "reference"},
        reference=values.get("reference") or "", note=note))   # whole: what was out of tolerance is never cut off
    uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=row.instrument_id, event_type="production.vna_check_recorded",
                             actor=_actor(row.snapshot), occurred_at=now,
                             details={"check_id": str(record_row.id), "kind": kind, "passed": passed,
                                      "source": record_row.source}))
    return record_row


def _calibrated(uow, repository, row, command, now):
    """11.2 (owner, 26.11.2026): the device read right after the ACM calibration — S2VNA ready, the same ACM, «Кор» on
    every trace, every temperature readable — makes the calibration valid with these temperatures; the journal row is
    «только калибровка» (no confidence test, no LOAD)."""
    result = command.result
    temperatures = result["temperatures"]
    if refusal := bench.device_refusal(result, row.snapshot["acm"]["serial"], _profile(row).traces, at_calibration=True):
        raise ProductionValidationError(refusal)
    if bench.temperature_refusal(temperatures, temperatures):
        raise ProductionValidationError("Температура ВАЦ или АКМ не прочитана — калибровка не принята, откалибруйте заново")
    record_row = _journal(uow, repository, row, command, "session", dict(calibration_only=True), temperatures, now,
                          note=CALIBRATION_ONLY_NOTE)
    calibrated = repository.receipts(row, "acm_calibrate")[-1]
    return dict(calibrated_at=calibrated.finished_at, calibration_temps=temperatures,
                profile_hash=bench.profile_hash(row.snapshot["profile"]), calibration_check_id=record_row.id)


def _confidence(uow, row, command, now):
    """An old session's confidence test (before 26.11.2026), judged as it was."""
    temperatures = command.result["temperatures"]
    if bench.temperature_refusal(temperatures, temperatures):
        raise ProductionValidationError("Температура ВАЦ или АКМ не прочитана — калибровка не проверена, откалибруйте заново")
    confidence = confidence_from_receipt(command.result)
    if confidence.passed:
        return {}
    _journal(uow, VnaSessionRepository(uow.session), row, command, "session",
             dict(confidence_passed=False, confidence_tx_dev_db=confidence.tx_dev_db,
                  confidence_rx_dev_db=confidence.rx_dev_db), temperatures, now)
    return dict(tail=[], error="Доверительный тест АКМ не пройден — проверьте соединения и откалибруйте заново "
                               "(СТО ФРАК-002-2026 п. 11.4)", **bench.UNCALIBRATED)


def _load(uow, repository, row, command, artifact, item, data, now):
    """An old session's LOAD (before 26.11.2026): at the calibration plane of each port, max VSWR ≤ 1,06."""
    confidence_receipt = repository.receipts(row, "acm_confidence")[-1]
    calibration_temps = confidence_receipt.result["temperatures"]
    temperatures = command.result["temperatures"]
    if refusal := bench.temperature_refusal(calibration_temps, temperatures):
        raise ProductionValidationError(refusal)
    port = 1 if item["target"] == "port1" else 2
    value = load_vswr(data, port)
    _add(repository, row, command, artifact.id, item, "pass" if value <= LOAD_LIMIT else "fail",
                        dict(vswr=journal_number(value), limit=LOAD_LIMIT, temperatures=temperatures), now)
    if port == 1:
        return {}
    loads = {i.target: i.result["vswr"] for i in repository.items(row.id, item["run_id"])}
    confidence = confidence_from_receipt(confidence_receipt.result)
    record_row = _journal(uow, repository, row, command, "session",
                          dict(confidence_passed=confidence.passed, confidence_tx_dev_db=confidence.tx_dev_db,
                               confidence_rx_dev_db=confidence.rx_dev_db, load_p1_vswr=loads["port1"],
                               load_p2_vswr=loads["port2"]), calibration_temps, now)
    if not record_row.passed:
        return dict(error="LOAD на порту превышает КСВН 1,06 — проверьте соединения и откалибруйте заново "
                          "(СТО ФРАК-002-2026 п. 11.4)", **bench.UNCALIBRATED)
    calibrated = repository.receipts(row, "acm_calibrate")[-1]
    return dict(calibrated_at=calibrated.finished_at, calibration_temps=calibration_temps,
                profile_hash=bench.profile_hash(row.snapshot["profile"]), calibration_check_id=record_row.id)


def _file_data(uow, file_id, sha256, what) -> TwoPort:
    file = uow.session.get(ProductionInstrumentFileRow, UUID(file_id))
    if file is None or hashlib.sha256(file.content).hexdigest() != sha256:
        raise ProductionValidationError(f"Файл {what} изменился после начала замера — повторите замер")
    return read_touchstone(file.content, file.file_name)


def _peak(data: TwoPort) -> tuple[float, float]:
    index, value = max(enumerate(max(vswr(a), vswr(b)) for a, b in zip(data.s11, data.s22)), key=lambda p: p[1])
    return journal_number(value), data.frequencies[index] / 1e6


def _instrument(uow, repository, row, command, artifact, item, data, now):
    """12.2 / 13.1 / 13.3: judged on the de-embedded file the card would get; with the earlier connections of the series
    after the 12.4 repeat. Matings are recorded at the sweep (10.7); the file goes to the card on «Записать»."""
    if item.get("pair"):
        return _instrument_pair(uow, repository, row, command, artifact, item, data, now)
    temperatures = command.result["temperatures"]
    name, content, result_data = _instrument_file(uow, row, item, None, data, dict(id=str(command.id), **item), now,
                                                  temperatures, _calibration_ref(row))
    snapshot = row.snapshot
    model = snapshot.get("vna_model") or bench.VNA_MODEL
    card, rf = _card(uow, UUID(item["instrument_id"]))
    current = bench.characterize(name, content, card.id, snapshot["operator"], now)
    repeats = []
    for previous in repository.items(row.id, item["run_id"]):
        if previous.group_id != UUID(item["group_id"]):
            continue
        stored = repository.artifact(previous.command_id)
        raw = read_touchstone(bytes(stored.content), stored.file_name)
        p_name, p_content, _ = _instrument_file(uow, row, item, previous, raw, dict(id=str(previous.command_id)),
                                                previous.created_at, previous.result["temperatures"],
                                                previous.result["calibration"])
        repeats.append(bench.characterize(p_name, p_content, card.id, snapshot["operator"], previous.created_at))
    judged = application(current, tuple(p.series for p in rf.interfaces),
                         _guarded(norm_for(card.name, card.doc_designation or "", rf), item.get("fixtures")),
                         uncertainty=uncertainty_for(model), loss_uncertainty=loss_uncertainty_for(model),
                         repeats=tuple(repeats))
    verdict = bench.verdict_of(judged)
    totals = summary(result_data)
    worst_vswr, worst_mhz = _peak(result_data)
    _add(repository, row, command, artifact.id, item, verdict, dict(
        file_name=name, fmax_hz=item["fmax_hz"], temperatures=temperatures, worst_vswr=worst_vswr, worst_mhz=worst_mhz,
        ports=bench_ports(item),
        vswr1=journal_number(totals.vswr1), vswr2=journal_number(totals.vswr2), loss_db=journal_number(totals.loss_db),
        **bench.application_view(judged)), now)
    return {}


VERDICT_RANK = {"pass": 0, "not_judged": 1, "border": 2, "fail": 3}


def _split_u(split, judged) -> dict:
    """The widened U of a half (main 04.12.2026, Q1): shown and stored, never fed into its verdict — the VNA's U at the
    norm value plus the split widening (`split_widening`, as in the passport); None where the VNA gives no U."""
    check, loss = judged.check, judged.loss_check
    widening = split_widening(split, check.limit if check is not None and check.limit else 1.0)
    vswr_u = check.uncertainty if check is not None else None
    loss_u = loss.uncertainty_db if loss is not None else None
    return dict(gamma_res=split.gamma_res, loss_res_db=split.loss_res_db, vswr_extra=float(widening.vswr),
                loss_extra_db=float(widening.loss_db),
                vswr=round(vswr_u + float(widening.vswr), 4) if vswr_u is not None else None,
                loss_db=round(loss_u + float(widening.loss_db), 4) if loss_u is not None else None)


def _instrument_pair(uow, repository, row, command, artifact, item, data, now):
    """T6: the pair's sweep split into halves; each half is judged by its own card's norm with the VNA's U (13.3, with the
    earlier connections of the series after the 12.4 repeat), its widened U is stored beside (`split_u`); the run's
    verdict is the worse half. A pair that cannot be split refuses the sweep (`SplitRefusal`, a VnaDataError)."""
    temperatures = command.result["temperatures"]
    snapshot, model = row.snapshot, row.snapshot.get("vna_model") or bench.VNA_MODEL
    split, files = _pair_files(uow, row, item, None, data, dict(id=str(command.id), **item), now, temperatures,
                               _calibration_ref(row))
    cards = [_card(uow, UUID(item["instrument_id"])), _card(uow, UUID(item["pair"]["instrument_id"]))]
    repeats = ([], [])
    for previous in repository.items(row.id, item["run_id"]):
        if previous.group_id != UUID(item["group_id"]):
            continue
        stored = repository.artifact(previous.command_id)
        raw = read_touchstone(bytes(stored.content), stored.file_name)
        _, earlier = _pair_files(uow, row, item, previous, raw, dict(id=str(previous.command_id)), previous.created_at,
                                 previous.result["temperatures"], previous.result["calibration"])
        for index, (name, content, _) in enumerate(earlier):
            repeats[index].append(bench.characterize(name, content, cards[index][0].id, snapshot["operator"],
                                                     previous.created_at))
    halves, judgements, raws = [], [], []
    for index, ((name, content, half), (card, rf)) in enumerate(zip(files, cards)):
        current = bench.characterize(name, content, card.id, snapshot["operator"], now)
        judged = application(current, tuple(p.series for p in rf.interfaces),
                             _guarded(norm_for(card.name, card.doc_designation or "", rf), item.get("fixtures")),
                             uncertainty=uncertainty_for(model), loss_uncertainty=loss_uncertainty_for(model),
                             repeats=tuple(repeats[index]))
        worst_vswr, worst_mhz = _peak(half)
        view = bench.application_view(judged)
        raws.append(bench.verdict_of(judged))   # raw code ranks the halves; the view gets the screen's code
        halves.append(dict(instrument_id=str(card.id), number=card.inventory_number, verdict=VERDICT_CODES[raws[-1]],
                           worst_vswr=worst_vswr, worst_mhz=worst_mhz, vswr_line=view["vswr_line"],
                           loss_line=view["loss_line"], range_line=view["range_line"], fit_ghz=view["fit_ghz"],
                           file_name=name, split_u=_split_u(split, judged)))
        judgements.append(judged)
    deciding = max(range(2), key=lambda i: (VERDICT_RANK[raws[i]], -i))
    worst = max(halves, key=lambda h: h["worst_vswr"])
    pair_data, _ = _instrument_data(uow, item, data)
    totals = summary(pair_data)
    _add(repository, row, command, artifact.id, item, raws[deciding], dict(
        file_name=files[0][0], fmax_hz=item["fmax_hz"], temperatures=temperatures, worst_vswr=worst["worst_vswr"],
        worst_mhz=worst["worst_mhz"], ports=bench_ports(item),
        vswr1=journal_number(totals.vswr1), vswr2=journal_number(totals.vswr2), loss_db=journal_number(totals.loss_db),
        halves=halves, split=dict(gamma_res=split.gamma_res, loss_res_db=split.loss_res_db,
                                  reciprocity=split.reciprocity, asymmetry=split.asymmetry),
        **bench.application_view(judgements[deciding])), now)
    return {}


def bench_ports(run: dict) -> dict:
    """«На каком порту стоял» (owner 01.12.2026): the item's side 1 (end А, port 1 of its `.s2p`) on VNA port 1, side 2
    on port 2; each fixture on the port of its side, reversed or not. De-embedding reads the same `fixtures`."""
    return dict(side_1=1, side_2=2, fixtures=[dict(inventory_number=f["inventory_number"],
                                                   port=1 if f["side"] == "left" else 2, order=f.get("order", 0),
                                                   reversed=bool(f["reversed"]))
                                              for f in run.get("fixtures") or ()])


def ports_text(ports: dict | None) -> str:
    """«Сторона 1 → порт 1 ВАЦ, сторона 2 → порт 2; СИ.012 на порту 1 (обратно)»."""
    if not ports:
        return ""
    text = f"Сторона 1 → порт {ports['side_1']} ВАЦ, сторона 2 → порт {ports['side_2']}"
    fixtures = [f"{f['inventory_number']} на порту {f['port']}" + (" (обратно)" if f["reversed"] else "")
                for f in ports.get("fixtures") or ()]
    return text + ("; оснастка: " + ", ".join(fixtures) if fixtures else "")


def _instrument_matings(row, item):
    """10.7: the item's both sides every connection; per side the item-facing end of the last fixture every connection,
    and — with the first connection only (the chain stays on the port) — the plane end with fixture 0's port-facing end
    and each later fixture's port-facing end with the previous one's item-facing end; without a fixture the plane mates
    the item every time. A pair (T6): the SMA ends of A and B every connection (the 12.4 turn is at the SMA joints), their
    joint of the other series with the first connection only (it stays screwed)."""
    if pair := item.get("pair"):
        a_sma, b_sma = ("B" if pair["reversed_a"] else "A"), ("A" if pair["reversed_b"] else "B")
        entries = [dict(instrument_id=item["instrument_id"], end=a_sma, delta=1, kind="measurement"),
                   dict(instrument_id=pair["instrument_id"], end=b_sma, delta=1, kind="measurement")]
        if item["connection_no"] == 1:
            entries += [dict(instrument_id=item["instrument_id"], end="A" if a_sma == "B" else "B", delta=1,
                             kind="measurement"),
                        dict(instrument_id=pair["instrument_id"], end="A" if b_sma == "B" else "B", delta=1,
                             kind="measurement")]
    else:
        entries = [dict(instrument_id=item["instrument_id"], end=end, delta=1, kind="measurement") for end in ("A", "B")]

    def entry(fixture, end):
        return dict(instrument_id=fixture["instrument_id"], end=end, delta=1, kind="measurement")
    for index, side in enumerate(("left", "right")):
        cable_entry = dict(**_plane_end(row.snapshot["cables"][index]), delta=1, kind="measurement")
        chain = sorted((f for f in item["fixtures"] if f["side"] == side), key=lambda f: f.get("order", 0))
        if not chain:
            entries.append(cable_entry)
            continue
        inner = [_toward_item(side, f["reversed"]) for f in chain]
        entries.append(entry(chain[-1], inner[-1]))
        if item["connection_no"] == 1:
            entries += [cable_entry, entry(chain[0], "A" if inner[0] == "B" else "B")]
            for k in range(1, len(chain)):
                entries += [entry(chain[k], "A" if inner[k] == "B" else "B"), entry(chain[k - 1], inner[k - 1])]
    return entries


def _assembly(uow, repository, row, command, artifact, item, data, now):
    """12.3 via the ОТК record (record_vswr): its 13.3 rule decides by this one measurement; the attempt is the record of
    the sweep (in «Замеры КСВН» at once, as every ОТК attempt)."""
    result = command.result
    settings = {**result["profile"], "session_id": str(row.id), "instrument_serial": result["serial"],
                "orientation": "both", "port_to_end": {"1": "A", "2": "B"}, "traces": list(result["profile"]["traces"]),
                "correction": result["correction"], "correction_enabled": True, "correction_status": "COR",
                "smoothing_enabled": False, "averaging_enabled": False, "qualification_reason": "",
                "automatic_acceptance": True, "bench_command_id": str(command.id)}
    file_name, content = artifact.file_name, bytes(artifact.content)
    assembly = _run_assembly(row, item)
    adapters = assembly.get("adapters") or []
    notes = [_adapter_note(a) for a in adapters if not a.get("correction", True)]
    held = _confirmation_required(adapters)
    if held:
        settings["automatic_acceptance"] = False
    if adapters:
        # 12.5.4: the adapter files and their SHA-256 go with the record; an adapter not corrected is said so (изм. 1).
        provenance = [dict(side=a["side"], order=a["order"], inventory_number=a["inventory_number"],
                           instrument_id=a["instrument_id"], file_name=a["file_name"], sha256=a["sha256"],
                           reversed=a["reversed"], correction=a.get("correction", True), reason=a.get("reason", ""),
                           evidence=a.get("evidence", ""), **({"within_band": True} if a.get("within_band") else {}))
                      for a in adapters]
        settings.update(adapters=provenance, adapter_notes=notes, raw_sha256=artifact.sha256)
    if assembly.get("band_note"):
        settings["band_note"] = assembly["band_note"]
    if any(a.get("correction", True) for a in adapters):
        clean = _assembly_data(uow, adapters, data, assembly["band_mhz"])
        settings.update(deembedding="T-matrix", **_item_band(clean, data, assembly["band_mhz"]))
        comments = [f"Raw=ERP command {command.id}; raw_sha256={artifact.sha256}; deembedding=T-matrix (СТО ФРАК-002 12.5)"]
        comments += [f"Adapter {'port 1' if a['side'] == 'left' else 'port 2'} #{a['order'] + 1}: {a['inventory_number']}; "
                     f"file={a['file_name']}; sha256={a['sha256']}; reversed={a['reversed']}; "
                     + (f"removed ({a.get('evidence') or 'own points'})" if a.get("correction", True)
                        else f"NOT removed: {a.get('reason', '')}") for a in adapters]
        stem = re.sub(r"\.s2p$", "", file_name, flags=re.IGNORECASE)
        file_name = f"{stem} без переходов стенда.s2p"
        content = write_touchstone(clean, comments).encode()
    widening, widening_reason = _adapter_widening(adapters, float(assembly["vswr_max"]))
    if widening:
        settings.update(uncertainty_extra=float(widening), uncertainty_extra_reason=widening_reason)
        notes.append(widening_reason)
    files = (VswrFileInput(file_name=file_name, content=content, end=None, capture_settings=settings,
                           capture_verified=True, evidence_id=artifact.id),)
    measurement = record_vswr(RecordVswrCommand(
        task_id=UUID(item["task_id"]), position=item["product_position"], instrument_id=row.instrument_id, file_name="",
        content=b"", files=files, port_mapping={"1": "A", "2": "B"}, norm=assembly["norm"],
        # Above the stand's top (03.12.2026) the loss is judged against its norm at the top measured, as the passport.
        loss_norm_db=measured_loss_norm(assembly["norm"], top_mhz=assembly.get("stand_top_mhz")),
        extra_uncertainty=widening, extra_uncertainty_reason=widening_reason,
        reason=assembly.get("band_note") or "", confirmation_required=held,
        stand_top_mhz=Decimal(str(assembly["stand_top_mhz"])) if assembly.get("stand_top_mhz") else None,
        remeasure_reason=item.get("remeasure_reason") or "",
        actor=_actor(row.snapshot), now=now, continue_series=not item.get("fresh_series")), uow, manage_transaction=False)
    # Результат изделия на стенде — худшее из КСВН и затухания (0226); «Годно», ждущее контролёра, остаётся «Годно» на
    # стенде с пометкой (его `outcome` для приёмки — не годен, пока контролёр не подтвердит).
    waiting = awaits_confirmation(measurement)
    _add(repository, row, command, artifact.id, item, "pass" if waiting else measurement.outcome.value, dict(
        **({"confirmation_required": held} if waiting else {}),
        measurement_id=str(measurement.id), attempt=measurement.attempt, max_vswr=float(measurement.max_vswr),
        max_vswr_mhz=float(measurement.max_vswr_mhz),
        reason="; ".join(filter(None, (measurement.verdict_reason, *notes))),
        repeat_of=str(measurement.repeat_of) if measurement.repeat_of else None,
        uncertainty=float(measurement.uncertainty) if measurement.uncertainty is not None else None,
        temperatures=result["temperatures"]), now, vswr_measurement_id=measurement.id)
    return {}


def _adhoc_uncertainty(table, measured: TwoPort, limit: float, peak_mhz: float) -> tuple[float | None, bool]:
    """СТО п. 13.3.1, as the КБ of a task (`vswr.point_uncertainty`): every in-band point is judged with the U of its own
    band for the norm value. The deciding U: the point exceeding [Норма + U(f)] the most (брак, even when the peak sits
    in a coarser band within its own U); else the highest point within ±U(f) of the norm; else the U at the peak.
    → (U, whether any point is above Норма + U(f)); without a known VNA U — (None, False)."""
    if table is None:
        return None, False
    fail = near = None
    for frequency, a, b in zip(measured.frequencies, measured.s11, measured.s22):
        value, u = round(max(vswr(a), vswr(b)), 4), table.for_value(frequency / 1e9, limit)   # at the peak's precision
        if value > limit + u + 1e-12:
            if fail is None or value - limit - u > fail[0]:
                fail = (value - limit - u, u)
        elif value >= limit - u and (near is None or value > near[0]):
            near = (value, u)
    chosen = fail or near
    return (chosen[1] if chosen else table.for_value(peak_mhz / 1000, limit)), fail is not None


def _adhoc(uow, repository, row, command, artifact, item, data, now):
    """Сборка из базы: наибольший КСВН max(S11, S22) в полосе её нормы по комплектующим. Решает один замер (СТО п. 13.3,
    владелец 04.12.2026 — то же правило, что у КБ задания): ≤ норма + U ВАЦ — годна, выше — не годна; без перемера."""
    desc, plan_card = item["adhoc"], item["plan"]
    top = plan_card["band_mhz"][1] * 1e6
    measured = select_band(data, top)
    if desc.get("adapters"):
        measured = _remove_adapters(uow, desc["adapters"], measured, top)
    worst, mhz = _peak(measured)
    limit = _adhoc_limit(desc["norm"])
    if limit is not None and desc.get("guard_gamma"):   # a split-half adapter in the chain (T6): the guard band
        limit = _guarded_vswr(limit, float(desc["guard_gamma"]))
    if limit is None:
        _add(repository, row, command, artifact.id, item, "not_judged", dict(
            worst_vswr=worst, worst_mhz=mhz, norm_vswr=None, uncertainty=None, reason=NO_NORM_REASON, no_norm=True,
            band_mhz=plan_card["band_mhz"], temperatures=command.result["temperatures"]), now)
        return {}
    table = uncertainty_for(row.snapshot.get("vna_model") or bench.VNA_MODEL)
    u, failing = _adhoc_uncertainty(table, measured, limit, mhz)
    reason = ""
    if u is not None and not vswr_resolvable(limit, u):
        verdict = "pass" if worst <= limit else "fail"
        reason = f"Норма {number_text(limit, 3)} ниже точности ВАЦ — решено прямым сравнением с нормой"
    elif u is not None:
        verdict = "fail" if failing else "pass"
    else:
        verdict = "pass" if worst <= limit else "fail"
    # СТО ФРАК-002 (#1151): «Годно» через переход без подтверждённых данных — совещательное, паспорт после подтверждения.
    held = (_confirmation_required(desc.get("adapters")) or _uncorrected_hold(desc.get("adapters"))) if verdict == "pass" else ""
    _add(repository, row, command, artifact.id, item, verdict, dict(
        worst_vswr=worst, worst_mhz=mhz, norm_vswr=limit, uncertainty=u, reason=reason, band_mhz=plan_card["band_mhz"],
        temperatures=command.result["temperatures"], **({"confirmation_required": held} if held else {})), now)
    return {}


# ---- «Характеристика мер»: SMA-MF06 (СИ.004) on the Planar, consumed by Arinst -----------------------------------------
# Two calibrated passes (kit_characterization_run.BANDS), every piece identified by its registered UUID. Accepted captures
# live in the session snapshot next to their immutable raw artifacts; «Сохранить» rebuilds the curve from those artifacts
# into an immutable revision (RfKitRepository.append_revision); activation is the kit's own transaction.

class BandInput(Version):
    band: Literal["low", "high"]


class KitCaptureInput(KitSubject, Version):
    pass


KIT_ORDER = [("OPEN", "female"), ("SHORT", "female"), ("LOAD", "female"), ("THRU", "female"),
             ("OPEN", "male"), ("SHORT", "male"), ("LOAD", "male"), ("THRU", "male")]


def _kit_card(uow, kit_id):
    card = uow.instruments.get(kit_id)
    rf = RfRepository(uow.session).get(kit_id) if card is not None else None
    if card is None or (rf.role, rf.kit_definition) not in (("load_kit", LOADS_DEFINITION),
                                                             ("solt_kit", CHARACTERIZED_DEFINITION)):
        raise Refusal("station_setup", "Характеристика мер — только для набора SMA-MF06", 422)
    return card, rf


def _characterization(row) -> dict:
    if row.snapshot.get("profile_kind") != "characterization":
        raise Refusal("other_calibration", "Меры снимают в сеансе «Характеристика мер» — откройте его для набора SMA-MF06")
    return row.snapshot["characterization"]


def _piece(uow, characterization, standard_id) -> RfKitStandardRow:
    piece = uow.session.get(RfKitStandardRow, standard_id)
    if piece is None or str(piece.kit_instrument_id) != characterization["kit_id"]:
        raise KeyError("Мера набора не найдена")
    return piece


def _fixture_card(uow, instrument_id):
    card, rf = _card(uow, instrument_id)
    if rf.role != "adapter" or len(rf.interfaces) != 2 or any(p.body != "розетка" for p in rf.interfaces) or _is_sma_ff(rf):
        raise Refusal("station_setup", f"{card.inventory_number}: для мер «вилка» нужен переход розетка–розетка "
                                       "(роль «Переход», оба разъёма — розетка 3,5 мм; SMA розетка–розетка не применяется)", 422)
    return card


def _numbers(row) -> list | None:
    """The permanent port adapters' numbers for the hints (port 1, port 2; None on a port opened without its own), None for
    a bench without them."""
    numbers = _port_adapter_numbers(row.snapshot)
    return numbers if len(numbers) == 2 and any(numbers) else None


def _kit_connections(row, characterization, arrangement: dict, inner: list[dict]) -> tuple[list[dict], dict]:
    """10.7 for «Характеристика мер»: the connections this capture actually makes, and what then stays on the cables.

    arrangement: per cable index (0 — port 1, 1 — port 2) what is on its end: None (free), "piece" (the piece itself)
    or {instrument_id, end} — a fixture side. A fixture side already on that cable since an earlier capture under the
    same calibration is not mated again (it stays on the cable between captures); the piece mates every time, and so
    does the fixture side the piece is screwed onto (inner). A calibration takes everything off the cables."""
    mounted = characterization.get("mounted") or {}
    current = str(row.calibration_check_id) if row.calibration_check_id else None
    before = mounted.get("cables", {}) if mounted.get("calibration_check_id") == current else {}
    cables, matings, after = row.snapshot["cables"], [], {}
    for index in (0, 1):
        required = arrangement.get(index)
        if required is None:
            continue
        cable = _plane_end(cables[index])
        if required == "piece":
            matings.append(cable)
            continue
        after[str(index)] = required
        if before.get(str(index)) != required:
            matings += [cable, required]
    matings += inner
    return matings, dict(calibration_check_id=current, cables=after)


def _fixture_end(side: int) -> str:
    return "A" if side == 1 else "B"   # the fixture card's interface 1 / 2 = its side 1 (marked) / 2


def _latest(captures, key, value) -> dict:
    """The newest accepted capture of a piece or fixture in each pass."""
    found = {}
    for capture in captures:
        if capture.get(key) == value:
            found[capture["band"]] = capture
    return found


def _kit_audit(uow, row, action, now, details):
    uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=row.id, event_type="production." + action, actor=_actor(row.snapshot),
                             occurred_at=now, details=details))


@router.post(PREFIX + "/sessions/{session_id}/characterization/band")
def characterization_band(session_id: UUID, payload: BandInput, principal: Person, now: Now, factory: Factory):
    """The other pass: its profile; its full new ACM calibration (11.2) follows the «Калибровать АКМ» click."""
    def action(uow, repository, row):
        _version(row, payload.version)
        characterization = _characterization(row)
        if row.state != "ready":
            raise Refusal("device_busy", "Дождитесь окончания команды")
        profile = kc.band_profile(payload.band)
        snapshot = {**row.snapshot, "profile": profile.model_dump(mode="json"),
                    "characterization": {**characterization, "band": payload.band}}
        # The profile only: the ACM calibration of this pass starts on the «Калибровать АКМ» click (`run_step`).
        steps = [bench.step("apply_profile", dict(profile=profile))]
        repository.append(row, steps, now, snapshot=snapshot, error="", **bench.UNCALIBRATED)
        _kit_audit(uow, row, "vna_kit_characterization_band", now, dict(band=payload.band))
    return _act(factory, session_id, principal, now, action, disconnects=True)


@router.post(PREFIX + "/sessions/{session_id}/characterization/captures")
def characterization_capture(session_id: UUID, payload: KitCaptureInput, principal: Person, now: Now, factory: Factory):
    """«Снять»: the piece (or an F–F fixture) is connected as the hint says — read the device, put the screen, sweep."""
    def action(uow, repository, row):
        _version(row, payload.version)
        characterization = _characterization(row)
        _gates(uow, row, now, "kit_characterization")
        band = characterization["band"]
        if kc.band_of(row.snapshot["profile"]) != band:
            raise Refusal("profile_changed", "Профиль сеанса не совпадает с сеткой характеристики — откалибруйте заново")
        if (payload.standard_id is None) == (payload.fixture_id is None):
            raise ValueError("Укажите меру набора или оснастку")
        if payload.fixture_id is not None:
            if payload.fixtures:
                raise ValueError("Оснастку снимают напрямую между концами кабелей")
            card = _fixture_card(uow, payload.fixture_id)
            matings, mounted = _kit_connections(row, characterization, *_kit_arrangement(uow, row, payload, None))
            meta = bench.run("kit_characterization", subject="fixture", band=band, instrument_id=str(card.id),
                             number=card.inventory_number, name=card.name, matings=matings, mounted=mounted)
            hint = f"Оснастка {card.inventory_number} — {kc.fixture_hint(_numbers(row))}"
        else:
            piece = _piece(uow, characterization, payload.standard_id)
            if band not in kc.bands_for(piece.f_min_hz, piece.f_max_hz):
                raise Refusal("other_calibration", f"{piece.piece_label}: полоса меры "
                              f"{kc.band_text(piece.f_min_hz, piece.f_max_hz)} — в диапазоне «{kc.BAND_LABELS[band]}» "
                              "её не снимают", 422)
            if len(payload.fixtures) != kc.fixture_count(piece.kind, piece.gender):
                raise ValueError("Мере «вилка» нужна оснастка розетка–розетка (проходу М–М — по одной на каждый кабель); "
                                 "мера «розетка» подключается прямо к кабелю")
            if len({f.instrument_id for f in payload.fixtures}) != len(payload.fixtures):
                raise ValueError("Оснастки на портах 1 и 2 должны быть разными экземплярами")
            fixtures, worn = [], _worn(uow, [f.instrument_id for f in payload.fixtures])
            for port, fixture in enumerate(payload.fixtures, start=1):
                card = _fixture_card(uow, fixture.instrument_id)
                # An F–F over its mating resource holds no piece; captured by itself (`fixture_id`) it is not asked.
                if refusal := _worn_refusal([dict(instrument_id=card.id, number=card.inventory_number)], worn):
                    raise Refusal("adapter_uncharacterized", refusal, 422)
                found = _latest(characterization["captures"], "instrument_id", str(card.id)).get(band)
                if found is None or found["calibration_check_id"] != str(row.calibration_check_id):
                    raise Refusal("no_fixture_file", f"Сначала снимите оснастку {card.inventory_number} в диапазоне "
                                                     f"«{kc.BAND_LABELS[band]}» на текущей калибровке", 422)
                fixtures.append(dict(instrument_id=str(card.id), number=card.inventory_number,
                                     reversed=_standing(uow, row, port, [fixture])[0],
                                     command_id=found["command_id"], artifact_id=found["artifact_id"],
                                     sha256=found["sha256"]))
            matings, mounted = _kit_connections(row, characterization, *_kit_arrangement(uow, row, payload, piece.kind))
            meta = bench.run("kit_characterization", subject="piece", band=band, standard_id=str(piece.id),
                             piece_label=piece.piece_label, piece_kind=piece.kind, piece_gender=piece.gender,
                             fixtures=fixtures, matings=matings, mounted=mounted)
            hint = kc.connection_hint(piece.kind, piece.gender, piece.piece_label,
                                      [(f["number"], f["reversed"]) for f in fixtures], _numbers(row))
        # `mounted` becomes the session's when the connection is counted (`_still_mounted`), not at the request.
        repository.append(row, bench.item_steps(_profile(row), bench_screen(_screen(uow, "engineer")),
                                                "Развёртка: " + hint, meta), now, error="")
    return _act(factory, session_id, principal, now, action, sides=lambda uow, row: _refuse_other_side(uow, row, capture=payload),
                again=lambda row, item: _same_capture(_unit_of(row), row, item, payload), press=_piece_press(payload))


def _piece_press(payload: KitCaptureInput) -> Callable[[object, VnaSessionRow], _Press]:
    """«Снять» of this piece through its fixtures as they stand (`_item_press`)."""
    def of(uow, row) -> _Press:
        stood = [one.model_copy(update=dict(reversed=turned)) for one, (_card_id, turned) in zip(
            payload.fixtures, _measure_sides(uow, row, payload.fixtures))]
        return _Press(payload.model_copy(update=dict(fixtures=stood)).model_dump_json(exclude={"version"}),
                      lambda uow, row: _kit_matings(uow, row, payload))
    return of


def _kit_arrangement(uow, row, subject: KitSubject, kind: str | None) -> tuple[dict, list[dict]]:
    """What stands on which cable for this «Снять» and the fixture sides a piece of this `kind` is screwed onto (`_kit_connections`)."""
    if subject.fixture_id is not None:   # an F–F fixture itself, side 1 on port 1
        return {index: dict(instrument_id=str(subject.fixture_id), end=_fixture_end(index + 1)) for index in (0, 1)}, []
    if not subject.fixtures:
        return ({0: "piece", 1: "piece"} if kind == "THRU" else {0: "piece"}), []
    arrangement, inner = {}, []
    for port, (fixture_id, turned) in enumerate(_measure_sides(uow, row, subject.fixtures), 1):
        facing = kc.cable_side(port, turned)
        arrangement[port - 1] = dict(instrument_id=fixture_id, end=_fixture_end(facing))
        inner.append(dict(instrument_id=fixture_id, end=_fixture_end(3 - facing)))
    return arrangement, inner


def _kit_matings(uow, row, subject: KitSubject) -> list[dict]:
    """What the accepted «Снять» would have mated: a fixture that stands already is not put on again."""
    piece = uow.session.get(RfKitStandardRow, subject.standard_id) if subject.standard_id is not None else None
    return _kit_connections(row, row.snapshot.get("characterization") or {}, *_kit_arrangement(uow, row, subject, piece and piece.kind))[0]


def _same_capture(uow, row, item: dict, subject: KitSubject) -> bool:
    """The very piece through the very fixtures as they stand, or the very fixture between the cables."""
    if subject.fixture_id is not None:
        return item.get("standard_id") is None and item.get("instrument_id") == str(subject.fixture_id)
    return (item.get("standard_id"), _kit_fixtures(item.get("fixtures"))) == (
        str(subject.standard_id), _measure_sides(uow, row, subject.fixtures))


def _kit_fixtures(fixtures) -> list[tuple]:
    return [(str(f["instrument_id"]), bool(f["reversed"])) for f in fixtures or ()]   # in the order of the ports


def _capture_data(repository, capture: dict, band: str, what: str) -> TwoPort:
    """An accepted sweep read back from its immutable artifact, on the exact pass grid."""
    artifact = repository.artifact(UUID(capture["command_id"]))
    if str(artifact.id) != capture["artifact_id"] or artifact.sha256 != capture["sha256"]:
        raise ProductionValidationError(f"Замер «{what}» изменился — снимите заново")
    return kc.snap(read_touchstone(bytes(artifact.content), artifact.file_name), band, what)


def _piece_curve(repository, piece, raw: TwoPort, fixtures: list[dict], band: str) -> CharacterizationCurve:
    return kc.piece_curve(piece.kind, piece.gender, raw, [
        (_capture_data(repository, f, band, f"оснастка {f['number']}"), f["reversed"]) for f in fixtures])


def _kit_capture(uow, repository, row, command, artifact, item, data, now):
    """An accepted characterization sweep: on the pass grid, the piece de-embedded without an ill-conditioned point;
    kept in the session with its preview. Nothing is published until «Сохранить»."""
    characterization = row.snapshot["characterization"]
    band = item["band"]
    if characterization["band"] != band or kc.band_of(row.snapshot["profile"]) != band:
        raise ProductionValidationError("Диапазон сеанса сменился — снимите заново")
    raw = kc.snap(data, band, "Замер")
    if item["subject"] == "fixture":
        curve = CharacterizationCurve.from_two_port(raw)
    else:
        piece = _piece(uow, characterization, UUID(item["standard_id"]))
        for fixture in item["fixtures"]:
            found = next((c for c in characterization["captures"] if c["command_id"] == fixture["command_id"]), None)
            if found is None or found["calibration_check_id"] != str(row.calibration_check_id):
                raise ProductionValidationError(f"Оснастка {fixture['number']} снята на другой калибровке — снимите её заново")
        curve = _piece_curve(repository, piece, raw, item["fixtures"], band)
    entry = dict(command_id=str(command.id), artifact_id=str(artifact.id), sha256=artifact.sha256, band=band,
                 subject=item["subject"], standard_id=item.get("standard_id"), instrument_id=item.get("instrument_id"),
                 number=item.get("number"), fixtures=item.get("fixtures", []),
                 calibration_check_id=str(row.calibration_check_id), calibrated_at=as_utc(row.calibrated_at).isoformat(),
                 captured_at=as_utc(now).isoformat(), temperatures=command.result["temperatures"],
                 summary=kc.summary(curve), preview=kc.preview(curve))
    return dict(snapshot={**row.snapshot, "characterization": {**characterization,
                                                                "captures": [*characterization["captures"], entry]}})


def _flat_temperatures(temperatures: dict) -> dict:
    flat = {f"vna_{i}_c": value for i, value in enumerate(temperatures.get("vna_c") or [], start=1)}
    if temperatures.get("acm_c") is not None:
        flat["acm_c"] = temperatures["acm_c"]
    return flat


def _kit_provenance(row, piece, entries: list[dict], curve: CharacterizationCurve) -> dict:
    first, profile = entries[0], kc.band_profile(entries[0]["band"])
    numbers = [f["number"] for f in first["fixtures"]]
    return dict(
        planar_instrument_id=str(row.instrument_id), planar_serial=row.instrument_serial, session_id=str(row.id),
        command_id=first["command_id"], calibration_id=first["calibration_check_id"], method="ACM",
        plane=kc.plane(piece.kind, piece.gender, numbers, _numbers(row)), operator=row.snapshot["operator"]["name"],
        processing_version=kc.PROCESSING_VERSION, captured_at=first["captured_at"],
        if_bandwidth_hz=profile.if_bandwidth_hz, power_dbm=profile.power_dbm,
        temperatures=_flat_temperatures(first["temperatures"]),
        fixtures=[dict(instrument_id=f["instrument_id"], number=f["number"], sha256=f["sha256"],
                       orientation="reverse" if f["reversed"] else "forward", side="port1" if i == 0 else "port2",
                       band=entry["band"], command_id=f["command_id"], artifact_id=f["artifact_id"])
                  for entry in entries for i, f in enumerate(entry["fixtures"])],
        acquisitions=[dict(band=e["band"], command_id=e["command_id"], artifact_id=e["artifact_id"], sha256=e["sha256"],
                           calibration_id=e["calibration_check_id"], calibrated_at=e["calibrated_at"],
                           captured_at=e["captured_at"], temperatures=_flat_temperatures(e["temperatures"]),
                           grid=dict(start_hz=kc.BANDS[e["band"]][0], stop_hz=kc.BANDS[e["band"]][1],
                                     points=kc.band_profile(e["band"]).points))
                      for e in entries],
        acm=dict(id=row.snapshot["acm"]["id"], serial=row.snapshot["acm"]["serial"]), cables=row.snapshot["cables"],
        kit_id=str(piece.kit_instrument_id), standard_id=str(piece.id), piece_label=piece.piece_label,
        torque=kc.TORQUE, stored_grid=dict(f_min_hz=curve.frequencies[0], f_max_hz=curve.frequencies[-1],
                                           points=len(curve.frequencies), step_hz=kc.STEP_HZ,
                                           interpolation_source_step_hz=2 * kc.STEP_HZ))


@router.post(PREFIX + "/sessions/{session_id}/characterization/pieces/{standard_id}/save")
def characterization_save(session_id: UUID, standard_id: UUID, payload: Version, principal: Person, now: Now,
                          factory: Factory):
    """«Сохранить»: the piece's curve from its latest captures of every needed pass — merged, cut to its band, checked
    (midpoints) — becomes a new immutable revision. A failed check is kept as evidence and blocks activation."""
    def action(uow, repository, row):
        _version(row, payload.version)
        characterization = _characterization(row)
        if row.state != "ready":
            raise Refusal("device_busy", "Дождитесь окончания команды")
        piece = _piece(uow, characterization, standard_id)
        latest = _latest(characterization["captures"], "standard_id", str(piece.id))
        bands = kc.bands_for(piece.f_min_hz, piece.f_max_hz)
        missing = [kc.BAND_LABELS[b] for b in bands if b not in latest]
        if missing:
            raise Refusal("not_final", f"{piece.piece_label}: снимите меру в диапазоне «{missing[0]}»", 422)
        entries = [latest[b] for b in bands]
        parts = {e["band"]: _piece_curve(repository, piece, _capture_data(repository, e, e["band"], piece.piece_label),
                                         e["fixtures"], e["band"]) for e in entries}
        curve = kc.merge(parts, piece.f_min_hz, piece.f_max_hz)
        validation, _ = kc.evidence(curve, parts)
        try:
            revision = RfKitRepository(uow.session).append_revision(
                piece.id, expected_version=piece.version, format="s2p" if piece.kind == "THRU" else "s1p",
                content=kc.content(curve), provenance=_kit_provenance(row, piece, entries, curve), validation=validation,
                actor=principal.actor.name, now=now, raw_artifact_id=UUID(entries[0]["artifact_id"]))
        except ConcurrentProductionUpdate as error:
            raise Refusal("stale", str(error)) from error
        uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=piece.kit_instrument_id,
                                 event_type="production.rf_kit_revision_saved",
                                 actor=Actor(id=principal.actor.id, name=principal.actor.name,
                                             department=principal.actor.department), occurred_at=now,
                                 details=dict(standard_id=str(piece.id), revision_id=str(revision.id),
                                              revision=revision.revision, sha256=revision.sha256,
                                              valid=validation["valid"], reason=validation["reason"],
                                              session_id=str(row.id), commands=[e["command_id"] for e in entries])))
    return _act(factory, session_id, principal, now, action)


def _piece_state(piece, latest: dict, revision, generation: int) -> str:
    if revision is not None and generation and piece.current_revision_id == revision.id:
        return "active"
    if revision is not None and revision.validation.get("valid"):
        return "validated"
    return "captured" if latest or revision is not None else "none"


def _revision_view(kit_id, piece, revision) -> dict | None:
    if revision is None:
        return None
    midpoints = revision.validation.get("midpoints") or {}
    join = revision.validation.get("join") or {}
    return dict(id=str(revision.id), revision=revision.revision, sha256=revision.sha256,
                valid=bool(revision.validation.get("valid")), reason=revision.validation.get("reason") or None,
                max_residual=midpoints.get("max_residual"), limit=midpoints.get("limit"),
                join_step=join.get("step"), join_limit=join.get("limit"),
                f_min_hz=revision.f_min_hz, f_max_hz=revision.f_max_hz, points=revision.points,
                created_at=revision.created_at, created_by=revision.created_by,
                download=f"/api/production/instruments/{kit_id}/standards/{piece.id}/revisions/{revision.id}/file")


def _kit_view(uow, row, commands) -> dict:
    """The guided list of the eight pieces with their state (нет данных / снято / проверено / действует)."""
    characterization = row.snapshot["characterization"]
    kit_id = UUID(characterization["kit_id"])
    details = uow.session.get(RfDetailsRow, kit_id)
    pieces = list(uow.session.scalars(select(RfKitStandardRow).where(RfKitStandardRow.kit_instrument_id == kit_id)))
    revisions = {}
    if pieces:
        for revision in uow.session.scalars(select(RfStandardCharacterizationRow).where(
                RfStandardCharacterizationRow.standard_id.in_([p.id for p in pieces]))
                .order_by(RfStandardCharacterizationRow.revision)):
            revisions[revision.standard_id] = revision
    captures, band = characterization["captures"], characterization["band"]
    current = str(row.calibration_check_id) if row.calibration_check_id else None
    generation = details.characterization_generation if details else 0
    order = {signature: i for i, signature in enumerate(KIT_ORDER)}
    views = []
    for piece in sorted(pieces, key=lambda p: order.get((p.kind, p.gender), 99)):
        latest = _latest(captures, "standard_id", str(piece.id))
        revision = revisions.get(piece.id)
        needed = kc.bands_for(piece.f_min_hz, piece.f_max_hz)
        saved = {a["command_id"] for a in (revision.provenance.get("acquisitions") or [])} if revision else set()
        shown = latest.get(band) or next(iter(latest.values()), None)
        numbers = [f["number"] for f in (shown or {}).get("fixtures") or []]
        active = bool(generation and revision is not None and piece.current_revision_id == revision.id)
        views.append(dict(
            id=str(piece.id), label=piece.piece_label, kind=piece.kind, gender=piece.gender, gender2=piece.gender2,
            name=kc.piece_name(piece.kind, piece.gender), f_min_hz=piece.f_min_hz, f_max_hz=piece.f_max_hz,
            version=piece.version, bands=list(needed), fixtures_needed=kc.fixture_count(piece.kind, piece.gender),
            in_band=band in needed, state=_piece_state(piece, latest, revision, generation), active=active,
            captures={b: dict(command_id=c["command_id"], captured_at=c["captured_at"], summary=c["summary"],
                              current=c["calibration_check_id"] == current, fixtures=[f["number"] for f in c["fixtures"]])
                      for b, c in latest.items()},
            preview=dict(band=shown["band"], points=shown["preview"]) if shown else None,
            plane=kc.plane(piece.kind, piece.gender, numbers if len(numbers) == kc.fixture_count(piece.kind, piece.gender) else ["?", "?"], _numbers(row)),
            can_save=all(b in latest for b in needed) and {c["command_id"] for c in latest.values()} != saved,
            latest_revision=_revision_view(kit_id, piece, revision)))
    registered = {(p.kind, p.gender) for p in pieces}
    missing = [dict(kind=kind, gender=gender, name=kc.piece_name(kind, gender),
                    f_max_hz=3e9 if gender == "female" and kind in ("OPEN", "SHORT") else 6e9)
               for kind, gender in KIT_ORDER if (kind, gender) not in registered]
    ready = (details is not None and not missing and len(views) == len(REQUIRED_PIECES)
             and all(v["latest_revision"] and v["latest_revision"]["valid"] for v in views))
    activation = dict(expected_kit_version=details.version, revisions={v["id"]: v["latest_revision"]["id"] for v in views},
                      expected_standard_versions={v["id"]: v["version"] for v in views}) if ready else None
    fixtures = {}
    for capture in captures:
        if capture["subject"] == "fixture":
            view = fixtures.setdefault(capture["instrument_id"], dict(instrument_id=capture["instrument_id"],
                                                                     number=capture["number"], bands={}))
            view["bands"][capture["band"]] = dict(captured_at=capture["captured_at"], summary=capture["summary"],
                                                  current=capture["calibration_check_id"] == current)
    return dict(kit=dict(id=str(kit_id), number=characterization["kit_number"], name=characterization["kit_name"],
                         version=details.version if details else None, generation=generation,
                         hash=details.characterization_hash if details else None,
                         manifest=f"/api/production/instruments/{kit_id}/standards/manifest" if generation else None),
                band=band, bands=[dict(key=key, label=kc.BAND_LABELS[key], start_mhz=start / 1e6, stop_mhz=stop / 1e6,
                                       points=kc.band_profile(key).points, step_mhz=kc.STEP_HZ / 1e6)
                                  for key, (start, stop) in kc.BANDS.items()],
                torque=kc.TORQUE, pieces=views, missing=missing, fixtures=list(fixtures.values()),
                fixture_choices=_fixture_choices(uow),
                can_activate=bool(activation) and not all(v["active"] for v in views), activation=activation)


# ---- Arinst: server-built standards from the ACTIVE SMA-MF06 generation (plan §4) -------------------------------------

def _arinst_characterized(uow, snapshot, kit, payload) -> dict:
    """Measured standards of the active generation on the exact session grid, pinned by generation and hash.

    Refused (422, Russian) when the kit is not active, a piece has no published revision, or the grid leaves the
    stored curve (female OPEN/SHORT stop at 3 GHz). Never an ideal standard."""
    details = uow.session.get(RfDetailsRow, kit.id)
    if details is None or not details.characterization_generation:
        raise ValueError("Набор SMA-MF06 не активирован — нет опубликованных характеристик мер")
    if payload.standard_gender is None:
        raise ValueError("Укажите, какие меры подключаются: «розетка» (к кабелям с вилкой SMA) или «вилка»")
    profile = ArinstProfile.model_validate(snapshot["profile"])
    target = tuple(float(f) for f in profile.frequencies())
    kinds = ("OPEN", "SHORT", "LOAD", "THRU") if payload.transmission else ("OPEN", "SHORT", "LOAD")
    by_kind = {p.kind: p for p in RfKitRepository(uow.session).standards(kit.id) if p.gender == payload.standard_gender}
    generation, digest = details.characterization_generation, details.characterization_hash
    version = f"{generation}:{digest}"
    standards, pieces, labels = {}, [], {}
    for kind in kinds:
        piece = by_kind.get(kind)
        revision = (uow.session.get(RfStandardCharacterizationRow, piece.current_revision_id)
                    if piece is not None and piece.current_revision_id else None)
        if revision is None:
            raise ValueError(f"В активном наборе нет меры «{kc.piece_name(kind, payload.standard_gender)}»")
        try:
            standard = kc.arinst_standard(
                dict(id=piece.id, piece_label=piece.piece_label, kind=piece.kind, gender=piece.gender,
                     gender2=piece.gender2, f_min_hz=piece.f_min_hz, f_max_hz=piece.f_max_hz),
                dict(revision=revision.revision, sha256=revision.sha256, content=revision.content), target,
                kit_id=str(kit.id), kit_version=version, source=f"SMA-MF06 {kit.inventory_number}, поколение {generation}",
                orientation=payload.thru_orientation if kind == "THRU" else "forward")
        except VnaDataError as error:
            raise ValueError(str(error)) from error
        standards[kind] = kc.standard_json(standard)
        pieces.append(dict(kind=kind, standard_id=str(piece.id), label=piece.piece_label, revision=revision.revision,
                           sha256=revision.sha256, f_min_hz=revision.f_min_hz, f_max_hz=revision.f_max_hz))
        labels[kind] = f"{kc.piece_name(kind, piece.gender)} {piece.piece_label}"
    chosen = [by_kind[kind] for kind in kinds]
    context = dict(instrument_uid=snapshot["hardware_uid"], firmware=snapshot["firmware"],
                   profile_fingerprint=bench.fingerprint(profile.model_dump(mode="json")),
                   if_bandwidth_hz=profile.if_bandwidth_hz, kit_id=str(kit.id), kit_version=version,
                   fixture_fingerprint=snapshot["calibration_setup"]["fixture_fingerprint"],
                   reference_plane=snapshot["calibration_setup"]["reference_plane"],
                   orientation=snapshot["calibration_setup"]["orientation"], connection_id=snapshot["connection_id"],
                   standard_genders=[payload.standard_gender] * (2 if payload.transmission else 1),
                   usable_band_hz=[max(p.f_min_hz for p in chosen), min(p.f_max_hz for p in chosen)])
    try:
        CalibrationContext(**context)
    except (VnaDataError, TypeError) as error:
        raise ValueError(str(error)) from error
    snapshot["calibration_context"] = context
    snapshot["characterized_standards"] = standards
    snapshot["calibration_setup"].update(kit_generation=generation, kit_hash=digest,
                                         standard_gender=payload.standard_gender,
                                         thru_orientation=payload.thru_orientation, pieces=pieces)
    return labels


def _arinst_kit_stale(uow, snapshot) -> str:
    """A newer activation (or none) after the run pinned its generation: the run and its results are stale."""
    setup = (snapshot or {}).get("calibration_setup") or {}
    if setup.get("kit_generation") is None:
        return ""
    details = uow.session.get(RfDetailsRow, UUID(setup["kit_id"]))
    if details is None or (details.characterization_generation, details.characterization_hash) != (
            setup["kit_generation"], setup["kit_hash"]):
        return "Набор мер переактивирован после начала калибровки — начните калибровку Arinst заново"
    return ""


def _arinst_calibration_view(uow, row) -> dict:
    if row is None:
        return dict(valid=False, status="required")
    calibration = row.snapshot.get("calibration") or dict(valid=False, status="required")
    stale = _arinst_kit_stale(uow, row.snapshot)
    # Any calibration built on the pinned generation — acquiring, awaiting verification or already valid — is stale
    # once another generation is active; «required»/«blocked» hold nothing reusable and keep their own reason.
    if stale and calibration.get("status") not in ("required", "blocked"):
        return dict(valid=False, status="stale", reason=stale, coefficient_artifact_id=None)
    return calibration


def _arinst_kits(uow) -> list[dict]:
    """SMA-MF06 kits for the Arinst kit choice: the active generation's pieces and bands by gender."""
    kits = []
    for details in uow.session.scalars(select(RfDetailsRow).where(
            RfDetailsRow.kit_definition.in_((CHARACTERIZED_DEFINITION, LOADS_DEFINITION)))):
        card = uow.session.get(ProductionInstrumentRow, details.instrument_id)
        pieces = list(uow.session.scalars(select(RfKitStandardRow).where(
            RfKitStandardRow.kit_instrument_id == details.instrument_id)))
        current = {r.id: r for r in uow.session.scalars(select(RfStandardCharacterizationRow).where(
            RfStandardCharacterizationRow.id.in_([p.current_revision_id for p in pieces if p.current_revision_id])))} \
            if any(p.current_revision_id for p in pieces) else {}
        sets = []
        for gender in ("female", "male"):
            own = {p.kind: current.get(p.current_revision_id) for p in pieces if p.gender == gender}
            sol = [own.get(kind) for kind in ("OPEN", "SHORT", "LOAD")]
            if details.characterization_generation and all(sol):
                thru = own.get("THRU")
                sets.append(dict(gender=gender, sol_mhz=[max(r.f_min_hz for r in sol) / 1e6, min(r.f_max_hz for r in sol) / 1e6],
                                 thru_mhz=[thru.f_min_hz / 1e6, thru.f_max_hz / 1e6] if thru else None,
                                 pieces=[dict(kind=p.kind, label=p.piece_label, revision=current[p.current_revision_id].revision)
                                         for p in pieces if p.gender == gender and p.current_revision_id in current]))
        kits.append(dict(id=str(details.instrument_id), number=card.inventory_number if card else "",
                         name=card.name if card else "", generation=details.characterization_generation,
                         hash=details.characterization_hash, active=bool(details.characterization_generation),
                         sets=sets))
    return sorted(kits, key=lambda kit: kit["number"])


def _arinst_setup_view(row) -> dict | None:
    setup = (row.snapshot.get("calibration_setup") if row else None) or {}
    if setup.get("kit_generation") is None:
        return None
    return dict(kit_id=setup["kit_id"], generation=setup["kit_generation"], hash=setup["kit_hash"],
                standard_gender=setup["standard_gender"], pieces=setup["pieces"])


def _fixture_choices(uow) -> list[dict]:
    """Registered F–F adapters (role «Переход», both connectors розетка): the fixtures for male pieces. One over its mating
    resource holds no piece (`characterization_capture`) — its name says so here, before it is connected and swept."""
    both = (select(RfInterfaceRow.instrument_id).group_by(RfInterfaceRow.instrument_id)
            .having(func.count() == 2, func.sum((RfInterfaceRow.body == "розетка").cast(Integer)) == 2))
    rows = uow.session.scalars(select(ProductionInstrumentRow).join(
        RfDetailsRow, RfDetailsRow.instrument_id == ProductionInstrumentRow.id).where(
        RfDetailsRow.role == "adapter", ProductionInstrumentRow.id.in_(both))
        .order_by(ProductionInstrumentRow.inventory_number))
    details = RfRepository(uow.session).list()
    # SMA female-female adapters are never used (owner, 03.12.2026): only 3.5 mm F–F fixtures.
    cards = {card.id: card for card in rows if not _is_sma_ff(details.get(card.id, RfDetails()))}
    usage = MatingRepository(uow.session).usage(list(cards), cards, details)
    return [dict(instrument_id=str(card.id), number=card.inventory_number,
                 name=" — ".join(filter(None, (card.name, resource_problem(*usage[card.id]))))) for card in cards.values()]
