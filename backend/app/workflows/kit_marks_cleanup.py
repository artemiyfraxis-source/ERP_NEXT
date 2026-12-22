"""Убрать из живых комплектов ждущие строки «Маркировка …» — расходник маркиратора:

    python -m app.workflows.kit_marks_cleanup [--with-tape] [--with-extra]                          — проверка
    python -m app.workflows.kit_marks_cleanup [--with-tape] [--with-extra] --apply --actor <логин>  — записать
    python -m app.workflows.kit_marks_cleanup --undo <номер запуска>                                — проверка возврата
    python -m app.workflows.kit_marks_cleanup --undo <номер запуска> --apply --actor <логин>        — вернуть

Owner 22.12.2026 (820К.): the marks the shop prints itself are no kit position. New kits do not get them since #1604; this
one-off command takes them out of the kits sent before.

* kits at «Новая», «Недоукомплектован», «Укомплектован», «Готов к выдаче» with a project and a КБ in НАЗНАЧЕНИЕ. A partly
  issued kit is only reported; issued, closed («Готово») and cancelled ones are not read;
* only WAITING lines (no lot, no reserve, no «есть, не заведено», nothing issued) the one rule calls a printer's consumable
  (`techcards.kitsets.is_printer_consumable`), and not a mark with a ГРН bound in the specification of that КБ;
* by default printed MARKS of main kits only. The printer's tape never came from a composition — a person put it in; a
  «Довыдача» was asked for by a person with a reason. Both are listed under «ПОСМОТРЕТЬ ГЛАЗАМИ» and removed only with
  `--with-tape` / `--with-extra` (tape of a «Довыдача» — with both);
* a kit that would be left without lines is reported, not touched: the person cancels it;
* the status never changes: a kit whose other lines are all picked is named — the storekeeper completes it;
* open purchases of the same project and article / name are listed («ЗАКУПКА ОТКРЫТА»), never changed.

Each kit gets version + 1 and one audit event `fulfillment.marks_removed` with the lines as they were; all kits of a run
share its id. `--undo <id>` puts those lines back at their places (`fulfillment.marks_restored`) — only into a kit nobody
changed since (its version is the one the run left), the others are named; never twice. A repeat of either writes nothing.

Every kit of a run goes in ONE transaction; a kit changed meanwhile (version check) writes nothing at all.
"""

from __future__ import annotations

import argparse
import os
import sys
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm.exc import StaleDataError

from app.modules.fulfillment.application import kit_key
from app.modules.fulfillment.domain import (
    DROP_WAITING_FROM, EXTRA_SUFFIX, FulfillmentKind, FulfillmentLine, FulfillmentRequest, FulfillmentStatus, FulfillmentValidationError,
)
from app.modules.fulfillment.infrastructure import FulfillmentLineRow, FulfillmentRequestRow
from app.modules.procurement.domain import ProcurementStatus
from app.modules.procurement.infrastructure import SqlAlchemyProcurementRepository
from app.modules.requests.domain import RequestStatus
from app.modules.requests.infrastructure import SqlAlchemyRequestRepository
from app.modules.techcards.kitset_infrastructure import SqlAlchemyKitsetRepository
from app.modules.techcards.kitsets import KitComponent, is_printed_mark, is_printer_consumable
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow
from app.workflows.goods_item_correction_cli import Usage, person
from app.workflows.project_kitset import _line_article, _project_chain, _supply_key as article_key, mark_positions

REMOVED = "fulfillment.marks_removed"
RESTORED = "fulfillment.marks_restored"
CHECKER = Actor(id=UUID(int=0), name="проверка без записи", department="")
# PostgreSQL gave way to another writer: deadlock, serialization failure, lock timeout.
_BUSY = {"40P01", "40001", "55P03"}


