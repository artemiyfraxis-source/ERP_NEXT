"""Read-only composition of the pinned assembly, authoritative norm and RF registry."""

from dataclasses import replace
from datetime import datetime
from typing import Annotated, Callable
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException

from app.modules.production.api import production_uow_factory, techcards_uow_factory
from app.modules.production.autoplan_api import references_uow_factory
from app.modules.production.domain import ProductionValidationError
from app.modules.production.mating_infrastructure import MatingRepository
from app.modules.production.matings import resource_problem, resource_refusal
from app.modules.production.rf_infrastructure import RfRepository
from app.modules.production.rf_interfaces import RfDetails, parse_interfaces
from app.modules.production.vna_sessions import FILE_POINTS_MAX
from app.modules.production.adapter_band import correction_sweeps
from app.modules.production.adapter_files import adapter_file_problem
from app.modules.production.instrument_norms import vna_model
from app.modules.production.vna_bench import VNA_MODEL
from app.modules.production.vna_port_adapters import PortOrder, StatedPorts, adapters_turned, cables_in_order, in_use
from app.modules.production.vna_port_cables import PortCablesRepository
from app.modules.production.vna_planner import (RfAsset, _find_port_adapters, band_judgement, plan_connections,
                                                rf_data_unconfirmed)
from app.modules.production.vna_profiles import derive_profile
from app.modules.production.vna_characterization import characterization_band
from app.modules.references.coax_vswr import cable_card, components_of, customer_of, parse_number, table_covers
from app.shared.clock import SHOP_TZ, as_utc, shop_now
from app.shared.http_auth import Principal, production_overview_principal
from . import vna_band_correction as band_correction
from .coax_vswr_api import CoaxRefs, _task_etk, coax_config, task_norm
from .otk_sample import ETK_UNREAD_REFUSAL, read_task_etk

router = APIRouter(prefix="/api/production", tags=["production"])


def _dut_interfaces(coax, rows):
    result, problems = [], []
    for key, label in (("sideA", "А"), ("sideB", "Б")):
        article = str((coax.get(key) or {}).get("article") or "").strip().casefold()
        matching = [row for row in rows if article and str(row.get("coaxArticle") or row.get("Артикул") or "").strip().casefold() == article]
        candidates = set()
        for row in matching:
            ports = parse_interfaces(str(row.get("coaxType") or row.get("Тип/Серия") or ""))
            ohms, maximum = parse_number(row.get("Волновое сопротивление, Ом")), parse_number(row.get("Частота до, ГГц"))
            if len(ports) == 1 and ohms and maximum:
                candidates.add(replace(ports[0], impedance_ohm=ohms, f_max_ghz=maximum, f_confirmed=True,
                                       f_source="Справочник коаксиальных разъёмов"))
            else:
                candidates.add(None)
        if len(candidates) != 1 or None in candidates:
            problems.append(f"Сторона {label}: интерфейс, сопротивление или полоса разъёма не определены однозначно в справочнике")
        else:
            result.append(next(iter(candidates)))
    return tuple(result), problems


def _unverified(item, now) -> str | None:
    """Why a measuring instrument may not be used for acceptance now (None — it may)."""
    if item.kind.value != "Средство измерений":
        return None
    try:
        item.validate_for(now)
    except ProductionValidationError as error:
        return str(error)
    return None


def _available(item, registry, now):
    # Verification does not decide availability (owner: warn, don't block while testing); the plan is qualified instead.
    seen = set()
    current = item
    while current is not None:
        if current.id in seen or current.status.value == "Не используется":
            return False
        seen.add(current.id)
        if current.parent_id is None:
            # Shared accessories depend only on their own status; linked ones still inherit the parent chain.
            return True
        current = registry.get(current.parent_id)
        if current is None:
            return False
    return False


def _gamma_basis(asset, covered, band_ghz) -> str:
    """What bounds the |Γ| of an adapter with unconfirmed maker data over the WHOLE band (review #1140) — the bench's
    rule (`adapter_band`): its own measurement file, else its assigned norm, else both together; '' — nothing does,
    the adapter is not planned. A pooled card's file is no piece's own."""
    if asset.id in covered:
        return "файл"
    judged = band_judgement(asset, band_ghz)
    return judged.source if judged.covered else ""


