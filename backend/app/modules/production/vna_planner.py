"""Bounded joint allocation of two RF paths, including a realizable calibration."""

from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass
from itertools import product
from uuid import UUID

from .adapter_band import AdapterBand, adapter_band, pooled_file_text
from .instrument_norms import norm_by_id
from .rf_interfaces import RfDetails, RfInterface, mates
from .vna_port_adapters import StatedPorts, port_adapter_sides, port_cables, select_port_adapters
from .rf_kit_characterization import CHARACTERIZED_DEFINITION, LOADS_DEFINITION

# SMA-MF06 keeps its 50-ohm loads in both states: loads only (СИ.004 as delivered) and, after activation of the measured
# standards, the characterized SOL kit. Activation only adds Arinst SOL use; it never takes the DUT loads away.
SMA_MF06_LOAD_KITS = (("load_kit", LOADS_DEFINITION), ("solt_kit", CHARACTERIZED_DEFINITION))


@dataclass(frozen=True)
class RfAsset:
    id: UUID
    label: str
    rf: RfDetails
    quantity: int = 1
    available: bool = True
    characterization_file_id: UUID | None = None
    parent_id: UUID | None = None
    number: str = ""
    # Adapters with unconfirmed maker data only: what bounds their |Γ| over the whole band — "файл" (own measurement),
    # "норма" (assigned norm), "файл и норма" or "" (nothing: never planned). Set by the caller, which knows files and norms.
    gamma_basis: str = ""
    # The span (ГГц) of the card's newest «Замер ВАЦ» file, also for a pooled card (whose file belongs to no piece).
    file_band_ghz: tuple[float, float] | None = None
    # Why that file does not hold (12 months / 100 matings / applicability, `adapter_file_problem`): then no correction.
    file_problem: str = ""


@dataclass(frozen=True)
class Leg:
    asset: RfAsset
    entry: int

    @property
    def end(self):
        return self.asset.rf.interfaces[1 - self.entry]


def _covers(asset, band):
    rf = asset.rf
    return (asset.available and asset.quantity >= 1 and rf.confirmed and bool(rf.interfaces)
            and rf.f_min_ghz is not None and rf.f_min_ghz <= band[0]
            and all(p.f_confirmed and p.impedance_ohm == 50 and p.f_max_ghz is not None
                    and p.f_max_ghz >= band[1] for p in rf.interfaces))


def _unconfirmed_adapter(asset, band, *, unbased=False):
    """An adapter whose RF data are not confirmed (prod 03.12.2026: every simple SMA/N/TNC/BNC adapter) but whose known
    data do not contradict the band: 50 Ом, any KNOWN f_max/f_min covering it, and a file or norm bounding its |Γ| over
    the whole band (review #1140; `unbased` only to name the adapters a plan would need). Used only when no confirmed
    chain exists, only after the calibration and never corrected (coordinator 03.12.2026)."""
    rf = asset.rf
    return (asset.available and asset.quantity >= 1 and rf.role == "adapter" and len(rf.interfaces) == 2
            and rf_data_unconfirmed(rf) and (rf.f_min_ghz is None or rf.f_min_ghz <= band[0])
            and (unbased or bool(asset.gamma_basis))
            and all(p.impedance_ohm == 50 and (p.f_max_ghz is None or p.f_max_ghz >= band[1]) for p in rf.interfaces))


def rf_data_unconfirmed(rf: RfDetails) -> bool:
    """The maker's RF data of a card are not confirmed: the card itself or any interface's f_max."""
    return not (rf.confirmed and all(p.f_confirmed and p.f_max_ghz is not None for p in rf.interfaces))


def frequency_limit_note(rf: RfDetails) -> str:
    return "; предел частоты не указан" if any(p.f_max_ghz is None for p in rf.interfaces) else ""


def _unconfirmed_note(asset):
    return (f"Переход {asset.number or asset.label} — данные производителя не подтверждены: замер без поправки, "
            f"неопределённость расширена" + frequency_limit_note(asset.rf))


