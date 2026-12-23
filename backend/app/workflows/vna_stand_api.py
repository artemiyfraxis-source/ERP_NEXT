"""The VNA bench stand on the server (T4b of the bench rebuild, 21.12.2026): what is mounted on each port.

Owner: «она выбирает, но я могу сменить»; «почему-то мне программа дала SMA F–SMA F которые я снял» — the program must
know what is physically on the ports. The session snapshot keeps `snapshot["stand"]`:

    {"mode": "two_port" | "one_port", "ports": {"1": [link, …], "2": [link, …]}, "updated_at": iso,
     "carried_from": the session id the links were carried over from, or None}
    link = {"instrument_id", "reversed" (null — its side was not said), "set_at" (iso), "source" (`vna_stand.SOURCES`),
            "confirmed"}

It is written only through the version-checked `VnaSessionRepository.set_stand`; a new session of the same VNA starts
with the links of the latest earlier one, marked «из прошлого раза» (source `carried-over`, not confirmed) until the
operator confirms or changes them (coordinator 21.12.2026: adapters stay mounted until changed). An old snapshot without
the key is read from its `ports` (the single adapter per port of `/ports`) — shown, but only a stored stand steers the
link selection.

Link SELECTION only: every item (КБ, СИ, «своя сборка») asks `kept` which declared links still fit (`vna_stand.
combine_port`: the registry, the frequency, the resource and control, mating from the calibration plane) and its own
engine in `vna_bench_api` prefers them; the engines still build the chain entries, read the files and judge. With the
declared links equal to the engine's own pick the chain is the same (the parity tests of T4b).
"""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import asdict, replace
from datetime import date, datetime
from types import SimpleNamespace
from uuid import UUID

from sqlalchemy import func, select

from app.modules.production import vna_bench as bench
from app.modules.production.adapter_files import adapter_file_problem
from app.modules.production.infrastructure import ProductionInstrumentFileRow, ProductionInstrumentRow
from app.modules.production.instrument_characterization import characterization, series_cap_ghz
from app.modules.production.instrument_control import control_due, next_control_date
from app.modules.production.instrument_concession_infrastructure import InstrumentConcessionRow
from app.modules.production.kit_characterization_run import cable_side
from app.modules.production.mating_infrastructure import InstrumentMatingRow, MatingRepository
from app.modules.production.matings import RESOURCE_WAY
from app.modules.production.rf_infrastructure import RfDetailsRow, RfRepository
from app.modules.production.rf_interfaces import RfDetails
from app.modules.production.vna_planner import rf_data_unconfirmed
from app.modules.production.vna_port_adapters import port_planes
from app.modules.production.vna_session_infrastructure import VnaSessionRow
from app.modules.production.vna_sessions import Profile
from app.shared.clock import SHOP_TZ, as_utc

from .vna_stand import (MAX_LINKS, SOURCES, Adapter, Face, Link, LinkResult, PortResult, PortSide, combine_port,
                        link_status, mates, mating_key, validate_declared)

KEY = "stand"
MODES = ("two_port", "one_port")
CARRIED = "carried-over"
CARRY_LOOKBACK = 10   # earlier sessions of the VNA looked at for the last stand


class StandReadError(ValueError):
    """A stored `snapshot["stand"]` that cannot be read: the screen says so, the selection ignores it."""


class StandRefused(ValueError):
    """`POST …/stand` refused: the text (every reason joined by «; ») and `problems` — the same reasons one by one,
    {instrument_id, port, code, text}, so the window marks the very link (#1548)."""

    def __init__(self, text: str, problems: list[dict]):
        super().__init__(text)
        self.problems = problems


_NUMBER = re.compile(r"(?<![\w.])[A-ZА-ЯЁ]{1,4}\.\d{2,4}(?![\w])")
_PORT = re.compile(r"(?:порт[ауе]?|порту|портом)\s+([12])", re.IGNORECASE)
_SIDE = re.compile(r"сторон[аыуе]\s+([АБ])", re.IGNORECASE)
_BRACKETS = re.compile(r"\([^()]*\)")


def refusal_problems(uow, row, code: str, message: str, plan: dict | None = None) -> list[dict]:
    """A plan refusal one reason at a time (the text split by «; »), each with the adapter it names (by inventory number
    in the registry, `instrument_id`; None — it names none, e.g. «нет перехода» for an empty port) and the port: said in
    the text («порта 1», «сторона Б»), else where the plan or the stand has that adapter. The text stays as it is."""
    parts: list[str] = []
    for piece in (one.strip() for one in str(message or "").split("; ")):
        # One refusal may hold «; » itself: a piece starting in lower case goes back to the previous one.
        if parts and piece and piece[0].islower():
            parts[-1] = f"{parts[-1]}; {piece}"
        elif piece:
            parts.append(piece)
    numbers = {n for part in parts for n in _NUMBER.findall(part)}
    cards = {c.inventory_number: str(c.id) for c in uow.session.scalars(select(ProductionInstrumentRow).where(
        ProductionInstrumentRow.inventory_number.in_(numbers)))} if numbers else {}
    where = {}
    for one in (plan or {}).get("adapters") or ():
        where.setdefault(one.get("instrument_id"), 1 if one.get("end") == "A" else 2)
    for port, links in stored_links(row.snapshot if row is not None else {}).items():
        for one in links:
            where.setdefault(one.instrument_id, port)
    out = []
    for part in parts:
        # A number in brackets is context (the permanent adapter of the port, the plane), never the culprit.
        named = [cards[n] for n in _NUMBER.findall(_BRACKETS.sub(" ", part)) if n in cards]
        port = _PORT.search(part)
        side = _SIDE.search(part)
        instrument_id = next((i for i in named if i in where), named[0] if named else None)
        out.append(dict(instrument_id=instrument_id,
                        port=int(port.group(1)) if port else ({"А": 1, "Б": 2}[side.group(1).upper()] if side
                                                              else where.get(instrument_id)),
                        code=code, text=part))
    return out


# ---- reading and writing the snapshot -----------------------------------------------------------------------------

