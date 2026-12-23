"""Daily owner jobs of SUPPLYMAP OwnerTick.gs that only read business data and write to the inbox.

- OP-4 `dailyOverdueDigest_` (OwnerTick.gs:377-431): once a day, «что горит» — overdue purchase
  deadlines of requests plus receiving lines stuck in «Ожидание»/«Карантин».
- `quarantineEscalations_` (OwnerTick.gs:586-624): once a day, a line in «Карантин» for
  ≥ QUARANTINE_DAYS_DISPOSAL calendar days → one notification asking for the disposal decision.
- OP-5 `alertOnErrors_` (OwnerTick.gs:655-681): new background failures (dead-lettered outbox
  messages) → admins, deduplicated by signature with a 6 h cooldown; the first run only seeds.

The jobs read Requests, Procurement and Receiving tables read-only (a cross-module read model, like
the other adapters in `app/workflows`); they never change a business row. Their day gates and marks
live in `operations_job_marks` (SUPPLYMAP ScriptProperties). The only inbox write is the digest's own: a new day's
digest retires the unread digests of the days before (SH-08).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
import hashlib
import json
from collections.abc import Sequence

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.modules.operations.infrastructure import NotificationRow, SqlAlchemyJobMarks, SqlAlchemyOperationsRepository
from app.modules.procurement.infrastructure import ProcurementLineRow
from app.modules.receiving.domain import QUARANTINE_WORKDAYS, ReceivingStatus, workdays_between
from app.modules.receiving.infrastructure import ReceivingLineRow
from app.modules.requests.infrastructure import RequestRow
from app.shared.notifications import (
    SUPPLY_AUDIENCE,
    TECHNOLOGIST_AUDIENCE,
    notification_requested,
    place,
    publish_notification,
)
from app.shared.clock import shop_day
from app.shared.persistence import SqlAlchemyOutboxRepository

# Config.gs:228 QUAR_DAYS_DISPOSAL.
QUARANTINE_DAYS_DISPOSAL = 90
# Config.gs:231 QUAR_DISPOSAL_EMAILS = Виктор (снабжение) + Артемий («Технолог»).
DISPOSAL_AUDIENCES = (TECHNOLOGIST_AUDIENCE, SUPPLY_AUDIENCE)
# Config.gs:238 OVERDUE_DIGEST_EMAILS = [] and CONFIG.ERROR_ALERT_EMAIL = '' → the owner of the
# script. ERP has no «owner» account; the owner's alerts go to the superadministrators and administrators
# (the technologist audience). Решено агентом — проверить.
OWNER_AUDIENCES = (TECHNOLOGIST_AUDIENCE,)
# CONFIG.ERROR_ALERT_COOLDOWN_H || 6.
ERROR_ALERT_COOLDOWN = timedelta(hours=6)
DIGEST_SHOWN = 3  # examples per line of the daily digest; the full lists are on «Заявки» and «Приёмка»
# overdueDigestText_: ['Закрыто', 'Отменено'] are not overdue.
_FINISHED_REQUEST_STATUSES = ("Закрыто", "Отменено")
# Config.gs PURCHASE_TO_REQUEST_STATUS: the request status SUPPLYMAP back-synced from its purchase row.
_PURCHASE_TO_REQUEST_STATUS = {
    "Отменено": "Отменено",
    "Готово": "Закрыто",
    "В пути": "В пути",
    "Согласование": "Согласование",
}

_DIGEST_GATE = "last_overdue_digest"
DIGEST_KIND = "digest"
_ESCALATION_GATE = "last_quar_escalation"
_DISPOSAL_MARKS = "quarantine_notified"
_ERROR_MARKS = "error_alerted"


def disposal_label() -> str:
    """quarDisposalLabel_: «3 мес» from QUAR_DAYS_DISPOSAL."""
    return f"{round(QUARANTINE_DAYS_DISPOSAL / 30)} мес"


def _dmy(day: date) -> str:
    return day.strftime("%d.%m.%Y")


@dataclass(frozen=True)
class _Overdue:
    legacy_id: str
    name: str
    deadline: date
    days: int
    status: str


def _request_status(request: RequestRow, purchase_statuses: Sequence[str]) -> str:
    """syncRequestStatusFromPurchase_: a mapped purchase status wins, else the request's own.

    A split request has several purchase lines; their statuses are joined, and it is finished only
    when every part is «Закрыто»/«Отменено».
    """
    if not purchase_statuses:
        return request.status
    return " / ".join(dict.fromkeys(
        _PURCHASE_TO_REQUEST_STATUS.get(status, request.status) for status in purchase_statuses
    ))


def overdue_requests(session: Session, today: date) -> list[_Overdue]:
    requests = list(session.scalars(
        select(RequestRow).where(
            RequestRow.procurement_deadline < today,
            RequestRow.status.not_in(_FINISHED_REQUEST_STATUSES),
        )
    ))
    if not requests:
        return []
    purchase: dict[object, list[str]] = {}
    for request_id, status in session.execute(
        select(ProcurementLineRow.source_request_id, ProcurementLineRow.status)
        .where(ProcurementLineRow.source_request_id.in_([row.id for row in requests]))
        .order_by(ProcurementLineRow.created_at, ProcurementLineRow.id)
    ):
        purchase.setdefault(request_id, [])
        if status not in purchase[request_id]:
            purchase[request_id].append(status)
    found: list[_Overdue] = []
    for request in requests:
        status = _request_status(request, purchase.get(request.id, []))
        if all(part in _FINISHED_REQUEST_STATUSES for part in status.split(" / ")):
            continue
        found.append(_Overdue(
            legacy_id=request.legacy_id,
            name=request.name or request.designation or "",
            deadline=request.procurement_deadline,
            days=(today - request.procurement_deadline).days,
            status=status,
        ))
    # overdueRows_: the most overdue first.
    found.sort(key=lambda item: (-item.days, item.legacy_id))
    return found


# WAITLIST_TABS (Config.gs): «ОЖ.ЦАР» is read before «ОЖ.ЖУК».
_WAREHOUSE_ORDER = ("ЦАР", "ЖУК")


def _stuck_receiving(session: Session) -> list[ReceivingLineRow]:
    rows = list(session.scalars(
        select(ReceivingLineRow)
        .where(ReceivingLineRow.status.in_((ReceivingStatus.WAITING.value, ReceivingStatus.QUARANTINE.value)))
        .order_by(ReceivingLineRow.created_at, ReceivingLineRow.id)
    ))
    order = {code: index for index, code in enumerate(_WAREHOUSE_ORDER)}
    return sorted(rows, key=lambda row: order.get(row.warehouse, len(order)))


def _many(count: int, forms: tuple[str, str, str]) -> str:
    tail = count % 100
    form = forms[2] if 10 < tail < 20 else forms[0] if tail % 10 == 1 else forms[1] if 2 <= tail % 10 <= 4 else forms[2]
    return f"{count} {form}"


def _first(items: list[str]) -> str:
    """The first few of a list and how many more: the digest is a count with examples, not the list (SHELL-19)."""
    shown = ", ".join(items[:DIGEST_SHOWN])
    return f"{shown} и ещё {len(items) - DIGEST_SHOWN}" if len(items) > DIGEST_SHOWN else shown


@dataclass(frozen=True)
class DigestPart:
    """One part of the daily digest — its own notification, so each leads to the screen that lists its items (review
    of #1316: overdue purchases, nonconformities and quarantine went to one place)."""

    key: str
    title: str
    body: str
    link: dict[str, str]


def digest_parts(session: Session, today: date) -> list[DigestPart]:
    """overdueDigestText_ as up to three short notifications — how many and the first few; the lists themselves are on
    the screens (SHELL-19: 88 overdue items in one cut line). [] when nothing is burning."""
    parts: list[DigestPart] = []
    overdue = overdue_requests(session, today)
    if overdue:
        items = [
            f"{item.legacy_id} {item.name or '—'} (срок {_dmy(item.deadline)}, {item.days} дн., {item.status or '—'})"
            for item in overdue
        ]
        # «Заявки» has no overdue filter (and «Снабжение» is not this module's): the text says how to see them.
        parts.append(DigestPart(
            "overdue", f"Сводка: просрочен срок закупки — {_many(len(overdue), ('заявка', 'заявки', 'заявок'))}",
            f"Дольше всех: {_first(items)}.\nВесь список — «Заявки», сортировка по столбцу «Дедлайн».",
            place("requests"),
        ))
    quarantine: list[tuple[bool, str]] = []
    waiting: list[str] = []
    for line in _stuck_receiving(session):
        ref = line.inspected_on  # АКТ ВК ДАТА — the date the nonconformity was fixed
        if line.status == ReceivingStatus.WAITING.value:
            wait = f", {workdays_between(ref, today)} из {QUARANTINE_WORKDAYS} р.д." if ref else ""
            waiting.append(f"{line.legacy_id} {line.name} ({line.warehouse}{wait})")
            continue
        days = (today - ref).days if ref else None
        stay = f", {days} дн." if days is not None else ""
        quarantine.append((days is not None and days >= QUARANTINE_DAYS_DISPOSAL,
                           f"{line.legacy_id} {line.name} ({line.warehouse}{stay})"))
    if waiting:
        parts.append(DigestPart(
            "waiting", f"Сводка: ждут решения по несоответствию — {len(waiting)}",
            f"{_first(waiting)}.\nСписок — «Приёмка», статус «Ожидание».", place("receiving"),
        ))
    if quarantine:
        old = sum(1 for due, _ in quarantine if due)
        due = f"Дольше {disposal_label()} — {old}, нужно решение об утилизации.\n" if old else ""
        # The ones that need the decision first.
        ordered = [text for _, text in sorted(quarantine, key=lambda pair: not pair[0])]
        parts.append(DigestPart(
            "quarantine", f"Сводка: в карантине — {len(quarantine)}",
            f"{due}{_first(ordered)}.\nСписок — «Приёмка», статус «Карантин».", place("receiving"),
        ))
    return parts


def retire_stale_digests(session: Session, now: datetime) -> int:
    """SH-08: the digest is a state, not an event — today's run replaces the days before. Every still unread digest
    delivered before `now` is marked read (never deleted; one already read keeps its own time), so the bell counts what
    is new and 22 days of «просрочен срок закупки — 88 заявок» do not pile up. On a day when nothing is burning the old
    digest is stale too and is retired the same way. Returns how many rows were marked."""
    result = session.execute(
        update(NotificationRow)
        .where(NotificationRow.kind == DIGEST_KIND, NotificationRow.read_at.is_(None), NotificationRow.created_at < now)
        .values(read_at=now)
        .execution_options(synchronize_session=False)
    )
    return int(result.rowcount or 0)


def done_for(mark: str | None, today: date) -> bool:
    """The day-gated job already ran for `today` or for the NEXT day: the shop day can step back once when the shop zone
    moves west (Moscow → Berlin, 22.12.2026, between 22:00 and 24:00 Berlin) — `==` would send that day twice. A mark
    further ahead is not a real day (a broken clock) and an unreadable one is no mark: the job runs."""
    try:
        marked = date.fromisoformat(str(mark)) if mark else None
    except ValueError:
        return False
    return marked is not None and today <= marked <= today + timedelta(days=1)


def daily_overdue_digest(now: datetime, sessions: sessionmaker[Session]) -> bool:
    """dailyOverdueDigest_, once a day. The parts are computed first; then the day mark, retiring the earlier digests
    (`retire_stale_digests`) and publishing today's go in ONE commit (SH-08 review): if computing or publishing fails,
    nothing is written — the old digests stay unread (their warning is still the latest one) and, the day not being
    marked, the next run of the same day tries again. SUPPLYMAP marked the day before sending so that a failure was not
    repeated; here a repeat is harmless (one notification per part and day: the outbox key carries the date), and losing
    the day's digest is not."""
    today = shop_day(now)
    with sessions() as session:
        marks = SqlAlchemyJobMarks(session)
        if done_for(marks.get(_DIGEST_GATE), today):
            return False
        parts = digest_parts(session, today)
        marks.put(_DIGEST_GATE, today.isoformat(), now)
        retire_stale_digests(session, now)
        outbox = SqlAlchemyOutboxRepository(session)
        published = [publish_notification(outbox, notification_requested(
            key=f"digest:{today.isoformat()}:{part.key}",
            now=now,
            title=part.title,
            body=part.body,
            kind=DIGEST_KIND,
            audiences=OWNER_AUDIENCES,
            link=part.link,
        )) for part in parts]
        session.commit()
        return any(published)


def _load_json(marks: SqlAlchemyJobMarks, key: str) -> dict | None:
    raw = marks.get(key)
    if raw is None:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def quarantine_escalations(now: datetime, sessions: sessionmaker[Session]) -> int:
    """quarantineEscalations_: one disposal notification per stay in «Карантин» ≥ 90 days."""
    today = shop_day(now)
    sent = 0
    with sessions() as session:
        marks = SqlAlchemyJobMarks(session)
        if done_for(marks.get(_ESCALATION_GATE), today):
            return 0
        marks.put(_ESCALATION_GATE, today.isoformat(), now)
        notified = _load_json(marks, _DISPOSAL_MARKS) or {}
        outbox = SqlAlchemyOutboxRepository(session)
        seen: set[str] = set()
        changed = False
        for line in _stuck_receiving(session):
            if line.status != ReceivingStatus.QUARANTINE.value or line.inspected_on is None:
                continue
            key = str(line.id)
            seen.add(key)
            days = (today - line.inspected_on).days
            if notified.get(key) or days < QUARANTINE_DAYS_DISPOSAL:
                continue
            nature = ", ".join(line.nonconformities or [])
            publish_notification(outbox, notification_requested(
                key=f"receiving:{line.id}:disposal:{today.isoformat()}",
                now=now,
                title=f"Карантин ≥{disposal_label()} — нужно решение об утилизации — {line.legacy_id}",
                body=(
                    f"{line.legacy_id} · {line.name or '—'} ({line.warehouse})\n"
                    f"В Карантине {days} дн. (с {_dmy(line.inspected_on)})."
                    + (f"\nХарактер несоответствия: {nature}" if nature else "")
                    + f"\n\nРешение о выводе из карантина за {disposal_label()} не получено — по регламенту "
                    "требуется решение об утилизации."
                ),
                kind="disposal",
                reference=line.legacy_id,
                audiences=DISPOSAL_AUDIENCES,
                link=place("receiving"),
            ))
            notified[key] = {"d": True}
            changed = True
            sent += 1
        # A line that left «Карантин» loses its mark: a new stay counts again.
        for key in [key for key in notified if key not in seen]:
            del notified[key]
            changed = True
        if changed:
            marks.put(_DISPOSAL_MARKS, json.dumps(notified, sort_keys=True), now)
        session.commit()
    return sent


def _signature(topic: str, error: str) -> str:
    return hashlib.sha1(f"{topic}|{error}".encode()).hexdigest()


def alert_on_dead_letters(now: datetime, sessions: sessionmaker[Session]) -> int:
    """alertOnErrors_: a digest of NEW failure signatures to admins, 6 h cooldown per signature.

    Every present signature is re-stamped on each run, so a failure that stays in the outbox is
    announced once; the first run only seeds the current ones (history is not sent).
    """
    stamp = now.timestamp()
    cooldown = ERROR_ALERT_COOLDOWN.total_seconds()
    with sessions() as session:
        marks = SqlAlchemyJobMarks(session)
        alerted = _load_json(marks, _ERROR_MARKS)
        first_run = alerted is None
        alerted = alerted or {}
        digest: list[str] = []
        for topic, error, count in SqlAlchemyOperationsRepository(session).dead_letter_signatures():
            signature = _signature(topic, error)
            if not first_run and stamp - float(alerted.get(signature, 0)) > cooldown:
                digest.append(f"{topic}" + (f" (×{count})" if count > 1 else "") + f": {error}")
            alerted[signature] = stamp
        alerted = {key: value for key, value in alerted.items() if stamp - float(value) <= cooldown * 4}
        marks.put(_ERROR_MARKS, json.dumps(alerted, sort_keys=True), now)
        if not first_run and digest:
            publish_notification(SqlAlchemyOutboxRepository(session), notification_requested(
                key=f"error-alert:{now.isoformat()}",
                now=now,
                title=f"Ошибки фоновых задач ({len(digest)})",
                body="Не доставлены после всех попыток:\n" + "\n".join(digest),
                kind="error",
                audiences=OWNER_AUDIENCES,
                link=place("operations"),
            ))
        session.commit()
        return 0 if first_run else len(digest)