def band_judgement(asset: RfAsset, band_ghz: tuple[float, float], corrected: bool = False,
                   file_problem: str = "") -> AdapterBand:
    """The bench's rule (`adapter_band`) for one planned adapter: its file span, its assigned norm, its card's quantity."""
    file_hz = (asset.file_band_ghz[0] * 1e9, asset.file_band_ghz[1] * 1e9) if asset.file_band_ghz else None
    return adapter_band((band_ghz[0] * 1e9, band_ghz[1] * 1e9), file_hz=file_hz, norm=norm_by_id(asset.rf.norm_id),
                        quantity=asset.quantity, corrected=corrected, file_problem=file_problem)


def _band_refusals(paths, planes, band_ghz, cache: dict) -> list[str]:
    """As the bench (`vna_bench_api._stand_adapters`) will judge the post-calibration adapters: from each VNA port
    outward an adapter is corrected while it and every one before it have their own file over the band (confirmed data,
    a card of one piece, a file that holds); an uncorrected one whose file and norm leave part of the band uncovered
    refuses the КБ — naming, as the bench does, why its file does not hold when that is the reason.
    `cache` — the reasons per (adapter, corrected, reason) within one plan."""
    refusals = []
    for path, plane in zip(paths, planes):
        blocked = False
        for leg in path[plane:]:
            asset = leg.asset
            # the bench's order (`_judge_adapter`): pooled file, unconfirmed data, an uncorrected one closer, the file
            own_check = not blocked and asset.quantity <= 1 and not rf_data_unconfirmed(asset.rf)
            corrected = own_check and _has_characterization(asset)
            blocked |= not corrected
            problem = asset.file_problem if own_check else ""
            key = (asset.id, corrected, problem)
            if key not in cache:
                judged = band_judgement(asset, band_ghz, corrected, problem)
                cache[key] = "" if judged.covered else f"Переход стенда {leg.asset.number or leg.asset.label}: {judged.text}"
            if cache[key] and cache[key] not in refusals:
                refusals.append(cache[key])
    return refusals


def _pooled_notes(adapters) -> list[str]:
    """A pooled card (quantity > 1) with a file: the file is not taken as the piece's own characterization."""
    return [f"Переход {a.number or a.label}: {pooled_file_text(a.quantity)}"
            for a in {a.id: a for a in adapters}.values() if a.quantity > 1 and a.file_band_ghz is not None]


def _precision_target(end, target):
    """A plain SMA DUT never mates a precision 3.5 mm end directly (owner, 03.12.2026)."""
    return mates(end, target) and not (target.series == "SMA" and end.series == "3.5mm")


def _paths(start, target, assets, *, max_depth, max_states, max_paths, strict=False):
    """strict: `start` is a precision plane end; the first item must mate it with a 3.5 mm end, not an SMA one."""
    reaches = _precision_target if strict else mates
    queue = deque([(start, ())])
    paths, visited = [], 0
    while queue and visited < max_states and len(paths) < max_paths:
        end, path = queue.popleft()
        visited += 1
        if reaches(end, target):
            paths.append(path)
        if len(path) >= max_depth:
            continue
        counts = Counter(leg.asset.id for leg in path)
        for asset in assets:
            if counts[asset.id] >= asset.quantity:
                continue
            for entry, connector in enumerate(asset.rf.interfaces):
                if mates(end, connector) and not (strict and not path and connector.series != "3.5mm"):
                    # Reversing an electrically symmetric item produces the same route.
                    if entry == 1 and asset.rf.interfaces[0] == asset.rf.interfaces[1]:
                        continue
                    queue.append((asset.rf.interfaces[1 - entry], (*path, Leg(asset, entry))))
                    if len(queue) + visited >= max_states:
                        break
            if len(queue) + visited >= max_states:
                break
    return paths, bool(queue)