def _moment(value) -> datetime | None:
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        raise StandReadError("время установки перехода не читается")
    try:
        return datetime.fromisoformat(value)
    except ValueError as error:
        raise StandReadError("время установки перехода не читается") from error


def _link(raw) -> Link:
    if not isinstance(raw, dict):
        raise StandReadError("звено стенда не читается")
    try:
        instrument_id = str(UUID(str(raw["instrument_id"])))
    except (KeyError, ValueError) as error:
        raise StandReadError("у звена стенда нет карточки СИ") from error
    source = raw.get("source", "picked")
    if source not in SOURCES:
        raise StandReadError(f"неизвестный источник звена стенда: {source}")
    side = raw.get("reversed")   # absent in the old `ports`: nobody was asked
    return Link(instrument_id=instrument_id, reversed=None if side is None else bool(side), set_at=_moment(raw.get("set_at")),
                source=source, confirmed=bool(raw.get("confirmed", False)))


def read_stand(snapshot: dict) -> dict:
    """{mode, ports: {1: (Link, …), 2: (Link, …)}, stored, carried_from, updated_at}. `stored` — the snapshot has its own
    stand; else the links come from the old `ports` (one adapter per port, `/ports`). StandReadError — a broken stand."""
    raw = (snapshot or {}).get(KEY)
    if raw is None:
        legacy = (snapshot or {}).get("ports") or {}
        if not isinstance(legacy, dict):
            raise StandReadError("переходы портов сеанса не читаются")
        ports = {}
        for port in (1, 2):
            value = legacy.get(f"port{port}")
            ports[port] = (_link(dict(instrument_id=value, source="picked", confirmed=True)),) if value else ()
        return dict(mode="two_port", ports=ports, stored=False, carried_from=None, updated_at=None)
    if not isinstance(raw, dict) or not isinstance(raw.get("ports", {}), dict):
        raise StandReadError("состояние стенда не читается")
    mode = raw.get("mode", "two_port")
    if mode not in MODES:
        raise StandReadError(f"неизвестный режим стенда: {mode}")
    ports = {}
    for port in (1, 2):
        links = raw.get("ports", {}).get(str(port)) or []
        if not isinstance(links, list) or len(links) > MAX_LINKS:
            raise StandReadError(f"звенья порта {port} не читаются")
        ports[port] = tuple(_link(one) for one in links)
    return dict(mode=mode, ports=ports, stored=True, carried_from=raw.get("carried_from"),
                updated_at=_moment(raw.get("updated_at")))


def _link_json(link: Link) -> dict:
    return dict(instrument_id=link.instrument_id, reversed=link.reversed,
                set_at=link.set_at.isoformat() if link.set_at else None, source=link.source, confirmed=link.confirmed)


def stand_json(mode: str, ports: dict, now: datetime, carried_from: str | None = None) -> dict:
    return dict(mode=mode, ports={str(port): [_link_json(one) for one in ports.get(port, ())] for port in (1, 2)},
                updated_at=now.isoformat(), carried_from=carried_from)


def stored_links(snapshot: dict) -> dict[int, tuple[Link, ...]]:
    """The declared links that steer the selection: only a stand of this very session that reads; else nothing (an old
    snapshot keeps its `ports` path in `vna_bench_api._mounted`)."""
    try:
        stand = read_stand(snapshot)
    except StandReadError:
        return {1: (), 2: ()}
    return stand["ports"] if stand["stored"] else {1: (), 2: ()}


def read_stand_stored(snapshot: dict) -> bool:
    """ONE source of truth per session (coordinator, review #1548 r5): the session is stand-owned from the moment its
    snapshot has the key `stand` — set by `POST …/stand` in this session (empty or not) or carried over non-empty from
    the previous one. From then on only the stand says what is mounted: the old `ports` is not read (the first
    `POST …/stand` takes it over and clears it, `VnaSessionRepository.set_stand`) and `/ports` is refused (409)."""
    return KEY in (snapshot or {})


def unconfirmed(links) -> bool:
    """A port still holding links «из прошлого раза» that nobody confirmed (review #1548: yesterday's adapter may have
    been taken off by hand) — shown, never used by the selection until one declaration confirms the whole port."""
    return any(one.source == CARRIED and not one.confirmed for one in links)


def selectable_links(snapshot: dict) -> dict[int, tuple[Link, ...]]:
    """`stored_links` without the ports that wait for a confirmation of carried-over links."""
    return {port: () if unconfirmed(links) else links for port, links in stored_links(snapshot).items()}


def permanent_ids(snapshot: dict) -> set[str]:
    return {c["port_adapter"]["instrument_id"] for c in (snapshot or {}).get("cables") or () if c.get("port_adapter")}


def carried_stand(session, vna_id: UUID, permanent: set[str], now: datetime) -> dict | None:
    """The stand of a new session: the links of the latest earlier session of THIS VNA that kept a stand, each marked
    «из прошлого раза» (`carried-over`, not confirmed) with its own «стоит с»; a link that is now a permanent port adapter
    is dropped. The newest earlier session WITH a stand decides: when the operator had cleared it, nothing is carried
    (review #1548 r4/r5: the new session then has no `stand` key and `/ports` works there as on main) and no older
    stand comes back.
    Per VNA, whoever opened the earlier session. None — nothing to carry."""
    rows = session.scalars(select(VnaSessionRow).where(VnaSessionRow.instrument_id == vna_id,
                                                       VnaSessionRow.purpose == "bench")
                           .order_by(VnaSessionRow.created_at.desc()).limit(CARRY_LOOKBACK))
    for row in rows:
        if KEY not in (row.snapshot or {}):
            continue
        try:
            stand = read_stand(row.snapshot)
        except StandReadError:
            return None
        ports = {port: tuple(Link(instrument_id=one.instrument_id, reversed=one.reversed, set_at=one.set_at,
                                  source=CARRIED, confirmed=False)
                             for one in links if one.instrument_id not in permanent)
                 for port, links in stand["ports"].items()}
        if not any(ports.values()):
            return None
        return stand_json(stand["mode"], ports, now, carried_from=str(row.id))
    return None


