"""Return named КБ of one project to the name and composition of an earlier card — a repair command:

    python -m app.workflows.kitset_restore --project "777К.2" --kb КБ2 --kb КБ3 --snapshot FILE
    … --apply --expected-version 8 --actor <e-mail | login | id> --reason "…" [--release-reserves] [--accept-unresolved-reserves]

FILE is the text of `pg_dump --data-only -t techcard_kitsets` — of that ONE table: the `COPY …techcard_kitsets (…)` block with
its header. Without `--apply` the whole path runs and is rolled back: КБ by КБ it prints every field that changes, the rows
that appear or go, the kit requests and the reserves, and whether the partner's next version may change the КБ again.

* The КБ gets the name and the rows of the file; its calc sheet lines only when the card has none. A row keeps the ГРН, the
  «Наименование» and the link it has NOW (matched by the article, in order), and a row a technologist added since stays: the
  partner's feed never writes over those. A number a person typed after the feed is named and goes back to the file's.
* The run is not touched: it has a window of its own, with a reason and the kit request behind it. A difference is printed.
* A partner project whose restored КБ never read its calc sheet lines gets the calculation link of the file back.
* Kit requests are never written. The report says which of them differ from the composition before and after: those are the
  ones the project card offers to recount.
* Reserves of the NAMED КБ only: the ones the card holds follow the restored rows, and a row with a ГРН but no reserve (the
  feed's change gave it back) takes it again from what the lot has now (`kitset_reserve.retake_reserves`). What this does is
  tried first, under the same lock and before the card is written; when a reserve would go or shrink, or a picked ГРН would
  leave with its row, `--apply` refuses unless `--release-reserves` is given. A reserve that cannot follow at all (an expired
  or blocked lot) refuses it too, unless `--accept-unresolved-reserves` is given: a repeat would not help there.
* A КБ whose whole run is accepted into finished goods gets no reserve and keeps the ones it has: nothing is picked for it any
  more (`kitset_reserve.made_kbs`). A run accepted in part is reserved whole, as on every save of the card; the report says so.
* The bridge does not apply the partner version it has already applied: nothing comes back until the partner sends another one,
  and a КБ with a history is not touched even then (`kb_history`). A КБ without one is named here.

The trial locks the rows of the lots it touches for a moment, a check without `--apply` too: do not run the command
while kits are being picked. One write transaction under the project lock: the card over `--expected-version`, one
journal comment per КБ, one audit event `techcards.kitset_kb_from_snapshot` with every changed row, before and after.
The reserves follow in their own transactions; a repeat of the command brings them in line again even when the
composition has nothing left to change. To undo, run the command with a dump taken before it: that returns names and
rows — not the reserves released meanwhile and not the «partner:» link. Exit: 0 — done or checked, 1 — refused, nothing
written, 2 — wrong arguments, 3 — the card is as asked, some reserve did not follow (repeat the command)."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, fields, replace
from datetime import datetime
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import sys
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.exc import StaleDataError

from app.modules.fulfillment.application import active_kit_reserves
from app.modules.fulfillment.domain import FulfillmentKind, FulfillmentStatus, item_index_key, kb_of
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentRepository, SqlAlchemyFulfillmentUnitOfWork
from app.modules.production.infrastructure import SqlAlchemyPlanEventRepository
from app.modules.production.plan import PLAN_KINDS, PlanEvent, normalize_project_number
from app.modules.shipping.infrastructure import SqlAlchemyFinishedGoodsRepository
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.kitset_infrastructure import KitsetRow, SqlAlchemyKitsetRepository
from app.modules.techcards.kitsets import (
    KitAssembly, KitComponent, Kitset, KitsetValidationError, KitsetVersionConflict, index_key, project_key,
)
from app.modules.techcards.partner_feed import CALC_SOURCE_PREFIX
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.workflows import kitset_reserve as reserve_flow
from app.workflows.goods_item_correction_cli import Usage, person
from app.workflows.kb_exclusion import _begin, _InTransaction
from app.workflows.kb_history import RESERVE, KbHistory, kb_history

EVENT = "techcards.kitset_kb_from_snapshot"
JOURNAL_FIELD = "kb_from_snapshot"
CHECKER = Actor(id=UUID(int=0), name="Проверка без записи", department="ERP")
_COPY = re.compile(r"^COPY (?:\w+\.)?techcard_kitsets \(([^)]*)\) FROM stdin;$")
_COLUMNS = {"project", "version", "customer", "calc_source", "assemblies", "created_at", "updated_at", "updated_by"}
MAX_DUMP_BYTES = 200 * 1024 * 1024  # the whole table is a few MB; more is a dump of the whole database
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v"}


# ── The card of the file ─────────────────────────────────────────────────


def _cell(text: str) -> str | None:
    if text == r"\N":
        return None
    return re.sub(r"\\(.)", lambda found: _ESCAPES.get(found[1], found[1]), text)


def read_snapshot(text: str, project: str) -> Kitset:
    """The project's card in the text of a dump. Refused: no block, no such project, or it is there twice."""
    columns: list[str] | None = None
    found: list[Kitset] = []
    blocks = 0
    for line in text.split("\n"):
        line = line.removesuffix("\r")
        if columns is None:
            header = _COPY.match(line)
            if header:
                columns, blocks = [name.strip().strip('"') for name in header[1].split(",")], blocks + 1
                if absent := sorted(_COLUMNS - set(columns)):
                    raise Usage(f"В блоке techcard_kitsets нет столбцов: {', '.join(absent)} — нужна таблица целиком")
            continue
        if line == r"\.":
            columns = None
            continue
        cells = line.split("\t")
        if len(cells) != len(columns):
            raise Usage("Файл снимка обрезан или изменён: в строке techcard_kitsets не то число столбцов")
        row = dict(zip(columns, map(_cell, cells)))
        if project_key(row["project"]) != project_key(project):
            continue
        try:
            found.append(SqlAlchemyKitsetRepository._domain(KitsetRow(
                project=row["project"], customer=row["customer"] or "", calc_source=row["calc_source"] or "",
                assemblies=json.loads(row["assemblies"] or "[]"), version=int(row["version"] or 0),
                created_at=datetime.fromisoformat(row["created_at"]), updated_at=datetime.fromisoformat(row["updated_at"]),
                updated_by=row["updated_by"] or "", folder_url=row.get("folder_url"),
            )))
        except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError) as error:
            raise Usage(f"Строка проекта «{project}» в снимке не читается ({type(error).__name__}) — файл изменён или обрезан") from None
    if not blocks:
        raise Usage("В файле нет блока «COPY … techcard_kitsets (…) FROM stdin;» — нужен текст pg_dump с этой таблицей")
    if columns is not None:
        raise Usage("Файл снимка обрезан: у блока techcard_kitsets нет конца")
    if len(found) != 1:
        raise Usage(f"Проекта «{project}» в снимке нет" if not found else f"Проект «{project}» в снимке не один раз")
    return found[0]


