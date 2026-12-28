"""The partner's ERP project feed → our «Проекты» (plan «partner bridge», 04.12.2026). Pure rules: no DB, no HTTP.

The feed is the partner's full list of live projects each poll (shipped and archived ones are absent):
{generated_at, projects: [{project, customer, stage, invoiced_at, paid_at, deadline?, version, assemblies: [{index,
name, run, components: [{type, name, drawing_name, art, per, linear, scrap, link, supplier, in_kp, tolling}]}]}]}.
`version` — the partner's sha256 of the content without version, invoiced_at and paid_at.

- `parse_feed` reads it into frozen records: unknown fields are ignored, a missing or malformed required field rejects
  that project (with the reason) and not the whole feed; a feed without a project list is refused as a whole.
- `match_report` lays the feed beside our kitsets by `project_key` («708К.» = «708К.1»).
- `missing_poll` counts polls a known project was absent from; 3 in a row marks it missing, an empty feed or a drop
  of more than 30 % marks nothing.
- `write_from_partner` merges one partner project into our kitset: the partner wins unless a person changed the value
  in ERP (it differs from the partner value stored with the row, `src_per` / `src_scrap`).

From the live feed (04.12.2026): one article may stand several times in one КБ (different places of the harness) —
rows match on КБ + article + «наименование по КД», then in order of occurrence; a row without an article is reported
and left out; a row without «на 1 шт» is kept at 0 and reported; `linear` means nothing yet and is ignored.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
import re
from typing import Any, Callable, Collection, Iterable, Mapping, Sequence

from .kitsets import (
    PER_MAX,
    KitAssembly,
    KitComponent,
    Kitset,
    customer_is_placeholder,
    default_scrap,
    designation_of,
    project_key,
    project_number_valid,
)
from .partner_types import map_partner_type


CALC_SOURCE_PREFIX = "partner:"

# Text limits of the columns and the kitset edit API the feed lands in: a longer value rejects the project, never the
# poll (`techcard_partner_projects` / `techcard_kitsets.project` 255, customer 512 as in the kitset and the registry,
# the КБ index 64 and its name 512 as in КД / finished goods, the row fields as `LinePayload`).
NUMBER_MAX = 255
CUSTOMER_MAX = 512
INDEX_MAX = 64
ASSEMBLY_NAME_MAX = 512
ROW_TEXT_MAX = {"art": 255, "type": 255, "name": 1024, "drawing_name": 1024, "link": 2000, "supplier": 512,
                "in_kp": 255}
# «На 1 шт» above this is a typo, not a composition; a number written longer than `NUMBER_TEXT_MAX` is not a quantity.
# `PER_MAX` («На 1 шт») — общий с «Спецификацией», из `kitsets`.
# A КБ run of the feed: the live feed orders up to 1 000 000 pieces of a marking КБ, and 0 for a КБ not ordered yet —
# wider than `RUN_MAX`, the bound of a run typed by hand.
FEED_RUN_MAX = Decimal("10000000")
NUMBER_TEXT_MAX = 32
MIN_EXPONENT = -9  # a non-zero quantity below 1e-9 is an absurd exponent, not a composition


class PartnerFeedError(ValueError):
    """The feed as a whole is unreadable (not JSON, no project list): nothing of it is used."""


class _Rejected(ValueError):
    """One project of the feed is malformed: it is reported and skipped, the rest of the feed goes on."""


# ── Feed records ─────────────────────────────────────────────────────────


@dataclass(frozen=True)
class PartnerComponent:
    art: str
    type: str  # the partner's word as is; our kind — `map_partner_type(type)`
    per: Decimal | None  # None — the partner gave no «на 1 шт»: the row is written with 0 and reported
    scrap: Decimal | None  # percent; None — not given, the kind's default applies
    name: str = ""
    drawing_name: str = ""
    link: str = ""
    supplier: str = ""
    in_kp: str = ""
    # customer material (`tolling`, or `in_kp` «-» / «—» in the partner's code): never purchased, never issued
    tolling: bool = False
    # A linear-metre multiplier (the partner's code); `per` is already in metres for linear material, so it is kept as
    # received and never applied (1 on every live row).
    linear: Any = None


@dataclass(frozen=True)
class PartnerAssembly:
    index: str
    name: str
    run: Decimal
    components: tuple[PartnerComponent, ...] = ()
    empty_articles: int = 0  # rows without an article: reported, never a kit row


@dataclass(frozen=True)
class PartnerProject:
    number: str
    key: str
    version: str
    customer: str = ""
    stage: str = ""
    invoiced_at: date | None = None
    paid_at: datetime | None = None
    assemblies: tuple[PartnerAssembly, ...] = ()
    deadline: date | None = None  # optional; fills our project's deadline only while ours is empty

    def assembly(self, index: str) -> PartnerAssembly | None:
        wanted = _index(index)
        return next((item for item in self.assemblies if item.index == wanted), None)


@dataclass(frozen=True)
class RejectedProject:
    number: str
    key: str  # "" when the number itself is missing
    reason: str


@dataclass(frozen=True)
class PartnerFeed:
    generated_at: datetime | None
    projects: tuple[PartnerProject, ...]
    rejected: tuple[RejectedProject, ...] = ()

    @property
    def keys(self) -> frozenset[str]:
        """Every project the partner listed this poll, the rejected ones too: a malformed project is not a gone one."""
        return frozenset({item.key for item in self.projects} | {item.key for item in self.rejected if item.key})

    def project(self, key: str) -> PartnerProject | None:
        return next((item for item in self.projects if item.key == key), None)


# ── Parsing ──────────────────────────────────────────────────────────────


def _text(value: object, field: str, *, required: bool = False, limit: int = NUMBER_MAX) -> str:
    if value is None:
        if required:
            raise _Rejected(f"нет поля «{field}»")
        return ""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise _Rejected(f"«{field}» — не строка")
    text = re.sub(r"\s+", " ", str(value)).strip()
    if required and not text:
        raise _Rejected(f"пустое поле «{field}»")
    if len(text) > limit:
        raise _Rejected(f"«{field}» длиннее {limit} символов")
    return text


def _number(value: object, field: str, *, required: bool = True, maximum: Decimal = PER_MAX,
            integer: bool = False, positive: bool = False) -> Decimal | None:
    """A quantity of the feed within its bounds: finite, 0…`maximum` (above 0 when `positive`), whole when `integer`.
    Anything else rejects the project — an absurd exponent never reaches the arithmetic of the merge."""
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise _Rejected(f"нет числа «{field}»")
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise _Rejected(f"«{field}» — не число")
    if isinstance(value, float) and math.isfinite(value):
        value = round(value, 9)  # 0.20999999999999996 from the partner's arithmetic is 0.21
    text = re.sub(r"\s", "", str(value)).replace(",", ".")
    shown = text if len(text) <= NUMBER_TEXT_MAX else text[:NUMBER_TEXT_MAX] + "…"
    if len(text) > NUMBER_TEXT_MAX:
        raise _Rejected(f"«{field}» — не число: {shown}")
    try:
        number = Decimal(text)
    except InvalidOperation:
        raise _Rejected(f"«{field}» — не число: {shown}") from None
    if (
        not number.is_finite() or number < 0 or number > maximum or (positive and number == 0)
        or (number != 0 and number.adjusted() < MIN_EXPONENT)
    ):
        raise _Rejected(f"«{field}» — недопустимое число: {shown}")
    if integer and number != number.to_integral_value():
        raise _Rejected(f"«{field}» — не целое: {shown}")
    return number


def _flag(value: object, field: str) -> bool:
    if value is None:
        return False
    if not isinstance(value, bool):
        raise _Rejected(f"«{field}» — не да/нет: {value!r}")
    return value


def _date(value: object, field: str) -> date | None:
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise _Rejected(f"«{field}» — не дата: {value!r}") from None


def _day(value: object, field: str) -> date | None:
    """A date or a date-time (its day): the optional `deadline`."""
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        raise _Rejected(f"«{field}» — не дата: {value!r}")
    try:
        return date.fromisoformat(value)
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(value).date()
    except ValueError:
        raise _Rejected(f"«{field}» — не дата: {value!r}") from None


# `in_kp` «-» / «—» is customer material in the partner's code, the same as `tolling: true`.
_TOLLING_IN_KP = frozenset({"-", "—", "–"})


def _datetime(value: object, field: str) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        raise _Rejected(f"«{field}» — не дата и время: {value!r}") from None


def _list(value: object, field: str) -> list[Any]:
    if value is None:
        raise _Rejected(f"нет списка «{field}»")
    if not isinstance(value, list):
        raise _Rejected(f"«{field}» — не список")
    return value


def _object(value: object, where: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise _Rejected(f"{where} — не объект")
    return value


def kb_index(value: object) -> str:
    """How КБ indexes compare: no spaces, upper case, a «КБ» typed with Latin letters («KБ5») read as ours."""
    return re.sub(r"^[KК][BБ](?=\d)", "КБ", re.sub(r"\s+", "", str(value or "")).upper())


_index = kb_index


# Every Unicode dash and minus a spelling may carry («DF13–2S», «DF13‑2S»): one «-» for the exact match.
_DASHES = re.compile(r"[\u002d\u00ad\u2010\u2011\u2012\u2013\u2014\u2015\u2043\u2212\ufe58\ufe63\uff0d]")


def _art_key(value: object) -> str:
    """Rows match on КБ + article; spacing, case and the dash variant of the article do not split a row in two."""
    return _DASHES.sub("-", re.sub(r"\s+", " ", str(value or "")).strip().casefold())


def _drawing_key(value: object) -> str:
    return _art_key(value)


def _component(raw: object, where: str) -> PartnerComponent | None:
    """One row; None — a row without an article (counted and reported by the assembly, never a kit row)."""
    data = _object(raw, where)

    def text(field: str, *, required: bool = False) -> str:
        return _text(data.get(field), f"{where}: {field}", required=required, limit=ROW_TEXT_MAX[field])

    art = text("art")
    if not art:
        return None
    in_kp = text("in_kp")
    return PartnerComponent(
        art=art,
        type=text("type"),
        per=_number(data.get("per"), f"{where}: per", required=False),
        scrap=_number(data.get("scrap"), f"{where}: scrap", required=False, maximum=Decimal("100")),
        name=text("name"),
        drawing_name=text("drawing_name"),
        link=text("link"),
        supplier=text("supplier"),
        in_kp=in_kp,
        tolling=_flag(data.get("tolling"), f"{where}: tolling") or in_kp in _TOLLING_IN_KP,
        linear=data.get("linear"),
    )


def _assembly(raw: object, position: int) -> PartnerAssembly:
    data = _object(raw, f"сборка {position}")
    index = _index(_text(data.get("index"), f"сборка {position}: index", required=True, limit=INDEX_MAX))
    rows = [
        _component(item, f"{index}, строка {number}")
        for number, item in enumerate(_list(data.get("components"), f"{index}: components"), start=1)
    ]
    # The same article twice in a КБ is real (the live feed: a connector at several places of one harness): kept.
    return PartnerAssembly(
        index=index,
        name=_text(data.get("name"), f"{index}: name", limit=ASSEMBLY_NAME_MAX),
        run=_number(data.get("run"), f"{index}: run", maximum=FEED_RUN_MAX, integer=True),
        components=tuple(row for row in rows if row is not None),
        empty_articles=sum(row is None for row in rows),
    )


def _project(data: Mapping[str, Any], number: str) -> PartnerProject:
    assemblies = tuple(
        _assembly(item, position)
        for position, item in enumerate(_list(data.get("assemblies"), "assemblies"), start=1)
    )
    indexes = [item.index for item in assemblies]
    repeated = sorted({index for index in indexes if indexes.count(index) > 1})
    if repeated:
        raise _Rejected(f"сборка {', '.join(repeated)} дважды")
    return PartnerProject(
        number=number,
        key=project_key(number),
        version=_text(data.get("version"), "version", required=True),
        customer=_text(data.get("customer"), "customer", limit=CUSTOMER_MAX),
        stage=_text(data.get("stage"), "stage"),
        invoiced_at=_date(data.get("invoiced_at"), "invoiced_at"),
        paid_at=_datetime(data.get("paid_at"), "paid_at"),
        assemblies=assemblies,
        deadline=_day(data.get("deadline"), "deadline"),
    )


def parse_feed(payload: object) -> PartnerFeed:
    """The feed (decoded JSON or its text) → `PartnerFeed`. A project the partner lists twice (by `project_key`:
    «708К.» and «708К.1» are one) is rejected in both spellings — which one is right is a person's call."""
    if isinstance(payload, (bytes, str)):
        try:
            payload = json.loads(payload)
        except ValueError as error:
            raise PartnerFeedError(f"Лента партнёра — не JSON: {error}") from None
    if not isinstance(payload, Mapping):
        raise PartnerFeedError("Лента партнёра — не объект")
    raw_projects = payload.get("projects")
    if not isinstance(raw_projects, list):
        raise PartnerFeedError("В ленте партнёра нет списка «projects»")
    try:
        generated_at = _datetime(payload.get("generated_at"), "generated_at")
    except _Rejected as error:
        raise PartnerFeedError(str(error)) from None
    parsed: list[PartnerProject] = []
    rejected: list[RejectedProject] = []
    for position, raw in enumerate(raw_projects, start=1):
        number = ""
        try:
            data = _object(raw, f"проект {position}")
            number = _text(data.get("project"), "project", required=True)
            parsed.append(_project(data, number))
        except _Rejected as error:
            rejected.append(RejectedProject(number=number, key=project_key(number) if number else "", reason=str(error)))
    keys = [item.key for item in parsed] + [item.key for item in rejected if item.key]
    twice = {key for key in keys if keys.count(key) > 1}
    for item in parsed:
        if item.key in twice:
            rejected.append(RejectedProject(item.number, item.key, "номер повторяется в ленте"))
    return PartnerFeed(
        generated_at=generated_at,
        projects=tuple(item for item in parsed if item.key not in twice),
        rejected=tuple(rejected),
    )