# ---- registry records for `vna_stand` -------------------------------------------------------------------------------

def face_of(interface) -> Face:
    """A registry interface as the stand sees it: the REAL series («3.5mm», «SMA»), the body, the centre contact."""
    return Face(interface.series, interface.body, interface.center)


def item_face(pair) -> Face | None:
    """`vna_bench_api._Face` (mating key, body, `shown`) → Face with the real series («3,5 мм», «SMA»)."""
    if pair is None:
        return None
    return Face(getattr(pair, "shown", "") or pair[0], pair[1])


def mate_of(face: Face) -> Face:
    """The face that mates this one (the item side a chain must reach)."""
    body = "розетка" if face.body == "вилка" else "вилка"
    center = {"штырь": "гнездо", "гнездо": "штырь"}.get(face.center, "")
    return Face(face.series, body, center)


def _f_max_ghz(rf: RfDetails) -> float | None:
    """The frequency limit of an adapter by its card: the lowest connector f_max and the series cap."""
    caps = [p.f_max_ghz for p in rf.interfaces if p.f_max_ghz] + (
        [cap] if (cap := series_cap_ghz(tuple(p.series for p in rf.interfaces))) else [])
    return min(caps) if caps else None


def session_points(snapshot: dict) -> tuple[float, ...]:
    """The frequencies a session sweeps; () — a snapshot without a profile."""
    profile = (snapshot or {}).get("profile")
    return bench.session_grid(Profile.model_validate(profile)) if profile else ()


def records(uow, ids, *, permanent: set[str], today: date | None = None, top_hz: float | None = None,
            model: str = "", files: bool = True, points=()) -> dict[str, Adapter]:
    """`vna_stand.Adapter` per card id: faces, status, frequency limit (the lowest interface f_max and the series cap)
    and, with `files`, the characterization file and why it does not hold (`adapter_file_problem` on the session's
    `points`, as its engines ask it), the periodic
    control by the file's day and matings (`ControlDue`) and the mating resource. An id without a card is absent.
    An empty quantity counts as in stock (review #1548): only an explicit 0 or «Не используется» refuses."""
    keys = list(dict.fromkeys(str(i) for i in ids))
    if not keys:
        return {}
    uuids = [UUID(k) for k in keys]
    cards = {str(c.id): c for c in uow.session.scalars(select(ProductionInstrumentRow).where(
        ProductionInstrumentRow.id.in_(uuids)))}
    registry = RfRepository(uow.session)
    latest = {str(i): f for i, f in registry.latest_characterization_file_ids(uuids)} if files else {}
    matings = MatingRepository(uow.session)
    by_id = {card.id: card for card in cards.values()}
    details = {card_id: registry.get(card_id) or RfDetails() for card_id in by_id}
    usage = matings.usage(list(by_id), by_id, details) if files and today is not None else {}
    out = {}
    for key, card in cards.items():
        rf = details[card.id]
        values = dict(instrument_id=key, number=card.inventory_number, faces=tuple(face_of(p) for p in rf.interfaces),
                      name=card.name, status=str(getattr(card.status, "value", card.status)), quantity=1 if card.quantity is None else card.quantity,
                      role=rf.role, permanent=key in permanent, f_max_ghz=_f_max_ghz(rf),
                      rf_unconfirmed=rf_data_unconfirmed(rf))
        if files and today is not None:
            file_id = latest.get(key)
            if file_id is not None:
                values.update(has_file=True, file_problem=adapter_file_problem(uow, card, rf, file_id, today, top_hz,
                                                                               model or bench.VNA_MODEL, points))
                measured = characterization(uow.instrument_files.get(card.id, file_id))
                if measured is not None:
                    due = control_due(measured.measured_on, matings.matings_since(card.id, measured.measured_on), today)
                    values.update(control_due=next_control_date(measured.measured_on), control_reason=due.reason)
            used, resource = usage[card.id]
            if resource:
                values.update(resource_limit=resource, resource_used=used)
        out[key] = Adapter(**values)
    return out


_FILE_HEAD = 16 * 1024   # bytes: the comments of a «Замер ВАЦ» file with its day and the first points


def card_lines(uow, ids) -> dict[str, dict]:
    """The window's card line «до 11 ГГц · ресурс 88 из 500 · контроль до …» of adapters that are not declared on the stand
    (the partners of a pair, #1578), under the names of a stand link (`_stand_view`): {card id: {f_max_ghz, resource_used,
    resource_limit, control_due}}, None where the card has no data. The resource is that of the busier side, as everywhere
    on the bench: a pair mates both sides of the partner. The day of the measurement is that of the newest file by
    the rule of `characterization` — its stamp; only the head of the file is read: a whole one takes 60 ms, and every partner
    of the list is asked."""
    uuids = [UUID(str(i)) for i in ids]
    details = RfRepository(uow.session).list()
    out = {}
    for card_id, (used, limit) in MatingRepository(uow.session).usage(uuids, details=details).items():
        out[str(card_id)] = dict(f_max_ghz=_f_max_ghz(details.get(card_id, RfDetails())),
                                 resource_used=used if limit else None, resource_limit=limit or None, control_due=None)
    file = ProductionInstrumentFileRow
    latest = [file_id for _, file_id in RfRepository(uow.session).latest_characterization_file_ids(uuids)]
    for card_id, name, uploaded_at, measured_local, calibrated_local, head in uow.session.execute(select(
            file.instrument_id, file.file_name, file.uploaded_at, file.measured_local, file.calibrated_local,
            func.substr(file.content, 1, _FILE_HEAD, type_=file.content.type)).where(file.id.in_(latest))) if latest else ():
        whole_lines = head if len(head) < _FILE_HEAD else head[:head.rfind(b"\n") + 1]
        measured = characterization(SimpleNamespace(file_name=name, content=whole_lines, uploaded_at=uploaded_at,
                                                    uploaded_by_name="", measured_local=measured_local,
                                                    calibrated_local=calibrated_local))
        if measured is not None and (due := next_control_date(measured.measured_on)) is not None:
            out[str(card_id)]["control_due"] = due.isoformat()
    return out


