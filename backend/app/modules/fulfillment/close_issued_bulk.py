"""Массовое закрытие выданных комплектов (решение владельца 08.12.2026: выданная 1:1 заявка — «Готово»).

    ERP_DATABASE_URL=… python -m app.modules.fulfillment.close_issued_bulk [--write-ids ids.txt]
    ERP_DATABASE_URL=… python -m app.modules.fulfillment.close_issued_bulk --ids-file ids.txt --apply
    ERP_DATABASE_URL=… python -m app.modules.fulfillment.close_issued_bulk --revert --ids-file ids.txt [--apply]

A request qualifies when it is «КБ Выдана» (main or «Довыдача»), no line holds a reserve, no line with a need was left
unissued and no line has a return. Every other request in «КБ Выдана» / «КБ Возвращена» / «Выдана частично» is listed
with its reasons. Closing is STATUS ONLY: the lot already went reserve → written off with its СПИСАНИЕ row at issue,
so no lot, reserve, journal or line is touched. Each close takes the domain path `close_issued` uses
(`FulfillmentRequest.close_issued`: only from «КБ Выдана», version + 1, the repository's version check) and writes the
same `fulfillment.closed` audit event; ЗАКРЫТА is the issue date instead of `stamped(now)`, because the kit was done
when it was handed out, not on the day of this run.

`--revert` puts the listed requests back to «КБ Выдана» (ЗАКРЫТА cleared, version + 1, `fulfillment.reopened`) — only
those at «Готово» whose last audit event is this bulk close.

Without `--apply` the very same steps run and are rolled back: the printout is what `--apply` would write. The whole
run is ONE transaction: a request changed meanwhile (version check) or a moved stock checksum writes nothing at all.
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.exc import StaleDataError

from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow

from .domain import FulfillmentRequest, FulfillmentStatus
from .infrastructure import FulfillmentRequestRow, SqlAlchemyFulfillmentUnitOfWork

CLOSED = "fulfillment.closed"  # the event `application.close_issued` writes
REOPENED = "fulfillment.reopened"  # the existing «вернуть заявку» event (`app.workflows.fulfillment_reopen`)
BULK_REASON = "массовое закрытие: выдача 1:1, решение владельца 08.12.2026"
REVERT_REASON = "откат массового закрытия"
ACTOR = Actor(id=UUID(int=0), name="система", department="Система")

LISTED = (FulfillmentStatus.ISSUED, FulfillmentStatus.RETURNED, FulfillmentStatus.PARTLY_ISSUED)
CHANGED = "changed since the list"

# Read, never written: the stock and the kit lines must be the same after the run.
CHECKSUM_SQL = {
    "warehouse_lots": "SELECT COUNT(*), SUM(inbound), SUM(written_off), SUM(reserved) FROM warehouse_lots",
    "warehouse_writeoffs": "SELECT COUNT(*), SUM(quantity) FROM warehouse_writeoffs",
    "fulfillment_lines": "SELECT COUNT(*), SUM(reserved), SUM(issued), "
                         "SUM(returned_good + defective_returned + defective_missing) FROM fulfillment_lines",
}


class BulkCloseRefused(RuntimeError):
    """The run writes nothing: the stock checksum moved or the data changed while writing."""


@dataclass(frozen=True)
class Excluded:
    request_id: UUID
    number: str
    status: str
    reasons: tuple[str, ...]


@dataclass
class RunResult:
    mode: str  # close | revert
    apply: bool
    done: list[FulfillmentRequest] = field(default_factory=list)  # closed (or reverted) — as written
    excluded: list[Excluded] = field(default_factory=list)
    before: dict[str, int] = field(default_factory=dict)
    after: dict[str, int] = field(default_factory=dict)
    checksum_before: dict[str, tuple[str, ...]] = field(default_factory=dict)
    checksum_after: dict[str, tuple[str, ...]] = field(default_factory=dict)
    audit_written: int = 0
    dates_ok: int = 0  # read back from the table: closed → ЗАКРЫТА = ВЫДАНА; reverted → «КБ Выдана» without ЗАКРЫТА


def reasons_of(request: FulfillmentRequest) -> tuple[str, ...]:
    """Why a request may not be bulk-closed; empty — it qualifies."""
    reasons: list[str] = []
    if request.status is not FulfillmentStatus.ISSUED:
        reasons.append("status")
    if any(line.reserved != 0 for line in request.lines):
        reasons.append("reserved_left")
    if any(line.issued == 0 and line.requirement > 0 for line in request.lines):
        reasons.append("line_not_issued")
    if any(line.returned_good + line.defective_returned + line.defective_missing > 0 for line in request.lines):
        reasons.append("has_return")
    if request.at_issued is None:  # ЗАКРЫТА = ВЫДАНА: without the issue date there is nothing to put there
        reasons.append("no_at_issued")
    return tuple(reasons)


def read_ids(path: Path) -> list[UUID]:
    """One UUID per line; blank lines and «#» comments are skipped. A bad line refuses the whole file."""
    ids: list[UUID] = []
    for number, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), start=1):
        value = raw.strip()
        if not value or value.startswith("#"):
            continue
        try:
            ids.append(UUID(value))
        except ValueError as error:
            raise ValueError(f"{path}:{number}: не UUID «{value}»") from error
    return list(dict.fromkeys(ids))


