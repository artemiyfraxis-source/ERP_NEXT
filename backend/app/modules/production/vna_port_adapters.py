"""Permanent port adapters of a VNA (owner, 03.12.2026) and the calibration plane of each port.

The port cables are no longer mated directly: one permanent adapter stays on port 1, the other on port 2 (3.5 mm male -
3.5 mm female; the female side sits on the cable's SMA male end, the outer end is 3.5 mm male). They are INSIDE the
calibration, so the calibration plane is their outer end and ERP never corrects or lists them as stand adapters.
Pure functions over (key, inventory number, RfDetails); no persistence.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass

from .rf_interfaces import RfDetails, RfInterface


def port_order(number: str) -> tuple:
    """Port order key of an inventory number: the numeric part first, then the prefix — «ВО.001» before «СИ.007»
    whatever the category letters (renumbering 04.12.2026)."""
    text = str(number or "").strip()
    return (tuple(int(part) for part in re.findall(r"\d+", text)), re.sub(r"[\d.\s]+", "", text).upper(), text)


# ---- what stands on which port (25.12.2026) ----------------------------------------------------------------------------
# By default the registry decides: port 1 gets the lower inventory number, of the cables and, separately, of the permanent
# adapters. A person may state it (`StatedPorts`, table `production_vna_port_cables`): then the statement alone decides. Every
# engine asks the same three functions — `port_cables`, `select_port_adapters`, `port_adapter_places` — with the same statement.

@dataclass(frozen=True)
class StatedPorts:
    """What a person said stands on ports 1 and 2: the keys of the cables and of the permanent adapters (None — nothing was said
    of the adapters: the VNA had not two of them)."""
    cables: tuple[object, object]
    adapters: tuple[object, object] | None = None


CABLES_CHANGED = ("На портах ВАЦ записан кабель, который убран из его карточки или не используется, — укажите заново, какой "
                  "кабель на каком порту")
ADAPTER_CHANGED = ("На порту {} записан постоянный переход, которого больше нет в карточке ВАЦ, — укажите заново, что стоит на "
                   "портах")
ADAPTER_IDLE = "На порту {} записан {}, он больше не используется, — укажите заново, что стоит на портах"


def eligible_cables(cables: Iterable[tuple[object, bool]]) -> list:
    """The cables a person may name, (key, in use) in the order of the registry: the ones in use. Fewer than two in use — all of
    them: the only pair of a VNA works as it always did, whatever its cards say."""
    cables = list(cables)
    in_use = [key for key, usable in cables if usable]
    return in_use if len(in_use) >= 2 else [key for key, _ in cables]


def port_cables(cables: Iterable[tuple[object, bool]], stated: StatedPorts | None = None) -> tuple[list, str | None]:
    """THE cables of ports 1 and 2 and a problem text. `cables` — (key, in use) of the test cables of the VNA in the order of the
    registry (by inventory number): that is the order of the ports while nothing is stated. More than two of them are no pair
    until a person names one; a stated cable that is gone or replaced must be stated anew."""
    cables = list(cables)
    if stated is None:
        return [key for key, _ in cables], None
    eligible = eligible_cables(cables)
    return (list(stated.cables), None) if set(stated.cables) <= set(eligible) else (eligible[:2], CABLES_CHANGED)


def port_adapter_sides(rf: RfDetails) -> tuple[int, int] | None:
    """(inner, outer) interface indexes of a 3.5 mm male-female adapter, else None.

    inner is the female side (it sits on the cable), outer is the male side (the calibration plane)."""
    if rf.role != "adapter" or not rf.confirmed or len(rf.interfaces) != 2:
        return None
    male = [i for i, p in enumerate(rf.interfaces) if (p.series, p.body, p.center) == ("3.5mm", "вилка", "штырь")]
    female = [i for i, p in enumerate(rf.interfaces) if (p.series, p.body, p.center) == ("3.5mm", "розетка", "гнездо")]
    return (female[0], male[0]) if len(male) == 1 and len(female) == 1 else None


def eligible_adapters(children: Iterable[tuple[object, str, RfDetails, bool]]) -> list:
    """The permanent adapters a person may name: the ones in use, in the order of the ports by number."""
    found = sorted(((number, str(key), key) for key, number, rf, usable in children if usable and port_adapter_sides(rf)),
                   key=lambda entry: (port_order(entry[0]), entry[1]))
    return [entry[2] for entry in found]


def select_port_adapters(children: Iterable[tuple[object, str, RfDetails]], without: Collection[int] = (),
                         idle: Iterable[tuple[object, str, RfDetails]] = (),
                         stated: StatedPorts | None = None) -> tuple[list, str | None]:
    """Keys of the permanent adapters of ports 1 and 2 among the children of one VNA, plus a problem text.

    `children` are (key, inventory number, rf) of the VNA's usable child cards. Port 1 gets the lower inventory
    number (as for the cables) by `port_order`: numeric part, then prefix. No candidates -> ([], None): the old
    behaviour (cable end is the plane) applies. Exactly one candidate cannot serve two ports -> a problem.
    `without` — the ports (1, 2) the operator opened the session without an adapter on: None stands there. The adapter of
    the other port stays the one it always is: a single candidate is enough for it, but never the card of the port that
    goes without. Whose card it is, the ones out of use tell (`idle`, as `children`): they keep their places
    (`port_adapter_places`), and a port whose own card is broken works without only -> a problem.
    `stated` — a person said which adapter is on which port: both must still be there and in use, else nothing opens until it is
    said anew (asked first: with none left in use the plane would silently become the cable end). He could name no pair (fewer
    than two in use): the cards out of use hold no place by number then."""
    children, idle = list(children), list(idle)
    if stated is not None and stated.adapters is not None:
        return _stated_adapters(stated.adapters, {key for key, _, rf in children if port_adapter_sides(rf)}, without, idle)
    if stated is not None:
        idle = []
    found = sorted(((number, str(key), key) for key, number, rf in children if port_adapter_sides(rf)),
                   key=lambda entry: (port_order(entry[0]), entry[1]))
    if not found:
        return [], None
    if len(found) == 1 and not without:
        return [], (f"У ВАЦ найден один постоянный переход порта ({found[0][0]}); нужны два — по одному на порт")
    chosen = [None if port in without else entry[2] for port, entry in zip((1, 2), (found[0], found[:2][-1]))]
    places = port_adapter_places([*((*one, True) for one in children), *((*one, False) for one in idle)])
    for port, (key, own) in enumerate(zip(chosen, places), start=1):
        if key is not None and key != own:
            number = next(number for one, number, _ in idle if one == own)
            return [], f"{number} отмечен «Не используется» — откройте сеанс без перехода на порту {port}"
    return chosen, None


def _stated_adapters(adapters, usable, without, idle) -> tuple[list, str | None]:
    broken = {key: number for key, number, rf in idle if port_adapter_sides(rf)}
    for port, key in enumerate(adapters, start=1):
        if key not in usable:
            return [], ADAPTER_IDLE.format(port, broken[key]) if key in broken else ADAPTER_CHANGED.format(port)
    return [None if port in without else key for port, key in enumerate(adapters, start=1)], None


def port_adapter_places(children: Iterable[tuple[object, str, RfDetails, bool]], stated: StatedPorts | None = None) -> list:
    """The card that belongs to port 1 and to port 2, for the choice before a session: [key | None, key | None]. `children` —
    (key, inventory number, rf, in use). Two in use — as `select_port_adapters`. Otherwise a card out of use keeps its
    place by number (the screen says why that port has none), and a card that is alone stands for either port. `stated` — the
    places a person named, in use or not; he named none — the cards out of use hold no place."""
    children = [one for one in children if stated is None or stated.adapters is not None or one[3]]
    if stated is not None and stated.adapters is not None:
        known = {key for key, _, rf, _ in children if port_adapter_sides(rf)}
        return [key if key in known else None for key in stated.adapters]
    found = sorted(((number, str(key), key, usable) for key, number, rf, usable in children if port_adapter_sides(rf)),
                   key=lambda entry: (port_order(entry[0]), entry[1]))
    in_use = [entry[2] for entry in found if entry[3]]
    first = [entry[2] for entry in found[:2]]
    if len(in_use) >= 2:
        return in_use[:2]
    if len(in_use) == 1 and in_use[0] not in first:
        first = in_use
    return first * 2 if len(first) == 1 else first or [None, None]


def outer_interface(rf: RfDetails):
    """The outer (3.5 mm male) interface of a port adapter, where the calibration plane is."""
    sides = port_adapter_sides(rf)
    return rf.interfaces[sides[1]] if sides else None


# ---- the calibration plane of each port ------------------------------------------------------------------------------

@dataclass(frozen=True)
class PortPlane:
    """The connector the АКМ sits on when the port is calibrated: everything behind it is inside the calibration."""
    instrument_id: str   # the permanent port adapter, else the port cable
    number: str
    end: str   # «A» / «B»: which interface of that card
    interface: RfInterface | None   # None — the registry does not describe it


def _joins(a: RfInterface, b: RfInterface) -> bool:
    """Two connectors screw together: the same series (3,5 мм mates SMA), a plug on a socket. Impedance is not asked: a
    card that does not state it still tells which end of the cable sits on the VNA."""
    return (a.series == b.series or {a.series, b.series} == {"SMA", "3.5mm"}) and a.body != b.body


def free_end(cable: RfDetails, vna_port: RfInterface | None, stated: str) -> str:
    """The end of a port cable that is not on the VNA: the one that does not mate its port. Both ends or neither do (the
    same connector twice, an undescribed card) — the stated end."""
    if vna_port is None or len(cable.interfaces) != 2:
        return stated
    on_vna = [_joins(vna_port, end) for end in cable.interfaces]
    return stated if on_vna[0] == on_vna[1] else "AB"[on_vna.index(False)]


def port_planes(cables: Iterable[Mapping], vna_ports: Sequence[RfInterface],
                rf_of: Callable[[str], RfDetails | None]) -> list[PortPlane]:
    """THE plane of ports 1 and 2, one rule for every engine of the bench: the outer end of the permanent adapter that
    stays on the port, else the free end of its cable. `cables` — a session's `cables` ({instrument_id,
    inventory_number, end, port_adapter?}); `rf_of` — the RF data of a card by its id."""
    planes = []
    for index, cable in enumerate(cables):
        if adapter := cable.get("port_adapter"):
            planes.append(PortPlane(adapter["instrument_id"], adapter.get("inventory_number") or "", adapter["end"],
                                    outer_interface(rf_of(adapter["instrument_id"]) or RfDetails())))
            continue
        rf = rf_of(cable["instrument_id"]) or RfDetails()
        end = free_end(rf, vna_ports[index] if len(vna_ports) > index else None, cable["end"])
        position = "AB".index(end)
        planes.append(PortPlane(cable["instrument_id"], cable.get("inventory_number") or "", end,
                                rf.interfaces[position] if len(rf.interfaces) > position else None))
    return planes


def plane_record(plane: PortPlane) -> dict:
    """The plane as a session keeps it (`cables[i]["plane"]`): what a reference curve of the VNA is bound to."""
    connector = plane.interface
    return dict(instrument_id=plane.instrument_id, inventory_number=plane.number, end=plane.end,
                series=connector.series if connector else None, body=connector.body if connector else None,
                center=connector.center if connector else None)


def calibrated_part_hash(cables: Iterable[Mapping]) -> str:
    """What the calibration of a session holds, port by port (`cables` with their `plane` records): the cable, the
    permanent adapter on it or none, and the connector of the plane. Another session may go on with a kept calibration
    only under the same hash. The cable is named beside the plane: a permanent adapter alone does not say which cable is
    behind it. Not here, compared separately: the VNA, the АКМ, the profile. The same hash says the same parts, not that
    nobody unscrewed them."""
    part = [[cable["instrument_id"], (cable.get("port_adapter") or {}).get("instrument_id"),
             *(cable["plane"][key] for key in ("end", "series", "body", "center"))] for cable in cables]
    return hashlib.sha256(json.dumps(part, ensure_ascii=False).encode()).hexdigest()
