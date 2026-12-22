"""Убрать из живых комплектов ждущие строки расходника маркиратора («Маркировка 2/1мм», лента):
`python -m app.workflows.kit_marks_cleanup [--dry-run | --apply | --undo <номер запуска>]`.

Owner 22.12.2026 (820К.): the marks the shop prints itself are no kit position. New kits do not get them since #1604; this
one-off command takes them out of the kits sent before.

* kits at «Новая», «Недоукомплектован», «Укомплектован», «Готов к выдаче» with a project and a КБ in НАЗНАЧЕНИЕ (a
  «Довыдача» too). A partly issued kit is only reported; issued, closed («Готово») and cancelled ones are not read;
* only WAITING lines (no lot, no reserve, no «есть, не заведено», nothing issued) the one rule calls a printer's consumable
  (`techcards.kitsets.is_printer_consumable`), and not a mark with a ГРН bound in the specification of that КБ;
* a kit that would be left without lines is reported, not touched: the person cancels it;
* the status never changes: a kit whose other lines are all picked is still completed by the storekeeper.

Each kit gets version + 1 and one audit event `fulfillment.marks_removed` with the lines as they were; all kits of a run
share its id. `--undo <id>` puts those lines back at their places (`fulfillment.marks_restored`) — not into a kit
completed or handed out since, and never twice. A repeat of either writes nothing.

Every kit of a run goes in ONE transaction; a kit changed meanwhile (version check) writes nothing at all. Without
`--apply` nothing is written — the printout is what `--apply` would do.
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
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from app.modules.fulfillment.application import kit_key
from app.modules.fulfillment.domain import (
    DROP_WAITING_FROM, FulfillmentLine, FulfillmentRequest, FulfillmentStatus, FulfillmentValidationError,
)
from app.modules.fulfillment.infrastructure import FulfillmentLineRow, FulfillmentRequestRow
from app.modules.techcards.kitset_infrastructure import SqlAlchemyKitsetRepository
from app.modules.techcards.kitsets import KitComponent, is_printer_consumable
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow
from app.workflows.project_kitset import _supply_key as article_key, mark_positions

REMOVED = "fulfillment.marks_removed"
RESTORED = "fulfillment.marks_restored"
ACTOR_NAME = "снятие маркировки из комплектов"


@dataclass(frozen=True)
class KitPlan:
    number: str
    project: str
    kb: str
    status_before: str
    status_after: str
    lines: tuple[str, ...] = ()
    skipped: str = ""


@dataclass
class RunResult:
    run_id: UUID
    undo: bool = False
    plans: list[KitPlan] = field(default_factory=list)
    applied: bool = False
    error: str = ""

    @property
    def changed(self) -> list[KitPlan]:
        return [plan for plan in self.plans if not plan.skipped]


def _number(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _text(line: FulfillmentLine) -> str:
    return f"{line.name} · {_number(line.requirement)} {line.unit}"


def _plan(request: FulfillmentRequest, after: FulfillmentRequest, lines: Iterable[FulfillmentLine], skipped="") -> KitPlan:
    project, kb = kit_key(request.purpose) or (request.purpose, "")
    return KitPlan(
        request.number, project, kb, request.status.value, after.status.value, tuple(_text(line) for line in lines), skipped,
    )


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


def _remove_in(uow, run_id: UUID, actor: Actor, now: datetime, *, write: bool) -> list[KitPlan]:
    found: list[tuple[FulfillmentRequest, tuple[str, str], list[FulfillmentLine]]] = []
    for request_id in _waiting_kits(uow.session):
        request = uow.fulfillment.get(request_id)
        key = kit_key(request.purpose)
        lines = [line for line in request.lines
                 if line.waiting and is_printer_consumable(KitComponent(article=line.article, name=line.name))]
        if key is not None and lines:
            found.append((request, key, lines))
    if not found:
        return []
    kitsets = SqlAlchemyKitsetRepository(uow.session).for_projects(sorted({key[0] for _request, key, _lines in found}))
    positions = {project: mark_positions(kitset) for project, kitset in kitsets.items()}
    plans = []
    for request, (project, kb), lines in found:
        lines = [line for line in lines
                 if (kb, article_key(line.article or line.name)) not in positions.get(project, set())]
        if not lines:
            continue
        try:
            updated = request.without_waiting([line.id for line in lines])
        except FulfillmentValidationError as error:
            plans.append(_plan(request, request, lines, str(error)))
            continue
        plans.append(_plan(request, updated, lines))
        if write:
            ids = {line.id for line in lines}
            _write(uow, updated, REMOVED, actor, now, {
                "status": updated.status.value, "removed": [_text(line) for line in lines], "run_id": str(run_id),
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
        lines = [_line(item) for item in data["lines"]]
        request = uow.fulfillment.get(event.aggregate_id)
        if request is None:
            plans.append(KitPlan(str(event.aggregate_id), "", "", "", "", tuple(_text(line) for _place, line in lines),
                                 "заявки больше нет"))
            continue
        try:
            updated = request.with_waiting(
                lines, removed_at=FulfillmentStatus(event.details["status"]),
                # НЕДОБОР as written then only while nothing else has changed in the kit since.
                note=data["shortfall_note"] if request.version == data["version"] else None,
            )
        except FulfillmentValidationError as error:
            plans.append(_plan(request, request, [line for _place, line in lines], str(error)))
            continue
        plans.append(_plan(request, updated, [line for _place, line in lines]))
        if write:
            _write(uow, updated, RESTORED, actor, now, {
                "status": updated.status.value, "restored": [_text(line) for _place, line in lines], "run_id": str(run_id),
            })
    return plans


def run(
    uow_factory: Callable[[], Any], actor: Actor, now: datetime, *, apply: bool = False, undo: UUID | None = None,
) -> RunResult:
    """Every kit in ONE transaction; without ``apply`` nothing is written. ``undo`` — the id of an applied run."""
    result = RunResult(run_id=undo or uuid.uuid4(), undo=undo is not None)
    step = _restore_in if undo is not None else _remove_in
    try:
        with uow_factory() as uow:
            result.plans = step(uow, result.run_id, actor, now, write=apply)
            if apply and result.changed:
                uow.commit()
                result.applied = True
    except (StaleDataError, IntegrityError) as error:
        result.applied = False
        result.error = f"комплект изменился во время записи — ничего не записано, повторите ({error.__class__.__name__})"
    except FulfillmentValidationError as error:
        result.error = f"ничего не записано: {error}"
    return result


def format_result(result: RunResult, *, apply: bool) -> str:
    verb, out = ("вернуть" if result.undo else "убрать"), []
    for plan in result.plans:
        head = f"{plan.number} · {plan.project} {plan.kb} · {plan.status_before} → {plan.status_after}"
        out.append(f"{head}: НЕ ТРОГАЕМ — {plan.skipped}" if plan.skipped else head)
        out.extend(f"  {'строка' if plan.skipped else verb}: {line}" for line in plan.lines)
    changed = result.changed
    out.append(f"Комплектов: {len(changed)}, строк: {sum(len(plan.lines) for plan in changed)}"
               + (f"; не тронуто комплектов: {len(result.plans) - len(changed)}" if len(changed) < len(result.plans) else ""))
    if result.error:
        out.append(f"ОШИБКА: {result.error}")
    elif result.applied:
        out.append("Записано." if result.undo else f"Записано. Вернуть строки: --undo {result.run_id}")
    elif not changed:
        out.append("Менять нечего — ничего не записано.")
    elif not apply:
        out.append("Проверка без записи. Записать — та же команда с --apply.")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Убрать из живых комплектов ждущие строки «Маркировка …» и ленты маркиратора. Без флагов — проверка.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="только показать (по умолчанию)")
    mode.add_argument("--apply", action="store_true", help="записать")
    mode.add_argument("--undo", type=UUID, metavar="ID", help="вернуть строки запуска ID (пишет сразу)")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    url = os.getenv("ERP_DATABASE_URL", "").strip()
    if not url:
        print("Задайте ERP_DATABASE_URL (та же база, что у приложения)", file=sys.stderr)
        return 2
    from types import SimpleNamespace

    from app.database import configure_database
    from app.shared.clock import moscow_now

    holder = SimpleNamespace(state=SimpleNamespace())
    engine = configure_database(holder, url)
    actor = Actor(id=uuid.uuid4(), name=ACTOR_NAME, department="")
    write = args.apply or args.undo is not None
    try:
        result = run(holder.state.fulfillment_uow_factory, actor, moscow_now(), apply=write, undo=args.undo)
    finally:
        engine.dispose()
    print(format_result(result, apply=write))
    return 1 if result.error else 0


if __name__ == "__main__":
    sys.exit(main())