def missing_per(projects: Iterable[PartnerProject]) -> list[tuple[str, str, str]]:
    """(project, КБ, article) of every row the partner gave no «на 1 шт» for."""
    return [
        (project.number, assembly.index, component.art)
        for project in projects for assembly in project.assemblies for component in assembly.components
        if component.per is None
    ]


def empty_articles(projects: Iterable[PartnerProject]) -> list[tuple[str, str, int]]:
    """(project, КБ, rows) of the rows without an article — left out of the kitset."""
    return [
        (project.number, assembly.index, assembly.empty_articles)
        for project in projects for assembly in project.assemblies if assembly.empty_articles
    ]


def is_test_counterparty(customer: object) -> bool:
    """The partner's test customer («Тестовый контрагент»): a word starting «тестов…» or «test». A name such as
    «Тест-Прибор» (a real company name may start so) is not one."""
    return bool(re.search(r"(?<![а-яёa-z])(тестов[а-яё]*|test)(?![а-яёa-z-])", _customer(customer)))


def unknown_types(projects: Iterable[PartnerProject]) -> dict[str, int]:
    """Partner type words with no kind of ours → how many rows carry them (empty word included)."""
    found: dict[str, int] = {}
    for project in projects:
        for assembly in project.assemblies:
            for component in assembly.components:
                mapped = map_partner_type(component.type)
                if not mapped.known:
                    found[mapped.partner] = found.get(mapped.partner, 0) + 1
    return found