def _kit_connections(kit, ends):
    rf = kit.rf
    if rf.role == "auto_calibration":
        for order in ((0, 1), (1, 0)):
            if all(mates(end, rf.interfaces[p]) for end, p in zip(ends, order)):
                return "АКМ", [dict(kind="АКМ", port=i + 1, standard=f"Порт {p + 1} АКМ",
                                    kit_id=str(kit.id), kit_label=kit.label) for i, p in enumerate(order)]
        return None
    if rf.role != "solt_kit" or rf.kit_definition != "6650F27-full":
        return None
    # A kit label alone never implies its contents. Both interfaces and the full definition must agree.
    by_body = {p.body: p for p in rf.interfaces if p.series == "3.5mm"
               and p.center == ("штырь" if p.body == "вилка" else "гнездо")}
    if len(by_body) != 2:
        return None
    standards = []
    genders = []
    for i, end in enumerate(ends, 1):
        matching = next((p for p in by_body.values() if mates(end, p)), None)
        if matching is None:
            return None
        genders.append(matching.body)
        for kind, label in (("OPEN", "Холостой ход"), ("SHORT", "Короткое замыкание"), ("LOAD", "Согласованная нагрузка")):
            standards.append(dict(kind=kind, port=i, standard=f"{label}, {matching.label}",
                                  kit_id=str(kit.id), kit_label=kit.label))
    thru = "MA6666A-11" if genders == ["вилка", "вилка"] else "MA6666B-11" if genders == ["розетка", "розетка"] else "MA6666C-11"
    standards.append(dict(kind="THRU", ports=[1, 2], standard=thru, kit_id=str(kit.id), kit_label=kit.label,
                          interfaces=genders, directions=["1 → 2", "2 → 1"]))
    return "SOLT 6650F27", standards


def _is_sma_ff(asset):
    ports = asset.rf.interfaces
    return len(ports) == 2 and all(p.series == "SMA" and p.center == "гнездо" for p in ports)


def _usable_links(eligible):
    # SMA female-female adapters are not used (owner, 03.12.2026), whatever the registry says.
    return [a for a in eligible if a.rf.role in ("adapter", "test_cable") and len(a.rf.interfaces) == 2
            and not (a.rf.role == "adapter" and _is_sma_ff(a))]


def _find_port_adapters(instrument, assets, band, without=(), stated: StatedPorts | None = None):
    """(adapters of ports 1 and 2 | None for the old cable-end plane, problem text | None).

    A permanent port adapter is a 3,5 мм M–F child card of the VNA (the registry keeps the VNA's accessories as its
    children; only a measuring instrument can be a parent) or of a port cable, should the registry allow it later.
    `without` — the ports the bench session was opened without one on: None in their place. `stated` — what a person said stands
    on the ports (`vna_port_adapters`)."""
    cables = {a.id for a in assets if a.rf.role == "test_cable"}
    known = [a for a in assets if (a.parent_id == instrument.id or a.parent_id in cables) and a.id != instrument.id]
    children, idle = ([(a.id, a.number, a.rf) for a in known if (a.available and a.quantity >= 1) == usable] for usable in (True, False))
    # What is out of use is asked about a stated adapter only: without a statement the plan stays as it was.
    chosen, problem = select_port_adapters(children, without, idle if stated is not None else (), stated)
    if problem:
        return None, problem
    by_id = {a.id: a for a in known}
    chosen = [None if key is None else by_id[key] for key in chosen]
    if not chosen:
        return None, None
    for item in chosen:
        if item is not None and not _covers(item, band):
            return None, f"Постоянный переход порта {item.label} не покрывает рабочую полосу нормы"
    return tuple(chosen), None


def _of_the_port(links, own_cable):
    """The accessories a path of one port may take: with a stated cable, no other test cable."""
    return links if own_cable is None else [a for a in links if a.rf.role != "test_cable" or a.id == own_cable]


def _cable_routes(port, target, links, limits):
    """A bench session opened without the permanent adapter on this port: the АКМ sat on the free end of the port cable, so
    every path is one cable + post-calibration adapters (the taken-off adapter among them, as any other)."""
    adapters = [a for a in links if a.rf.role == "adapter"]
    cables = [Leg(cable, entry) for cable in links if cable.rf.role == "test_cable"
              for entry, connector in enumerate(cable.rf.interfaces) if mates(port, connector)]
    tails = {end: _paths(end, target, adapters, **limits) for end in dict.fromkeys(leg.end for leg in cables)}
    combined = sorted(((leg, *tail) for leg in cables for tail in tails[leg.end][0]), key=len)
    return combined[:limits["max_paths"]], any(cut for _, cut in tails.values())


