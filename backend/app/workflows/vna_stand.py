"""The VNA bench stand: «что стоит + что предложить» per port (T4a of the bench rebuild, 21.12.2026).

The owner wants one link-selection step instead of the three engines of `vna_bench_api` (the КБ plan `_adapter_chain`,
the СИ suggestion `_fixture_suggestion`, «своя сборка» `_manual_chain`): the program proposes adapters, the operator may
change ANY link, and the bench remembers what is mounted. This module re-states the present selection rules as pure
functions over plain records — no database, no FastAPI, no measurement, no correction math, no record texts. Judging a
measurement is not here and is not unified.

Per port: the calibration plane face (the cable end or the permanent port adapter's outer end — fixed when the session
opens) → the DECLARED removable links in order (0–3) → the item face. `combine_port`/`combine_stand` walk the declared
links, keep what fits, mark what does not (`unfit`, with a Russian reason, never dropped) and propose only the missing
tail (`proposed`). `replace_link` keeps the links before i and re-proposes the tail after it. `validate_declared` refuses
an operator's list for the future `/stand` endpoint.

Mating uses the KEY of a series (3,5 мм and SMA mate, `mating_key`); every text uses the REAL series (`series_text`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Iterable, Literal, Sequence

from app.modules.production.matings import resource_text

MAX_LINKS = 3           # removable links per port: 3,5 F–F + a simple SMA adapter + one spare (owner 03.12.2026)
PRECISION = "3.5mm"     # the real series of a precision face (the permanent port adapters' outer end)
NOT_USED = "Не используется"
SOURCES = ("proposed-confirmed", "scan", "picked", "carried-over")

State = Literal["kept", "unfit", "proposed"]


# ---- plain records ----------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Face:
    """One connector face: the REAL series («3.5mm», «SMA», «N», …), the body «вилка»/«розетка», the centre contact
    («штырь»/«гнездо», '' when unknown — then the body decides)."""
    series: str
    body: str
    center: str = ""


@dataclass(frozen=True)
class Adapter:
    """A registry card as the stand sees it. `f_max_ghz` — the caller's frequency limit (the lowest interface f_max and
    the series cap), None when not stated; `resource_*` — matings used / the card's resource; `control_due` — the last
    day of the periodic control, `control_reason` — the caller's overdue text by matings (ControlDue.reason) if any;
    `has_file` / `file_problem` — the characterization file and why it does not hold ('' — it holds)."""
    instrument_id: str
    number: str
    faces: tuple[Face, ...]
    name: str = ""
    status: str = ""
    quantity: int = 1
    role: str = "adapter"
    permanent: bool = False
    f_max_ghz: float | None = None
    resource_used: int | None = None
    resource_limit: int | None = None
    control_due: date | None = None
    control_reason: str = ""
    has_file: bool = False
    file_problem: str = ""
    rf_unconfirmed: bool = False


@dataclass(frozen=True)
class Link:
    """A declared removable link on a port, as the bench remembers it. `reversed` None — nobody has said how it stands."""
    instrument_id: str
    reversed: bool | None = None
    set_at: datetime | None = None
    source: str = "picked"
    confirmed: bool = False


@dataclass(frozen=True)
class PortSide:
    """One VNA port: `port` 1 or 2; `plane` — the calibration plane face (None — not described in the registry);
    `item` — the item's face on this side (None — the port is not used: one-port mode)."""
    port: int
    plane: Face | None
    item: Face | None
    declared: tuple[Link, ...] = ()
    plane_name: str = ""
    item_name: str = ""


@dataclass(frozen=True)
class LinkStatus:
    """What the screen prints on a link. `faces` — real series, `keys` — mating keys (never printed)."""
    faces: tuple[str, ...]
    keys: tuple[str, ...]
    f_max_ghz: float | None
    top_ghz: float
    frequency_ok: bool
    frequency_text: str
    resource_left: int | None
    resource_text: str
    control_overdue: bool
    control_text: str
    has_file: bool
    file_problem: str
    file_text: str
    rf_unconfirmed: bool