# ── What changes ─────────────────────────────────────────────────────────


def restored_assembly(now: KitAssembly, then: KitAssembly) -> KitAssembly:
    """`then` with what the card holds from people since: the ГРН, names and links of its rows, the technologist's rows.
    The run stays as it is now."""
    current: dict[str, list[KitComponent]] = {}
    for row in now.components:
        current.setdefault(row.article, []).append(row)
    rows = []
    for row in then.components:
        same = current.get(row.article)
        held = same.pop(0) if same else None
        rows.append(row if held is None else replace(
            row, lot=held.lot, name=held.name or row.name, link=held.link or row.link))
    listed = {row.article for row in then.components}
    rows += [row for row in now.components if row.manual and row.article not in listed]
    return replace(now, name=then.name, components=tuple(rows), calc_ops=now.calc_ops or then.calc_ops)


# (КБ, article, lot id, ГРН) → quantity: what the card holds on the warehouse for the named КБ.
Held = dict[tuple[str, str, UUID, str], Decimal]


@dataclass(frozen=True)
class KbPlan:
    index: str
    before: KitAssembly
    after: KitAssembly
    run_then: Decimal
    history: str = ""  # why the partner cannot change the КБ any more; '' — nothing keeps it
    requests: tuple[str, ...] = ()
    reserves: tuple[str, ...] = ()
    losses: tuple[str, ...] = ()  # a reserve or a picked ГРН the restore gives back to the warehouse
    made: str = ""  # accepted into finished goods: the whole run — no reserve is touched — or a part of it

    @property
    def changed(self) -> bool:
        return self.before != self.after


