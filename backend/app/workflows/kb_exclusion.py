"""«Снять с заказа» и «Вернуть в заказ» для одной КБ проекта (владелец 10.12.2026, 663К.3 КБ4 — «совсем»).

The КБ leaves the order with a reason, who and when (`techcard_kit_exclusions`, domain `Kitset.excluded`); the card and
its history stay. One write transaction on the techcards session, under the project lock (PostgreSQL advisory
`project-kb-run`; SQLite BEGIN IMMEDIATE): the card version is checked, the obstacles are read in the same
transaction, the exclusion row is saved, the КБ's finished-goods row without movement is dropped (`shipping.drop_kb`
on the same session), one «Комментарий» with the КБ goes into the project journal, all audited — then one commit.
Refused (422, every obstacle named): a kit request of the КБ in any status but «Отменена», a shop task of the КБ not
cancelled, finished goods of the КБ with movement, the last КБ of the project still in the order.
The send path (`project_kitset.issue_from_kitset`) creates each kit request under the same lock and re-reads the КБ's
exclusion first, so an exclusion and a send of the same КБ can never both commit.

After the commit the warehouse reserves of the project's spec rows follow the card as stored (`kitset_reserve.sync_rows`;
its `row_wants` reads only the КБ in the order): what was held for the excluded КБ goes back to its lot. That step runs in its own
transactions per row, as every reserve resync does; a failure there never undoes the exclusion and comes back as text
(`reserve_error`) — the next resync of the project («Обновить из расчёта», «Отправить на комплектацию») repeats it.

«Вернуть в заказ» closes the exclusion row (the row stays as history), queues the КБ's finished-goods row again the way
a new КБ gets it (`shipping.queue_project` for that КБ), writes «КБn возвращена в заказ» to the journal — one
transaction — and then holds the reserves of the КБ's rows that have a ГРН picked again."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.modules.fulfillment.domain import FulfillmentStatus, item_index_key, kb_of
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentRepository
from app.modules.production.domain import ProductionStatus
from app.modules.production.infrastructure import SqlAlchemyPlanEventRepository, SqlAlchemyProductionRepository
from app.modules.production.plan import PLAN_KINDS, PlanEvent, normalize_project_number
from app.modules.shipping.application import DropKbCommand, QueueProjectCommand, drop_kb, queue_project
from app.modules.shipping.domain import FinishedGood, ProjectAssembly
from app.modules.shipping.infrastructure import SqlAlchemyShippingUnitOfWork
from app.modules.techcards.kitsets import (
    KitExclusion, Kitset, KitsetNotFound, KitsetValidationError, item_id,
)
from app.shared.advisory_lock import lock_project_run
from app.shared.clock import MOSCOW
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.workflows import kitset_reserve as reserve_flow
from app.workflows.kitset_reserve import ConcurrentKitsetUpdate

# `field` of the journal rows these commands write: a «Комментарий» with the КБ, told apart from a hand-written one.
EXCLUDED_FIELD = "kb_excluded"
RESTORED_FIELD = "kb_restored"

_log = logging.getLogger(__name__)


class KbExclusionRefused(KitsetValidationError):
    """«Снять с заказа» refused by what the КБ already has (kit request, shop tasks, goods) or as the last КБ (422)."""


@dataclass(frozen=True)
class ExcludeKbCommand:
    project: str
    index: str
    reason: str
    expected_version: int
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class RestoreKbCommand:
    project: str
    index: str
    expected_version: int
    actor: Actor
    now: datetime


@dataclass
class KbExclusionResult:
    kitset: Kitset
    index: str
    # The project journal row written («КБ4 снята с заказа: …» / «КБ4 возвращена в заказ»).
    journal: str
    # Exclude: the КБ's finished-goods row was dropped; restore: the row was queued again.
    goods: bool = False
    # Reserves that did not follow the card (text; '' — none).
    reserve_error: str = ""

    def payload(self) -> dict[str, Any]:
        current = self.kitset.exclusion(self.index)
        return {
            "project": self.kitset.project, "index": self.index, "version": self.kitset.version,
            "excluded": exclusion_json(current), "journal": self.journal, "goods": self.goods,
            "reserve_error": self.reserve_error,
        }


def exclusion_json(item: KitExclusion | None) -> dict[str, str] | None:
    if item is None:
        return None
    # SQLite hands the moment back naive; the server wrote moscow_now(), so a naive value is Moscow time.
    moment = item.excluded_at if item.excluded_at.tzinfo is not None else item.excluded_at.replace(tzinfo=MOSCOW)
    return {"who": item.excluded_by, "at": moment.isoformat(), "reason": item.reason}


class _InTransaction:
    """Another module's unit of work on the command's open session: its `commit` only flushes and its exit neither
    rolls back nor closes — the command commits (or rolls back) everything once."""

    def __init__(self, inner):
        self._inner = inner

    def __enter__(self):
        self._inner.__enter__()
        return self

    def __exit__(self, exc_type, exc, traceback):
        return None

    def commit(self) -> None:
        self._inner.session.flush()

    def __getattr__(self, name):
        return getattr(self._inner, name)


def _shipping(session) -> _InTransaction:
    return _InTransaction(SqlAlchemyShippingUnitOfWork(lambda: session))


def _begin(uow, project: str) -> None:
    """The project lock before the first read: PostgreSQL — the advisory lock every card save and task launch takes;
    SQLite — a write transaction from the start (no other writer until the commit)."""
    session = uow.session
    if session.get_bind().dialect.name == "sqlite":
        session.execute(text("BEGIN IMMEDIATE"))
    lock_project_run(session, project)


def _fresh(uow, project: str, expected_version: int) -> Kitset:
    kitset = uow.kitsets.get(project)
    if kitset is None:
        raise KitsetNotFound(f"Карточка набора «{project}» не найдена")
    if kitset.version != expected_version:
        raise ConcurrentKitsetUpdate("Карточка проекта изменена — обновите и повторите.")
    return kitset


def _quantity(value: Decimal) -> str:
    text_value = format(Decimal(value).normalize(), "f")
    return text_value.rstrip("0").rstrip(".") if "." in text_value else text_value


def _goods_obstacle(good: FinishedGood, referenced: bool) -> str:
    moved = [
        f"{label} {_quantity(amount)} {good.unit}"
        for label, amount in (("принято", good.accepted), ("упаковано", good.shipped), ("отгружено", good.sent))
        if amount > 0
    ]
    if moved:
        return "в готовой продукции уже есть движение: " + ", ".join(moved)
    if referenced:
        return "строка готовой продукции уже в отправке или в журнале склада ГП"
    return ""


def _obstacles(session, kitset: Kitset, index: str, shipping: _InTransaction) -> list[str]:
    """What keeps the КБ in the order, read in the command's transaction: kit requests, shop tasks, goods."""
    key = item_index_key(index)
    problems: list[str] = []
    requests = [
        request for request in SqlAlchemyFulfillmentRepository(session).for_project(kitset.project)
        if request.status is not FulfillmentStatus.CANCELLED and item_index_key(kb_of(request.purpose)) == key
    ]
    if requests:
        named = ", ".join(
            f"{request.number} ({request.status.value})" for request in sorted(requests, key=lambda item: item.number))
        problems.append(
            f"заявка на комплектацию {named} — сначала отмените её" if len(requests) == 1
            else f"заявки на комплектацию {named} — сначала отмените их"
        )
    tasks = [
        task for task in SqlAlchemyProductionRepository(session).for_project(kitset.project)
        if task.status is not ProductionStatus.CANCELLED and item_index_key(task.item) == key
    ]
    if tasks:
        named = ", ".join(f"{task.number} ({task.status.value})" for task in sorted(tasks, key=lambda item: item.number))
        problems.append(
            f"задание цеха {named} — сначала отмените его" if len(tasks) == 1
            else f"задания цеха {named} — сначала отмените их"
        )
    with shipping as uow:
        goods = [good for good in uow.goods.for_project(kitset.project) if item_index_key(good.item_index) == key]
        referenced = uow.goods.in_shipments([good.id for good in goods]) | uow.goods.in_journal([good.id for good in goods])
    for good in goods:
        problem = _goods_obstacle(good, good.id in referenced)
        if problem:
            problems.append(problem)
    return problems