@dataclass(frozen=True)
class LinkResult:
    instrument_id: str
    number: str
    name: str
    text: str                # «3,5 мм розетка – 3,5 мм розетка» — real series
    reversed: bool           # its side 2 faces VNA port 1 (port 1) / its side 1 faces port 2 (port 2)
    order: int
    state: State
    source: str | None       # the declared source; None for a proposed link
    reasons: tuple[str, ...] = ()
    corrected: bool = False  # its correction holds: own file holds and every link nearer the port is corrected
    status: LinkStatus | None = None


@dataclass(frozen=True)
class PortResult:
    port: int
    used: bool
    links: tuple[LinkResult, ...] = ()
    as_is: bool = False                  # «стоит как есть»: the declared links fit and reach the item
    needs_confirmation: bool = False
    problem: str | None = None           # nothing to propose: the reason
    replace_at: int | None = None        # the first unfit declared link
    replacement: tuple[LinkResult, ...] = ()   # what `replace_link(replace_at)` proposes in its place
    note: str = ""

    @property
    def ids(self) -> list[str]:
        return [one.instrument_id for one in self.links]


@dataclass(frozen=True)
class StandResult:
    ports: tuple[PortResult, ...]

    @property
    def needs_confirmation(self) -> bool:
        return any(p.needs_confirmation for p in self.ports)


@dataclass(frozen=True)
class DeclaredRefusal:
    port: int
    index: int | None
    instrument_id: str | None
    reason: str


# ---- faces ------------------------------------------------------------------------------------------------------------

def mating_key(series: str) -> str:
    """The mating key of a series, one for the stand and the engines: SMA, 3,5 мм and 2,92 мм screw together, every other
    series only with itself. Never printed."""
    key = " ".join(str(series or "").upper().split())
    plain = key.replace(",", ".").replace("ММ", "MM").replace(" ", "")   # «3,5 мм» of a person is «3.5mm» of the registry
    return "SMA" if plain in ("3.5MM", "2.92MM") else key


def series_text(series: str) -> str:
    """The series as a person reads it: «3,5 мм», «2,92 мм», «SMA» — never the mating key."""
    plain = str(series or "").upper().replace(",", ".").replace("ММ", "MM").replace(" ", "")
    return {"3.5MM": "3,5 мм", "2.92MM": "2,92 мм"}.get(plain, str(series))


def face_text(face: Face) -> str:
    return f"{series_text(face.series)} {face.body}"


def mates(a: Face | None, b: Face | None) -> bool:
    return a is not None and b is not None and mating_key(a.series) == mating_key(b.series) and a.body != b.body


def _female(face: Face) -> bool:
    return face.center == "гнездо" if face.center else face.body == "розетка"


def is_sma_ff(adapter: Adapter) -> bool:
    """SMA female–female: never used on the bench (owner 03.12.2026), whatever the registry says."""
    return len(adapter.faces) == 2 and all(f.series == "SMA" and _female(f) for f in adapter.faces)


def is_35_ff(adapter: Adapter) -> bool:
    return len(adapter.faces) == 2 and all(f.series == PRECISION and f.body == "розетка" for f in adapter.faces)


def is_active(adapter: Adapter) -> bool:
    return adapter.status != NOT_USED and (adapter.quantity or 0) >= 1


def links_text(adapter: Adapter) -> str:
    return " – ".join(face_text(f) for f in adapter.faces)


def _number(value: float) -> str:
    text = f"{round(value, 2):.2f}".rstrip("0").rstrip(".")
    return text.replace(".", ",")


def _day(value: date) -> str:
    return f"{value:%d.%m.%Y}"


# ---- per-link status --------------------------------------------------------------------------------------------------