@dataclass
class RestoreResult:
    project: str
    version: int
    snapshot: Kitset
    plans: list[KbPlan] = field(default_factory=list)
    calc_source: tuple[str, str] | None = None
    partner: str = ""  # the partner's number of the project; '' — the bridge does not lead it
    applied: bool = False  # `--apply` went through: written, or there was nothing to write
    retaken: dict[str, str] = field(default_factory=dict)  # КБ → what became of the reserves of its ГРН
    reserve_errors: tuple[str, ...] = ()

    @property
    def changed(self) -> list[KbPlan]:
        return [plan for plan in self.plans if plan.changed]


def _number(value: Decimal) -> str:
    text = format(Decimal(value).normalize(), "f")
    return (text.rstrip("0").rstrip(".") if "." in text else text).replace(".", ",")


def _requests_of(before: Kitset, after: Kitset, requests: Iterable[Any], units) -> dict[str, list[str]]:
    """КБ → its live kit requests in words, and whether the card calls each of them old before and after."""
    requests = [item for item in requests if item.status is not FulfillmentStatus.CANCELLED]

    def differ(kitset: Kitset) -> dict[str, dict[str, Any]]:
        return {item["no"]: item for item in reserve_flow.open_stale_kits(kitset, requests, reference_units=units)}

    stale_now, stale_then = differ(before), differ(after)
    found: dict[str, list[str]] = {}
    for request in requests:
        waiting = sum(1 for line in request.lines if line.waiting)
        says = " → ".join("расходится с составом, карточка предлагает пересчёт" if request.number in stale else "пересчёт не предлагается"
                          for stale in (stale_now, stale_then))
        found.setdefault(item_index_key(kb_of(request.purpose)), []).append(
            f"{request.number} · {'основная' if request.kind is FulfillmentKind.MAIN else 'довыдача'} · {request.status.value} · строк {len(request.lines)}, ждут {waiting} · {says}")
    return found


def _held_in(uow, project: str, kbs: set[str]) -> Held:
    found: Held = {}
    for reserve in active_kit_reserves(uow, project):
        kb = item_index_key(reserve.item_index)
        if kb in kbs:
            key = kb, reserve.article.strip(), reserve.lot_id, reserve.grn
            found[key] = found.get(key, Decimal("0")) + reserve.quantity
    return found


def _settle(kitset: Kitset, indexes: list[str], actor: Actor, now: datetime, fulfillment_uow: Callable[[], Any],
            units) -> tuple[tuple[str, ...], dict[str, str]]:
    """The reserves of the named КБ after the card: held ones follow their rows, a ГРН without a reserve takes it again.
    → (what failed, КБ → what a person must know)."""
    with fulfillment_uow() as uow:
        keys = {(kb, article) for kb, article, _lot, _grn in _held_in(uow, kitset.project, {item_index_key(i) for i in indexes})}
    wants = reserve_flow.row_wants(kitset, units)
    errors = []
    for key in sorted(keys):  # one by one: the words of a failure name the row, the lot is added here
        lot = wants[key].lot if key in wants else None
        errors += [f"{text} (ГРН {lot.grn})" if lot is not None else text for text in reserve_flow.sync_rows(
            kitset.project, kitset, {key}, actor, now, fulfillment_uow, strict=False, reference_units=units)]
    told = reserve_flow.retake_reserves(kitset, indexes, actor, now, fulfillment_uow, reference_units=units)
    return tuple(errors), told