def _port_routes(port, permanent, target, links, limits, at_cable=False):
    """Paths from a VNA port to the DUT end. With a permanent port adapter every path is cable(s) + adapter +
    post-calibration adapters, and the adapter's outer end is the only possible calibration plane. `at_cable` — the
    session has none on this port: `_cable_routes`."""
    if at_cable:
        return _cable_routes(port, target, links, limits)
    if permanent is None:
        return _paths(port, target, links, **limits)
    inner, outer = port_adapter_sides(permanent.rf)
    # Only port cables sit between the VNA port and its permanent adapter (the bench refuses anything else there).
    # An adapter bound to a cable card sits on that very cable.
    cables = [a for a in links if a.rf.role == "test_cable"]
    own = [a for a in cables if a.id == permanent.parent_id]
    prefixes, cut = _paths(port, permanent.rf.interfaces[inner], own or cables, **limits)
    tails, cut_tail = _paths(permanent.rf.interfaces[outer], target, [a for a in links if a.rf.role == "adapter"],
                             strict=True, **limits)
    combined = sorted(((*prefix, Leg(permanent, inner), *tail) for prefix in prefixes for tail in tails), key=len)
    return combined[:limits["max_paths"]], cut or cut_tail


def _planes(path, permanent, at_cable=False):
    if at_cable:
        return (1,)
    if permanent is None:
        return range(len(path), -1, -1)
    return (next(i for i, leg in enumerate(path) if leg.asset.id == permanent.id) + 1,)


def _visible(path, plane, permanent):
    """Legs listed to the operator (the permanent adapter is not a stand adapter) and the plane among them."""
    if permanent is None:
        return list(path), plane
    return [leg for leg in path if leg.asset.id != permanent.id], plane - 1