def link_status(adapter: Adapter, top_hz: float, today: date) -> LinkStatus:
    top_ghz = top_hz / 1e9
    if adapter.f_max_ghz is None:
        frequency_ok, frequency = True, "предел частоты не указан"
    elif adapter.f_max_ghz * 1e9 < top_hz * (1 - 1e-9):
        frequency_ok = False
        frequency = f"годен до {_number(adapter.f_max_ghz)} ГГц, а норма до {_number(top_ghz)} ГГц"
    else:
        frequency_ok, frequency = True, f"годен до {_number(adapter.f_max_ghz)} ГГц"
    # The engines refuse by the same rule and in the same words (`matings.resource_problem`): 0 left — never used.
    left = None if adapter.resource_limit is None else max(0, adapter.resource_limit - (adapter.resource_used or 0))
    resource = resource_text(adapter.resource_used, adapter.resource_limit)
    if adapter.control_due is not None and adapter.control_due < today:
        overdue, control = True, f"контроль просрочен с {_day(adapter.control_due + timedelta(days=1))}"
    elif adapter.control_reason:
        overdue, control = True, adapter.control_reason
    elif adapter.control_due is not None:
        overdue, control = False, f"контроль до {_day(adapter.control_due)}"
    else:
        overdue, control = False, "срок контроля не указан"
    if not adapter.has_file:
        file_text = "файла снятия нет"
    elif adapter.file_problem:
        file_text = f"файл снятия не годится: {adapter.file_problem}"
    else:
        file_text = "поправка учтётся"
    return LinkStatus(faces=tuple(face_text(f) for f in adapter.faces),
                      keys=tuple(mating_key(f.series) for f in adapter.faces),
                      f_max_ghz=adapter.f_max_ghz, top_ghz=top_ghz, frequency_ok=frequency_ok, frequency_text=frequency,
                      resource_left=left, resource_text=resource, control_overdue=overdue, control_text=control,
                      has_file=adapter.has_file, file_problem=adapter.file_problem, file_text=file_text,
                      rf_unconfirmed=adapter.rf_unconfirmed)


def _registry_refusal(adapter: Adapter) -> str:
    """Why a card may never be a removable link on the bench; '' — it may."""
    if adapter.role != "adapter":
        return "не переход — в цепочку стенда не ставится"
    if adapter.permanent:
        return "стоит на порту постоянно и входит в калибровку — его в цепочку не ставят"
    if len(adapter.faces) != 2:
        return "в реестре не описаны два разъёма"
    if is_sma_ff(adapter):
        return "SMA розетка – розетка: на стенде такие не используются"
    if adapter.status == NOT_USED:
        return "снят с использования"
    if (adapter.quantity or 0) < 1:
        return "нет в наличии"
    return ""


def _usage_reasons(status: LinkStatus) -> list[str]:
    reasons = []
    if not status.frequency_ok:
        reasons.append(status.frequency_text)
    if status.resource_left == 0:
        reasons.append(status.resource_text)
    if status.control_overdue:
        reasons.append(status.control_text)
    return reasons


def _orientation(port: int, adapter: Adapter, face_in: Face) -> tuple[bool, Face] | None:
    """(reversed, onward face) of an adapter put onto `face_in`: port 1 meets its side 1, port 2 its side 2 when not
    reversed (as `_adapter_chain`); None — neither end mates."""
    toward, away = (adapter.faces[0], adapter.faces[1]) if port == 1 else (adapter.faces[1], adapter.faces[0])
    if mates(face_in, toward):
        return False, away
    if mates(face_in, away):
        return True, toward
    return None


# ---- the walk over declared links -------------------------------------------------------------------------------------

@dataclass
class _Walk:
    links: list[LinkResult] = field(default_factory=list)
    face: Face | None = None
    name: str = ""
    corrected: bool = True
    first_unfit: int | None = None
    kept_face: Face | None = None      # the outer face of the links before the first unfit one
    kept_name: str = ""