def _tried(session, kitset: Kitset, indexes: list[str], picked: list[str], actor: Actor, now: datetime, units,
           ) -> tuple[Held, Held, tuple[str, ...], dict[str, str]]:
    """`_settle` of the КБ `picked` on the command's own session, then undone: the reserves of all named КБ as they are,
    as they would be, and its words. The command holds the project lock, so nobody writes the project's reserves between
    this and the real run."""
    kbs = {item_index_key(index) for index in indexes}

    def fulfillment():
        return _InTransaction(SqlAlchemyFulfillmentUnitOfWork(lambda: session))

    def held() -> Held:
        with fulfillment() as uow:
            return _held_in(uow, kitset.project, kbs)

    before = held()
    trial = session.begin_nested()
    try:
        errors, told = _settle(kitset, picked, actor, now, fulfillment, units)
        session.flush()
        after = held()
    finally:
        trial.rollback()
    return before, after, errors, told


# ── The command ──────────────────────────────────────────────────────────


def restore_kbs(
    snapshot: Kitset, indexes: Iterable[str], actor: Actor, now: datetime, techcards_uow: Callable[[], Any],
    fulfillment_uow: Callable[[], Any], *, reason: str = "", expected_version: int | None = None, apply: bool = False,
    release_reserves: bool = False, accept_unresolved: bool = False, reference_units: dict[str, str] | None = None,
) -> RestoreResult:
    """See the module doc. `apply` False — the same transaction, rolled back."""
    reason = re.sub(r"\s+", " ", reason).strip()
    if apply and not reason:
        raise KitsetValidationError("Укажите причину: она пойдёт в журнал проекта.")
    if apply and expected_version is None:
        raise KitsetValidationError("Укажите версию карточки, которую показала проверка.")
    chosen = list(dict.fromkeys(str(index).strip().upper() for index in indexes if str(index).strip()))
    if not chosen:
        raise KitsetValidationError("Назовите КБ, которые нужно вернуть.")
    with techcards_uow() as uow:
        _begin(uow, snapshot.project)
        current = uow.kitsets.get(snapshot.project)
        if current is None:
            raise KitsetValidationError(f"Карточка набора «{snapshot.project}» не найдена")
        if expected_version is not None and current.version != expected_version:
            raise KitsetVersionConflict(
                f"Карточка {current.project}: версия {current.version}, а проверяли {expected_version} — проверьте заново.")
        missing = [f"{index} ({where})" for index in chosen for where, kitset in (("в карточке", current), ("в снимке", snapshot))
                   if kitset.assembly(index) is None]
        if missing:
            raise KitsetValidationError(f"Нет КБ: {', '.join(missing)}. Ничего не записано.")
        twice = [index for index in chosen for kitset in (current, snapshot)
                 if sum(index_key(item.index) == index for item in kitset.assemblies) > 1]
        if twice:
            raise KitsetValidationError(f"Индекс КБ стоит дважды: {', '.join(dict.fromkeys(twice))} — какую возвращать, неясно.")
        after = {current.assembly(index).index: restored_assembly(current.assembly(index), snapshot.assembly(index))
                 for index in chosen}
        updated = replace(current, assemblies=tuple(after.get(item.index, item) for item in current.assemblies))
        result = RestoreResult(current.project, current.version, snapshot)
        if current.calc_source.startswith(CALC_SOURCE_PREFIX) and not snapshot.calc_source.startswith(CALC_SOURCE_PREFIX) \
                and snapshot.calc_source and any(item.calc_ops is None for item in after.values()):
            updated = replace(updated, calc_source=snapshot.calc_source)
            result.calc_source = current.calc_source, snapshot.calc_source
        history = kb_history(uow.session, current.project, updated)
        kits = SqlAlchemyFulfillmentRepository(uow.session).for_project(current.project)
        requests = _requests_of(current, updated, kits, reference_units)
        goods = SqlAlchemyFinishedGoodsRepository(uow.session).for_project(current.project)
        whole = reserve_flow.made_kbs(updated, goods)
        picked = [index for index in after if item_index_key(index) not in whole]
        held, settled, result.reserve_errors, result.retaken = _tried(
            uow.session, updated, list(after), picked, actor, now, reference_units)
        for index, assembly in after.items():
            result.plans.append(_plan(index, current.assembly(index), assembly, snapshot.assembly(index).run, history,
                                      requests, held, settled, _made_words(assembly, goods, whole)))
        link = uow.partner_projects.by_our_key(project_key(current.project))
        result.partner = link.partner_number if link is not None and link.adopted_at is not None else ""
        losses = [f"{plan.index}: {text}" for plan in result.plans for text in plan.losses]
        if apply and losses and not release_reserves:
            raise KitsetValidationError(
                "Восстановление вернёт на склад то, что держат эти КБ: " + "; ".join(losses)
                + ". Ничего не записано. Согласны — та же команда с --release-reserves.")
        if apply and result.reserve_errors and not accept_unresolved:
            raise KitsetValidationError(
                "Резервы не сойдутся с прежним составом, повтор не поможет: " + "; ".join(result.reserve_errors)
                + ". Ничего не записано. Записать без них — та же команда с --accept-unresolved-reserves.")
        if not result.changed:
            result.applied = apply
        else:
            _write(uow, current, updated, result, reason, actor, now)
            if apply:
                uow.commit()
                result.applied = True
    # Here the card is committed, or it already was as asked: the same reserves again, now for good. A check — nothing more.
    if apply:
        try:
            with techcards_uow() as uow:
                stored = uow.kitsets.get(result.project)
            result.reserve_errors, result.retaken = _settle(stored, picked, actor, now, fulfillment_uow, reference_units)
        except Exception as error:  # noqa: BLE001 — the card is written; the person repeats the command for the reserves
            result.reserve_errors, result.retaken = (f"{type(error).__name__}: {error}",), {}
    return result