def write_ids(path: Path, requests: list[FulfillmentRequest]) -> None:
    path.write_text("".join(f"{request.id}\n" for request in requests), encoding="utf-8", newline="\n")


def status_counts(session: Session) -> dict[str, int]:
    rows = session.execute(
        select(FulfillmentRequestRow.status, func.count()).group_by(FulfillmentRequestRow.status)
    )
    return {status: count for status, count in rows}


def stock_checksum(session: Session) -> dict[str, tuple[str, ...]]:
    return {
        name: tuple(str(value) for value in session.execute(text(sql)).one())
        for name, sql in CHECKSUM_SQL.items()
    }


def _audit_count(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(AuditEventRow)) or 0


def _last_event(session: Session, request_id: UUID) -> AuditEventRow | None:
    return session.scalars(
        select(AuditEventRow)
        .where(AuditEventRow.aggregate_id == request_id)
        .order_by(AuditEventRow.occurred_at.desc(), AuditEventRow.id.desc())
        .limit(1)
    ).first()


def _audit(uow, request: FulfillmentRequest, event_type: str, now: datetime, details: dict[str, str]) -> None:
    uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=request.id, event_type=event_type, actor=ACTOR,
                             occurred_at=now, details=details))


def _candidates(uow, ids: list[UUID] | None) -> list[FulfillmentRequest]:
    """The requests looked at: every one in a listed status, or exactly the ids of the list (any status)."""
    query = select(FulfillmentRequestRow.id).order_by(FulfillmentRequestRow.number)
    if ids is None:
        query = query.where(FulfillmentRequestRow.status.in_([status.value for status in LISTED]))
    else:
        query = query.where(FulfillmentRequestRow.id.in_(ids))
    return [uow.fulfillment.get(request_id) for request_id in uow.session.scalars(query)]


def _close(uow, result: RunResult, ids: list[UUID] | None, now: datetime) -> None:
    requests = _candidates(uow, ids)
    if ids is not None:
        found = {request.id for request in requests}
        result.excluded += [Excluded(request_id, "—", "—", ("not_found",)) for request_id in ids if request_id not in found]
    for request in requests:
        reasons = reasons_of(request)
        if reasons:
            if ids is not None:
                reasons = (CHANGED, *reasons)
            result.excluded.append(Excluded(request.id, request.number, request.status.value, reasons))
            continue
        # The domain step of `close_issued` («КБ Выдана» only, version + 1); ЗАКРЫТА = ВЫДАНА instead of stamped(now).
        closed = replace(request.close_issued(), at_closed=request.at_issued)
        uow.fulfillment.add(closed)
        _audit(uow, closed, CLOSED, now, {
            "reason": BULK_REASON,
            "previous_status": request.status.value,
            "at_closed": closed.at_closed.isoformat(),
        })
        result.audit_written += 1
        result.done.append(closed)


def _is_bulk_close(event: AuditEventRow | None) -> bool:
    return event is not None and event.event_type == CLOSED and (event.details or {}).get("reason") == BULK_REASON


def _revert(uow, result: RunResult, ids: list[UUID], now: datetime) -> None:
    requests = {request.id: request for request in _candidates(uow, ids)}
    for request_id in ids:
        request = requests.get(request_id)
        if request is None:
            result.excluded.append(Excluded(request_id, "—", "—", ("not_found",)))
            continue
        if request.status is not FulfillmentStatus.DONE:
            result.excluded.append(Excluded(request.id, request.number, request.status.value, ("status",)))
            continue
        if not _is_bulk_close(_last_event(uow.session, request.id)):
            result.excluded.append(Excluded(request.id, request.number, request.status.value, ("not_bulk_closed",)))
            continue
        # No domain transition leads from «Готово» back: this one-off undo is kept here, next to the close it undoes.
        reopened = replace(request, status=FulfillmentStatus.ISSUED, at_closed=None, version=request.version + 1)
        uow.fulfillment.add(reopened)
        _audit(uow, reopened, REOPENED, now, {"reason": REVERT_REASON, "previous_status": request.status.value})
        result.audit_written += 1
        result.done.append(reopened)