def _walk(side: PortSide, declared: Sequence[Link], by_id: dict[str, Adapter], top_hz: float, today: date,
          other: dict[str, int]) -> _Walk:
    walk = _Walk(face=side.plane, name=side.plane_name or f"плоскость порта {side.port}",
                 kept_face=side.plane, kept_name=side.plane_name or f"плоскость порта {side.port}")
    seen: set[str] = set()
    for order, link in enumerate(declared):
        adapter = by_id.get(link.instrument_id)
        if adapter is None:
            walk.links.append(LinkResult(instrument_id=link.instrument_id, number=link.instrument_id, name="", text="",
                                         reversed=bool(link.reversed), order=order, state="unfit", source=link.source,
                                         reasons=("не найден в реестре СИ",)))
            walk.first_unfit = order if walk.first_unfit is None else walk.first_unfit
            walk.corrected = False
            continue
        reasons = []
        refusal = _registry_refusal(adapter)
        if refusal:
            reasons.append(refusal)
        if link.instrument_id in seen:
            reasons.append("стоит в цепочке дважды")
        seen.add(link.instrument_id)
        if link.instrument_id in other:
            reasons.append(f"уже стоит на порту {other[link.instrument_id]} — один переход не может стоять на обоих портах")
        status = link_status(adapter, top_hz, today)
        reasons += _usage_reasons(status)
        oriented = _orientation(side.port, adapter, walk.face) if len(adapter.faces) == 2 and walk.face else None
        if oriented is None:
            if walk.face is not None and len(adapter.faces) == 2:
                reasons.append(f"не стыкуется с {walk.name} ({face_text(walk.face)})")
            reversed_ = bool(link.reversed)
            onward = (None if len(adapter.faces) != 2 else
                      adapter.faces[0 if (side.port == 1) == reversed_ else 1])
        else:
            reversed_, onward = oriented
        usable = adapter.has_file and not adapter.file_problem
        corrected = walk.corrected and usable and not reasons
        walk.corrected = corrected
        walk.links.append(LinkResult(instrument_id=adapter.instrument_id, number=adapter.number, name=adapter.name,
                                     text=links_text(adapter), reversed=reversed_, order=order,
                                     state="unfit" if reasons else "kept", source=link.source, reasons=tuple(reasons),
                                     corrected=corrected, status=status))
        if reasons and walk.first_unfit is None:
            walk.first_unfit = order
        walk.face, walk.name = onward, adapter.number
        if walk.first_unfit is None:
            walk.kept_face, walk.kept_name = onward, adapter.number
    return walk


def _done(face: Face | None, item: Face, at_plane: bool) -> bool:
    """The chain may end here: the face mates the item — but never the 3,5 мм plane directly, and never a plain SMA item
    on a precision 3,5 мм face (the wear lands on a cheap adapter, owner 03.12.2026; a 3,5 мм item is keyed SMA too —
    conservative, as `_adapter_chain`)."""
    if face is None or not mates(face, item):
        return False
    return not (face.series == PRECISION and (at_plane or mating_key(item.series) == "SMA"))


# ---- the proposal of the missing tail ---------------------------------------------------------------------------------

def _pool(candidates: Iterable[Adapter], top_hz: float, today: date, exclude: set[str]) -> list[Adapter]:
    """Adapters the program may propose: registry-allowed, usable now (frequency, resource, control), not excluded."""
    return sorted((a for a in candidates if a.instrument_id not in exclude and not _registry_refusal(a)
                   and not _usage_reasons(link_status(a, top_hz, today))), key=lambda a: a.number)


def _stage(pool: list[Adapter], port: int, face_in: Face, wanted: Face | None, strict_35: bool = False):
    """Candidates putting `face_in` onto `wanted` (None: any onward face) → [(adapter, reversed, onward face)]."""
    found = []
    for adapter in pool:
        if strict_35 and not is_35_ff(adapter):
            continue
        toward, away = (adapter.faces[0], adapter.faces[1]) if port == 1 else (adapter.faces[1], adapter.faces[0])
        if mates(face_in, toward) and (wanted is None or mates(away, wanted)):
            found.append((adapter, False, away))
        elif mates(face_in, away) and (wanted is None or mates(toward, wanted)):
            found.append((adapter, True, toward))
    return found


def _pick(found):
    """With a file that holds, then with a file, then the first (by inventory number)."""
    return (next((c for c in found if c[0].has_file and not c[0].file_problem), None)
            or next((c for c in found if c[0].has_file), None) or (found[0] if found else None))


def _proposed(choice, order: int, corrected: bool, top_hz: float, today: date) -> LinkResult:
    adapter, reversed_, _ = choice
    return LinkResult(instrument_id=adapter.instrument_id, number=adapter.number, name=adapter.name,
                      text=links_text(adapter), reversed=reversed_, order=order, state="proposed", source=None,
                      corrected=corrected and adapter.has_file and not adapter.file_problem,
                      status=link_status(adapter, top_hz, today))