def plane_for(uow, snapshot: dict, vna_id) -> list[tuple[Face | None, str]]:
    """The calibration plane of ports 1 and 2 as the stand sees it — its face and the inventory number of its card; the very
    plane every engine starts a chain from (`vna_port_adapters.port_planes`), so the stand never disagrees with the engine
    that judges the item (review #1548 r3). (None, …) when the registry does not describe it."""
    registry = RfRepository(uow.session)
    planes = port_planes(((snapshot or {}).get("cables") or ())[:2],
                         registry.get(UUID(str(vna_id))).interfaces if vna_id else (), lambda key: registry.get(UUID(key)))
    out = [(face_of(plane.interface) if plane.interface is not None else None, plane.number or f"кабель порта {port}")
           for port, plane in enumerate(planes, start=1)]
    return out + [(None, "")] * (2 - len(out))


def _context(row, now: datetime | None) -> tuple[date, float, str]:
    """(today in shop time, the top of the band the links must hold, the VNA model): a КБ session — its band; else 0 — no
    item chosen yet, its own top decides (review #1548: the grid's 18 ГГц would refuse a 12 ГГц link a 6 ГГц item uses),
    so `/state` judges the frequency softly and the plan judges it at the item's top."""
    today = as_utc(now or datetime.now(SHOP_TZ)).astimezone(SHOP_TZ).date()
    assembly = (row.snapshot or {}).get("assembly")
    top = float(assembly["band_mhz"][1]) * 1e6 if assembly and assembly.get("band_mhz") else 0.0
    return today, top, (row.snapshot or {}).get("vna_model") or bench.VNA_MODEL


# ---- link selection -----------------------------------------------------------------------------------------------

def _file_reason(adapter: Adapter) -> str:
    if not adapter.has_file:
        return "файла снятия нет"
    return f"файл снятия не годится: {adapter.file_problem}" if adapter.file_problem else ""


# ---- which side of an adapter faces the port, when it can stand either way (22.12.2026) ----------------------------------
# Both its ends take the same mate (розетка – розетка, вилка – вилка; 3,5 мм and SMA too), so mating cannot tell how it
# stands, and its file — side 1 toward port 1 — is not the same from both sides: corrected from the wrong one, the item is
# off by the difference of the adapter's two reflections. Only the operator knows, and he may not have said it: None.

def turnable(rf: RfDetails | None) -> bool:
    """The adapter can stand in its place either way. Any other one has a single way to stand, whatever its flag says."""
    ends = [(mating_key(p.series), p.body) for p in rf.interfaces] if rf is not None else []
    return len(ends) == 2 and ends[0] == ends[1]


def declared_turns(snapshot: dict, details: dict) -> dict[tuple[int, str], bool]:
    """{(port, card id): its `reversed`} of the turnable links whose side was said on the stand — what every engine corrects
    by. Absent: not declared, its side not said, or its port still waits for a confirmation of «из прошлого раза» — there the
    engine keeps its own default (the own assembly: as measured; the КБ planner: side 1 of a like-ended one toward the port, on
    both ports). `details` — {card id: RF data}."""
    return {(port, one.instrument_id): one.reversed for port, links in selectable_links(snapshot).items() for one in links
            if one.reversed is not None and turnable(details.get(UUID(one.instrument_id)))}


def side_view(rf: RfDetails | None, port: int, reversed_: bool | None) -> dict:
    """What the window says of an adapter on a port: `turnable` — it can stand either way, so only a person can say how;
    `side_to_port` — its side (1 — the marked one, toward port 1 when it was measured) that faces the VNA port, None — not
    said."""
    return dict(turnable=turnable(rf), side_to_port=cable_side(port, reversed_) if reversed_ is not None else None)


def declared_orientation(uow, snapshot: dict) -> dict[str, bool]:
    """{instrument_id: reversed} of `declared_turns` for the ledger (10.7): which of its two like ends is toward the port, and so
    which one is counted. The chain of an item says the same since it is corrected by the declared side."""
    if not any(selectable_links(snapshot).values()):
        return {}
    return {card_id: turned for (_port, card_id), turned in declared_turns(snapshot, RfRepository(uow.session).list()).items()}


def _either_way(adapter: Adapter | None) -> bool:
    """`turnable` for a record of the stand."""
    ends = [(mating_key(face.series), face.body) for face in adapter.faces] if adapter is not None else []
    return len(ends) == 2 and ends[0] == ends[1]


def judge_port(side: PortSide, adapters: dict[str, Adapter], top_hz: float, today: date,
               other: dict[str, int]) -> PortResult:
    """`vna_stand.combine_port`, keeping the side SAID of a link that can stand either way (parity rerun 22.12.2026: the КБ
    planner stored ВО.004 on port 2 as `reversed=True` — its side 1 toward the port — while mating alone returns False
    for a розетка – розетка). Not said, or a link with one way to stand — oriented by mating as before."""
    result = combine_port(side, list(adapters.values()), top_hz, today, other)
    said = {one.instrument_id: one.reversed for one in side.declared
            if one.reversed is not None and _either_way(adapters.get(one.instrument_id))}
    links = tuple(replace(one, reversed=said[one.instrument_id]) if one.state != "proposed" and one.instrument_id in said else one
                  for one in result.links)
    return replace(result, links=links)


def combine(uow, row, items: list[Face | None], *, today: date, top_hz: float
            ) -> tuple[dict[int, PortResult], dict[str, Adapter]]:
    """Per port with SELECTABLE declared links (confirmed — `selectable_links`): `vna_stand.combine_port` from its plane
    to the item face (`items[0]` side А → port 1, `items[1]` side Б → port 2), and the registry records it judged. A port
    without such links, without a described plane or without an item face is absent — its engine picks as on main."""
    declared = selectable_links(row.snapshot)
    if not any(declared.values()):
        return {}, {}
    ids = [one.instrument_id for links in declared.values() for one in links]
    adapters = records(uow, ids, permanent=permanent_ids(row.snapshot), today=today, top_hz=top_hz,
                       model=(row.snapshot or {}).get("vna_model") or bench.VNA_MODEL, points=session_points(row.snapshot))
    out = {}
    for port, (plane, name) in enumerate(plane_for(uow, row.snapshot, row.instrument_id), start=1):
        item = items[port - 1] if len(items) >= port else None
        if not declared[port] or plane is None or item is None:
            continue
        other = {one.instrument_id: 3 - port for one in declared[3 - port]}
        side = PortSide(port=port, plane=plane, item=item, declared=declared[port], plane_name=name)
        out[port] = judge_port(side, adapters, top_hz, today, other)
    return out, adapters