def _calibration_kit_ids(chains) -> list[UUID]:
    """Kits the chosen chain calibrates with; an unused registry kit never qualifies the plan."""
    connections = chains.get("calibration_connections") or []
    entries = [connections] if isinstance(connections, dict) else connections
    return list(dict.fromkeys(UUID(entry["kit_id"]) for entry in entries if entry.get("kit_id")))


def _two_port(chains: dict) -> bool:
    return chains.get("status") != "blocked" and chains.get("mode") == "two_port"


def _port_order(vna_id, registry, details, stated: StatedPorts | None) -> PortOrder:
    """The stated order of the ports, judged by the cards the bench chooses (`vna_bench_api._find_port_adapters`): what the plan
    leaves out — a worn adapter that is taken off — changes no order."""
    if stated is None:
        return PortOrder()
    cables = [key for key, item in registry.items() if item.parent_id == vna_id and in_use(item)
              and details.get(key, RfDetails()).role == "test_cable"]
    void = cables_in_order(cables, stated)[1] or len(cables) != 2
    children = [(key, item.inventory_number, details.get(key, RfDetails()), in_use(item)) for key, item in registry.items()
                if item.parent_id in (vna_id, *cables) and key not in cables]
    return PortOrder(None if void else stated.cables, adapters_turned(children, stated)[0])


def _plan_within_resource(instrument, dut, assets, band_ghz, worn: dict[UUID, str],
                          without: frozenset[int] = frozenset(), order: PortOrder = PortOrder()) -> dict:
    """The connections of a КБ without the adapters over their mating resource (`worn` — {card: «ресурс исчерпан: 500
    из 500»}, owner: never a stand link): to the planner they are not available, so it takes another. When no two-port
    chain is left without them, `resource_refusal` names the very ones the plan would have taken — the bench measures a
    КБ by two ports only and refuses with these words; a one-port plan of the ОТК session says them as a warning."""
    chains = plan_connections(instrument, dut, [replace(a, available=False) if a.id in worn else a for a in assets],
                              band_ghz, band_rule=True, without=without, order=order)
    if not worn or _two_port(chains):
        return chains
    whole = plan_connections(instrument, dut, assets, band_ghz, band_rule=True, without=without, order=order)
    named = {str(a.id): f"{a.number or a.label}: {worn[a.id]}" for a in assets if a.id in worn}
    steps = [step for connection in whole["measurement_connections"] for step in connection["steps"]]
    refusal = resource_refusal("; ".join(dict.fromkeys(
        named[step["instrument_id"]] for step in steps if step["instrument_id"] in named)))
    if not refusal or not _two_port(whole):
        return chains
    key = "problems" if chains["status"] == "blocked" else "warnings"
    return {**chains, key: [refusal, *chains[key]], "resource_refusal": refusal}


STAND_LOSS_UNDEFINED = "Норма затухания на 18 ГГц не определена — перевыпустите ЭТК изделия"


def stand_loss_defined(norm, top_mhz: float) -> bool:
    """A loss norm at the stand's top (03.12.2026): the customer's `lossMaxDb`, or the cable's maximum-loss table
    (`cable.attenuationMax`, ETK since 02.12) covering that frequency. Older snapshots carry only the loss at the top of
    the components' band — judging by it would be looser than the passport's norm at 18 ГГц."""
    if parse_number((customer_of(norm) or {}).get("lossMaxDb")):
        return True
    cable = norm.get("cable") if isinstance(norm.get("cable"), dict) else {}
    curve = tuple(sorted((float(freq), float(loss)) for freq, loss in cable.get("attenuationMax") or ()
                         if parse_number(freq) and parse_number(loss)))
    return bool(curve) and table_covers(curve, top_mhz)


@router.get("/vna-plan")
def vna_plan_view(task_id: UUID, operation_id: UUID, instrument_id: UUID,
                  principal: Annotated[Principal, Depends(production_overview_principal)],
                  now: Annotated[datetime, Depends(shop_now)],
                  factory: Annotated[Callable, Depends(production_uow_factory)],
                  techcards_factory: Annotated[Callable | None, Depends(techcards_uow_factory)],
                  refs_factory: Annotated[Callable | None, Depends(references_uow_factory)]):
    return vna_plan(task_id, operation_id, instrument_id, principal, now, factory, techcards_factory, refs_factory)