def _made_words(assembly: KitAssembly, goods: Iterable[Any], whole: dict[str, Decimal]) -> str:
    kb = item_index_key(assembly.index)
    if kb in whole:
        return "КБ изготовлена — резерв не берётся"
    accepted = sum((good.accepted for good in goods if item_index_key(good.item_index) == kb), Decimal("0"))
    return f"на склад ГП принято {_number(accepted)} из {_number(assembly.run)}: резерв берётся на весь тираж" if accepted > 0 else ""


def _plan(index: str, before: KitAssembly, after: KitAssembly, run_then: Decimal, history: KbHistory,
          requests: dict[str, list[str]], held: Held, settled: Held, made: str) -> KbPlan:
    kb = item_index_key(index)
    mine = {key: (held.get(key, Decimal("0")), settled.get(key, Decimal("0"))) for key in (*held, *settled) if key[0] == kb}
    reserves = [f"{article} · {grn} · {_number(was)} → {_number(will)}" + (" — ВЕРНЁТСЯ НА СКЛАД" if will < was else "")
                for (_kb, article, _lot, grn), (was, will) in mine.items()]
    losses = [f"резерв {article} {grn}: {_number(was)} → {_number(will)}"
              for (_kb, article, _lot, grn), (was, will) in mine.items() if will < was]
    losses += [f"ГРН {old.lot.grn} уйдёт со строкой {article}"
               for (article, _), old, new in _pairs(before, after) if old is not None and new is None and old.lot is not None]
    # A reserve keeps the КБ from the partner only if it is there after the restore.
    why = [reason for reason in history.reasons(index) if reason != RESERVE]
    if any(will > 0 for _was, will in mine.values()):
        why.append(RESERVE)
    return KbPlan(index, before, after, run_then, ", ".join(why), tuple(requests.get(kb, ())), tuple(reserves), tuple(losses), made)