def kept(result: PortResult | None, adapters: dict[str, Adapter]) -> list[LinkResult]:
    """The declared links that fit, from the plane up to the first one that does not: `vna_stand` keeps it (registry,
    frequency, resource, control, mating) and its own characterization file holds (review #1548 — a link without a
    usable file is not taken: the program picks one that has it)."""
    out = []
    for one in (result.links if result is not None else ()):
        adapter = adapters.get(one.instrument_id)
        if one.state != "kept" or adapter is None or _file_reason(adapter):
            break
        out.append(one)
    return out


def kept_ids(uow, row, items: list[Face | None], *, today: date, top_hz: float) -> dict[str, list[str]]:
    """{"left": ids, "right": ids} — the fitting declared links per side, for `_adapter_chain(declared=…)`."""
    results, adapters = combine(uow, row, items, today=today, top_hz=top_hz)
    out = {}
    for port, side in ((1, "left"), (2, "right")):
        if links := kept(results.get(port), adapters):
            out[side] = [one.instrument_id for one in links]
    return out


def reaching(uow, row, items: list[Face | None], *, today: date, top_hz: float) -> dict[str, list[dict]]:
    """СИ (`_fixture_suggestion`): per side the declared links when ALL of them fit (each with a characterization file
    that holds, as the measured fixtures of main) and the last one mates the item face — [{instrument_id, reversed}] as
    a fixture chain; a side whose declared links do not reach the item is absent."""
    results, adapters = combine(uow, row, items, today=today, top_hz=top_hz)
    declared = selectable_links(row.snapshot)
    out = {}
    for port, side in ((1, "left"), (2, "right")):
        links = kept(results.get(port), adapters)
        if not links or len(links) != len(declared[port]):
            continue
        last = adapters[links[-1].instrument_id]
        # Onward face: port 1 meets side 1 (onward side 2) unless reversed; port 2 meets side 2 (onward side 1).
        onward = last.faces[1 if (port == 1) != links[-1].reversed else 0]
        if mates(onward, items[port - 1]):
            out[side] = [dict(instrument_id=one.instrument_id, reversed=one.reversed) for one in links]
    return out


NOT_USED_LINE = "стенд не используется для замера: {}, программа подберёт сама"
NOWHERE = Face("—", "—")   # an item face nothing mates: judges the declared links alone, proposes nothing


def port_lines(uow, row, adapters: dict[str, Adapter], *, today: date, top_hz: float,
               now: datetime) -> dict[int, str | None]:
    """Per port the plain line for the screen when its declared links will not steer the measurement (review #1548):
    links «из прошлого раза» not confirmed, or a link refused by the registry, the frequency, the resource, the control,
    mating from the plane, or its file. None — the declared links are used (or there are none). In a КБ session the line
    says what the КБ engine will do (`_assembly_line`). With no item chosen the links are judged from the plane alone, the
    same for every engine."""
    stored = stored_links(row.snapshot)
    lines: dict[int, str | None] = {}
    assembly = (row.snapshot or {}).get("assembly")
    for port, (plane, name) in enumerate(plane_for(uow, row.snapshot, row.instrument_id), start=1):
        links = stored[port]
        if not links:
            lines[port] = None
            continue
        if unconfirmed(links):
            lines[port] = _unless_plan_stops(uow, row, assembly, port, now, NOT_USED_LINE.format(
                "переходы из прошлого раза не подтверждены"))
            continue
        if plane is None:
            lines[port] = _unless_plan_stops(uow, row, assembly, port, now, NOT_USED_LINE.format(
                "у порта не описан разъём плоскости калибровки в реестре СИ"))
            continue
        other = {one.instrument_id: 3 - port for one in stored[3 - port]}
        side = PortSide(port=port, plane=plane, item=NOWHERE, declared=links, plane_name=name)
        result = judge_port(side, adapters, top_hz, today, other)
        parts = []
        for one in result.links:
            if one.state == "proposed":
                continue
            adapter = adapters.get(one.instrument_id)
            reasons = list(one.reasons) + ([why] if adapter is not None and (why := _file_reason(adapter)) else [])
            if reasons:
                parts.append(f"{one.number}: {'; '.join(reasons)}")
        lines[port] = (_assembly_line(uow, row, assembly, links, adapters, port, "; ".join(parts), now) if assembly
                       else NOT_USED_LINE.format("; ".join(parts)) if parts else None)
    return lines


NOT_USED_FOR_ITEM = "стенд не используется для этого изделия: {}, замер — через переходы плана"
PLAN_STOPS = "{}; по плану {} — замер не начнётся"   # neither the declared links nor the plan's own ones can be used
SWEEP_REFUSED = "замер не начнётся: {}"
# The quick way out, in the line of the stand and in the refusal of the plan alike.
ANOTHER_OF_THE_KIND = "поставьте другой переход того же вида"
ANOTHER_SESSION = "нужен новый сеанс: цепочка из нескольких переходов в этом сеансе не меняется"
UNCORRECTED = "замер — без поправки на переход {}"   # СТО п. 12.5.4: such an adapter widens U, it does not stop the КБ