# ── Match report ─────────────────────────────────────────────────────────

MATCHED = "matched"
MATCHED_SHORT = "matched_short"  # same key, other spelling: «708К.» ↔ «708К.1»
LINKED = "linked"  # by the link row (`our_project_key`), whatever the numbers say now
PARTNER_ONLY = "partner_only"
OURS_ONLY = "ours_only"


@dataclass(frozen=True)
class MatchEntry:
    key: str
    status: str
    partner: str = ""  # the partner's number
    ours: str = ""  # our project number
    flags: tuple[str, ...] = ()  # each one stops adoption and creation
    notes: tuple[str, ...] = ()  # reported only: another КБ set, a customer written otherwise


@dataclass(frozen=True)
class MatchReport:
    entries: tuple[MatchEntry, ...]

    def _with(self, *statuses: str) -> tuple[MatchEntry, ...]:
        return tuple(item for item in self.entries if item.status in statuses)

    @property
    def matched(self) -> tuple[MatchEntry, ...]:
        return self._with(MATCHED, MATCHED_SHORT, LINKED)

    @property
    def linked(self) -> tuple[MatchEntry, ...]:
        return self._with(LINKED)

    @property
    def matched_short(self) -> tuple[MatchEntry, ...]:
        return self._with(MATCHED_SHORT)

    @property
    def partner_only(self) -> tuple[MatchEntry, ...]:
        return self._with(PARTNER_ONLY)

    @property
    def ours_only(self) -> tuple[MatchEntry, ...]:
        return self._with(OURS_ONLY)

    @property
    def flagged(self) -> tuple[MatchEntry, ...]:
        return tuple(item for item in self.entries if item.flags)

    @property
    def noted(self) -> tuple[MatchEntry, ...]:
        return tuple(item for item in self.entries if item.notes)


def _spelling(value: object) -> str:
    """`project_key` without the short-form fold: what tells «708К.» from «708К.1»."""
    return re.sub(r"\s+", "", str(value or "")).upper()


def _customer(value: object) -> str:
    return re.sub(r"[\s\"'«»“”„]+", " ", str(value or "")).strip().casefold().replace("ё", "е")


_LEGAL_FORMS = frozenset({"ооо", "ип", "ао", "зао", "пао", "оао", "нао"})


def customer_key(value: object) -> str:
    """A customer name as written either way: quotes, punctuation, legal forms, spaces and word order out
    («ООО "Ромашка"» = «Ромашка ООО», «ИП Иванов А.А.» = «Иванов А. А.»)."""
    words = re.findall(r"[0-9a-zа-я]+", str(value or "").casefold().replace("ё", "е"))
    return " ".join(sorted(word for word in words if word not in _LEGAL_FORMS))


# The ERP project number proper: digits and «К…» or «МФ». A П-number passes `project_number_valid` but is not a project
# the bridge creates or adopts (coordinator 04.12.2026).
_ERP_FORM = re.compile(r"^[1-9]\d*(?:К|МФ)")