def run(uow_factory, now: datetime, *, apply: bool, revert: bool = False,
        ids: list[UUID] | None = None) -> RunResult:
    if revert and ids is None:
        raise ValueError("--revert — только по списку (--ids-file)")
    result = RunResult(mode="revert" if revert else "close", apply=apply)
    with uow_factory() as uow:
        session = uow.session
        result.before = status_counts(session)
        result.checksum_before = stock_checksum(session)
        audit_before = _audit_count(session)
        if revert:
            _revert(uow, result, ids, now)
        else:
            _close(uow, result, ids, now)
        session.flush()
        result.after = status_counts(session)
        result.checksum_after = stock_checksum(session)
        if result.checksum_after != result.checksum_before:
            raise BulkCloseRefused("Склад или позиции заявок изменились за прогон — ничего не записано")
        if _audit_count(session) - audit_before != result.audit_written:
            raise BulkCloseRefused("Число записанных событий журнала не сходится — ничего не записано")
        result.dates_ok = _dates_ok(session, result)
        if result.dates_ok != len(result.done):
            raise BulkCloseRefused("Даты в таблице не сходятся с ожидаемыми — ничего не записано")
        if apply:
            uow.commit()
    return result


def _dates_ok(session: Session, result: RunResult) -> int:
    """Count, from the table itself, the processed rows whose dates are as intended (not from the objects in memory)."""
    ids = [request.id for request in result.done]
    if not ids:
        return 0
    row = FulfillmentRequestRow
    if result.mode == "close":
        wanted = (row.status == FulfillmentStatus.DONE.value) & (row.at_closed == row.at_issued)
    else:
        wanted = (row.status == FulfillmentStatus.ISSUED.value) & row.at_closed.is_(None)
    return int(session.scalar(select(func.count()).select_from(row).where(row.id.in_(ids), wanted)) or 0)


def format_result(result: RunResult) -> str:
    verb = {"close": ("Закрыть", "Закрыто"), "revert": ("Вернуть в «КБ Выдана»", "Возвращено")}[result.mode]
    head = verb[1] if result.apply else f"{verb[0]} (проверка, ничего не записано)"
    lines = [f"{head}: {len(result.done)}"]
    for request in result.done:
        when = request.at_closed.isoformat() if request.at_closed else "—"
        lines.append(f"  {request.number}  {request.kind.value:5}  ЗАКРЫТА {when}  {request.purpose}")
    lines.append(f"Исключено: {len(result.excluded)}")
    for item in result.excluded:
        lines.append(f"  {item.number}  «{item.status}»  {', '.join(item.reasons)}  {item.request_id}")
    lines.append("Статусы до → после:")
    for status in sorted(set(result.before) | set(result.after)):
        lines.append(f"  {status}: {result.before.get(status, 0)} → {result.after.get(status, 0)}")
    lines.append(f"Событий журнала {'записано' if result.apply else 'было бы записано'}: {result.audit_written}")
    check = "ЗАКРЫТА = ВЫДАНА, статус «Готово»" if result.mode == "close" else "статус «КБ Выдана», ЗАКРЫТА пусто"
    lines.append(f"Проверка по таблице ({check}): {result.dates_ok} из {len(result.done)}")
    same = result.checksum_before == result.checksum_after
    lines.append(f"Контрольная сумма склада и позиций {'не изменилась' if same else 'ИЗМЕНИЛАСЬ'}:")
    for name, values in result.checksum_before.items():
        lines.append(f"  {name}: {', '.join(values)} → {', '.join(result.checksum_after.get(name, ()))}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="записать (без флага — проверка без записи)")
    parser.add_argument("--revert", action="store_true", help="откат массового закрытия по --ids-file")
    parser.add_argument("--ids-file", type=Path, help="утверждённый список id заявок, по одному UUID в строке")
    parser.add_argument("--write-ids", type=Path, help="записать id подходящих заявок (для утверждения)")
    parser.add_argument("--database-url", default=os.getenv("ERP_DATABASE_URL", ""))
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.revert and args.ids_file is None:
        parser.error("--revert требует --ids-file")
    url = args.database_url.strip()
    if not url:
        print("Задайте ERP_DATABASE_URL (та же база, что у приложения)", file=sys.stderr)
        return 2
    try:
        ids = read_ids(args.ids_file) if args.ids_file else None
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 2
    from app.shared.clock import moscow_now

    engine = create_engine(url)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    try:
        result = run(lambda: SqlAlchemyFulfillmentUnitOfWork(sessions), moscow_now(),
                     apply=args.apply, revert=args.revert, ids=ids)
    except BulkCloseRefused as error:
        print(str(error), file=sys.stderr)
        return 1
    except StaleDataError:
        print("Заявка изменилась во время прогона — ничего не записано, запустите снова", file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    print(format_result(result))
    if args.write_ids:
        write_ids(args.write_ids, result.done)
        print(f"Список id ({len(result.done)}): {args.write_ids}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