def _assembly_line(uow, row, assembly: dict, links, adapters: dict[str, Adapter], port: int, reasons: str,
                   now: datetime) -> str | None:
    """The line of a port in a КБ session — what the КБ engine does with it, never the stand's own opinion (22.12.2026: it
    said «программа подберёт сама» of the plan's own adapter with an overdue file, which the КБ was then measured through
    uncorrected). The very links of the plan are connected as they are: the next sweep is refused by them (the mating
    resource, a contribution nothing bounds), goes without their correction, or corrects them. Other links are used when
    `assembly_wanted` puts one in place of the plan's; otherwise the plan keeps its own — said so only while they work."""
    planned = _planned(assembly, port)
    if [one.instrument_id for one in links] == [a["instrument_id"] for a in planned]:
        refused, uncorrected = _plan_verdict(uow, row, assembly, port, now)
        if refused:
            return f"{SWEEP_REFUSED.format(refused)} — {ANOTHER_OF_THE_KIND if len(planned) == 1 else ANOTHER_SESSION}"
        return UNCORRECTED.format("; ".join(uncorrected)) if uncorrected else None
    if reasons:
        return _unless_plan_stops(uow, row, assembly, port, now, NOT_USED_LINE.format(reasons))
    why = _assembly_outcome(assembly, links, adapters, port)
    return _unless_plan_stops(uow, row, assembly, port, now, NOT_USED_FOR_ITEM.format(why)) if why else None


def _unless_plan_stops(uow, row, assembly: dict | None, port: int, now: datetime, line: str) -> str:
    """`line` says the measurement goes on without the declared links («…, программа подберёт сама»). In a КБ session that
    holds only while the plan's own links of the port work; when the next sweep is refused by them, the line ends with
    that instead."""
    refused = _plan_verdict(uow, row, assembly, port, now)[0] if assembly else ""
    return PLAN_STOPS.format(line.rsplit(", ", 1)[0], refused) if refused else line


def _planned(assembly: dict, port: int) -> list[dict]:
    side = "left" if port == 1 else "right"
    return sorted((a for a in assembly.get("adapters") or () if a["side"] == side), key=lambda a: a["order"])


def _plan_verdict(uow, row, assembly: dict, port: int, now: datetime) -> tuple[str, list[str]]:
    """The КБ engine itself (`vna_bench_api._revalidate_adapters`, run before every sweep) on the plan's own links of one
    port: (its refusal or '', the links it leaves uncorrected — «СИ.020: <причина>»)."""
    from .vna_bench_api import Refusal, _revalidate_adapters   # the engine imports this module

    try:
        judged = _revalidate_adapters(uow, row, {**assembly, "adapters": _planned(assembly, port)}, now)
    except Refusal as refusal:   # what brings the adapter back is for its card; the line says what to do at the stand
        return refusal.message.removesuffix(f" — {RESOURCE_WAY}"), []
    return "", [f"{a['inventory_number']}: {a['reason']}" for a in judged["adapters"] if not a["correction"]]


def _kind(adapter: Adapter | None):
    """The kind of an adapter as `vna_bench_api._assembly_port_choices` compares it: both faces by mating key and body."""
    return sorted((mating_key(f.series), f.body) for f in adapter.faces) if adapter is not None else None


def _assembly_outcome(assembly: dict, links, adapters: dict[str, Adapter], port: int) -> str:
    """Review #1548 r4: the КБ plan takes a declared chain only as `assembly_wanted` does — the very planned chain, or
    ONE link of the same kind in place of the plan's one adapter. Otherwise why not, in words ('' — it is taken)."""
    letter, planned = "А" if port == 1 else "Б", _planned(assembly, port)
    declared = [one.instrument_id for one in links]
    if declared == [a["instrument_id"] for a in planned]:
        return ""
    if len(planned) != len(declared):
        return f"по плану на стороне {letter} переходов {len(planned)}, объявлено {len(declared)}"
    if len(planned) == 1:
        mounted = adapters.get(declared[0])
        if _kind(mounted) is not None and _kind(mounted) == _kind(adapters.get(planned[0]["instrument_id"])):
            return ""
        number = mounted.number if mounted is not None else declared[0]
        return f"звено {number} не того вида, что {planned[0]['inventory_number']} по плану"
    return (f"по плану на стороне {letter} цепочка {' → '.join(a['inventory_number'] for a in planned)}, звенья цепочки "
            "из нескольких переходов не заменяются")


def assembly_items(uow, row, assembly: dict) -> list[Face | None]:
    """The КБ faces per side, read from its planned chain: the mate of the last planned adapter's outer end, or of the
    plane when the side has none (the КБ plan holds the faces as labels, not the connector articles — spike T4b)."""
    registry = RfRepository(uow.session)
    out = []
    for port, side in ((1, "left"), (2, "right")):
        chain = sorted((a for a in assembly.get("adapters") or () if a["side"] == side), key=lambda a: a["order"])
        if not chain:
            plane = plane_for(uow, row.snapshot, row.instrument_id)[port - 1][0]
            out.append(mate_of(plane) if plane is not None else None)
            continue
        interfaces = registry.get(UUID(chain[-1]["instrument_id"])).interfaces
        if len(interfaces) != 2:
            out.append(None)
            continue
        outer = interfaces[1 if (port == 1) != bool(chain[-1]["reversed"]) else 0]
        out.append(mate_of(face_of(outer)))
    return out


def assembly_wanted(uow, row, assembly: dict, now) -> dict[str, str]:
    """КБ: per side with ONE planned adapter and one declared fitting link — its id when it differs from the plan's
    (`_choose_ports` then puts it, same kind, in place of the planner's pick), None when the stand holds the plan's own
    (nothing changes, and the session's old `/ports` choice does not override the stand). Other sides are absent."""
    today, _, _ = _context(row, now)
    top = float(assembly["band_mhz"][1]) * 1e6
    results, adapters = combine(uow, row, assembly_items(uow, row, assembly), today=today, top_hz=top)
    declared = selectable_links(row.snapshot)
    out: dict[str, str | None] = {}
    for port, side in ((1, "left"), (2, "right")):
        planned = [a for a in assembly.get("adapters") or () if a["side"] == side]
        links = kept(results.get(port), adapters)
        if len(planned) == 1 and len(links) == 1 == len(declared[port]):   # a longer chain with one unfit link is not it
            out[side] = links[0].instrument_id if links[0].instrument_id != planned[0]["instrument_id"] else None
    return out


# ---- the operator declares a port (`POST …/stand`) -------------------------------------------------------------------

