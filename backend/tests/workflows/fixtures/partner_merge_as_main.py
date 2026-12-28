"""The merge of `app.modules.techcards.partner_feed` as main had it before 28.12.2026 (0b51a5b5e), verbatim from «Merge into
our kitset» to the end: `test_partner_kb_history.py` proves by it that a КБ without a history is merged as before. A change
of the merge itself changes this copy too."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
import re
from typing import Callable

from app.modules.techcards.kitsets import (
    KitAssembly, KitComponent, Kitset, customer_is_placeholder, default_scrap,
)
from app.modules.techcards.partner_feed import (
    CALC_SOURCE_PREFIX, PartnerAssembly, PartnerComponent, PartnerProject, _art_key, _DASHES, _drawing_key, _index,
)
from app.modules.techcards.partner_types import map_partner_type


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
# First contact: a row of ours the partner composition does not match, holding a ГРН or a reserve, stays as it is
# («замена: наша строка с ГРН оставлена»); one without either is zeroed like a dropped row (`DROPPED`).
ROW_KEPT = "row_kept"

COMPOSITION_CHANGES = frozenset({ADDED, UPDATED, ADOPTED, DROPPED, REPLACED, ASSEMBLY_ADDED, ASSEMBLY_DROPPED, RUN})


@dataclass(frozen=True)
class RowChange:
    kind: str
    index: str
    article: str = ""
    detail: str = ""


@dataclass(frozen=True)
class PartnerMerge:
    kitset: Kitset
    changes: tuple[RowChange, ...]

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
    def __init__(self, first_contact: bool = False, reserved: Callable[[str, str], bool] | None = None) -> None:
        self.changes: list[RowChange] = []
        self.first_contact = first_contact
        self.reserved = reserved or (lambda index, article: False)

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
            if found is None and self.first_contact and not row.manual and row.per_unit != 0 and (
                    row.lot is not None or self.reserved(previous.index, row.article)):
                # First contact: a row of ours the partner does not match (another spelling, an ambiguous one) that
                # holds a ГРН or a reserve is left exactly as it is — its number, ГРН and reserve; one without is
                # zeroed below like a dropped row, so the old and the partner's new part are never both bought.
                held = f"с ГРН {row.lot.grn or '—'}" if row.lot is not None else "с резервом"
                self.note(ROW_KEPT, previous.index, row.article,
                          f"замена: наша строка {held} оставлена, на 1 шт {_shown(row.per_unit)} (первый контакт)")
                components.append(row)
                continue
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


def write_from_partner(project: PartnerProject, current: Kitset | None, *, who: str, now: datetime,
                       first_contact: bool = False,
                       reserved: Callable[[str, str], bool] | None = None) -> PartnerMerge:
    """The partner project merged into our kitset (not `write_from_calc`: the partner, not a Google calc).

    Rows match on КБ + article. «На 1 шт» and «% брака»: the partner's value, unless the ERP value differs from the
    partner value stored with the row (`src_per` / `src_scrap`) — a person changed it, it stays. A row the partner
    no longer lists gets «на 1 шт» 0 (never removed, rows keep their places); rows a technologist added (`manual`)
    and a run typed in ERP (`run_manual`) stay. A КБ the partner no longer lists stays with its rows zeroed.
    `tolling` rows are written with the flag — supply, issue and reserves skip them. Every assembly, a dropped one
    too, gets `calc_ops` () where none were read: a partner project never reads a Google calc.

    `first_contact` — the partner composition has never been applied to this kitset: a КБ only ours is reported and
    left as it is (`ASSEMBLY_KEPT`). In a shared КБ a row of ours the partner does not match (or matches ambiguously)
    is zeroed like a dropped row, unless it holds a ГРН (`lot`) or a reserve (`reserved(КБ, article)` — the caller
    reads the fulfillment reserves): then it stays as it is, reported as «замена» (`ROW_KEPT`). The partner's unmatched
    rows are added either way."""
    merge = _Merge(first_contact, reserved)
    assemblies: list[KitAssembly] = []
    for previous in current.assemblies if current is not None else ():
        partner = project.assembly(previous.index)
        if partner is not None:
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
    for partner in project.assemblies:
        if partner.index in have:
            continue
        merge.note(ASSEMBLY_ADDED, partner.index, detail=partner.name)
        assemblies.append(KitAssembly(
            index=partner.index, name=partner.name, run=partner.run, calc_ops=(),
            components=tuple(merge.new_row(partner.index, component) for component in partner.components),
        ))
    kitset = Kitset(
        project=current.project if current is not None else project.number,
        # Our customer stays once set (the partner's spelling differs at most: reported by `match_report`); «-» from
        # the partner is no customer.
        customer=(current.customer if current is not None and (
            customer_is_placeholder(project.customer) or not customer_is_placeholder(current.customer))
                  else project.customer or (current.customer if current is not None else "")),
        calc_source=CALC_SOURCE_PREFIX + project.number,
        assemblies=tuple(assemblies),
        updated_at=now,
        updated_by=who,
        created_at=current.created_at if current is not None else now,
        version=current.version + 1 if current is not None else 1,
        folder_url=current.folder_url if current is not None else "",
    )
    return PartnerMerge(kitset=kitset, changes=tuple(merge.changes))