def _two_port_plan(instrument: RfAsset, dut: tuple[RfInterface, RfInterface], assets: list[RfAsset],
                     band_ghz: tuple[float, float], *, max_depth=4, max_states=4000, max_paths=96,
                     permanent=(None, None), at_cable=(False, False), own_cables=(None, None), unconfirmed=False, unbased=False,
                     band_rule=False) -> dict:
    """`band_rule`: the caller set every asset's file span and characterization (`vna_plan_api`) — a chain whose
    post-calibration adapter the bench would refuse (`_band_refusals`) is not planned; with no other chain the plan is
    blocked with the bench's reason (`band_refusals`). `at_cable` — per port, `_port_routes`; `own_cables` — per port the stated
    cable, `_of_the_port`."""
    limits = dict(max_depth=max_depth, max_states=max_states, max_paths=max_paths)
    def blocked(message, **extra):
        return dict(status="blocked", problems=[message], calibration_connections=[], measurement_connections=[],
                    calibration_plane=[], method=None, automatic_acceptance=False, **extra)

    if len(dut) != 2 or any(p.impedance_ohm != 50 or p.f_max_ghz is None or p.f_max_ghz < band_ghz[1] for p in dut):
        return blocked("Интерфейсы изделия должны иметь подтверждённые 50 Ом и покрывать всю полосу нормы")
    if instrument.rf.role != "vna" or len(instrument.rf.interfaces) != 2 or not _covers(instrument, band_ghz):
        return blocked("ВАЦ недоступен либо его ВЧ-интерфейсы и рабочая полоса не подтверждены")
    fixed = {a.id for a in permanent if a is not None}
    eligible = sorted((a for a in assets if a.id != instrument.id and a.id not in fixed and _covers(a, band_ghz)), key=lambda a: (
        a.rf.role != "test_cable", a.label, str(a.id)))
    # Among them an adapter with its own file first, then one with a norm (review #1140).
    loose = sorted((a for a in assets if unconfirmed and a.id != instrument.id and a.id not in fixed
                    and _unconfirmed_adapter(a, band_ghz, unbased=unbased)),
                   key=lambda a: (a.gamma_basis != "файл", a.label, str(a.id)))
    unsure = {a.id for a in loose}
    links = _usable_links(eligible + loose)
    kits = sorted((a for a in eligible if a.rf.role in ("auto_calibration", "solt_kit")),
                  key=lambda a: (a.rf.role != "auto_calibration", a.label))
    if not kits:
        return blocked("Нет доступного подтверждённого АКМ или полного 6650F27 на всю полосу нормы")
    routes = [_port_routes(p, perm, d, _of_the_port(links, own), limits, at)
              for p, d, perm, at, own in zip(instrument.rf.interfaces, dut, permanent, at_cable, own_cables)]
    truncated = any(result[1] for result in routes)
    best = refused = None
    judged = {}
    for paths in product(routes[0][0], routes[1][0]):
        counts = Counter(leg.asset.id for path in paths for leg in path)
        if any(counts[leg.asset.id] > leg.asset.quantity for path in paths for leg in path):
            continue
        # Every prefix is a possible calibration plane; remaining legs are post-calibration adapters.
        for planes in product(*(_planes(path, perm, at) for path, perm, at in zip(paths, permanent, at_cable))):
            if any(any(leg.asset.rf.role != "adapter" for leg in path[n:]) for path, n in zip(paths, planes)):
                continue
            # An adapter with unconfirmed data never sits inside the calibration: it stays a visible, uncorrected item.
            if any(leg.asset.id in unsure for path, n in zip(paths, planes) for leg in path[:n]):
                continue
            ends = tuple(path[n - 1].end if n else port for path, n, port in zip(paths, planes, instrument.rf.interfaces))
            refusals = None
            for kit in kits:
                calibration = _kit_connections(kit, ends)
                if calibration is None:
                    continue
                if refusals is None:
                    refusals = _band_refusals(paths, planes, band_ghz, judged) if band_rule else []
                method, standards = calibration
                after = sum(len(path) - n for path, n in zip(paths, planes))
                cables = sum(any(leg.asset.rf.role == "test_cable" for leg in path) for path in paths)
                adapters = sum(leg.asset.rf.role == "adapter" and leg.asset.id not in fixed for path in paths for leg in path)
                doubtful = sum(leg.asset.id in unsure for path in paths for leg in path)
                normed = sum(leg.asset.id in unsure and leg.asset.gamma_basis != "файл" for path in paths for leg in path)
                score = (doubtful, normed, after > 0, method != "АКМ", -cables, adapters, after, sum(map(len, paths)))
                if refusals:
                    # The chain this plan would have taken; the bench refuses it — its reason is the plan's.
                    if refused is None or score < refused[0]:
                        refused = (score, refusals)
                    continue
                if best is None or score < best[0]:
                    best = (score, paths, planes, ends, method, standards, kit)
    if best is None and refused is not None:
        return dict(blocked(refused[1][0], search_limited=truncated), problems=list(refused[1]),
                    band_refusals=list(refused[1]))
    if best is None:
        return blocked("Не найдены две совместимые цепи с доступным количеством принадлежностей и калибровочным проходом",
                       search_limited=truncated)
    _, paths, planes, ends, method, standards, kit = best
    slots = Counter()
    measurements, calibration_paths, plane_labels = [], [], []
    for i, (path, plane, end, target, perm) in enumerate(zip(paths, planes, ends, dut, permanent), 1):
        steps = []
        listed, shown = _visible(path, plane, perm)
        for leg in listed:
            slots[leg.asset.id] += 1
            steps.append(dict(instrument_id=str(leg.asset.id), unit_slot=slots[leg.asset.id], label=leg.asset.label,
                              entry=leg.entry + 1, from_interface=leg.asset.rf.interfaces[leg.entry].label,
                              to_interface=leg.end.label, role=leg.asset.rf.role))
        adapter = None if perm is None else dict(instrument_id=str(perm.id), label=perm.label, interface=end.label)
        measurements.append(dict(port=i, label=f"Порт {i} → сторона {'А' if i == 1 else 'Б'} изделия", steps=steps,
                                 dut_interface=target.label, after_calibration=steps[shown:], port_adapter=adapter))
        calibration_paths.append(dict(port=i, steps=steps[:shown], interface=end.label, port_adapter=adapter))
        plane_labels.append(dict(port=i, after_items=shown, interface=end.label, port_adapter=adapter,
                                 label=f"Порт {i}: {end.label} — плоскость калибровки"
                                       + ("" if perm is None else f" (на постоянном переходе {perm.label})")))
    qualified = any(len(path) != plane for path, plane in zip(paths, planes))
    post_adapters = [leg.asset for path, plane in zip(paths, planes) for leg in path[plane:]]
    doubtful = list({a.id: a for a in post_adapters if a.id in unsure}.values())
    characterized = bool(post_adapters) and not doubtful and all(_has_characterization(a) for a in post_adapters)
    notes = [_unconfirmed_note(a) for a in doubtful] + _pooled_notes(post_adapters)
    if refused is not None and refused[0] < best[0]:
        notes += list(refused[1])   # a better chain was skipped: the operator sees which adapter and why
    return dict(status="qualified" if qualified else "ready", mode="two_port", unconfirmed_adapters=[str(a.id) for a in doubtful], one_attempt=True, problems=[], search_limited=truncated,
                method="с исключением переходника (де-эмбеддинг)" if characterized else "через переходник после калибровки" if qualified else method,
                qualification="Характеризация требует применения и проверки" if characterized else "через переходник, вклад не исключён" if qualified else "На интерфейсах изделия",
                characterizations=_characterizations(post_adapters), calibration_method=method,
                automatic_acceptance=not qualified, calibration_plane=plane_labels,
                calibration_connections=dict(chains=calibration_paths, standards=standards,
                                             kit_id=str(kit.id), unit_slot=1),
                measurement_connections=measurements,
                warnings=(["Де-эмбеддинг запланирован; подтвердите ориентацию файлов, примените и проверьте коррекцию"] if characterized else
                          ["Вклад переходников после калибровки не исключён; автоматическая приёмка запрещена"] if qualified else []) + notes,
                allocations=[dict(instrument_id=str(key), quantity=value) for key, value in sorted(slots.items(), key=lambda p: str(p[0]))])