def declare(uow, row, port: int | None, links: list[dict] | None, mode: str | None, now: datetime) -> dict:
    """The new `snapshot["stand"]`: `links` (each {instrument_id, reversed, source}) on `port`, confirmed now — a link
    standing where it stood keeps its «стоит с» and the side said of it before, one turned there was taken off and put on
    again; `reversed` None — the side is not said. `mode` when given. ValueError with every reason refused (unknown card,
    not an adapter, a permanent port adapter, SMA розетка – розетка, «Не используется», over MAX_LINKS, twice, both
    ports) for the declared port only — a stale link on the other port does not block it."""
    if port is None and mode is None:
        raise ValueError("Укажите порт и его переходы или режим стенда")
    if (port is None) != (links is None):
        raise ValueError("Переходы указывают вместе с портом")
    try:
        current = read_stand(row.snapshot)
    except StandReadError:
        current = dict(mode="two_port", ports={1: (), 2: ()}, carried_from=None)
    ports = dict(current["ports"])
    if port is not None:
        before = {(k, one.instrument_id): one for k, one in enumerate(ports.get(port, ()))}
        new, registry = [], RfRepository(uow.session)
        for index, raw in enumerate(links):
            key, side = str(raw["instrument_id"]), raw.get("reversed")
            old = before.get((index, key))
            if old is not None and side is None:
                side = old.reversed
            if old is not None and None not in (old.reversed, side) and old.reversed != side and turnable(registry.get(UUID(key))):
                old = None   # a side said for the first time is no turn
            new.append(Link(instrument_id=key, reversed=side,
                            set_at=old.set_at if old is not None and old.set_at else now,
                            source=raw.get("source") or "picked", confirmed=True))
        ports[port] = tuple(new)
        sides = [PortSide(port=p, plane=None, item=None, declared=ports.get(p, ())) for p in (1, 2)]
        adapters = records(uow, [one.instrument_id for p in (1, 2) for one in ports.get(p, ())],
                           permanent=permanent_ids(row.snapshot), files=False)
        posted = {one.instrument_id for one in ports[port]}
        refused = [r for r in validate_declared(sides, list(adapters.values()))
                   if r.port == port or (r.instrument_id in posted)]
        if refused:
            raise StandRefused("; ".join(dict.fromkeys(r.reason for r in refused)),
                               [dict(instrument_id=r.instrument_id, port=r.port, code="stand_refused", text=r.reason)
                                for r in refused])
    return stand_json(mode or current["mode"], ports, now, carried_from=current.get("carried_from"))


# ---- `/state.stand` ---------------------------------------------------------------------------------------------------