def _journal(session, kitset: Kitset, index: str, text_value: str, field: str, actor: Actor, now: datetime,
             reason: str = "") -> PlanEvent:
    return SqlAlchemyPlanEventRepository(session).add(PlanEvent(
        project=normalize_project_number(kitset.project), occurred_at=now, who=actor.name, kind=PLAN_KINDS["note"],
        text=text_value, item_index=index.strip().upper(), field=field, reason=reason,
    ))


def _audit(uow, project: str, event_type: str, actor: Actor, now: datetime, details: dict[str, str]) -> None:
    uow.audit.add(AuditEvent(
        id=uuid4(), aggregate_id=actor.id, event_type=event_type, actor=actor, occurred_at=now,
        details={"project": project, **details},
    ))


def exclude_kb(
    command: ExcludeKbCommand,
    techcards_uow: Callable[[], Any],
    fulfillment_uow: Callable[[], Any] | None,
    *, reference_units: dict[str, str] | None = None,
) -> KbExclusionResult:
    """«Снять с заказа»: see the module doc. Refusals: unknown card (404), stale version (409), empty reason, unknown or
    already excluded КБ, an obstacle or the last КБ in the order (422)."""
    project = str(command.project or "").strip()
    with techcards_uow() as uow:
        _begin(uow, project)
        current = _fresh(uow, project, command.expected_version)
        updated = current.excluded(command.index, reason=command.reason, who=command.actor.name, now=command.now)
        index = current.assembly(command.index).index
        if not updated.live_assemblies:
            raise KbExclusionRefused(
                f"Нельзя снять {index} с заказа: это последняя КБ проекта «{current.project}» в заказе — "
                "отмените проект: этап ▾ → «Отменён».")
        shipping = _shipping(uow.session)
        problems = _obstacles(uow.session, current, index, shipping)
        if problems:
            raise KbExclusionRefused(f"Нельзя снять {index} с заказа: " + "; ".join(problems) + ".")
        uow.kitsets.save(updated, expected_version=command.expected_version)
        if uow.session.get_bind().dialect.name == "postgresql":
            # Production foreign keys are DEFERRABLE INITIALLY DEFERRED (migrations/env.py): without this a row still
            # referring to the goods row would fail only at COMMIT, past the refusal below, as a false 409.
            uow.session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        try:
            dropped = drop_kb(DropKbCommand(project=current.project, item_index=index, actor=command.actor,
                                            now=command.now), shipping)
        except IntegrityError as error:
            # A row the pre-check does not read (an act, a stock lot, an archive item…) still refers to the goods row:
            # the foreign key (ON DELETE RESTRICT) stops the drop — that is movement, not a version conflict.
            raise KbExclusionRefused(
                f"Нельзя снять {index} с заказа: в готовой продукции уже есть движение — снять КБ нельзя.") from error
        if dropped.kept is not None:  # read above in this transaction: only a row changed under us lands here
            raise KbExclusionRefused(
                f"Нельзя снять {index} с заказа: {_goods_obstacle(dropped.kept, True)}.")
        reason = updated.exclusion(index).reason
        journal = f"{index} снята с заказа: {reason}"
        _journal(uow.session, current, index, journal, EXCLUDED_FIELD, command.actor, command.now, reason=reason)
        _audit(uow, current.project, "techcards.kb_excluded", command.actor, command.now, {
            "index": index, "reason": reason, "goods_dropped": str(dropped.deleted).lower(),
        })
        uow.commit()
    result = KbExclusionResult(kitset=updated, index=index, journal=journal, goods=dropped.deleted)
    # Every row of the project that holds a reserve follows the card without the КБ: its own rows release.
    result.reserve_error = _sync(current.project, None, command.actor, command.now, techcards_uow, fulfillment_uow,
                                 reference_units)
    return result