@dataclass(frozen=True)
class KitPlan:
    number: str
    project: str = ""
    kb: str = ""
    kind: str = ""  # «основная» or «Довыдача: <причина>»
    status_before: str = ""
    status_after: str = ""
    lines: tuple[str, ...] = ()  # removed (put back by an undo)
    review: tuple[str, ...] = ()  # left for a person: tape, a «Довыдача»
    purchases: tuple[str, ...] = ()
    skipped: str = ""
    to_complete: bool = False  # nothing waits any more: only «Укомплектован» is left to press


@dataclass
class RunResult:
    run_id: UUID
    undo: bool = False
    plans: list[KitPlan] = field(default_factory=list)
    applied: bool = False
    error: str = ""

    @property
    def changed(self) -> list[KitPlan]:
        return [plan for plan in self.plans if plan.lines and not plan.skipped]


def _number(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _text(line: FulfillmentLine) -> str:
    return f"{line.name} · {_number(line.requirement)} {line.unit}"


def _tagged(line: FulfillmentLine) -> str:
    return f"[{'метка' if is_printed_mark(line.article, line.name) else 'лента'}] {_text(line)}"


def _plan(request: FulfillmentRequest, after: FulfillmentRequest, lines: Iterable[FulfillmentLine], **extra) -> KitPlan:
    project, kb = kit_key(request.purpose) or (request.purpose, "")
    reason = request.purpose.partition(EXTRA_SUFFIX)[2].strip()
    kind = "основная" if request.kind is FulfillmentKind.MAIN else f"Довыдача: {reason or 'причина не записана'}"
    return KitPlan(
        number=request.number, project=project, kb=kb, kind=kind, status_before=request.status.value,
        status_after=after.status.value, lines=tuple(_tagged(line) for line in lines), **extra,
    )


def _completable(request: FulfillmentRequest) -> bool:
    if request.status not in {FulfillmentStatus.NEW, FulfillmentStatus.UNDERFILLED}:
        return False
    try:
        request.mark_complete()
    except FulfillmentValidationError:
        return False
    return True


class _Purchases:
    """Open purchases of a project, read only: a request not handed over yet and every procurement line still on its way.
    A lot that arrives finds no waiting line any more, so a person decides on them."""

    def __init__(self, session):
        self._requests, self._lines = SqlAlchemyRequestRepository(session), SqlAlchemyProcurementRepository(session)
        self._projects: dict[str, list[tuple[set[str], str]]] = {}

    def _open(self, project: str) -> list[tuple[set[str], str]]:
        requests = self._requests.for_project(project)
        by_request, lines = _project_chain(
            project, requests, self._lines.for_project(project, [request.id for request in requests]),
        )
        handed = {line.source_request_id for line in lines}
        found = [
            ({article_key(request.design_article), article_key(request.name)},
             f"заявка {request.legacy_id} · {request.status.value} · {request.name} · {_number(request.quantity)} {request.unit}")
            for request in by_request.values()
            if request.id not in handed and request.status not in {RequestStatus.CLOSED, RequestStatus.CANCELLED}
        ]
        for line in lines:
            if line.status in {ProcurementStatus.DONE, ProcurementStatus.CANCELLED}:
                continue
            source = by_request.get(line.source_request_id)
            order = f" · заказ {line.order_number}" if line.order_number else ""
            found.append((
                {article_key(_line_article(line, source)), article_key(line.calculated_name)},
                f"закупка {line.legacy_id}{order} · {line.status.value} · {line.calculated_name} · "
                f"{_number(line.calculated_quantity)} {line.calculated_unit}",
            ))
        return found

    def of(self, project: str, lines: Iterable[FulfillmentLine]) -> tuple[str, ...]:
        if project not in self._projects:
            self._projects[project] = self._open(project)
        wanted = {article_key(text) for line in lines for text in (line.article, line.name)} - {""}
        return tuple(text for keys, text in self._projects[project] if keys & wanted)


def _snapshot(place: int, line: FulfillmentLine) -> dict[str, Any]:
    return {
        "place": place, "id": str(line.id), "requirement_id": str(line.requirement_id), "article": line.article,
        "name": line.name, "unit": line.unit, "requirement": str(line.requirement),
        "absent_at": line.absent_at.isoformat() if line.absent_at is not None else None, "absent_by": line.absent_by,
    }


def _line(data: dict[str, Any]) -> tuple[int, FulfillmentLine]:
    absent_at = data.get("absent_at")
    return int(data["place"]), FulfillmentLine(
        id=UUID(data["id"]), requirement_id=UUID(data["requirement_id"]), article=data["article"], name=data["name"],
        unit=data["unit"], requirement=Decimal(data["requirement"]),
        absent_at=datetime.fromisoformat(absent_at) if absent_at else None, absent_by=data.get("absent_by") or "",
    )


def _write(uow, request: FulfillmentRequest, event_type: str, actor: Actor, now: datetime, details: dict[str, Any]) -> None:
    uow.fulfillment.add(request)
    uow.audit.add(AuditEvent(
        id=uuid.uuid4(), aggregate_id=request.id, event_type=event_type, actor=actor, occurred_at=now, details=details,
    ))


def _waiting_kits(session) -> list[UUID]:
    """Kits still open that hold a waiting line, oldest first; the domain and the rule decide on each line."""
    statuses = [status.value for status in (*DROP_WAITING_FROM, FulfillmentStatus.PARTLY_ISSUED)]
    waiting = select(FulfillmentLineRow.request_id).where(
        FulfillmentLineRow.lot_id.is_(None), FulfillmentLineRow.off_book.is_(False), FulfillmentLineRow.reserved == 0,
        FulfillmentLineRow.issued == 0,
    )
    return list(session.scalars(select(FulfillmentRequestRow.id).where(
        FulfillmentRequestRow.status.in_(statuses), FulfillmentRequestRow.id.in_(waiting),
    ).order_by(FulfillmentRequestRow.created_at, FulfillmentRequestRow.number)))


def _remove_in(
    uow, run_id: UUID, actor: Actor, now: datetime, *, write: bool, with_tape: bool = False, with_extra: bool = False,
) -> list[KitPlan]:
    plans: list[KitPlan] = []
    found: list[tuple[FulfillmentRequest, tuple[str, str], list[FulfillmentLine]]] = []
    for request_id in _waiting_kits(uow.session):
        request = uow.fulfillment.get(request_id)
        if request is None:
            plans.append(KitPlan(str(request_id), skipped="заявку удалили, пока шла проверка"))
            continue
        key = kit_key(request.purpose)
        lines = [line for line in request.lines
                 if line.waiting and is_printer_consumable(KitComponent(article=line.article, name=line.name))]
        if key is not None and lines:
            found.append((request, key, lines))
    if not found:
        return plans
    kitsets = SqlAlchemyKitsetRepository(uow.session).for_projects(sorted({key[0] for _request, key, _lines in found}))
    positions = {project: mark_positions(kitset, by_name=True) for project, kitset in kitsets.items()}
    purchases = _Purchases(uow.session)
    for request, (project, kb), lines in found:
        lines = [line for line in lines
                 if (kb, article_key(line.article or line.name)) not in positions.get(project, set())]
        if not lines:
            continue
        wanted = [line for line in lines
                  if (with_tape or is_printed_mark(line.article, line.name))
                  and (with_extra or request.kind is FulfillmentKind.MAIN)]
        ids = {line.id for line in wanted}
        extra = {
            "review": tuple(_tagged(line) for line in lines if line.id not in ids), "purchases": purchases.of(project, lines),
        }
        try:
            updated = request.without_waiting([line.id for line in wanted])
        except FulfillmentValidationError as error:
            plans.append(_plan(request, request, wanted, skipped=str(error), **extra))
            continue
        plans.append(_plan(request, updated, wanted, to_complete=bool(wanted) and _completable(updated), **extra))
        if write and wanted:
            _write(uow, updated, REMOVED, actor, now, {
                "status": updated.status.value, "removed": [_text(line) for line in wanted], "run_id": str(run_id),
                "undo_data": {
                    "version": updated.version, "shortfall_note": request.shortfall_note,
                    "lines": [_snapshot(place, line) for place, line in enumerate(request.lines) if line.id in ids],
                },
            })
    return plans


def _restore_in(uow, run_id: UUID, actor: Actor, now: datetime, *, write: bool) -> list[KitPlan]:
    events = [event for event in uow.session.scalars(
        select(AuditEventRow).where(AuditEventRow.event_type.in_((REMOVED, RESTORED)))
        .order_by(AuditEventRow.occurred_at, AuditEventRow.id)
    ) if (event.details or {}).get("run_id") == str(run_id)]
    if not any(event.event_type == REMOVED for event in events):
        raise FulfillmentValidationError(f"запуска {run_id} в журнале нет")
    done = {event.aggregate_id for event in events if event.event_type == RESTORED}
    plans = []
    for event in events:
        if event.event_type != REMOVED or event.aggregate_id in done:
            continue
        data = event.details["undo_data"]
        places = [_line(item) for item in data["lines"]]
        lines = [line for _place, line in places]
        request = uow.fulfillment.get(event.aggregate_id)
        if request is None:
            plans.append(KitPlan(str(event.aggregate_id), lines=tuple(_tagged(line) for line in lines),
                                 skipped="заявки больше нет"))
            continue
        if request.version != data["version"]:
            # Recounted, picked, completed, … since: the old quantity could be wrong or asked for twice.
            plans.append(_plan(request, request, lines, skipped="комплект меняли после снятия — верните строки вручную, "
                                                                "если они ещё нужны"))
            continue
        try:
            updated = request.with_waiting(places, note=data["shortfall_note"])
        except FulfillmentValidationError as error:
            plans.append(_plan(request, request, lines, skipped=str(error)))
            continue
        plans.append(_plan(request, updated, lines))
        if write:
            _write(uow, updated, RESTORED, actor, now, {
                "status": updated.status.value, "restored": [_text(line) for line in lines], "run_id": str(run_id),
            })
    return sorted(plans, key=lambda plan: plan.number)  # the events of a run share one instant


def run(
    uow_factory: Callable[[], Any], actor: Actor, now: datetime, *, apply: bool = False, undo: UUID | None = None,
    with_tape: bool = False, with_extra: bool = False,
) -> RunResult:
    """Every kit in ONE transaction; without ``apply`` nothing is written. ``undo`` — the id of an applied run."""
    result = RunResult(run_id=undo or uuid.uuid4(), undo=undo is not None)
    try:
        with uow_factory() as uow:
            if undo is not None:
                result.plans = _restore_in(uow, undo, actor, now, write=apply)
            else:
                result.plans = _remove_in(
                    uow, result.run_id, actor, now, write=apply, with_tape=with_tape, with_extra=with_extra,
                )
            if apply and result.changed:
                uow.commit()
                result.applied = True
    except (StaleDataError, IntegrityError):
        result.applied, result.error = False, "комплект изменился во время записи — ничего не записано, повторите"
    except OperationalError as error:
        if getattr(error.orig, "sqlstate", None) not in _BUSY:
            raise
        result.applied, result.error = False, "база занята другой записью — ничего не записано, повторите"
    except FulfillmentValidationError as error:
        result.error = f"ничего не записано: {error}"
    return result


def _head(plan: KitPlan) -> str:
    return " · ".join(part for part in (plan.number, f"{plan.project} {plan.kb}".strip(), plan.kind) if part)


def format_result(result: RunResult, *, apply: bool) -> str:
    verb, out = ("вернуть" if result.undo else "убрать"), []
    changed = result.changed
    for plan in changed:
        out.append(f"{_head(plan)} · {plan.status_before} → {plan.status_after}")
        out.extend(f"  {verb}: {line}" for line in plan.lines)
        out.extend(f"  ЗАКУПКА ОТКРЫТА: {text}" for text in plan.purchases)
        if plan.to_complete:
            out.append("  ждущих строк не останется — кладовщику нажать «Укомплектован»")
    skipped = [plan for plan in result.plans if plan.skipped]
    if skipped:
        out.append("НЕ ТРОГАЕМ:")
    for plan in skipped:
        out.append(f"{_head(plan)}{f' · {plan.status_before}' if plan.status_before else ''} — {plan.skipped}")
        out.extend(f"  строка: {line}" for line in plan.lines)
        out.extend(f"  ЗАКУПКА ОТКРЫТА: {text}" for text in plan.purchases)
    review = [plan for plan in result.plans if plan.review]
    if review:
        out.append("ПОСМОТРЕТЬ ГЛАЗАМИ (не убираем: ленту — только с --with-tape, «Довыдачу» — с --with-extra):")
    for plan in review:
        out.append(f"{_head(plan)} · {plan.status_before}")
        out.extend(f"  ждёт: {line}" for line in plan.review)
        if plan not in changed and not plan.skipped:
            out.extend(f"  ЗАКУПКА ОТКРЫТА: {text}" for text in plan.purchases)
    out.append(
        f"Комплектов: {len(changed)}, строк: {sum(len(plan.lines) for plan in changed)}"
        + (f"; не тронуто: {len(skipped)}" if skipped else "") + (f"; посмотреть глазами: {len(review)}" if review else "")
    )
    if result.error:
        out.append(f"ОШИБКА: {result.error}")
    elif result.applied:
        out.append("Записано." if result.undo else f"Записано. Вернуть строки: --undo {result.run_id}")
    elif not changed:
        out.append("Менять нечего — ничего не записано.")
    elif not apply:
        out.append("Проверка без записи. Записать — та же команда с --apply --actor <логин>.")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Убрать из живых комплектов ждущие строки «Маркировка …». Без --apply — только проверка.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="только показать (по умолчанию)")
    mode.add_argument("--apply", action="store_true", help="записать")
    parser.add_argument("--actor", help="кто запускает: e-mail, логин или id — это имя пойдёт в журнал")
    parser.add_argument("--with-tape", action="store_true", help="убрать и ленту маркиратора")
    parser.add_argument("--with-extra", action="store_true", help="убрать и из «Довыдач»")
    parser.add_argument("--undo", type=UUID, metavar="ID", help="вернуть строки запуска ID (без --apply — проверка)")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    url = os.getenv("ERP_DATABASE_URL", "").strip()
    if not url:
        print("Задайте ERP_DATABASE_URL (та же база, что у приложения)", file=sys.stderr)
        return 2
    if args.apply and not args.actor:
        print("Для записи укажите --actor: чьё имя пойдёт в журнал", file=sys.stderr)
        return 2
    if args.undo is not None and (args.with_tape or args.with_extra):
        print("--undo возвращает весь запуск: --with-tape и --with-extra с ним не нужны", file=sys.stderr)
        return 2
    from types import SimpleNamespace

    from app.database import configure_database
    from app.shared.clock import moscow_now

    holder = SimpleNamespace(state=SimpleNamespace())
    engine = configure_database(holder, url)
    factory = holder.state.fulfillment_uow_factory
    try:
        actor = CHECKER
        if args.actor:
            with factory() as uow:
                actor = person(uow.session, args.actor)
        result = run(factory, actor, moscow_now(), apply=args.apply, undo=args.undo,
                     with_tape=args.with_tape, with_extra=args.with_extra)
    except Usage as error:
        print(error, file=sys.stderr)
        return 2
    finally:
        engine.dispose()
    print(format_result(result, apply=args.apply))
    return 1 if result.error else 0


if __name__ == "__main__":
    sys.exit(main())
