"""Часы смены при смене пояса цеха и при переводе часов.

Часы смены (`production_shift`: начало, конец, перерывы; нет строки — смена по умолчанию 09:00–17:30) хранятся без пояса и
читаются по поясу цеха. Пояс цеха сменился — те же цифры значат другое время: 09:00 прежних часов — это 07:00 новых. Без
перевода план сдвинул бы рабочий день на разницу поясов, а уже сохранённые окна (они — моменты) оказались бы вне смены.

Три действия, каждое сначала показывает (запись — только с `--apply`):

- `--from-zone <прежний пояс>` — первый перевод в день выпуска: начало, конец и перерывы сдвигаются на разницу поясов в день
  перехода. Второй раз не выполняется.
- `--realign --anchor-zone <тот же пояс>` — два раза в год, в день перевода часов (решение 22.12.2026: цех живёт по часам
  пояса без летнего времени, поэтому его настоящие часы не должны меняться). Сдвиг = разница поясов в новый день минус всё,
  что уже сдвинули прежние переводы: весной +60 минут, осенью −60. На один день — один раз.
- `--revert` — отменить ровно последний свой перевод: вернуть часы «было» из журнала и снять отметку. Нужен при откате версии
  (запустить ДО отката кода) и при повторном выпуске, если часы после отката уже вернули руками: тогда снимается только
  отметка. Часы смены правили после перевода — отказ: отмена стёрла бы правку.

Каждое действие пишет событие журнала (было → стало, пояса, день). Праздники, отсутствия и рабочие дни недели — даты, их не
трогает. Окна плана не трогает — это моменты; печатает, сколько сохранённых окон после дня перехода считают другое рабочее
время и чьи они: перепланировать ли их, решает человек.

    python -m app.workflows.shift_zone_move --from-zone <пояс> --cutover 2026-12-23 [--apply]
    python -m app.workflows.shift_zone_move --realign --anchor-zone <пояс> --cutover 2027-03-28 [--apply]
    python -m app.workflows.shift_zone_move --revert [--apply]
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
from app.modules.production.scheduling import work_seconds_between
from app.shared.clock import SHOP_TZ, as_utc, shop_day, shop_midnight, shop_moment, shop_now, shop_today
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow

CONVERTED = "production.shift_zone_converted"
REALIGNED = "production.shift_realigned"
REVERTED = "production.shift_zone_reverted"
MOVES = (CONVERTED, REALIGNED)
CALENDAR_SAVED = "production.calendar_replaced"
# Один календарь на цех — одна запись журнала на всех переводах.
CALENDAR_ID = uuid5(NAMESPACE_URL, "erp:production-shift")
ACTOR_NAME = "перевод календаря смен"
DAY = 24 * 60
# Записать можно только около дня перехода: летняя дата, набранная зимой, сдвинула бы смену на час вместо двух.
CUTOVER_REACH = 3


class MoveRefused(ValueError):
    """Отказ по-русски; ничего не записано."""


@dataclass(frozen=True)
class ChangedWindows:
    """Сохранённые окна плана, которые кончаются после дня перехода и считают другое рабочее время."""
    operations: int = 0
    shares: int = 0
    less: int = 0                    # рабочего времени в окне стало меньше
    items: tuple[str, ...] = ()      # «проект · КБ»

    @property
    def count(self) -> int:
        return self.operations + self.shares


@dataclass(frozen=True)
class ShiftMove:
    before: WorkShift
    after: WorkShift
    minutes: int
    calendar_saved_at: datetime | None = None
    applied: bool = False
    realigned: bool = False
    windows: ChangedWindows = ChangedWindows()
    edited_from: dict[str, Any] | None = None   # часы последнего перевода, если их с тех пор правили


@dataclass(frozen=True)
class ShiftRevert:
    before: WorkShift
    after: WorkShift
    converted_at: datetime
    cutover: date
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


def _standing(uow: Any) -> list[AuditEventRow]:
    """Переводы, которые не отменены, последний первым."""
    rows = uow.session.scalars(select(AuditEventRow).where(AuditEventRow.event_type.in_((*MOVES, REVERTED)))).all()
    undone = {row.details.get("reverts") for row in rows if row.event_type == REVERTED}
    return sorted((row for row in rows if row.event_type in MOVES and str(row.id) not in undone),
                  key=lambda row: (as_utc(shop_moment(row.occurred_at)), row.details["cutover"]), reverse=True)


def _when(row: AuditEventRow) -> str:
    return f"{shop_moment(row.occurred_at):%d.%m.%Y %H:%M}, {row.actor_name}"


def next_clock_change(old: ZoneInfo, cutover: date) -> tuple[date, int] | None:
    """Первый день после перехода, когда разница поясов другая, и какой она станет; за год не меняется — None."""
    minutes = offset_minutes(old, cutover)
    for ahead in range(1, 367):
        day = cutover + timedelta(days=ahead)
        if (changed := offset_minutes(old, day)) != minutes:
            return day, changed
    return None


def changed_windows(uow: Any, since: date, seconds: Callable[[datetime, datetime], tuple[int, int]]) -> ChangedWindows:
    """Окна невыполненных этапов и долей монтажников, которые кончаются после полуночи `since` и в которых рабочих секунд
    стало больше или меньше; `seconds` — (было, стало) окна."""
    midnight = shop_midnight(since)
    task, operation, share = ProductionTaskRow, ProductionOperationRow, ProductionOperationOperatorRow
    base = select(task.project, task.item).join(operation, operation.task_id == task.id).where(task.finished_at.is_(None))
    found = {
        "operations": uow.session.execute(base.add_columns(operation.planned_start, operation.planned_finish).where(
            operation.planned_start.is_not(None), operation.planned_finish > midnight)).all(),
        "shares": uow.session.execute(base.add_columns(share.planned_start, share.planned_finish).join(
            share, share.operation_id == operation.id).where(
            share.finished_at.is_(None), share.planned_start.is_not(None), share.planned_finish > midnight)).all(),
    }
    counts, less, items = {}, 0, set()
    for kind, rows in found.items():
        counts[kind] = 0
        for project, item, start, finish in rows:
            was, now = seconds(shop_moment(start), shop_moment(finish))
            if was == now:
                continue
            counts[kind] += 1
            less += now < was
            items.add(f"{project} · {item}")
    return ChangedWindows(counts["operations"], counts["shares"], less, tuple(sorted(items)))


def _realign_minutes(moves: list[AuditEventRow], anchor: ZoneInfo, cutover: date) -> int:
    """Сдвиг под новый день: разница поясов в этот день минус всё, что уже сдвинули прежние переводы."""
    if not moves:
        raise MoveRefused("Первого перевода часов смены в журнале нет: сначала --from-zone")
    known = sorted({row.details["from_zone"] for row in moves})
    if known != [anchor.key]:
        raise MoveRefused(f"Прежний перевод считался от пояса {', '.join(known)}, а не {anchor.key} — укажите его")
    for row in moves:
        if row.details["cutover"] == cutover.isoformat():
            raise MoveRefused(f"На {cutover:%d.%m.%Y} часы смены уже переведены: {_when(row)} — второй раз на тот же день не "
                              "переводятся (отменить последний перевод — --revert)")
    last = date.fromisoformat(max(row.details["cutover"] for row in moves))
    if cutover < last:
        raise MoveRefused(f"Последний перевод — на {last:%d.%m.%Y}: на более ранний день часы смены не переводятся")
    minutes = offset_minutes(anchor, cutover) - sum(row.details["minutes"] for row in moves)
    if minutes == 0:
        raise MoveRefused(f"На {cutover:%d.%m.%Y} разница поясов та же, что при последнем переводе ({last:%d.%m.%Y}) — "
                          "сдвигать нечего")
    return minutes


def move_shift(zone: ZoneInfo, cutover: date, uow_factory: Callable[[], Any], actor: Actor, now: datetime, *,
               apply: bool, realign: bool = False) -> ShiftMove:
    """Первый перевод от пояса `zone` или (`realign`) сдвиг под перевод часов в день `cutover`."""
    if zone.key == SHOP_TZ.key:
        raise MoveRefused(f"Прежний пояс совпадает с поясом цеха ({SHOP_TZ.key}) — переводить нечего")
    if apply and abs((cutover - shop_day(now)).days) > CUTOVER_REACH:
        raise MoveRefused(f"День перехода {cutover:%d.%m.%Y} дальше {CUTOVER_REACH} дней от сегодня ({shop_day(now):%d.%m.%Y}): "
                          "разница поясов зимой и летом разная — укажите день, с которого меняются часы")
    with uow_factory() as uow:
        uow.calendar.lock()   # тот же замок, что у сохранения календаря: проверка и запись — одним действием
        moves = [row for row in _standing(uow) if row.details["to_zone"] == SHOP_TZ.key]
        if realign:
            minutes = _realign_minutes(moves, zone, cutover)
        elif moves:
            raise MoveRefused(f"Часы смены уже переведены на {SHOP_TZ.key}: {_when(moves[0])} — второй раз не переводятся "
                              "(сдвиг под перевод часов — --realign, отменить последний перевод — --revert)")
        elif (minutes := offset_minutes(zone, cutover)) == 0:
            raise MoveRefused(f"{cutover:%d.%m.%Y} часы {zone.key} и {SHOP_TZ.key} совпадают — переводить нечего")
        before = uow.calendar.shift()
        after = moved_shift(before, minutes)
        saved = uow.session.scalar(select(AuditEventRow.occurred_at).where(
            AuditEventRow.event_type == CALENDAR_SAVED).order_by(AuditEventRow.occurred_at.desc()).limit(1))
        holidays = uow.calendar.holidays()
        # Первый перевод: окна поставлены по прежним часам. Сдвиг под перевод часов: по часам цеха и прежней смене.
        read = SHOP_TZ if realign else zone

        def seconds(start: datetime, finish: datetime) -> tuple[int, int]:
            return (work_seconds_between(start.astimezone(read), finish.astimezone(read), holidays, before),
                    work_seconds_between(start, finish, holidays, after))
        windows = changed_windows(uow, cutover, seconds)
        edited = moves[0].details["after"] if realign and _hours(before) != moves[0].details["after"] else None
        if apply:
            uow.calendar.replace_shift(after)
            uow.audit.add(AuditEvent(
                id=uuid4(), aggregate_id=CALENDAR_ID, event_type=REALIGNED if realign else CONVERTED, actor=actor,
                occurred_at=now,
                details={"before": _hours(before), "after": _hours(after), "minutes": minutes, "from_zone": zone.key,
                         "to_zone": SHOP_TZ.key, "cutover": cutover.isoformat()}))
            uow.commit()
        return ShiftMove(before, after, minutes, saved, applied=apply, realigned=realign, windows=windows,
                         edited_from=edited)


def revert_shift(uow_factory: Callable[[], Any], actor: Actor, now: datetime, *, apply: bool) -> ShiftRevert:
    """Отменить свой последний перевод: часы «было» из его события; второе событие снимает отметку."""
    with uow_factory() as uow:
        uow.calendar.lock()
        done = next(iter(_standing(uow)), None)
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
        return ShiftRevert(before, after, shop_moment(done.occurred_at), date.fromisoformat(moved["cutover"]), applied=apply)


def _line(hours: dict[str, Any]) -> str:
    return f"{hours['start']}–{hours['finish']}, перерывы: {', '.join(hours['breaks']) or 'нет'}"


SAVED, SHOWN = "Записано.", "Проверка без записи. Записать — та же команда с --apply."
ITEMS_SHOWN = 20


def _windows_lines(move: ShiftMove, change: tuple[date, int] | None) -> list[str]:
    windows = move.windows
    if move.realigned:
        out = [f"  окон после перевода: {windows.count} — перепланировать (этапов {windows.operations}, долей монтажников "
               f"{windows.shares}; рабочего времени в окне меньше — {windows.less}, больше — {windows.count - windows.less})"
               if windows.count else "  окон плана после перевода с другим рабочим временем нет"]
    elif windows.count and change is not None:
        out = [f"  окон плана после {change[0]:%d.%m.%Y}: {windows.count} (этапов {windows.operations}, долей монтажников "
               f"{windows.shares}): до сдвига под перевод часов они расходятся со сменой на {change[1] - move.minutes:+d} мин"]
    else:
        out = ["  сохранённые окна плана считают столько же рабочего времени"]
    if windows.items:
        more = f" и ещё {len(windows.items) - ITEMS_SHOWN}" if len(windows.items) > ITEMS_SHOWN else ""
        out.append(f"    {', '.join(windows.items[:ITEMS_SHOWN])}{more}")
    return out


def report(move: ShiftMove, zone: ZoneInfo, cutover: date) -> str:
    title = (f"Сдвиг смены под перевод часов: пояс цеха {SHOP_TZ.key}, настоящие часы — {zone.key}," if move.realigned
             else f"Смена цеха: {zone.key} → {SHOP_TZ.key}")
    out = [f"{title} на {cutover:%d.%m.%Y}, сдвиг {move.minutes:+d} мин",
           f"  было:  {_line(_hours(move.before))}", f"  стало: {_line(_hours(move.after))}"]
    if move.edited_from is not None:
        out.append(f"  часы смены правили после последнего перевода (он ставил {_line(move.edited_from)}) — проверьте, что их "
                   "ещё не выставили под новый день")
    elif not move.realigned and move.calendar_saved_at is not None:
        out.append(f"  календарь последний раз сохраняли {move.calendar_saved_at:%d.%m.%Y %H:%M} — если часы смены уже "
                   "поправили под новый пояс, переводить не нужно")
    change = next_clock_change(zone, cutover)
    out += _windows_lines(move, change)
    if change is not None:
        out.append(f"  следующий перевод часов — {change[0]:%d.%m.%Y}: --realign --anchor-zone {zone.key} "
                   f"--cutover {change[0].isoformat()}")
    out.append(SAVED if move.applied else SHOWN)
    return "\n".join(out)


def revert_report(move: ShiftRevert) -> str:
    same = move.before == move.after
    return "\n".join([
        f"Отмена последнего перевода часов смены: на {move.cutover:%d.%m.%Y}, записан {move.converted_at:%d.%m.%Y %H:%M}",
        f"  сейчас: {_line(_hours(move.before))}", f"  станет: {_line(_hours(move.after))}",
        *(["  часы уже прежние — снимается только отметка о переводе"] if same else []),
        SAVED if move.applied else SHOWN])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Часы смены цеха: первый перевод на новый пояс, сдвиг под перевод часов "
                                                 "два раза в год, отмена. Без --apply — только показать.")
    parser.add_argument("--from-zone", help="первый перевод: прежний пояс (имя IANA), по которому вводили часы смены")
    parser.add_argument("--realign", action="store_true",
                        help="сдвиг под перевод часов: настоящие часы цеха остаются прежними; нужен --anchor-zone")
    parser.add_argument("--anchor-zone", help="для --realign: пояс (имя IANA), по часам которого цех живёт на самом деле")
    parser.add_argument("--revert", action="store_true",
                        help="отменить последний записанный перевод: вернуть часы «было» и снять отметку")
    parser.add_argument("--cutover", type=date.fromisoformat, help="день перехода ГГГГ-ММ-ДД (по умолчанию — сегодня)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="только показать было и стало (так и без ключа)")
    mode.add_argument("--apply", action="store_true", help="записать и отметить в журнале")
    args = parser.parse_args(argv)
    if sum((bool(args.from_zone), args.realign, args.revert)) != 1:
        parser.error("нужно одно действие: --from-zone <пояс>, --realign --anchor-zone <пояс> или --revert")
    if args.realign != bool(args.anchor_zone):
        parser.error("--realign и --anchor-zone <пояс> — вместе")
    if args.revert and args.cutover:
        parser.error("--revert берёт день и часы из журнала: --cutover не нужен")
    named = args.anchor_zone if args.realign else args.from_zone
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        zone = None if args.revert else ZoneInfo(named)
    except (ZoneInfoNotFoundError, ValueError):
        print(f"Неизвестный пояс «{named}»: нужно имя IANA", file=sys.stderr)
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
        text = (revert_report(revert_shift(factory, actor, shop_now(), apply=args.apply)) if zone is None else
                report(move_shift(zone, cutover, factory, actor, shop_now(), apply=args.apply, realign=args.realign),
                       zone, cutover))
    except MoveRefused as error:
        print(f"ОТКАЗ: {error}. Ничего не записано.")
        return 1
    finally:
        engine.dispose()
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