def match_report(feed: PartnerFeed, ours: Iterable[Kitset], links: Mapping[str, str] | None = None) -> MatchReport:
    """The feed beside our kitsets. A partner project with a link (`links`: partner key → our kitset key) matches
    that kitset whatever the numbers say now (a renamed project of ours); only an unlinked one matches by
    `project_key` («708К.» = «708К.1»), and never a kitset already linked to another partner project.

    Flags stop adoption and creation: a number failing `project_number_valid` («000К.1») or not of the ERP project form
    (a П-number), a project the feed could not be read for, the partner's test customer, a new project without a
    customer («-» is a placeholder), a linked kitset that is gone, a kitset linked to another partner project. Notes are
    reported only: another КБ set, a customer written otherwise (`customer_key`)."""
    links = dict(links or {})
    our_by_key = {project_key(kitset.project): kitset for kitset in ours}
    linked_ours = set(links.values())
    used: set[str] = set()
    entries: list[MatchEntry] = []
    for item in [*feed.projects, *feed.rejected]:
        flags: list[str] = []
        notes: list[str] = []
        if not item.number:
            flags.append("нет номера проекта")
        elif not project_number_valid(item.number):
            flags.append(f"номер «{item.number}» не по правилам")
        elif not _ERP_FORM.match(re.sub(r"\s+", "", item.number.upper())):
            flags.append(f"номер «{item.number}» не формата проекта ERP")
        if isinstance(item, RejectedProject):
            flags.append(f"не разобран: {item.reason}")
        if isinstance(item, PartnerProject) and is_test_counterparty(item.customer):
            flags.append(f"тестовый заказчик «{item.customer}»")
        our_key = links.get(item.key) if item.key else None
        if our_key is not None:
            kitset = our_by_key.get(our_key)
            if kitset is None:
                flags.append(f"наш проект по связи ({our_key}) не найден")
        else:
            kitset = our_by_key.get(item.key) if item.key else None
            if kitset is not None and project_key(kitset.project) in linked_ours:
                flags.append(f"наш проект {kitset.project} связан с другим проектом партнёра")
        if kitset is None:
            if isinstance(item, PartnerProject) and customer_is_placeholder(item.customer):
                flags.append(f"заказчик не указан («{item.customer}»)" if item.customer else "заказчик не указан")
            entries.append(MatchEntry(item.key, PARTNER_ONLY, partner=item.number, flags=tuple(flags)))
            continue
        used.add(project_key(kitset.project))
        if isinstance(item, PartnerProject):
            if (
                not customer_is_placeholder(item.customer) and not customer_is_placeholder(kitset.customer)
                and customer_key(item.customer) != customer_key(kitset.customer)
            ):
                notes.append(f"заказчик: у партнёра «{item.customer}», у нас «{kitset.customer}»")
            theirs = {assembly.index for assembly in item.assemblies}
            mine = {_index(assembly.index) for assembly in kitset.assemblies}
            if theirs != mine:
                parts = []
                if theirs - mine:
                    parts.append("только у партнёра " + ", ".join(sorted(theirs - mine)))
                if mine - theirs:
                    parts.append("только у нас " + ", ".join(sorted(mine - theirs)))
                notes.append("КБ: " + "; ".join(parts))
        if our_key is not None:
            status = LINKED
        else:
            status = MATCHED if _spelling(item.number) == _spelling(kitset.project) else MATCHED_SHORT
        entries.append(MatchEntry(item.key, status, partner=item.number, ours=kitset.project, flags=tuple(flags),
                                  notes=tuple(notes)))
    entries += [
        MatchEntry(key, OURS_ONLY, ours=kitset.project)
        for key, kitset in our_by_key.items() if key not in used
    ]
    return MatchReport(tuple(sorted(entries, key=lambda entry: (entry.status, entry.key))))


# ── Missing projects ─────────────────────────────────────────────────────

MISSING_POLLS = 3
MAX_DROP_PERCENT = 30


@dataclass(frozen=True)
class MissingPoll:
    counts: Mapping[str, int]  # key → polls in a row without it, for every known key
    became_missing: tuple[str, ...] = ()  # reached `MISSING_POLLS` on this poll
    returned: tuple[str, ...] = ()  # was missing, listed again
    guard: str = ""  # "" | "empty" | "drop": the poll marked nothing


def missing_poll(counts: Mapping[str, int], seen: Collection[str], *, previous_size: int | None) -> MissingPoll:
    """One poll against the known partner projects (`counts`: key → polls in a row it was absent from).

    A listed project goes back to 0. An absent one counts up and is missing at `MISSING_POLLS`. Nothing counts up when
    the feed is empty or lists more than `MAX_DROP_PERCENT` % fewer projects than the previous poll (`previous_size`
    — the size of the last non-empty feed; None on the first poll): a half-broken feed is not a mass shipment. The
    caller stores the new size even after a guarded poll, so a real shrink counts from the next poll on.
    Missing only marks — nothing is ever deleted or moved to another status."""
    seen = frozenset(seen)
    guard = ""
    if not seen:
        guard = "empty"
    elif previous_size and (previous_size - len(seen)) * 100 > previous_size * MAX_DROP_PERCENT:
        guard = "drop"
    result: dict[str, int] = {}
    became, returned = [], []
    for key, count in counts.items():
        if key in seen:
            result[key] = 0
            if count >= MISSING_POLLS:
                returned.append(key)
        elif guard:
            result[key] = count
        else:
            result[key] = count + 1
            if count + 1 == MISSING_POLLS:
                became.append(key)
    return MissingPoll(result, tuple(sorted(became)), tuple(sorted(returned)), guard)


# ── Merge into our kitset ────────────────────────────────────────────────

ADDED = "added"  # a new row from the partner
UPDATED = "updated"  # the partner's value written over the partner's previous one
KEPT = "kept"  # a person's value kept, the partner says otherwise
ADOPTED = "adopted"  # no partner value stored yet (a calc-era row): the partner's value replaced ours
DROPPED = "dropped"  # the partner no longer lists the row: «на 1 шт» → 0
ASSEMBLY_ADDED = "assembly_added"
ASSEMBLY_DROPPED = "assembly_dropped"
RUN = "run"
RUN_KEPT = "run_kept"  # a run typed in ERP kept
UNKNOWN_TYPE = "unknown_type"
PER_MISSING = "per_missing"  # the partner gave no «на 1 шт»: a new row gets 0, ours keeps its number
DIVERGED = "norm_diverged"  # first contact, ours set and differing: ours kept, the partner value stored as `src_*`
SPELLING = "art_spelling"  # matched on a loose spelling of the article: our article (and ГРН) kept
AMBIGUOUS = "art_ambiguous"  # a loose spelling fits several rows: nothing matched by it
REPLACED = "replaced"  # «замена»: a row with a bound ГРН the partner no longer lists → 0
ASSEMBLY_KEPT = "assembly_kept"  # first contact: a КБ only ours stays as it is
MOVED = "moved"  # the partner keeps this КБ under another index
RENAMED = "renamed"  # the partner's name of a КБ whose change is held (`HeldKb`)

COMPOSITION_CHANGES = frozenset({ADDED, UPDATED, ADOPTED, DROPPED, REPLACED, ASSEMBLY_ADDED, ASSEMBLY_DROPPED, RUN})


@dataclass(frozen=True)
class RowChange:
    kind: str
    index: str
    article: str = ""
    detail: str = ""