def restore_kb(
    command: RestoreKbCommand,
    techcards_uow: Callable[[], Any],
    fulfillment_uow: Callable[[], Any] | None,
    *, reference_units: dict[str, str] | None = None,
) -> KbExclusionResult:
    """«Вернуть в заказ»: see the module doc. Refusals: unknown card (404), stale version (409), КБ not excluded (422)."""
    project = str(command.project or "").strip()
    with techcards_uow() as uow:
        _begin(uow, project)
        current = _fresh(uow, project, command.expected_version)
        updated = current.restored(command.index, who=command.actor.name, now=command.now)
        # «Обновить из расчёта» may have dropped the КБ meanwhile: the exclusion still closes, nothing to queue.
        assembly = current.assembly(command.index)
        index = assembly.index if assembly is not None else str(command.index or "").strip().upper()
        uow.kitsets.save(updated, expected_version=command.expected_version)
        queued = 0
        if assembly is not None:
            queued = queue_project(QueueProjectCommand(
                project=current.project, customer=current.customer,
                assemblies=(ProjectAssembly(
                    item_index=index, name=assembly.name, run=assembly.run, article=item_id(current.project, index),
                ),),
                actor=command.actor, now=command.now,
            ), _shipping(uow.session)).added
        journal = f"{index} возвращена в заказ"
        _journal(uow.session, current, index, journal, RESTORED_FIELD, command.actor, command.now)
        _audit(uow, current.project, "techcards.kb_restored", command.actor, command.now, {
            "index": index, "goods_queued": str(bool(queued)).lower(),
        })
        uow.commit()
    result = KbExclusionResult(kitset=updated, index=index, journal=journal, goods=bool(queued))
    # The КБ's rows with a ГРН picked hold their reserve again (it was given back when the КБ left the order).
    keys = [
        reserve_flow.row_key(index, component.article) for component in (assembly.components if assembly else ())
        if component.lot is not None and str(component.article or "").strip()
    ]
    if keys:
        result.reserve_error = _sync(current.project, keys, command.actor, command.now, techcards_uow, fulfillment_uow,
                                     reference_units)
    return result


def _sync(project: str, keys, actor: Actor, now: datetime, techcards_uow, fulfillment_uow, reference_units) -> str:
    """The reserves follow the card as stored now (`row_wants` reads only the КБ in the order); never fails the
    command (text, '' — none)."""
    if fulfillment_uow is None:
        return ""
    try:
        with techcards_uow() as uow:
            stored = uow.kitsets.get(project)
        return "; ".join(reserve_flow.sync_rows(
            stored.project if stored is not None else project, stored, keys, actor, now, fulfillment_uow, strict=False,
            reference_units=reference_units,
        ))
    except Exception as error:  # noqa: BLE001 — the command is committed; the person sees what did not follow
        _log.exception("kb exclusion reserves %s", project)
        return str(error)