def _side_text(side: PortSide) -> str:
    return side.item_name or f"порт {side.port}"


def _propose(side: PortSide, face: Face, name: str, at_plane: bool, start: int, corrected: bool,
             candidates: Sequence[Adapter], top_hz: float, today: date,
             exclude: set[str]) -> tuple[list[LinkResult], str | None]:
    """The missing tail from `face` (the links so far end there) to the item: [] when it is not needed."""
    item = side.item
    if _done(face, item, at_plane):
        return [], None
    pool = _pool(candidates, top_hz, today, exclude)
    tail: list = []
    if at_plane and face.series == PRECISION:
        first = _stage(pool, side.port, face, None, strict_35=True)
        if not first:
            return [], (f"В реестре нет годного перехода 3,5 мм розетка – розетка для порта {side.port} "
                        f"({name} → {_side_text(side)})")
        tail.append(_pick(first))
        face, name = tail[-1][2], tail[-1][0].number
        pool = [a for a in pool if a.instrument_id != tail[-1][0].instrument_id]
    if not _done(face, item, False):
        second = _stage(pool, side.port, face, item)
        if not second:
            wanted = Face(item.series, "розетка" if item.body == "вилка" else "вилка")
            return [], (f"В реестре нет годного перехода {face_text(face)} – {face_text(wanted)} для порта {side.port} "
                        f"({name} → {_side_text(side)})")
        tail.append(_pick(second))
    if start + len(tail) > MAX_LINKS:
        return [], (f"На порту {side.port} не больше {MAX_LINKS} переходов, а нужно ещё {len(tail)} — "
                    "снимите лишний переход")
    result = []
    for k, choice in enumerate(tail):
        one = _proposed(choice, start + k, corrected, top_hz, today)
        corrected = one.corrected
        result.append(one)
    return result, None


# ---- public: one port, the stand, a replacement -----------------------------------------------------------------------

def _unused(side: PortSide) -> PortResult:
    return PortResult(port=side.port, used=False, note="порт не используется")


def _no_plane(side: PortSide) -> PortResult:
    return PortResult(port=side.port, used=True, needs_confirmation=True,
                      problem=(f"У порта {side.port} не описан разъём плоскости калибровки в реестре СИ — переход не "
                               "определить; заполните карточку кабеля или постоянного перехода"))


def _combine(side: PortSide, declared: Sequence[Link], candidates: Sequence[Adapter], top_hz: float, today: date,
             other: dict[str, int], extra_exclude: set[str] = frozenset()) -> PortResult:
    if side.item is None:
        return _unused(side)
    if side.plane is None:
        return _no_plane(side)
    by_id = {a.instrument_id: a for a in candidates}
    walk = _walk(side, declared, by_id, top_hz, today, other)
    exclude = set(other) | {link.instrument_id for link in declared} | set(extra_exclude)
    if walk.first_unfit is not None:
        kept = walk.links[:walk.first_unfit]
        corrected = all(one.corrected for one in kept)
        replacement, problem = _propose(side, walk.kept_face, walk.kept_name, not kept, len(kept), corrected,
                                        candidates, top_hz, today, exclude)
        return PortResult(port=side.port, used=True, links=tuple(walk.links), needs_confirmation=True,
                          problem=problem, replace_at=walk.first_unfit, replacement=tuple(replacement))
    tail, problem = _propose(side, walk.face, walk.name, not walk.links, len(walk.links), walk.corrected,
                             candidates, top_hz, today, exclude)
    links = tuple(walk.links) + tuple(tail)
    as_is = not tail and problem is None
    return PortResult(port=side.port, used=True, links=links, as_is=as_is, needs_confirmation=not as_is,
                      problem=problem, note="стоит как есть" if as_is else "")