def _when(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment else None


_STATE_CACHE: dict[tuple, dict] = {}
_STATE_CACHE_SIZE = 32
_STATE_LOCK = threading.Lock()
LOG = logging.getLogger(__name__)


def _state_key(uow, row, ids: list[str], today: date, top: float) -> tuple:
    """What `stand_state` depends on (review #1548: the screen polls every 2 s): the session and its version (every
    command and declaration bumps it — matings of the bench too), the day, the band top, and per declared card and per
    card the plane is read from (cables, permanent adapters, the VNA) its row version, RF row version, a fingerprint of
    its mating ledger (manual entries and corrections are posted without any version, review #1548 r2) and of its
    concessions; plus the newest characterization file of each declared card and of the plan's own. Two statements."""
    if not ids:   # nothing declared: no statement at all
        return (str(row.id), row.version, today, top)
    uuids = [UUID(i) for i in dict.fromkeys(ids)]
    snapshot = row.snapshot or {}
    around = {UUID(str(row.instrument_id))} | {UUID(c["instrument_id"]) for c in snapshot.get("cables") or ()} | {
        UUID(c["port_adapter"]["instrument_id"]) for c in snapshot.get("cables") or () if c.get("port_adapter")}
    # The plan's own adapters too: the КБ line compares their faces (`_kind`) and judges them as the next sweep will
    # (`_plan_verdict`); an edit of their RF row, a mating or a new file moves the key.
    planned = {UUID(str(a["instrument_id"])) for a in (snapshot.get("assembly") or {}).get("adapters") or ()}
    around |= planned
    keyed = set(uuids) | around   # review #1548 r3: the ledgers of these cards only, never the whole tables
    mating = (select(InstrumentMatingRow.instrument_id.label("key"), func.count().label("n"),
                     func.sum(InstrumentMatingRow.delta).label("total"), func.max(InstrumentMatingRow.created_at).label("last"))
              .where(InstrumentMatingRow.instrument_id.in_(keyed))
              .group_by(InstrumentMatingRow.instrument_id).subquery())
    concession = (select(InstrumentConcessionRow.instrument_id.label("key"), func.count().label("n"),
                         func.max(InstrumentConcessionRow.granted_at).label("granted"),
                         func.max(InstrumentConcessionRow.withdrawn_at).label("withdrawn"))
                  .where(InstrumentConcessionRow.instrument_id.in_(keyed))
                  .group_by(InstrumentConcessionRow.instrument_id).subquery())
    cards = tuple(sorted(tuple(str(v) for v in one) for one in uow.session.execute(
        select(ProductionInstrumentRow.id, ProductionInstrumentRow.version, RfDetailsRow.version, mating.c.n,
               mating.c.total, mating.c.last, concession.c.n, concession.c.granted, concession.c.withdrawn)
        .outerjoin(RfDetailsRow, RfDetailsRow.instrument_id == ProductionInstrumentRow.id)
        .outerjoin(mating, mating.c.key == ProductionInstrumentRow.id)
        .outerjoin(concession, concession.c.key == ProductionInstrumentRow.id)
        .where(ProductionInstrumentRow.id.in_(keyed)))))
    files = tuple(sorted((str(i), str(f)) for i, f in RfRepository(uow.session).latest_characterization_file_ids(
        list(dict.fromkeys([*uuids, *planned])))))
    return (str(row.id), row.version, today, top, cards, files)


def stand_state(uow, row, now: datetime) -> dict:
    """`state.stand` keys of T4b (T1 adds `source` and `ports` — the cable skeleton): the declared links per port with
    each link's status (`vna_stand.link_status`: frequency, resource, control, file) and its registry refusal; per port
    `unused` — the plain line when the stand will not steer the measurement (`port_lines`); the mode, the session version
    the next `POST …/stand` must send, and whether links still wait for «из прошлого раза» to be confirmed. Cached per
    `_state_key`: a poll costs no statement without declared links and two with them (the key); the full view is built
    again only when the key changes."""
    empty = dict(links=[dict(port=1, links=[], unused=None), dict(port=2, links=[], unused=None)], mode="two_port",
                 version=None, carried_over=False, carried_from=None, stored=False, problem=None)
    if row is None:
        return {}   # no session: nothing is declared — `state.stand` is the window's cable skeleton alone
    try:
        stand = read_stand(row.snapshot)
    except StandReadError as error:
        return {**empty, "version": row.version, "problem": f"Состояние стенда не читается: {error}"}
    today, top, model = _context(row, now)
    ids = [one.instrument_id for links in stand["ports"].values() for one in links]
    key = _state_key(uow, row, ids, today, top)
    with _STATE_LOCK:
        cached = _STATE_CACHE.get(key)
    if cached is not None:
        return cached
    view = _stand_view(uow, row, stand, ids, today, top, model, now)
    if view["problem"] is None:   # a view that could not read its files is never kept
        with _STATE_LOCK:
            while len(_STATE_CACHE) >= _STATE_CACHE_SIZE:
                _STATE_CACHE.pop(next(iter(_STATE_CACHE), None), None)
            _STATE_CACHE[key] = view
    return view


def _stand_view(uow, row, stand: dict, ids: list[str], today: date, top: float, model: str, now: datetime) -> dict:
    from .vna_bench_api import _face, _face_text, _ident   # the screen's own texts (avoids a circular import)

    problem = None
    planned = [a["instrument_id"] for a in ((row.snapshot or {}).get("assembly") or {}).get("adapters") or ()]
    try:
        adapters = records(uow, ids, permanent=permanent_ids(row.snapshot), today=today, top_hz=top or None, model=model,
                           points=session_points(row.snapshot) if ids and top else ())
        adapters = {**records(uow, [i for i in planned if i not in adapters], permanent=permanent_ids(row.snapshot),
                              files=False), **adapters}
        lines = (port_lines(uow, row, adapters, today=today, top_hz=top, now=now) if stand["stored"]
                 else {1: None, 2: None})
    except Exception:   # noqa: BLE001 — the 2 s poll never breaks; the screen says what was not read, the log says why
        LOG.exception("ВАЦ: файлы снятия переходов стенда сеанса %s не прочитаны", row.id)
        adapters = records(uow, ids, permanent=permanent_ids(row.snapshot), files=False)
        problem = "Файлы снятия переходов не прочитаны — статус файла и контроля неизвестен"
    sides = [PortSide(port=p, plane=None, item=None, declared=stand["ports"][p]) for p in (1, 2)]
    problems: dict[tuple[int, int], list[str]] = {}
    for refusal in validate_declared(sides, list(adapters.values())):
        if refusal.index is not None:
            problems.setdefault((refusal.port, refusal.index), []).append(refusal.reason)
    if problem:
        lines = {port: NOT_USED_LINE.format("файлы снятия не прочитаны") if stand["ports"][port] else None
                 for port in (1, 2)}
    cards = {str(c.id): c for c in uow.session.scalars(select(ProductionInstrumentRow).where(
        ProductionInstrumentRow.id.in_([UUID(i) for i in ids])))} if ids else {}
    registry = RfRepository(uow.session)
    ports = []
    for port in (1, 2):
        views = []
        for order, link in enumerate(stand["ports"][port]):
            adapter, card = adapters.get(link.instrument_id), cards.get(link.instrument_id)
            rf = registry.get(card.id) if card is not None else None
            faces = [_face(p) for p in rf.interfaces] if rf is not None else []
            views.append(dict(order=order, instrument_id=link.instrument_id,
                              number=card.inventory_number if card else "", name=card.name if card else "",
                              **_ident(card), text=" – ".join(_face_text(f) for f in faces if f[0]),
                              reversed=link.reversed,   # an adapter that can stand one way only: its connectors tell, not the word
                              **side_view(rf, port, link.reversed if turnable(rf) else None),
                              source=link.source, set_at=_when(link.set_at),
                              confirmed=link.confirmed, carried_over=link.source == CARRIED and not link.confirmed,
                              status=(asdict(link_status(adapter, top, today))
                                      if adapter is not None and problem is None else None),
                              # The window's card line «до 12 ГГц · ресурс 288 из 500 · контроль до …» (#1548).
                              f_max_ghz=adapter.f_max_ghz if adapter is not None else None,
                              resource_used=adapter.resource_used if adapter is not None else None,
                              resource_limit=adapter.resource_limit if adapter is not None else None,
                              control_due=(adapter.control_due.isoformat()
                                           if adapter is not None and adapter.control_due else None),
                              problem="; ".join(problems.get((port, order), [])) or None))
        ports.append(dict(port=port, links=views, unused=lines.get(port)))
    return dict(links=ports, mode=stand["mode"], version=row.version,
                carried_over=any(v["carried_over"] for p in ports for v in p["links"]),
                carried_from=stand.get("carried_from"), stored=stand["stored"], problem=problem)


PORTS_REFUSED = "Стенд этого сеанса задан окном стенда — меняйте переходы там"


__all__ = ["CARRIED", "KEY", "MODES", "StandReadError", "assembly_items", "assembly_wanted", "carried_stand", "combine",
           "card_lines", "declare", "declared_turns", "face_of", "side_view", "turnable", "item_face", "kept", "kept_ids", "mate_of", "reaching", "read_stand", "records",
           "PORTS_REFUSED", "StandRefused", "judge_port", "plane_for", "read_stand_stored", "port_lines", "refusal_problems", "selectable_links", "stand_json", "stand_state", "stored_links",
           "unconfirmed"]