# What the partner did to a КБ whose change is held (`HeldKb.kind`, `techcard_partner_questions.kind`).
HELD_CHANGED, HELD_DROPPED, HELD_NEW = "changed", "dropped", "new"


@dataclass(frozen=True)
class HeldKb:
    """A change of the partner's that waits for a person: nothing of it is in the kitset.

    `index` — our КБ; for `HELD_NEW` the partner's index, taken in our card by another КБ or by work left behind.
    `partner` — his КБ as sent, None when he does not list it any more. `changes` — everything accepting would change.
    `about` — which of it is worth asking: «name», «run», «rows»; empty for a dropped and a new КБ, `kind` says it."""

    index: str
    kind: str
    partner: PartnerAssembly | None
    changes: tuple[RowChange, ...]
    about: frozenset[str] = frozenset()

    @property
    def digest(self) -> str:
        return partner_digest(self.partner)


def partner_digest(partner: PartnerAssembly | None) -> str:
    """What makes two versions of a partner's КБ the same question: its name, run and of every row what a question may be
    about. Not its index — a reordered list asks nothing new — not links or suppliers, and not «% брака» (`SCRAP_ASKS`)."""
    content = None if partner is None else [
        partner.name, format(partner.run.normalize(), "f"), sorted(
            [_art_key(row.art), map_partner_type(row.type).kind, "" if row.per is None else format(row.per.normalize(), "f"),
             _drawing_key(row.drawing_name), row.tolling] for row in partner.components),
    ]
    return hashlib.sha256(json.dumps(content, ensure_ascii=False).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class PartnerMerge:
    kitset: Kitset
    changes: tuple[RowChange, ...]
    held: tuple[HeldKb, ...] = ()

    @property
    def changed(self) -> bool:
        """The composition moved (the «Состав изменён партнёром» banner, the audit event)."""
        return any(change.kind in COMPOSITION_CHANGES for change in self.changes)

    @property
    def unknown_types(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(change.detail for change in self.changes if change.kind == UNKNOWN_TYPE))


def _shown(value: Decimal | None) -> str:
    if value is None:
        return "—"
    text = format(value.normalize(), "f")
    return text.replace(".", ",")


# A leading type word one side writes into the article and the other does not («ТРУБКА ТВ-50 …» / «ТВ-50 …»).
_TYPE_WORDS = tuple(sorted((
    "трубка радиант", "трубка термоусадочная", "трубка", "лак", "провод", "кабель", "разъем", "соединитель",
    "терминал", "контакт", "маркер", "лента",
), key=len, reverse=True))
LOOSE_MIN = 4  # a shorter loose article («A», «X1») matches nothing loosely


def _loose(value: object) -> str:
    """The article for a loose match: case, «ё», spaces, commas, quotes and dashes out («ABC-1234» = «ABC1234»), a
    leading type word dropped."""
    text = _DASHES.sub("", str(value or "").casefold().replace("ё", "е"))
    text = re.sub(r"[\s,;:\"'«»“”„()]+", " ", text).strip()
    for word in _TYPE_WORDS:
        if text.startswith(word + " "):
            return text[len(word) + 1:]
    return text


def _loosely_same(left: str, right: str) -> bool:
    if min(len(left), len(right)) < LOOSE_MIN:
        return False
    short, long = sorted((left, right), key=len)
    return short == long or long.startswith(short + " ") or long.endswith(" " + short)


def _match_rows(ours: tuple[KitComponent, ...], theirs: tuple[PartnerComponent, ...]) -> tuple[
        dict[int, int], set[int], list[tuple[str, int]]]:
    """Our row position → the partner row position it is, the positions matched loosely, and the articles of ours a
    loose spelling fits ambiguously (with the candidate count).

    First on article + «наименование по КД», in order of occurrence among equal keys; then what is left on the article
    alone, in order (a calc-era row has no КД name, a partner may rename one); then, still within the КБ, on a loose
    spelling (`_loose`: equal, or one a word-boundary prefix or suffix of the other) — only where the pair is the one
    candidate both ways. Two rows with one article never collapse into one."""
    matched: dict[int, int] = {}
    for key_of_ours, key_of_theirs in (
        (lambda row: (_art_key(row.article), _drawing_key(row.drawing_name)),
         lambda row: (_art_key(row.art), _drawing_key(row.drawing_name))),
        (lambda row: _art_key(row.article), lambda row: _art_key(row.art)),
    ):
        taken = set(matched.values())
        waiting: dict[object, list[int]] = {}
        for position, row in enumerate(theirs):
            if position not in taken:
                waiting.setdefault(key_of_theirs(row), []).append(position)
        for position, row in enumerate(ours):
            if position in matched:
                continue
            queue = waiting.get(key_of_ours(row))
            if queue:
                matched[position] = queue.pop(0)
    free_ours = [position for position in range(len(ours)) if position not in matched]
    taken = set(matched.values())
    free_theirs = [position for position in range(len(theirs)) if position not in taken]
    loose_ours = {position: _loose(ours[position].article) for position in free_ours}
    loose_theirs = {position: _loose(theirs[position].art) for position in free_theirs}
    candidates = {
        mine: [other for other in free_theirs if _loosely_same(loose_ours[mine], loose_theirs[other])]
        for mine in free_ours
    }
    backwards: dict[int, list[int]] = {}
    for mine, others in candidates.items():
        for other in others:
            backwards.setdefault(other, []).append(mine)
    fuzzy: set[int] = set()
    ambiguous: list[tuple[str, int]] = []
    for mine, others in candidates.items():
        if len(others) == 1 and len(backwards[others[0]]) == 1:
            matched[mine] = others[0]
            fuzzy.add(mine)
        elif len(others) > 1 or any(len(backwards[other]) > 1 for other in others):
            ambiguous.append((ours[mine].article, max(len(others), *(len(backwards[o]) for o in others))))
    return matched, fuzzy, ambiguous


class _Merge:
    def __init__(self) -> None:
        self.changes: list[RowChange] = []

    def note(self, kind: str, index: str, article: str = "", detail: str = "") -> None:
        self.changes.append(RowChange(kind, index, article, detail))

    def new_row(self, index: str, partner: PartnerComponent, *, note_missing: bool = True) -> KitComponent:
        mapped = map_partner_type(partner.type)
        if not mapped.known:
            self.note(UNKNOWN_TYPE, index, partner.art, mapped.partner)
        scrap = partner.scrap if partner.scrap is not None else default_scrap(mapped.kind)
        # No «на 1 шт» from the partner: a new row gets 0, never a guessed 1 — nothing is bought or issued for it until
        # someone types it; no partner value is stored, so the first value the partner sends is the first contact.
        per = partner.per
        if per is None and note_missing:
            self.note(PER_MISSING, index, partner.art, "у партнёра не указано «на 1 шт» — записано 0")
        return KitComponent(
            article=partner.art, type=mapped.kind, name=partner.name, link=partner.link,
            per_unit=per if per is not None else Decimal("0"), scrap_pct=scrap, tolling=partner.tolling,
            supplier=partner.supplier, in_kp=partner.in_kp, src_per=per,
            # No «% брака» from the partner: the kind's default is what it implies, stored as its value.
            src_scrap=scrap, drawing_name=partner.drawing_name,
        )

    def _value(self, index: str, row: KitComponent, field: str, ours: Decimal, stored: Decimal | None,
               theirs: Decimal) -> Decimal:
        """The partner wins only while ours still equals the partner value stored with the row (`src_*`).

        First contact (nothing stored — a calc-era or hand-typed row): a differing partner value is taken only where
        ours is unset (0); otherwise ours stays and the difference is reported («расхождение нормы»), the partner value
        is stored, and from then on a partner change applies only while ours still equals it. A row a technologist
        added (`manual`) keeps its numbers."""
        label = "на 1 шт" if field == "per" else "% брака"
        if stored is None:
            if ours == theirs:
                return ours
            if row.manual:
                self.note(KEPT, index, row.article, f"{label}: в ERP {_shown(ours)}, у партнёра {_shown(theirs)}")
                return ours
            if ours == 0:
                self.note(ADOPTED, index, row.article, f"{label}: {_shown(ours)} → {_shown(theirs)}")
                return theirs
            self.note(DIVERGED, index, row.article,
                      f"расхождение нормы, {label}: в ERP {_shown(ours)}, у партнёра {_shown(theirs)} — оставлено ERP")
            return ours
        if ours != stored:
            if ours != theirs:
                self.note(KEPT, index, row.article, f"{label}: в ERP {_shown(ours)}, у партнёра {_shown(theirs)}")
            return ours
        if ours != theirs:
            self.note(UPDATED, index, row.article, f"{label}: {_shown(ours)} → {_shown(theirs)}")
        return theirs

    def merged_row(self, index: str, row: KitComponent, partner: PartnerComponent, *, loose: bool = False) -> KitComponent:
        fresh = self.new_row(index, partner, note_missing=False)
        # None never overwrites a number: no partner value — ours and the stored one stay.
        if partner.per is None:
            self.note(PER_MISSING, index, row.article,
                      f"у партнёра не указано «на 1 шт» — в ERP оставлено {_shown(row.per_unit)}")
            per, src_per = row.per_unit, row.src_per
        else:
            per, src_per = self._value(index, row, "per", row.per_unit, row.src_per, partner.per), partner.per
        if partner.scrap is None:
            scrap, src_scrap = row.scrap_pct, row.src_scrap
        else:
            scrap = self._value(index, row, "scrap", row.scrap_pct, row.src_scrap, partner.scrap)
            src_scrap = partner.scrap
        if loose:
            self.note(SPELLING, index, row.article, f"написание артикула: партнёр «{partner.art}», у нас «{row.article}»")
        # A partner word we do not know never replaces a kind of ours.
        kind = fresh.type if map_partner_type(partner.type).known or not row.type else row.type
        # Поставщик и «в КП» просто следуют за партнёром: на состав они не влияют.
        moved = [
            label for label, old, new in (("тип", row.type, kind), ("давальческий", row.tolling, fresh.tolling))
            if old != new
        ]
        if moved:
            self.note(UPDATED, index, row.article, ", ".join(moved))
        # Артикул, партия склада (ГРН) и место строки — наши. Наименование и ссылка — как в `write_from_calc`:
        # заполненное в ERP (человеком или с сайта поставщика) сильнее пришедшего; пустое берётся у партнёра.
        return replace(
            fresh, article=row.article, type=kind, per_unit=per, scrap_pct=scrap, src_per=src_per,
            src_scrap=src_scrap, name=row.name or fresh.name, link=row.link or fresh.link, lot=row.lot,
            manual=False,
        )

    def dropped_row(self, index: str, row: KitComponent) -> KitComponent:
        if row.manual or row.per_unit == 0:
            return row
        if row.lot is not None:
            # A row bound to a warehouse lot is never zeroed silently: «замена», listed in the report.
            self.note(REPLACED, index, row.article,
                      f"замена: строка с ГРН {row.lot.grn or '—'} убрана партнёром, на 1 шт {_shown(row.per_unit)} → 0")
        else:
            self.note(DROPPED, index, row.article, f"на 1 шт: {_shown(row.per_unit)} → 0")
        return replace(row, per_unit=Decimal("0"), src_per=Decimal("0"))

    def assembly(self, previous: KitAssembly, partner: PartnerAssembly) -> KitAssembly:
        matched, loose, ambiguous = _match_rows(previous.components, partner.components)
        for article, count in ambiguous:
            self.note(AMBIGUOUS, previous.index, article,
                      f"написание артикула подходит к нескольким строкам ({count}) — не сопоставлено")
        taken = set(matched.values())
        components = []
        # Строки остаются на своих местах (номера kit-N генератора не сдвигаются), новые встают в конец.
        for position, row in enumerate(previous.components):
            found = matched.get(position)
            if found is None:
                components.append(self.dropped_row(previous.index, row))
                continue
            components.append(self.merged_row(previous.index, row, partner.components[found], loose=position in loose))
        for position, component in enumerate(partner.components):
            if position not in taken:
                components.append(self.new_row(previous.index, component))
                self.note(ADDED, previous.index, component.art, f"на 1 шт {_shown(component.per)}")
        run = partner.run
        if previous.run_manual:
            if previous.run != partner.run:
                self.note(RUN_KEPT, previous.index, detail=f"тираж в ERP {_shown(previous.run)}, у партнёра {_shown(partner.run)}")
            run = previous.run
        elif previous.run != partner.run:
            self.note(RUN, previous.index, detail=f"тираж {_shown(previous.run)} → {_shown(partner.run)}")
        return replace(
            previous, name=partner.name or previous.name, run=run, components=tuple(components),
            calc_ops=previous.calc_ops if previous.calc_ops is not None else (),
        )


def _identity(name: object) -> tuple[str, str] | None:
    """What a КБ is, whatever its index: its decimal designation, else its whole name."""
    designation = designation_of(name)
    if designation:
        return "designation", designation
    text = re.sub(r"\s+", " ", str(name or "")).strip().casefold()
    return ("name", text) if text else None


def pair_assemblies(ours: Sequence[KitAssembly], theirs: Sequence[PartnerAssembly]) -> dict[int, int]:
    """Place of our КБ → place of the partner's КБ it is. The index is no identity: each side numbers its list itself
    (28.12.2026: the first merge laid one list over the other by index).

    First the same index with the same designation or name; then a designation or a name that stands once on each side,
    whatever the index; then, for what neither rule names, the index."""
    mine, his = [_identity(item.name) for item in ours], [_identity(item.name) for item in theirs]
    by_index = {item.index: place for place, item in enumerate(theirs)}
    pairs: dict[int, int] = {}
    taken: set[int] = set()
    for place, item in enumerate(ours):
        other = by_index.get(_index(item.index))
        if other is not None and other not in taken and mine[place] is not None and mine[place] == his[other]:
            pairs[place] = other
            taken.add(other)
    seen_mine, seen_his = Counter(mine), Counter(his)
    places = {key: place for place, key in enumerate(his)}
    for place, key in enumerate(mine):
        if key is not None and place not in pairs and seen_mine[key] == seen_his[key] == 1:
            pairs[place] = places[key]
            taken.add(places[key])
    for place, item in enumerate(ours):
        other = by_index.get(_index(item.index))
        if place not in pairs and other is not None and other not in taken:
            pairs[place] = other
            taken.add(other)
    return pairs


def held_new(partner: PartnerAssembly) -> HeldKb:
    return HeldKb(partner.index, HELD_NEW, partner, (
        RowChange(ASSEMBLY_ADDED, partner.index, detail=f"новая КБ партнёра «{partner.name}»"),))


def _built(merge: _Merge, partner: PartnerAssembly, index: str) -> KitAssembly:
    return KitAssembly(index=index, name=partner.name, run=partner.run, calc_ops=(),
                       components=tuple(merge.new_row(index, component) for component in partner.components))


# What accepting the partner's КБ writes into a row we both have, and so what a question compares and the screen shows. The
# rest of the row stays ours: ГРН, name, link, supplier. `src_per` / `src_scrap` follow silently: his last values.
ROW_FIELDS = {"per_unit": "на 1 шт", "scrap_pct": "% брака", "type": "тип", "tolling": "давальческий"}


def _accepted_row(row: KitComponent, partner: PartnerComponent) -> KitComponent:
    per = row.per_unit if partner.per is None else partner.per
    if per == 0 and row.per_unit == 0:
        return row  # it is in no kit on either side
    kind = map_partner_type(partner.type)
    return replace(
        row, per_unit=per, scrap_pct=row.scrap_pct if partner.scrap is None else partner.scrap,
        type=kind.kind if kind.known or not row.type else row.type, tolling=partner.tolling,
        src_per=row.src_per if partner.per is None else partner.per,
        src_scrap=row.src_scrap if partner.scrap is None else partner.scrap)


def accepted_assembly(previous: KitAssembly | None, partner: PartnerAssembly | None, *, index: str,
                      floor: Decimal = Decimal("0")) -> KitAssembly:
    """The КБ after a person takes the partner's one: his name, run and rows (`ROW_FIELDS`), also over numbers of ours; a row
    he does not list goes to 0. Rows a technologist added, a run typed in ERP and the calc sheet lines stay. A run below
    `floor` (accepted or shipped already) stays ours: that much is made. `previous` None — a КБ our card does not have;
    `partner` None — he dropped it."""
    merge = _Merge()
    if previous is None:
        return _built(merge, partner, index)
    if partner is None:
        return replace(previous, components=tuple(merge.dropped_row(previous.index, row) for row in previous.components))
    matched, _loose_ones, _ambiguous = _match_rows(previous.components, partner.components)
    rows = [_accepted_row(row, partner.components[matched[place]]) if place in matched else merge.dropped_row(previous.index, row)
            for place, row in enumerate(previous.components)]
    taken = set(matched.values())
    rows += [merge.new_row(previous.index, row) for place, row in enumerate(partner.components) if place not in taken]
    run = previous.run if previous.run_manual or partner.run < min(floor, previous.run) else partner.run
    return replace(previous, name=partner.name or previous.name, run=run, components=tuple(rows))


def _field(value: object) -> str:
    return ("да" if value else "нет") if isinstance(value, bool) else _shown(value) if isinstance(value, Decimal) else str(value or "—")


def differing_rows(before: KitAssembly | None, after: KitAssembly) -> list[tuple[KitComponent | None, KitComponent]]:
    """(the row now, the row accepting leaves) wherever they differ in `ROW_FIELDS`: what a person sees and decides about.
    Accepting keeps our rows in their places and puts new ones after them; a row at 0 on both sides is in no kit."""
    ours = before.components if before is not None else ()
    pairs = [*zip(ours, after.components), *((None, row) for row in after.components[len(ours):])]
    return [(old, new) for old, new in pairs
            if (new.per_unit != 0 if old is None else (old.per_unit != 0 or new.per_unit != 0)
                and any(getattr(old, name) != getattr(new, name) for name in ROW_FIELDS))]


# A difference in «% брака» alone asks nobody: the allowance is not in any need (`kitsets.SCRAP_APPLIED`), and on 23.12.2026 the
# partner set 3 % on every КБ. It is shown in the window of a question about something else, and accepting writes it.
SCRAP_ASKS = False


def _asks(old: KitComponent | None, new: KitComponent) -> bool:
    """Is this difference of a row (`differing_rows`) worth asking a person. Not one of «% брака» alone — and not a number a
    person has typed over the partner's while he still sends the one it was typed over: that is an answer already. The card
    keeps his last value with the row, not the one of that day (`src_per`); it does not move while the КБ is held."""
    if old is None or old.type != new.type or old.tolling != new.tolling:
        return True
    if old.per_unit != new.per_unit:
        typed = old.src_per is not None and old.per_unit != old.src_per
        if not typed or new.src_per != old.src_per:
            return True
    return SCRAP_ASKS and old.scrap_pct != new.scrap_pct


def _held(previous: KitAssembly, partner: PartnerAssembly | None, floor: Decimal) -> HeldKb | None:
    """The question about a КБ nobody may rewrite: the КБ as it is now against the КБ accepting would leave, two states,
    whatever a merge would make of the same numbers. None — nothing worth asking (`_asks`)."""
    after = accepted_assembly(previous, partner, index=previous.index, floor=floor)
    changes: list[RowChange] = []
    about = set()
    if after.name != previous.name:
        about.add("name")
        changes.append(RowChange(RENAMED, previous.index, detail=f"название: «{previous.name}» → «{after.name}»"))
    if after.run != previous.run:
        about.add("run")
        changes.append(RowChange(RUN, previous.index, detail=f"тираж {_shown(previous.run)} → {_shown(after.run)}"))
    for old, new in differing_rows(previous, after):
        if _asks(old, new):
            about.add("rows")
        kind = ADDED if old is None else DROPPED if new.per_unit == 0 else UPDATED
        fields = {"per_unit": "на 1 шт"} if kind == DROPPED else ROW_FIELDS
        changes.append(RowChange(kind, previous.index, new.article, "; ".join(
            f"{label}: {_field(getattr(old, name)) if old is not None else '—'} → {_field(getattr(new, name))}"
            for name, label in fields.items() if old is None or getattr(old, name) != getattr(new, name))))
    if not about:
        return None
    if partner is None:
        changes.insert(0, RowChange(ASSEMBLY_DROPPED, previous.index, detail="партнёр убрал КБ"))
        return HeldKb(previous.index, HELD_DROPPED, None, tuple(changes))
    return HeldKb(previous.index, HELD_CHANGED, partner, tuple(changes), frozenset(about))


def _with_his_scrap(previous: KitAssembly, partner: PartnerAssembly | None) -> KitAssembly:
    """A held КБ with the partner's «% брака» noted next to ours: nobody is asked about it, and it is not lost."""
    if partner is None:
        return previous
    matched, _loose_ones, _ambiguous = _match_rows(previous.components, partner.components)
    rows = tuple(row if place not in matched or partner.components[matched[place]].scrap is None
                 else replace(row, src_scrap=partner.components[matched[place]].scrap)
                 for place, row in enumerate(previous.components))
    return previous if rows == previous.components else replace(previous, components=rows)


def write_from_partner(project: PartnerProject, current: Kitset | None, *, who: str, now: datetime,
                       first_contact: bool = False, protected: Callable[[str], bool] | None = None,
                       taken: Callable[[str], bool] | None = None,
                       floor: Callable[[str], Decimal] = lambda index: Decimal("0")) -> PartnerMerge:
    """The partner project merged into our kitset (not `write_from_calc`: the partner, not a Google calc).

    КБ are paired by `pair_assemblies`, rows on the article. «На 1 шт» and «% брака»: the partner's value, unless the ERP
    value differs from the partner value stored with the row (`src_per` / `src_scrap`) — a person changed it, it stays. A
    row the partner no longer lists gets «на 1 шт» 0 (never removed, rows keep their places); rows a technologist added
    (`manual`) and a run typed in ERP (`run_manual`) stay. A КБ the partner no longer lists stays with its rows zeroed.
    `tolling` rows are written with the flag — supply, issue and reserves skip them. Every assembly, a dropped one
    too, gets `calc_ops` () where none were read: a partner project never reads a Google calc.

    `first_contact` — the partner composition has never been applied to this kitset: a КБ only ours is reported and
    left as it is (`ASSEMBLY_KEPT`).

    `protected(КБ)` — the КБ has a history (`workflows.kb_history`) or a person's decision: it stays exactly as it is, name,
    rows and run, and the partner's variant comes back in `held` for a person to decide, when there is something to ask
    (`_held`); only his «% брака» is noted next to ours (`src_scrap`). `floor(КБ)` — how much of it is made: its run never goes below. So does a new КБ of his whose index is taken:
    by another КБ of ours, or — `taken(index)` — by work whose КБ the card has lost. A project with a protected КБ keeps its
    calculation link: the cut lengths of a КБ that never read them are still behind it."""
    merge = _Merge()
    ours = current.assemblies if current is not None else ()
    pairs = pair_assemblies(ours, project.assemblies)
    assemblies: list[KitAssembly] = []
    held: list[HeldKb] = []
    kept = {previous.index for previous in ours if protected(previous.index)} if protected is not None else set()
    for place, previous in enumerate(ours):
        partner = project.assemblies[pairs[place]] if place in pairs else None
        if previous.index in kept:
            assemblies.append(_with_his_scrap(previous, partner))
            # First contact: the partner says nothing yet of a КБ only ours; the next poll asks.
            change = _held(previous, partner, floor(previous.index)) if partner is not None or not first_contact else None
            if change is not None:
                held.append(change)
            continue
        if partner is not None:
            if partner.index != _index(previous.index):
                merge.note(MOVED, previous.index, detail=f"у партнёра это {partner.index}")
            assemblies.append(merge.assembly(previous, partner))
            continue
        if first_contact:
            merge.note(ASSEMBLY_KEPT, previous.index, detail="КБ только у нас — оставлена как есть")
            assemblies.append(replace(previous, calc_ops=previous.calc_ops if previous.calc_ops is not None else ()))
            continue
        merge.note(ASSEMBLY_DROPPED, previous.index)
        # A dropped КБ of a partner project never falls back to the Google calc either.
        assemblies.append(replace(previous, components=tuple(
            merge.dropped_row(previous.index, row) for row in previous.components
        ), calc_ops=previous.calc_ops if previous.calc_ops is not None else ()))
    have = {_index(assembly.index) for assembly in assemblies}
    paired = set(pairs.values())
    for place, partner in enumerate(project.assemblies):
        if place in paired:
            continue
        if partner.index in have or (taken is not None and taken(partner.index)):
            held.append(held_new(partner))
            continue
        merge.note(ASSEMBLY_ADDED, partner.index, detail=partner.name)
        assemblies.append(_built(merge, partner, partner.index))
    kitset = Kitset(
        project=current.project if current is not None else project.number,
        # Our customer stays once set (the partner's spelling differs at most: reported by `match_report`); «-» from
        # the partner is no customer.
        customer=(current.customer if current is not None and (
            customer_is_placeholder(project.customer) or not customer_is_placeholder(current.customer))
                  else project.customer or (current.customer if current is not None else "")),
        calc_source=current.calc_source if current is not None and kept else CALC_SOURCE_PREFIX + project.number,
        assemblies=tuple(assemblies),
        updated_at=now,
        updated_by=who,
        created_at=current.created_at if current is not None else now,
        version=current.version + 1 if current is not None else 1,
        folder_url=current.folder_url if current is not None else "",
        # «Снята с заказа» lives in its own rows: without them the card would never read as unchanged, and the shipping
        # queue would take the КБ back.
        exclusions=current.exclusions if current is not None else (),
    )
    return PartnerMerge(kitset=kitset, changes=tuple(merge.changes), held=tuple(held))