def _has_characterization(asset):
    # A file belongs to a physical piece, never all slots of a pooled registry row.
    return asset.quantity == 1 and asset.characterization_file_id is not None


def _characterizations(assets):
    return [dict(instrument_id=str(a.id), file_id=str(a.characterization_file_id), requires_orientation_confirmation=True)
            for a in {a.id: a for a in assets}.values() if _has_characterization(a)]


def _one_port_calibration(kit, end):
    if kit.rf.role == "auto_calibration":
        for i, connector in enumerate(kit.rf.interfaces, 1):
            if mates(end, connector):
                return "АКМ, один порт", [dict(kind="АКМ", port=1, standard=f"Порт {i} АКМ", kit_id=str(kit.id), kit_label=kit.label)]
    if kit.rf.role == "solt_kit" and kit.rf.kit_definition == "6650F27-full":
        # Reuse the verified full-set check; only the port-1 SOL steps are acquired.
        calibration = _kit_connections(kit, (end, end))
        if calibration:
            return "SOL 6650F27", [s for s in calibration[1] if s.get("port") == 1]
    return None


def _steps(path, slots):
    result = []
    for leg in path:
        slots[leg.asset.id] += 1
        result.append(dict(instrument_id=str(leg.asset.id), unit_slot=slots[leg.asset.id], label=leg.asset.label,
                           entry=leg.entry + 1, from_interface=leg.asset.rf.interfaces[leg.entry].label,
                           to_interface=leg.end.label, role=leg.asset.rf.role))
    return result


def _one_orientation(port, measured, far_end, links, kits, loads, limits, permanent=None, at_cable=False):
    paths, truncated = _port_routes(port, permanent, measured, links, limits, at_cable)
    adapters = [a for a in links if a.rf.role == "adapter"]
    terminations = []
    for load in loads:
        for connector in load.rf.interfaces:
            tails, limited = _paths(far_end, connector, adapters, **{**limits, "max_depth": min(2, limits["max_depth"]), "max_paths": 24})
            truncated |= limited
            terminations.extend((load, connector, tail) for tail in tails)
    best = None
    for path, (load, connector, tail) in product(paths, terminations):
        counts = Counter(leg.asset.id for leg in (*path, *tail))
        if any(counts[leg.asset.id] > leg.asset.quantity for leg in (*path, *tail)):
            continue
        for plane in _planes(path, permanent, at_cable):
            if any(leg.asset.rf.role != "adapter" for leg in path[plane:]):
                continue
            end = path[plane - 1].end if plane else port
            for kit in kits:
                cal = _one_port_calibration(kit, end)
                if cal is None:
                    continue
                score = (plane != len(path), kit.rf.role != "auto_calibration", bool(tail),
                         not any(leg.asset.rf.role == "test_cable" for leg in path), len(path) + len(tail))
                if best is None or score < best[0]:
                    best = (score, path, plane, end, kit, cal, load, connector, tail)
    return best, truncated