def _write(uow, current: Kitset, updated: Kitset, result: RestoreResult, reason: str, actor: Actor, now: datetime) -> None:
    snapshot = result.snapshot
    updated = replace(updated, version=current.version + 1, updated_at=now, updated_by=actor.name)
    uow.kitsets.save(updated, expected_version=current.version)
    taken = f"{snapshot.updated_at:%d.%m.%Y}"
    events = SqlAlchemyPlanEventRepository(uow.session)
    for plan in result.changed:
        events.add(PlanEvent(
            project=normalize_project_number(current.project), occurred_at=now, who=actor.name, kind=PLAN_KINDS["note"],
            text=f"{plan.index}: название и состав возвращены к карточке от {taken} · причина: {reason}",
            item_index=plan.index, field=JOURNAL_FIELD, reason=reason))
    uow.audit.add(AuditEvent(
        id=uuid4(), aggregate_id=actor.id, event_type=EVENT, actor=actor, occurred_at=now, details={
            "project": current.project, "kbs": ", ".join(plan.index for plan in result.changed), "reason": reason,
            "snapshot": f"версия {snapshot.version} от {taken}", "version": f"{current.version} → {updated.version}",
            # The former composition, row by row: the card keeps only the new one.
            "rows": {plan.index: [*_changes(plan), *_come_and_gone(plan)] for plan in result.changed},
            "summary": "; ".join(_change_words(plan) for plan in result.changed)[:2000],
        }))
    uow.session.flush()


# ── Report ───────────────────────────────────────────────────────────────


def _live(assembly: KitAssembly) -> int:
    return sum(row.per_unit > 0 for row in assembly.components)


def _change_words(plan: KbPlan) -> str:
    name = "" if plan.before.name == plan.after.name else f" «{plan.before.name}» → «{plan.after.name}»,"
    return f"{plan.index}{name} строк с количеством {_live(plan.before)} → {_live(plan.after)}"


# Every field of a composition row in words: whatever the restore writes is said, a field added later too.
_FIELD_WORDS = {
    "type": "тип", "name": "наименование", "link": "ссылка", "per_unit": "на 1 шт", "scrap_pct": "% брака", "lot": "ГРН",
    "manual": "строка технолога", "tolling": "давальческий", "supplier": "поставщик", "in_kp": "в КП",
    "src_per": "на 1 шт у партнёра", "src_scrap": "% брака у партнёра", "drawing_name": "наименование по КД",
}


def _value_words(value: object) -> str:
    if isinstance(value, bool):
        return "да" if value else "нет"
    if isinstance(value, Decimal):
        return _number(value)
    return str(getattr(value, "grn", value) or "—")


def _pairs(before: KitAssembly, after: KitAssembly):
    """((article, its number among the rows of the article), the row now, the row after): both lists, in order."""
    def by_place(assembly: KitAssembly) -> dict[tuple[str, int], KitComponent]:
        seen: dict[str, int] = {}
        found = {}
        for row in assembly.components:
            seen[row.article] = seen.get(row.article, 0) + 1
            found[row.article, seen[row.article]] = row
        return found

    old, new = by_place(before), by_place(after)
    return [(key, old.get(key), new.get(key)) for key in dict.fromkeys((*new, *old))]


def _typed(row: KitComponent, name: str) -> bool:
    """The quantity differs from the partner's one stored with it: a person typed it, a 0 as well. «% брака» tells nothing:
    the partner's is noted next to ours without a person (`partner_feed._with_his_scrap`)."""
    return name == "per_unit" and row.src_per is not None and row.per_unit != row.src_per


def _changes(plan: KbPlan) -> list[str]:
    """Rows on both sides: every field that will be written over."""
    lines = []
    for (article, _), old, new in _pairs(plan.before, plan.after):
        if old is None or new is None or old == new:
            continue
        lines.append(f"{article}: " + "; ".join(
            f"{_FIELD_WORDS.get(item.name, item.name)} {_value_words(getattr(old, item.name))} → {_value_words(getattr(new, item.name))}"
            + (" (ВПИСАНО ЧЕЛОВЕКОМ)" if _typed(old, item.name) else "")
            for item in fields(KitComponent) if getattr(old, item.name) != getattr(new, item.name)))
    return lines


