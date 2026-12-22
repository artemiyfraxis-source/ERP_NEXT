"""Перевод календаря смен при смене пояса цеха — один раз, в день выпуска.

Часы смены (`production_shift`: начало, конец, перерывы; нет строки — смена по умолчанию 09:00–17:30) хранятся без пояса и
читаются по поясу цеха. Пояс цеха сменился — те же цифры значат другое время: 09:00 прежних часов — это 07:00 новых. Без
перевода план сдвинул бы рабочий день на разницу поясов, а уже сохранённые окна (они — моменты) оказались бы вне смены.

Команда сдвигает начало, конец и перерывы на разницу поясов В ДЕНЬ ПЕРЕХОДА, пишет событие журнала
`production.shift_zone_converted` (было → стало, пояса, день) и второй раз не выполняется: событие с тем же новым поясом уже
есть. Праздники, отсутствия и рабочие дни недели — даты, их не трогает. Окна плана не трогает: это моменты.

    python -m app.workflows.shift_zone_move --from-zone <прежний пояс> --cutover 2026-12-23 --dry-run   # показать
    python -m app.workflows.shift_zone_move --from-zone <прежний пояс> --cutover 2026-12-23 --apply     # записать
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
import os
import sys
from typing import Any
from uuid import NAMESPACE_URL, uuid4, uuid5
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select

from app.modules.production.domain import WorkShift
from app.shared.clock import SHOP_TZ, shop_now, shop_today
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow

CONVERTED = "production.shift_zone_converted"
CALENDAR_SAVED = "production.calendar_replaced"
# Один календарь на цех — одна запись журнала на всех переводах.
CALENDAR_ID = uuid5(NAMESPACE_URL, "erp:production-shift")
ACTOR_NAME = "перевод календаря смен"
DAY = 24 * 60


class MoveRefused(ValueError):
    """Отказ по-русски; ничего не записано."""


@dataclass(frozen=True)
class ShiftMove:
    before: WorkShift
    after: WorkShift
    minutes: int
    calendar_saved_at: datetime | None = None
    applied: bool = False


def offset_minutes(old: ZoneInfo, day: date) -> int:
    """На сколько минут часы цеха отличаются от прежних в этот день (в полдень: вдали от ночного перевода часов)."""
    noon = datetime.combine(day, time(12))
    was, now = noon.replace(tzinfo=old).utcoffset(), noon.replace(tzinfo=SHOP_TZ).utcoffset()
    return int((now - was) / timedelta(minutes=1))


def moved_shift(shift: WorkShift, minutes: int) -> WorkShift:
    def move(value: time) -> time:
        moved = value.hour * 60 + value.minute + minutes
        if not 0 <= moved < DAY:
            raise MoveRefused(f"{value:%H:%M} после перевода выходит за сутки — задайте часы смены в календаре цеха вручную")
        return time(moved // 60, moved % 60)
    return replace(shift, start=move(shift.start), finish=move(shift.finish),
                   breaks=tuple((move(start), move(finish)) for start, finish in shift.breaks))


def _hours(shift: WorkShift) -> dict[str, Any]:
    return {"start": f"{shift.start:%H:%M}", "finish": f"{shift.finish:%H:%M}",
            "breaks": [f"{start:%H:%M}–{finish:%H:%M}" for start, finish in shift.breaks]}


def move_shift(old: ZoneInfo, cutover: date, uow_factory: Callable[[], Any], actor: Actor, now: datetime, *,
               apply: bool) -> ShiftMove:
    if old.key == SHOP_TZ.key:
        raise MoveRefused(f"Прежний пояс совпадает с поясом цеха ({SHOP_TZ.key}) — переводить нечего")
    minutes = offset_minutes(old, cutover)
    if minutes == 0:
        raise MoveRefused(f"{cutover:%d.%m.%Y} часы {old.key} и {SHOP_TZ.key} совпадают — переводить нечего")
    with uow_factory() as uow:
        uow.calendar.lock()   # тот же замок, что у сохранения календаря: проверка и запись — одним действием
        done = uow.session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == CONVERTED).order_by(AuditEventRow.occurred_at.desc())).all()
        for row in done:
            if (row.details or {}).get("to_zone") == SHOP_TZ.key:
                raise MoveRefused(f"Часы смены уже переведены на {SHOP_TZ.key}: {row.occurred_at:%d.%m.%Y %H:%M}, "
                                  f"{row.actor_name} — второй раз не переводятся")
        before = uow.calendar.shift()
        after = moved_shift(before, minutes)
        saved = uow.session.scalar(select(AuditEventRow.occurred_at).where(
            AuditEventRow.event_type == CALENDAR_SAVED).order_by(AuditEventRow.occurred_at.desc()).limit(1))
        if apply:
            uow.calendar.replace_shift(after)
            uow.audit.add(AuditEvent(
                id=uuid4(), aggregate_id=CALENDAR_ID, event_type=CONVERTED, actor=actor, occurred_at=now,
                details={"before": _hours(before), "after": _hours(after), "minutes": minutes, "from_zone": old.key,
                         "to_zone": SHOP_TZ.key, "cutover": cutover.isoformat()}))
            uow.commit()
        return ShiftMove(before, after, minutes, saved, applied=apply)


def report(move: ShiftMove, old: ZoneInfo, cutover: date) -> str:
    def line(shift: WorkShift) -> str:
        hours = _hours(shift)
        return f"{hours['start']}–{hours['finish']}, перерывы: {', '.join(hours['breaks']) or 'нет'}"
    out = [f"Смена цеха: {old.key} → {SHOP_TZ.key} на {cutover:%d.%m.%Y}, сдвиг {move.minutes:+d} мин",
           f"  было:  {line(move.before)}", f"  стало: {line(move.after)}"]
    if move.calendar_saved_at is not None:
        out.append(f"  календарь последний раз сохраняли {move.calendar_saved_at:%d.%m.%Y %H:%M} — если часы смены уже "
                   "поправили под новый пояс, переводить не нужно")
    out.append("Записано." if move.applied else "Проверка без записи. Записать — та же команда с --apply.")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Перевод часов смены цеха при смене пояса: один раз, в день выпуска. "
                                                 "Сначала --dry-run.")
    parser.add_argument("--from-zone", required=True, help="прежний пояс (имя IANA), по которому вводили часы смены")
    parser.add_argument("--cutover", type=date.fromisoformat, help="день перехода ГГГГ-ММ-ДД (по умолчанию — сегодня)")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="только показать было и стало")
    mode.add_argument("--apply", action="store_true", help="записать и отметить в журнале")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        old = ZoneInfo(args.from_zone)
    except (ZoneInfoNotFoundError, ValueError):
        print(f"Неизвестный пояс «{args.from_zone}»: нужно имя IANA", file=sys.stderr)
        return 2
    url = os.getenv("ERP_DATABASE_URL", "").strip()
    if not url:
        print("Задайте ERP_DATABASE_URL (та же база, что у приложения)", file=sys.stderr)
        return 2
    from app.database import build_engine, build_production_uow_factory

    engine = build_engine(url)
    cutover = args.cutover or shop_today()
    try:
        move = move_shift(old, cutover, build_production_uow_factory(engine),
                          Actor(id=uuid4(), name=ACTOR_NAME, department=""), shop_now(), apply=args.apply)
    except MoveRefused as error:
        print(f"ОТКАЗ: {error}. Ничего не записано.")
        return 1
    finally:
        engine.dispose()
    print(report(move, old, cutover))
    return 0


if __name__ == "__main__":
    sys.exit(main())
