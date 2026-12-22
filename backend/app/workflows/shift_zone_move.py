"""Перевод календаря смен при смене пояса цеха — один раз, в день выпуска.

Часы смены (`production_shift`: начало, конец, перерывы; нет строки — смена по умолчанию 09:00–17:30) хранятся без пояса и
читаются по поясу цеха. Пояс цеха сменился — те же цифры значат другое время: 09:00 прежних часов — это 07:00 новых. Без
перевода план сдвинул бы рабочий день на разницу поясов, а уже сохранённые окна (они — моменты) оказались бы вне смены.

Команда сдвигает начало, конец и перерывы на разницу поясов В ДЕНЬ ПЕРЕХОДА, пишет событие журнала
`production.shift_zone_converted` (было → стало, пояса, день) и второй раз не выполняется: событие с тем же новым поясом уже
есть. Праздники, отсутствия и рабочие дни недели — даты, их не трогает. Окна плана не трогает: это моменты. Сколько окон
стоит после следующего перевода часов (там разница поясов уже другая) — печатает.

`--revert` отменяет ровно свой записанный перевод: возвращает часы «было» из события и пишет второе событие
`production.shift_zone_reverted` — после него перевод снова можно выполнить. Нужен при откате версии (запустить ДО отката кода)
и при повторном выпуске, если часы после отката уже вернули руками: тогда снимается только отметка. Часы смены правили после
перевода — отказ: обратный перевод стёр бы правку.

    python -m app.workflows.shift_zone_move --from-zone <прежний пояс> --cutover 2026-12-23 --dry-run   # показать
    python -m app.workflows.shift_zone_move --from-zone <прежний пояс> --cutover 2026-12-23 --apply     # записать
    python -m app.workflows.shift_zone_move --revert --dry-run                                          # показать отмену
    python -m app.workflows.shift_zone_move --revert --apply                                            # отменить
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
from app.modules.production.infrastructure import (
    ProductionOperationOperatorRow,
    ProductionOperationRow,
    ProductionTaskRow,
)
from app.shared.clock import SHOP_TZ, shop_day, shop_midnight, shop_moment, shop_now, shop_today
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow

CONVERTED = "production.shift_zone_converted"
REVERTED = "production.shift_zone_reverted"
CALENDAR_SAVED = "production.calendar_replaced"
# Один календарь на цех — одна запись журнала на всех переводах.
CALENDAR_ID = uuid5(NAMESPACE_URL, "erp:production-shift")
ACTOR_NAME = "перевод календаря смен"
DAY = 24 * 60
# Записать можно только около дня выпуска: летняя дата, набранная зимой, сдвинула бы смену на час вместо двух.
CUTOVER_REACH = 3


class MoveRefused(ValueError):
    """Отказ по-русски; ничего не записано."""


@dataclass(frozen=True)
class LaterWindows:
    """Сохранённые окна плана, которые кончаются после следующего перевода часов: разница поясов там другая."""
    day: date
    minutes: int
    operations: int
    shares: int
    items: tuple[str, ...]


@dataclass(frozen=True)
class ShiftMove:
    before: WorkShift
    after: WorkShift
    minutes: int
    calendar_saved_at: datetime | None = None
    applied: bool = False
    later: LaterWindows | None = None


@dataclass(frozen=True)
class ShiftRevert:
    before: WorkShift
    after: WorkShift
    converted_at: datetime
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
            raise MoveRefused(f"{value:%H:%M} после перевода выходит за сутки, а смену через полночь календарь цеха не "
                              "хранит (начало раньше конца в один день) — решите, какие часы поставить, и задайте их в "
                              "календаре цеха сами")
        return time(moved // 60, moved % 60)
    return replace(shift, start=move(shift.start), finish=move(shift.finish),
                   breaks=tuple((move(start), move(finish)) for start, finish in shift.breaks))


def _hours(shift: WorkShift) -> dict[str, Any]:
    return {"start": f"{shift.start:%H:%M}", "finish": f"{shift.finish:%H:%M}",
            "breaks": [f"{start:%H:%M}–{finish:%H:%M}" for start, finish in shift.breaks]}


def _shift_with(shift: WorkShift, hours: dict[str, Any]) -> WorkShift:
    """Смена с часами из события журнала (`_hours`); дни недели и норма дня — как сейчас."""
    pairs = (value.split("–") for value in hours["breaks"])
    return replace(shift, start=time.fromisoformat(hours["start"]), finish=time.fromisoformat(hours["finish"]),
                   breaks=tuple((time.fromisoformat(start), time.fromisoformat(finish)) for start, finish in pairs))


def _standing(uow: Any) -> AuditEventRow | None:
    """Последний перевод, который не отменён."""
    rows = uow.session.scalars(select(AuditEventRow).where(
        AuditEventRow.event_type.in_((CONVERTED, REVERTED))).order_by(AuditEventRow.occurred_at.desc())).all()
    undone = {(row.details or {}).get("reverts") for row in rows if row.event_type == REVERTED}
    return next((row for row in rows if row.event_type == CONVERTED and str(row.id) not in undone), None)


def next_clock_change(old: ZoneInfo, cutover: date) -> tuple[date, int] | None:
    """Первый день после перехода, когда разница поясов другая, и какой она станет; за год не меняется — None."""
    minutes = offset_minutes(old, cutover)
    for ahead in range(1, 367):
        day = cutover + timedelta(days=ahead)
        if (changed := offset_minutes(old, day)) != minutes:
            return day, changed
    return None


def later_windows(uow: Any, old: ZoneInfo, cutover: date) -> LaterWindows | None:
    change = next_clock_change(old, cutover)
    if change is None:
        return None
    since = shop_midnight(change[0])
    operations = uow.session.execute(select(ProductionTaskRow.project, ProductionTaskRow.item).join(
        ProductionOperationRow, ProductionOperationRow.task_id == ProductionTaskRow.id).where(
        ProductionOperationRow.planned_finish > since)).all()
    shares = uow.session.execute(select(ProductionTaskRow.project, ProductionTaskRow.item).join(
        ProductionOperationRow, ProductionOperationRow.task_id == ProductionTaskRow.id).join(
        ProductionOperationOperatorRow, ProductionOperationOperatorRow.operation_id == ProductionOperationRow.id).where(
        ProductionOperationOperatorRow.planned_finish > since)).all()
    items = tuple(sorted({f"{project} · {item}" for project, item in (*operations, *shares)}))
    return LaterWindows(change[0], change[1], len(operations), len(shares), items)


def move_shift(old: ZoneInfo, cutover: date, uow_factory: Callable[[], Any], actor: Actor, now: datetime, *,
               apply: bool) -> ShiftMove:
    if old.key == SHOP_TZ.key:
        raise MoveRefused(f"Прежний пояс совпадает с поясом цеха ({SHOP_TZ.key}) — переводить нечего")
    minutes = offset_minutes(old, cutover)
    if minutes == 0:
        raise MoveRefused(f"{cutover:%d.%m.%Y} часы {old.key} и {SHOP_TZ.key} совпадают — переводить нечего")
    if apply and abs((cutover - shop_day(now)).days) > CUTOVER_REACH:
        raise MoveRefused(f"День перехода {cutover:%d.%m.%Y} дальше {CUTOVER_REACH} дней от сегодня ({shop_day(now):%d.%m.%Y}): "
                          "разница поясов зимой и летом разная — укажите день выпуска")
    with uow_factory() as uow:
        uow.calendar.lock()   # тот же замок, что у сохранения календаря: проверка и запись — одним действием
        done = _standing(uow)
        if done is not None and (done.details or {}).get("to_zone") == SHOP_TZ.key:
            raise MoveRefused(f"Часы смены уже переведены на {SHOP_TZ.key}: {shop_moment(done.occurred_at):%d.%m.%Y %H:%M}, "
                              f"{done.actor_name} — второй раз не переводятся (отменить тот перевод — --revert)")
        before = uow.calendar.shift()
        after = moved_shift(before, minutes)
        saved = uow.session.scalar(select(AuditEventRow.occurred_at).where(
            AuditEventRow.event_type == CALENDAR_SAVED).order_by(AuditEventRow.occurred_at.desc()).limit(1))
        later = later_windows(uow, old, cutover)
        if apply:
            uow.calendar.replace_shift(after)
            uow.audit.add(AuditEvent(
                id=uuid4(), aggregate_id=CALENDAR_ID, event_type=CONVERTED, actor=actor, occurred_at=now,
                details={"before": _hours(before), "after": _hours(after), "minutes": minutes, "from_zone": old.key,
                         "to_zone": SHOP_TZ.key, "cutover": cutover.isoformat()}))
            uow.commit()
        return ShiftMove(before, after, minutes, saved, applied=apply, later=later)


def revert_shift(uow_factory: Callable[[], Any], actor: Actor, now: datetime, *, apply: bool) -> ShiftRevert:
    """Отменить свой последний перевод: часы «было» из его события; второе событие снимает отметку."""
    with uow_factory() as uow:
        uow.calendar.lock()
        done = _standing(uow)
        if done is None:
            raise MoveRefused("Отменять нечего: в журнале нет перевода часов смены (или он уже отменён)")
        moved = done.details
        before = uow.calendar.shift()
        hours = _hours(before)
        if hours not in (moved["after"], moved["before"]):
            raise MoveRefused(
                f"Часы смены после перевода правили: сейчас {_line(hours)}, перевод ставил {_line(moved['after'])}. "
                "Отмена стёрла бы правку — поставьте прежние часы в календаре цеха сами и повторите: останется снять отметку")
        after = _shift_with(before, moved["before"])
        if apply:
            if after != before:
                uow.calendar.replace_shift(after)
            uow.audit.add(AuditEvent(
                id=uuid4(), aggregate_id=CALENDAR_ID, event_type=REVERTED, actor=actor, occurred_at=now,
                details={"before": hours, "after": moved["before"], "reverts": str(done.id),
                         "from_zone": moved["to_zone"], "to_zone": moved["from_zone"]}))
            uow.commit()
        return ShiftRevert(before, after, shop_moment(done.occurred_at), applied=apply)


def _line(hours: dict[str, Any]) -> str:
    return f"{hours['start']}–{hours['finish']}, перерывы: {', '.join(hours['breaks']) or 'нет'}"


SAVED, SHOWN = "Записано.", "Проверка без записи. Записать — та же команда с --apply."
ITEMS_SHOWN = 20


def report(move: ShiftMove, old: ZoneInfo, cutover: date) -> str:
    out = [f"Смена цеха: {old.key} → {SHOP_TZ.key} на {cutover:%d.%m.%Y}, сдвиг {move.minutes:+d} мин",
           f"  было:  {_line(_hours(move.before))}", f"  стало: {_line(_hours(move.after))}"]
    if move.calendar_saved_at is not None:
        out.append(f"  календарь последний раз сохраняли {move.calendar_saved_at:%d.%m.%Y %H:%M} — если часы смены уже "
                   "поправили под новый пояс, переводить не нужно")
    if (later := move.later) is not None:
        out.append(f"  с {later.day:%d.%m.%Y} (перевод часов) разница поясов {later.minutes:+d} мин, а не {move.minutes:+d}: "
                   f"сохранено окон плана после этого дня — этапов {later.operations}, долей монтажников {later.shares}")
        if later.items:
            more = f" и ещё {len(later.items) - ITEMS_SHOWN}" if len(later.items) > ITEMS_SHOWN else ""
            out.append(f"    {', '.join(later.items[:ITEMS_SHOWN])}{more}")
            out.append(f"    эти окна встанут на {later.minutes - move.minutes:+d} мин от часов смены — перепланировать, когда "
                       "решены летние часы смены")
    out.append(SAVED if move.applied else SHOWN)
    return "\n".join(out)


def revert_report(move: ShiftRevert) -> str:
    same = move.before == move.after
    return "\n".join([
        f"Отмена перевода часов смены от {move.converted_at:%d.%m.%Y %H:%M}",
        f"  сейчас: {_line(_hours(move.before))}", f"  станет: {_line(_hours(move.after))}",
        *(["  часы уже прежние — снимается только отметка о переводе"] if same else []),
        SAVED if move.applied else SHOWN])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Перевод часов смены цеха при смене пояса: один раз, в день выпуска. "
                                                 "Сначала --dry-run.")
    parser.add_argument("--from-zone", help="прежний пояс (имя IANA), по которому вводили часы смены")
    parser.add_argument("--revert", action="store_true",
                        help="отменить свой записанный перевод: вернуть часы «было» и снять отметку")
    parser.add_argument("--cutover", type=date.fromisoformat, help="день перехода ГГГГ-ММ-ДД (по умолчанию — сегодня)")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="только показать было и стало")
    mode.add_argument("--apply", action="store_true", help="записать и отметить в журнале")
    args = parser.parse_args(argv)
    if args.revert and (args.from_zone or args.cutover):
        parser.error("--revert берёт прежние часы и пояс из журнала: --from-zone и --cutover не нужны")
    if not args.revert and not args.from_zone:
        parser.error("нужен --from-zone — прежний пояс")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        old = None if args.revert else ZoneInfo(args.from_zone)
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
    factory, actor = build_production_uow_factory(engine), Actor(id=uuid4(), name=ACTOR_NAME, department="")
    try:
        text = (revert_report(revert_shift(factory, actor, shop_now(), apply=args.apply)) if old is None else
                report(move_shift(old, cutover, factory, actor, shop_now(), apply=args.apply), old, cutover))
    except MoveRefused as error:
        print(f"ОТКАЗ: {error}. Ничего не записано.")
        return 1
    finally:
        engine.dispose()
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