def _come_and_gone(plan: KbPlan) -> list[str]:
    """Rows only one side has — the feed's, or added and removed by a technologist since the file."""
    def said(row: KitComponent) -> str:
        return " · ".join(filter(None, (
            f"на 1 шт {_number(row.per_unit)}", row.type, row.name, "давальческий" if row.tolling else "",
            "строка технолога" if row.manual else "", f"ГРН {row.lot.grn} СНИМЕТСЯ" if row.lot is not None else "")))

    lines = []
    for (article, _), old, new in _pairs(plan.before, plan.after):
        if new is None:
            lines.append(f"{article}: {said(old)} → нет")
        elif old is None:
            lines.append(f"{article}: нет → {said(new).replace(' СНИМЕТСЯ', '')}")
    return lines


def _shifted(plan: KbPlan) -> list[str]:
    """Rows whose place changes: the generator keeps them by it (`kit-N`), a saved form would point at another row."""
    places = [{id(row): place for place, row in enumerate(item.components)} for item in (plan.before, plan.after)]
    return [f"{article}: kit-{places[0][id(old)]} → kit-{places[1][id(new)]}"
            for (article, _), old, new in _pairs(plan.before, plan.after)
            if old is not None and new is not None and places[0][id(old)] != places[1][id(new)]]