def vna_plan(task_id: UUID, operation_id: UUID, instrument_id: UUID, _principal: Principal | None, now: datetime,
             factory: Callable, techcards_factory: Callable | None, refs_factory: Callable | None,
             without: frozenset[int] = frozenset(), grid: tuple[float, ...] = ()) -> dict:
    """The plan of a КБ. `without` — the configuration of the bench session that asks: the ports it was opened without a
    permanent adapter on (`plan_connections`); the ОТК session and the page of the plan have no such choice. `grid` — the
    frequencies that session sweeps, when they are not the КБ's own: a session on the instrument grid."""
    with factory() as uow:
        task = uow.production.get(task_id)
        if task is None:
            raise HTTPException(404, "Задание не найдено")
        if not any(operation.id == operation_id for operation in task.operations):
            raise HTTPException(404, "Операция не принадлежит заданию")
        registry = {item.id: item for item in uow.instruments.list()}
        if instrument_id not in registry:
            raise HTTPException(404, "ВАЦ не найден")
        stated = PortCablesRepository(uow.session).stated(instrument_id)
        repository = RfRepository(uow.session)
        details = repository.list()
        # A filename alone is insufficient: require two-port data, 50 ohms and complete band coverage.
        characterizations = {}
        # Every adapter's newest file: a card of one piece may be corrected by it, an unconfirmed one bounded by it; a
        # pooled card's file is read only to say it belongs to no piece (`adapter_band`).
        candidates = [key for key, rf in details.items() if rf.role == "adapter" and key in registry]
        for item_id, file_id, content in repository.characterization_files(candidates):
            characterized_band = characterization_band(content)
            if characterized_band:
                characterizations[item_id] = (file_id, characterized_band)
    read = read_task_etk(techcards_factory, task, reader=_task_etk)
    if read.unread:   # ЭТК не прочитана — нормы нет, плана замера нет
        raise HTTPException(409, ETK_UNREAD_REFUSAL)
    document, etk, current = read.document, read.etk, read.current
    refs = CoaxRefs(refs_factory)
    norm = task_norm(document, current, etk.get("current_revision"), refs, now)
    coax = coax_config(document) or {}
    loaded = refs.get()
    rows, cards, _ = loaded or ((), (), ())
    component_norm = components_of(norm)
    cable = component_norm.get("cable") or norm.get("cable") or {}
    card = cable_card(cards, str(cable.get("name") or coax.get("cableArt") or coax.get("cableName") or ""))
    velocity_pct = card.params.get("velocity_pct") if card else None
    length = component_norm.get("lengthM") or norm.get("lengthM")
    rf = details.get(instrument_id, RfDetails())
    band = (rf.f_min_ghz, min(p.f_max_ghz for p in rf.interfaces)) if (
        rf.confirmed and rf.f_min_ghz is not None and len(rf.interfaces) == 2 and all(p.f_max_ghz is not None for p in rf.interfaces)) else None
    profile = derive_profile(norm, length_m=length, velocity_factor=float(velocity_pct) / 100 if velocity_pct else None,
                             # Р-4 (прил. А.2): the VNA's maximum, but no more than a sweep file ERP can store (6 МиБ).
                             max_points=min(rf.max_points, FILE_POINTS_MAX) if rf.confirmed and rf.max_points else None,
                             instrument_band_ghz=band)
    if profile.get("stand_top_mhz") and not stand_loss_defined(norm, float(profile["stand_top_mhz"])):
        # Координатор 08.12.2026 (ревью #1261): без таблицы потерь кабеля норма затухания на 18 ГГц не определена —
        # судить по норме верха полосы (26,5 ГГц, мягче) нельзя; клип отказывает.
        profile = {**profile, "status": "blocked", "problems": [*profile["problems"], STAND_LOSS_UNDEFINED]}
    dut, problems = _dut_interfaces(coax, rows)
    if card is None or card.params.get("impedance_ohm") != 50:
        problems.append("Не подтверждено волновое сопротивление кабеля 50 Ом")
    assets = [RfAsset(item.id, f"{item.inventory_number} · {item.name}", details.get(item.id, RfDetails()),
                      item.quantity, _available(item, registry, now), parent_id=item.parent_id,
                      number=item.inventory_number) for item in registry.values()]
    instrument = next(a for a in assets if a.id == instrument_id)
    low, high = profile["band_mhz"]
    if not problems and low is not None and high is not None and 0 < low < high:
        band_ghz = (low / 1000, high / 1000)
        # The bench corrects by a file only while it holds (12 months / 100 matings / applicability to the top of the
        # band, `adapter_file_problem`) — asked of every card of one piece with confirmed data, as the bench asks it.
        selected = registry[instrument_id]
        model = vna_model(f"{selected.name} {selected.doc_designation or ''}") or VNA_MODEL
        today = as_utc(now).astimezone(SHOP_TZ).date()
        # The mating resource is asked of the stand adapters only: the permanent port adapters, as the planner picks them,
        # sit inside the calibration (coordinator 22.12.2026: no stop by their resource until the owner decides). A plan
        # the planner refuses for those adapters keeps its own reason.
        order = _port_order(instrument_id, registry, details, stated)
        permanent, unfit = _find_port_adapters(instrument, assets, band_ghz, without, order.turned)
        inside = {a.id for a in permanent or () if a is not None}
        asked = [] if unfit else [key for key, one in details.items()
                                  if one.role == "adapter" and key in registry and key not in inside]
        # What an adapter file has to reach, asked as the bench asks it (`correction_sweeps`). A КБ in its own session is swept to
        # the very ends of its band; for one on the instrument grid the plan asks for them too while the switch is off.
        band_hz = (low * 1e6, high * 1e6)
        swept = grid if grid and band_correction.enabled() else band_hz
        with factory() as uow:
            problems_of = {key: problem for key, (file_id, _) in characterizations.items()
                           if registry[key].quantity == 1 and not rf_data_unconfirmed(details[key])
                           and (problem := adapter_file_problem(uow, registry[key], details[key], file_id, today,
                                                                high * 1e6, model, swept))}
            usage = MatingRepository(uow.session).usage(asked, registry, details)
        worn = {key: text for key, (used, limit) in usage.items() if (text := resource_problem(used, limit))}
        # The file corrects the adapter over the band as the bench resamples it (its first point held down to 1 МГц).
        covered = {key for key, (_, (start, stop)) in characterizations.items() if key not in problems_of
                   and correction_sweeps((start * 1e9, stop * 1e9), swept, band_hz, registry[key].quantity)}
        assets = [replace(a, file_band_ghz=characterizations[a.id][1] if a.id in characterizations else None,
                          file_problem=problems_of.get(a.id, "")) for a in assets]
        # An uncorrected adapter is bounded by its file's own span only (no hold).
        whole = {key for key, (_, (start, stop)) in characterizations.items()
                 if registry[key].quantity == 1 and start <= band_ghz[0] and stop >= band_ghz[1]}
        assets = [replace(a, characterization_file_id=characterizations[a.id][0]
                          if a.id in covered and not rf_data_unconfirmed(a.rf) else None,
                          gamma_basis=_gamma_basis(a, whole, band_ghz) if rf_data_unconfirmed(a.rf) else "")
                  for a in assets]
        chains = _plan_within_resource(instrument, dut, assets, band_ghz, worn, without, order)
    else:
        chains = dict(status="blocked", problems=problems or ["Не задана полоса нормы"], method=None,
                      calibration_connections=[], measurement_connections=[], calibration_plane=[], automatic_acceptance=False)
    status = "blocked" if profile["status"] == "blocked" or chains["status"] == "blocked" else chains["status"]
    # The selected analyser is checked on its own, not through accessory availability: a VNA moved to «Принадлежность»
    # or not confirmed as a VNA blocks the plan; one without valid verification may still be planned but never for acceptance.
    selected = registry[instrument_id]
    if selected.kind.value != "Средство измерений" or rf.role != "vna" or not rf.confirmed:
        chains = {**chains, "problems": [*chains.get("problems", []),
                  f"{selected.inventory_number} не подтверждён в реестре как ВАЦ (средство измерений с разъёмами портов)"]}
        status = "blocked"
    else:
        calibration = [registry[key] for key in _calibration_kit_ids(chains) if key in registry]
        notes = [f"{item.inventory_number} без действующей поверки: {reason}"
                 for item in (selected, *calibration) if (reason := _unverified(item, now))]
        if notes:
            chains = {**chains, "problems": [*chains.get("problems", []), *notes,
                      "Замер по такому плану не идёт в автоматическую приёмку"]}
            if status == "ready":
                status = "qualified"
    if chains.get("mode") == "one_port_reversal":
        profile = {**profile, "traces": ["S11"], "required_orientations": ["А", "Б"], "one_attempt": True}
    return dict(status=status, label={"ready": "План подготовлен", "blocked": "Нужны исходные данные", "qualified": "Требуется согласование метода"}[status],
                task_id=str(task_id), operation_id=str(operation_id), instrument_id=str(instrument_id), etk=etk,
                profile=profile, chains=chains, automatic_acceptance=status == "ready")