def combine_port(side: PortSide, candidates: Sequence[Adapter], top_hz: float, today: date,
                 other_port: dict[str, int] | None = None) -> PortResult:
    """One port: the declared links judged (kept / unfit with reasons), the missing tail proposed. `other_port` —
    {instrument_id: port} of the links on the other port, never proposed here and refused when declared here too."""
    return _combine(side, side.declared, candidates, top_hz, today, dict(other_port or {}))


def combine_stand(sides: Sequence[PortSide], candidates: Sequence[Adapter], top_hz: float, today: date) -> StandResult:
    """Both ports. Port 1 avoids the links declared on port 2; port 2 avoids everything port 1 ends up with (declared
    and proposed). An adapter declared on both ports is marked unfit on the later one."""
    results: list[PortResult] = []
    for k, side in enumerate(sides):
        earlier = {i: sides[j].port for j in range(k) for i in results[j].ids}
        # Links declared on a later port: never proposed here; a clash is reported on the later port only.
        later = {link.instrument_id for peer in sides[k + 1:] for link in peer.declared}
        results.append(_combine(side, side.declared, candidates, top_hz, today, earlier, later))
    return StandResult(ports=tuple(results))


def replace_link(side: PortSide, index: int, candidates: Sequence[Adapter], top_hz: float, today: date,
                 new_id: str | None = None, other_port: dict[str, int] | None = None) -> PortResult:
    """The operator changes declared link `index`: the links before it stay, `new_id` (if given) takes its place as
    «picked», and the tail after it is proposed anew. Without `new_id` the old link is excluded from the proposal."""
    if not 0 <= index <= len(side.declared):
        raise ValueError("Нет такого перехода на порту")
    declared = list(side.declared[:index])
    if new_id is not None:
        declared.append(Link(instrument_id=new_id, source="picked"))
    old = {side.declared[index].instrument_id} if index < len(side.declared) and new_id is None else set()
    return _combine(side, declared, candidates, top_hz, today, dict(other_port or {}), old)


# ---- validation of an operator's declared list (future `/stand`) ------------------------------------------------------

def validate_declared(sides: Sequence[PortSide], candidates: Sequence[Adapter]) -> list[DeclaredRefusal]:
    """Each refusal with a Russian reason: unknown id, not an adapter, a permanent port adapter, SMA розетка – розетка,
    «Не используется» / none in stock, more than MAX_LINKS on a port, the same adapter twice or on both ports.
    [] — the lists may be stored. A port with no item face (one-port mode) is not an error."""
    by_id = {a.instrument_id: a for a in candidates}
    refusals: list[DeclaredRefusal] = []
    where: dict[str, int] = {}
    for side in sides:
        if len(side.declared) > MAX_LINKS:
            refusals.append(DeclaredRefusal(side.port, None, None,
                                            f"На порту {side.port} не больше {MAX_LINKS} переходов, "
                                            f"указано {len(side.declared)}"))
        for index, link in enumerate(side.declared):
            if link.source not in SOURCES:
                refusals.append(DeclaredRefusal(side.port, index, link.instrument_id,
                                                f"Неизвестный источник перехода: {link.source}"))
            adapter = by_id.get(link.instrument_id)
            if adapter is None:
                refusals.append(DeclaredRefusal(side.port, index, link.instrument_id, "Переход не найден в реестре СИ"))
                continue
            problem = _registry_refusal(adapter)
            if problem:
                refusals.append(DeclaredRefusal(side.port, index, link.instrument_id, f"{adapter.number}: {problem}"))
            if link.instrument_id in where:
                text = ("стоит в цепочке дважды" if where[link.instrument_id] == side.port else
                        "выбран и для порта 1, и для порта 2 — один переход не может стоять на обоих портах")
                refusals.append(DeclaredRefusal(side.port, index, link.instrument_id, f"Переход {adapter.number} {text}"))
            where.setdefault(link.instrument_id, side.port)
    return refusals


__all__ = ["Adapter", "DeclaredRefusal", "Face", "Link", "LinkResult", "LinkStatus", "MAX_LINKS", "PortResult",
           "PortSide", "StandResult", "combine_port", "combine_stand", "face_text", "is_35_ff", "is_active", "is_sma_ff",
           "link_status", "mates", "mating_key", "replace_link", "series_text", "validate_declared"]