def format_result(result: RestoreResult) -> str:
    out = [f"Проект {result.project}, карточка до команды версии {result.version}; снимок — версия {result.snapshot.version}, "
           f"сохранена {result.snapshot.updated_at:%d.%m.%Y %H:%M} ({result.snapshot.updated_by})"]
    if result.calc_source and result.changed:
        out.append(f"Ссылка на расчёт: {result.calc_source[0]} → {result.calc_source[1]} (у КБ не прочитаны длины резки)")
    for plan in result.plans:
        out.append(f"{plan.index}: " + (_change_words(plan)[len(plan.index):].strip() if plan.changed else "уже как в снимке"))
        out += [f"    {text}" for text in _changes(plan)]
        same = sum(old == new for _, old, new in _pairs(plan.before, plan.after))
        if plan.changed and same:
            out.append(f"    без изменений строк: {same}")
        if (plan.before.calc_ops or ()) != (plan.after.calc_ops or ()):
            out.append(f"    строки листа расчёта: {len(plan.before.calc_ops or ())} → {len(plan.after.calc_ops or ())}")
        if look := _come_and_gone(plan):
            out += ["    ПРОВЕРЬТЕ ГЛАЗАМИ — строка есть только с одной стороны:", *(f"      {text}" for text in look)]
        if moved := _shifted(plan):
            out += ["    НОМЕРА СТРОК СДВИНУТСЯ — сохранённая форма генератора укажет на другую строку:",
                    *(f"      {text}" for text in moved)]
        if plan.before.run != plan.run_then:
            out.append(f"    ТИРАЖ не меняем: сейчас {_number(plan.before.run)}, в снимке {_number(plan.run_then)} — окно «Изменить тираж»")
        out += [f"    заявка {text}" for text in plan.requests] or ["    заявок на комплектацию нет"]
        out += [f"    резерв {text}" for text in plan.reserves] or ["    резервов нет"]
        if plan.made:
            out.append(f"    {plan.made}")
        if plan.index in result.retaken:
            out.append(f"    ГРН без резерва: {result.retaken[plan.index]}")
        if plan.history:
            out.append(f"    ERP партнёра эту КБ больше не изменит: {plan.history}")
        elif result.partner:
            out.append("    ИСТОРИИ НЕТ: следующая версия партнёра изменит КБ снова — внесите в PARTNER_PROJECTS_EXCLUDE его номер "
                       f"проекта: {result.partner}")
    again = f"--expected-version {result.version + bool(result.changed)}"
    losses = any(plan.losses for plan in result.plans)
    if result.applied:
        out.append(f"Записано: КБ — {len(result.changed)}, карточка версии {result.version + 1}. Заявки не менялись." if result.changed
                   else "Состав менять нечего — карточка не тронута.")
        out.append(f"РЕЗЕРВЫ НЕ СВЕРЕНЫ: {'; '.join(result.reserve_errors)}. Повторите команду с {again}." if result.reserve_errors
                   else "Резервы названных КБ сверены с составом.")
    else:
        if result.reserve_errors:
            out.append(f"РЕЗЕРВЫ НЕ СОЙДУТСЯ: {'; '.join(result.reserve_errors)}")
        out.append(f"Проверка: ничего не записано. Записать — та же команда с --apply --expected-version {result.version} "
                   "--actor <логин> --reason \"…\"" + (" --release-reserves (на склад вернётся названное выше)" if losses else "")
                   + (" --accept-unresolved-reserves (эти резервы останутся как есть)" if result.reserve_errors else ""))
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.workflows.kitset_restore",
        description="Вернуть названные КБ проекта к названию и составу из снимка карточки. Без --apply — только проверка. "
                    "Не запускайте во время набора комплектов: и проверка на миг блокирует партии склада.")
    parser.add_argument("--project", required=True, help="номер проекта, как в карточке")
    parser.add_argument("--kb", action="append", required=True, metavar="КБ", help="индекс КБ; ключ повторяется")
    parser.add_argument("--snapshot", type=Path, required=True, help="текст pg_dump с таблицей techcard_kitsets")
    parser.add_argument("--apply", action="store_true", help="записать")
    parser.add_argument("--expected-version", type=int, help="версия карточки, которую показала проверка")
    parser.add_argument("--actor", help="кто запускает: e-mail, логин или id — это имя пойдёт в журнал")
    parser.add_argument("--reason", default="", help="причина — в журнал проекта")
    parser.add_argument("--release-reserves", action="store_true",
                        help="согласие вернуть на склад резервы и ГРН, которым в прежнем составе нет места")
    parser.add_argument("--accept-unresolved-reserves", action="store_true",
                        help="записать, даже если резерв нельзя пересчитать (просроченная или заблокированная партия)")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    if args.apply and not (args.actor and args.reason.strip() and args.expected_version is not None):
        print("Для записи нужны --actor, --reason и --expected-version (её показывает проверка)", file=sys.stderr)
        return 2
    url = os.getenv("ERP_DATABASE_URL", "").strip()
    if not url:
        print("Задайте ERP_DATABASE_URL (та же база, что у приложения)", file=sys.stderr)
        return 2
    from app.database import build_engine
    from app.shared.clock import shop_now
    from app.workflows.instrument_catalog import SqlAlchemyInstrumentReferencesUnitOfWork
    from app.workflows.project_kitset import material_units, reference_records

    try:
        if args.snapshot.stat().st_size > MAX_DUMP_BYTES:
            raise Usage(f"Файл больше {MAX_DUMP_BYTES // 2**20} МБ — дайте выгрузку одной таблицы: pg_dump --data-only -t techcard_kitsets")
        snapshot = read_snapshot(args.snapshot.read_text(encoding="utf-8"), args.project)
    except (OSError, UnicodeDecodeError, Usage) as error:
        print(error, file=sys.stderr)
        return 2
    engine = build_engine(url)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    try:
        actor = CHECKER
        if args.actor:
            with sessions() as session:
                actor = person(session, args.actor)
        result = restore_kbs(
            snapshot, args.kb, actor, shop_now(), lambda: SqlAlchemyTechcardsUnitOfWork(sessions),
            lambda: SqlAlchemyFulfillmentUnitOfWork(sessions), reason=args.reason, expected_version=args.expected_version,
            apply=args.apply, release_reserves=args.release_reserves,
            accept_unresolved=args.accept_unresolved_reserves,
            reference_units=material_units(reference_records(lambda: SqlAlchemyInstrumentReferencesUnitOfWork(sessions))))
    except Usage as error:
        print(error, file=sys.stderr)
        return 2
    except (KitsetValidationError, KitsetVersionConflict, StaleDataError) as error:
        print(f"ОТКАЗ: {error}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    print(format_result(result))
    return 3 if result.applied and result.reserve_errors else 0


if __name__ == "__main__":
    sys.exit(main())