def plan_connections(instrument: RfAsset, dut: tuple[RfInterface, RfInterface], assets: list[RfAsset],
                     band_ghz: tuple[float, float], *, max_depth=4, max_states=4000, max_paths=96,
                     band_rule=False, without=(), stated: StatedPorts | None = None) -> dict:
    """`band_rule` (the API, which sets file spans and characterizations): the adapter band rule of the bench
    (`adapter_band`) — the plan never takes a chain the bench would refuse, and says why when no other chain exists.
    `without` — the configuration of a bench session: the ports (1, 2) it was opened without a permanent adapter on. There
    the plane is the free end of the port cable; the other port keeps its adapter. Empty — the adapters are found in the
    registry as before. `stated` — the cables and the permanent adapters a person named port by port; None — by number."""
    limits = dict(max_depth=max_depth, max_states=max_states, max_paths=max_paths)
    permanent, problem = _find_port_adapters(instrument, assets, band_ghz, without, stated)
    if stated is not None:
        problem = port_cables([(a.id, a.available and a.quantity != 0) for a in assets if a.rf.role == "test_cable"
                               and a.parent_id == instrument.id], stated)[1] or problem
    if problem:
        return dict(status="blocked", problems=[problem], calibration_connections=[], measurement_connections=[],
                    calibration_plane=[], method=None, automatic_acceptance=False)
    permanent, at_cable = permanent or (None, None), tuple(port in without for port in (1, 2))
    stand = dict(permanent=permanent, at_cable=at_cable, own_cables=stated.cables if stated is not None else (None, None))
    two_port = _two_port_plan(instrument, dut, assets, band_ghz, band_rule=band_rule, **stand, **limits)
    if two_port["status"] != "blocked":
        return two_port  # Two-port measurement is the owner's default, including qualified adapter methods.
    # No confirmed chain: a simple adapter with unconfirmed maker data may close it, qualified and uncorrected.
    doubtful = _two_port_plan(instrument, dut, assets, band_ghz, unconfirmed=True, band_rule=band_rule, **stand, **limits)
    if doubtful["status"] != "blocked":
        # a worse chain than the refused confirmed one: the refusal goes along as a warning
        return {**doubtful, "warnings": [*doubtful["warnings"], *two_port.get("band_refusals", ())]}
    refusals = two_port.get("band_refusals") or doubtful.get("band_refusals") or []
    if refusals and not two_port.get("band_refusals"):
        two_port = {**two_port, "problems": [*two_port["problems"], *refusals], "band_refusals": refusals}
    # Name the unconfirmed adapters a two-port chain would need but whose |Γ| nothing bounds over the band.
    needed = _two_port_plan(instrument, dut, assets, band_ghz, unconfirmed=True, unbased=True, **stand, **limits)
    unbounded = [a for a in assets if str(a.id) in needed.get("unconfirmed_adapters", ()) and not a.gamma_basis]
    if unbounded:
        band = f"{band_ghz[0]:g}–{band_ghz[1]:g}".replace(".", ",")
        names = ", ".join(a.number or a.label for a in unbounded)
        two_port = {**two_port, "problems": [*two_port["problems"], (
            f"Цепь возможна только через {names} — данные производителя не подтверждены, а ни файл замера, ни норма не "
            f"покрывают полосу {band} ГГц: вклад перехода не оценить; охарактеризуйте переход (СТО п. 12.5.2)"),
            *_pooled_notes(unbounded)]}
    if (len(dut) != 2 or instrument.rf.role != "vna" or len(instrument.rf.interfaces) != 2 or
            not _covers(instrument, band_ghz) or any(p.impedance_ohm != 50 or p.f_max_ghz is None or p.f_max_ghz < band_ghz[1] for p in dut)):
        return two_port
    fixed = {a.id for a in permanent if a is not None}
    eligible = sorted((a for a in assets if a.id != instrument.id and a.id not in fixed and _covers(a, band_ghz)),
                      key=lambda a: (a.label, str(a.id)))
    links = _usable_links(eligible)
    kits = [a for a in eligible if a.rf.role in ("auto_calibration", "solt_kit")]
    # Reference SOLT standards are never DUT terminations. SMA-MF06 contributes only its explicitly described loads.
    loads = [a for a in eligible if a.rf.role == "load" or
             ((a.rf.role, a.rf.kit_definition) in SMA_MF06_LOAD_KITS and all(p.series == "SMA" for p in a.rf.interfaces))]
    if not loads:
        return {**two_port, "problems": [*two_port["problems"], "Для однопортового измерения нужна нагрузка SMA 50 Ом либо согласованная нагрузка серии изделия; стандарты 6650F27 использовать нельзя"]}
    orientations = []
    truncated = two_port.get("search_limited", False)
    allocations = Counter()
    characterizations = []
    all_characterized = True
    has_post_adapters = False
    post_all = []
    for index, (measured, far_end) in enumerate((dut, tuple(reversed(dut)))):
        best, limited = _one_orientation(instrument.rf.interfaces[0], measured, far_end,
                                         _of_the_port(links, stand["own_cables"][0]), kits, loads, limits,
                                         permanent[0], at_cable[0])
        truncated |= limited
        if best is None:
            return {**two_port, "search_limited": truncated, "problems": [*two_port["problems"],
                f"Сторона {'А' if index == 0 else 'Б'}: не хватает совместимых переходников для измерительной цепи и нагрузки 50 Ом одновременно"]}
        _, path, plane, end, kit, cal, load, connector, tail = best
        slots = Counter()
        listed, shown = _visible(path, plane, permanent[0])
        steps, termination_steps = _steps(listed, slots), _steps(tail, slots)
        slots[load.id] += 1
        allocations |= slots  # Orientations are sequential, unlike the two ends within each orientation.
        post_adapters = [leg.asset for leg in path[plane:]]
        post_all.extend(post_adapters)
        has_post_adapters |= bool(post_adapters)
        characterizations.extend(_characterizations(post_adapters))
        all_characterized &= all(_has_characterization(a) for a in post_adapters)
        orientations.append(dict(side="А" if index == 0 else "Б", label="Измерить сторону А" if index == 0 else "Перевернуть изделие и измерить сторону Б",
            measurement=dict(port=1, steps=steps, dut_interface=measured.label, after_calibration=steps[shown:],
                             port_adapter=None if permanent[0] is None else dict(
                                 instrument_id=str(permanent[0].id), label=permanent[0].label, interface=end.label)),
            termination=dict(label="Составная нагрузка 50 Ом" if tail else "Согласованная нагрузка 50 Ом", steps=termination_steps,
                             load_id=str(load.id), load_label=load.label, unit_slot=1, interface=connector.label,
                             contribution="Вклад оконечной нагрузки и её переходников не исключён"),
            calibration=dict(method=cal[0], steps=steps[:shown], standards=cal[1], kit_id=str(kit.id), unit_slot=1),
            calibration_plane=dict(port=1, after_items=shown, interface=end.label, label=f"Порт 1: {end.label} — плоскость калибровки")))
    deembed = has_post_adapters and all_characterized
    return dict(status="qualified", mode="one_port_reversal", one_attempt=True, automatic_acceptance=False,
                method="с исключением переходника (де-эмбеддинг)" if deembed else
                       "через переходник, вклад не исключён" if has_post_adapters else "Однопортовое измерение с переворотом",
                calibration_method="; ".join(dict.fromkeys(o["calibration"]["method"] for o in orientations)),
                problems=[], search_limited=truncated, orientations=orientations, characterizations=characterizations,
                calibration_connections=[o["calibration"] for o in orientations],
                measurement_connections=[o["measurement"] for o in orientations],
                calibration_plane=[o["calibration_plane"] for o in orientations],
                warnings=["Обе стороны измеряются с переворотом в одной попытке; сохраняйте состав оконечной нагрузки",
                          "Вклад оконечной нагрузки не исключён; автоматическая приёмка запрещена"] +
                         (["Де-эмбеддинг запланирован; подтвердите ориентацию файлов, примените и проверьте коррекцию"] if deembed else []) +
                         # the two-port chain the bench would refuse, and pooled files taken as no piece's own
                         list(two_port.get("band_refusals") or ()) + _pooled_notes(post_all),
                allocations=[dict(instrument_id=str(key), quantity=value) for key, value in sorted(allocations.items(), key=lambda p: str(p[0]))])
