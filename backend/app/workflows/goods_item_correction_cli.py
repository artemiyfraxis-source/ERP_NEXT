"""Командная строка «Исправить позицию: не то изделие» — та же команда, что у окна (`goods_item_correction.py`):

    python -m app.workflows.goods_item_correction_cli --project "900К.2" --from КБ7 --to КБ5 --quantity 58 \\
        --receipt-date 2026-12-15 --reason "приняли КБ5 как КБ7" --dry-run
    … --apply --actor <e-mail | логин | id руководителя>
    … --undo <id исправления> --reason "…" --dry-run | --apply --actor …
    … --project "900К.2" --list

База — `ERP_DATABASE_URL`, как у приложения. `--dry-run` проходит весь путь с той же сверкой и откатывает транзакцию:
показывает обе КБ, строки и короба отправок до и после, лимиты, ходы журнала ГП и события — и ничего не пишет.
Приёмку находят по `--receipt-date` или по её ГРН (`--grn`). Короба — с последнего к первому или названные:
`--boxes 5=15,6=15,7=14,8=14` (отправка одна или `--shipment PL…`). Повтор `--apply` с теми же числами второй раз не
пишет; отменили именно это исправление — та же команда исправляет заново (новым актом и новым ГРН). Нужно исправить ещё
столько же штук того же акта на ту же КБ — назовите другую причину: с прежней это повтор. Приёмок в этот день было
несколько, даже если в одной уже ничего не осталось, — команда просит `--grn`, а не выбирает сама.

Выход: 0 — сделано или проверка прошла, 1 — отказ словами (ничего не записано), 2 — неверные параметры."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.exc import StaleDataError

from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.shipping.application import ConcurrentShippingUpdate, ShippingConflict
from app.modules.shipping.domain import (
    GOODS_STATE_LABELS, AcceptanceAct, FinishedGood, Shipment, ShippingValidationError,
)
from app.modules.shipping.infrastructure import (
    SHIPMENT_CORRECTED, SHIPMENT_CORRECTION_UNDONE, FinishedGoodRow, FinishedGoodsActRow, FinishedGoodsItemCorrectionRow,
    SqlAlchemyFinishedGoodsRepository,
)
from app.modules.shipping.item_correction import plain, shipment_title
from app.shared.clock import moscow_now
from app.shared.identity import Actor
from app.shared.persistence import lost_race
from app.shared.project_number import normalize_project_number

from .goods_item_correction import (
    EVENT, UNDO_EVENT, CorrectCommand, CorrectionResult, CorrectionWindow, Share, UndoCommand, correct, correction_id,
    good_by_index, recorded, undo, window,
)

CHECKER = Actor(id=UUID(int=0), name="Проверка без записи", department="ERP")
# События команды — словами журнала действий.
EVENT_TITLES = {
    EVENT: "позиция исправлена", UNDO_EVENT: "исправление позиции отменено",
    SHIPMENT_CORRECTED: "позиция исправлена в отправке", SHIPMENT_CORRECTION_UNDONE: "исправление отменено в отправке",
}


SECOND_ONE = "Нужно исправить ещё столько же штук этого акта — та же команда с другой причиной (--reason)."


class Usage(ValueError):
    """Параметры не дают найти приёмку, КБ, отправку или человека (выход 2)."""


def _number(value: str) -> Decimal:
    try:
        return Decimal(value.strip().replace(",", "."))
    except InvalidOperation as error:
        raise Usage(f"Не число: {value}") from error


def boxes_of(text: str) -> dict[int, Decimal]:
    """«5=15,6=15,7=14,8=14» → {место: штук}."""
    found: dict[int, Decimal] = {}
    for part in filter(None, (item.strip() for item in text.split(","))):
        place, equals, quantity = part.partition("=")
        if not equals or not place.strip().isdigit():
            raise Usage(f"--boxes: «{part}» — нужно «короб=штук», например 5=15")
        if int(place) in found:
            raise Usage(f"--boxes: короб {int(place)} указан дважды")
        found[int(place)] = _number(quantity)
    return found


def person(session: Session, wanted: str) -> Actor:
    """Кто исправляет: действующий сотрудник по e-mail, логину или id. Имя пойдёт в журнал."""
    text = wanted.strip()
    row = IdentityUserRow
    condition = or_(func.lower(row.email) == text.lower(), func.lower(row.login) == text.lower())
    try:
        condition = or_(condition, row.id == UUID(text))
    except ValueError:
        pass
    found = session.scalars(select(row).where(condition, row.active.is_(True))).all()
    if len(found) != 1:
        raise Usage(f"--actor {text}: сотрудник не найден" if not found else f"--actor {text}: найдено несколько")
    return Actor(id=found[0].id, name=found[0].name or found[0].email, department=found[0].department)


def receipt(session: Session, source: FinishedGood, day: date | None, grn: str) -> AcceptanceAct:
    """Акт приёмки КБ по дате или ГРН; несколько — просим уточнить. Считаются и акты, где штук уже не осталось: иначе
    повтор команды после исправления взял бы следующую приёмку того же дня и исправил ещё раз."""
    acts = SqlAlchemyFinishedGoodsRepository(session).acts([source.id]).get(source.id, ())
    found = [act for act in acts if (not grn or act.grn == grn) and (day is None or act.received_at == day)]
    if len(found) == 1:
        return found[0]
    shown = "; ".join(f"{act.grn} от {act.received_at:%d.%m.%Y} — {plain(act.net)} {source.unit}" for act in (found or acts)) or "актов нет"
    raise Usage(f"{source.item_index}: {'приёмок несколько' if found else 'такой приёмки нет'}, укажите --grn ({shown})")


def places_of(seen: CorrectionWindow, boxes: dict[int, Decimal], shipment: str) -> tuple[Share, ...] | None:
    """`--boxes` / `--shipment` → места исправления; ничего не названо — None (по умолчанию команды)."""
    titles = {place.shipment_id: place.title for place in seen.places if place.shipment_id is not None}
    if shipment:
        titles = {key: title for key, title in titles.items() if title.casefold() == shipment.strip().casefold()}
        if not titles:
            raise Usage(f"--shipment {shipment}: в этой отправке нет штук акта {seen.act.grn}")
    if not boxes:
        if shipment:
            raise Usage("--shipment нужен вместе с --boxes")
        return None
    if len(titles) != 1:
        raise Usage("--boxes: штуки акта в нескольких отправках (" + ", ".join(titles.values()) + ") — добавьте --shipment"
                    if titles else "--boxes: штук этого акта в отправках нет")
    [shipment_id] = titles
    return tuple(Share(quantity, shipment_id, place) for place, quantity in sorted(boxes.items()))


# ── Отчёт ───────────────────────────────────────────────────────────────────────────────────────────────────────


def _was_is(before: object, after: object) -> str:
    left, right = (plain(value) if isinstance(value, Decimal) else str(value) for value in (before, after))
    return left if left == right else f"{left} → {right}"


def _lines(shipment: Shipment, item: str) -> tuple[str, str, str]:
    lines = [line for line in shipment.lines if line.item_index == item]
    if not lines:
        return "нет", "нет", "—"
    lots = ", ".join(f"{lot.grn}: {plain(lot.quantity)}" for line in lines for lot in line.lots) or "—"
    return plain(sum(line.requested for line in lines)), plain(sum(line.picked for line in lines)), lots


def _box(shipment: Shipment, place: int) -> str:
    box = next(item for item in shipment.boxes if item.place == place)
    return ", ".join(f"{item.item_index} {plain(item.quantity)}" for item in box.items)


def report(result: CorrectionResult) -> str:
    """Что записано или было бы записано — до и после, словами для сверки с ожидаемым."""
    source, target = result.source, result.target
    done = ("Отмена записана" if result.undo else "Записано") if result.applied else "Проверка: ничего не записано"
    if result.replayed:
        done = "Уже записано раньше — повтор ничего не изменил" + (" (исправление отменено)" if result.undone else "")
    head = "Отмена исправления позиции" if result.undo else "Исправление позиции"
    out = [
        f"{done}.",
        f"{head} · проект {result.project} · {source.before.item_index} → {target.before.item_index} · "
        f"{plain(result.quantity)} {result.unit} · акт {result.source_grn}, принят {result.received_at:%d.%m.%Y}",
        f"Причина: {result.reason}", f"Id исправления: {result.id}, версия {result.version}", "", "Готовая продукция:",
    ]
    for change in (source, target):
        before, after = change.before, change.after
        out.append(
            f"  {before.item_index}: заказано {plain(before.ordered)}; принято {_was_is(before.accepted, after.accepted)}; "
            f"упаковано {_was_is(before.shipped, after.shipped)}; отгружено {_was_is(before.sent, after.sent)}")
    out.append(f"  Акт {result.source_grn} ({source.before.item_index}): осталось {_was_is(*result.source_act)}")
    number = result.target_grn if result.applied else f"{result.target_grn} (номер выдаётся при записи, может быть другим)"
    out.append(f"  {'Акт исправления' if result.undo else 'Новый акт'} {number} ({target.before.item_index}): "
               f"{'снят, ' if result.undo else ''}{plain(result.quantity)}")
    if result.allocation.shelf > 0:
        out.append(f"  На складе, не упаковано: {plain(result.allocation.shelf)} {result.unit}")
    for change in result.shipments:
        before, after = change.before, change.after
        out += ["", f"Отправка {shipment_title(before)} · {_was_is(before.status.value, after.status.value)} · мест {len(before.boxes)}"]
        for item in dict.fromkeys((source.before.item_index, target.before.item_index)):
            old, new = _lines(before, item), _lines(after, item)
            out.append(f"  строка {item}: заказано {_was_is(old[0], new[0])}; набрано {_was_is(old[1], new[1])}; ГРН {_was_is(old[2], new[2])}")
        for box in before.boxes:
            old, new = _box(before, box.place), _box(after, box.place)
            if old != new:
                out.append(f"  короб {box.place}: {old} → {new}")
    if result.limits:
        out += ["", "Разрешено упаковать: " + "; ".join(f"{item.item_index} {_was_is(item.before, item.after)}" for item in result.limits)]
    if result.moves:
        out += ["", f"Журнал готовой продукции, ходов: {len(result.moves)}"]
        out += [f"  {move.item_index}: {GOODS_STATE_LABELS[move.from_state]} → {GOODS_STATE_LABELS[move.to_state]}, "
                f"{plain(move.quantity)} — {move.reason}" for move in result.moves]
        out.append("Журнал действий: " + "; ".join(EVENT_TITLES[event] for event in result.events))
    if result.warnings:
        out += ["", "Обратите внимание:", *(f"  {line}" for line in result.warnings)]
    if not result.replayed:
        out += ["", "Сверка: счётчики равны журналу, акты — ходам, партии и короба — набранному, упаковано и отгружено — отправкам, "
                    "из актов взято не больше, чем в них есть."]
        out += [f"  было и осталось: {line}" for line in result.standing]
    return "\n".join(out)


def history(session: Session, project: str) -> str:
    """Исправления проекта: id для `--undo`."""
    key = normalize_project_number(project)
    row, act = FinishedGoodsItemCorrectionRow, FinishedGoodsActRow
    goods = {good.id: good for good in SqlAlchemyFinishedGoodsRepository(session).for_project(project)}
    if not goods:
        raise Usage(f"--project {project}: проекта нет в готовой продукции")
    rows = session.execute(select(row, act.grn).join(act, act.id == row.to_act_id).join(
        FinishedGoodRow, FinishedGoodRow.id == row.from_good_id).where(FinishedGoodRow.project_key == key)
        .order_by(row.created_at)).all()
    if not rows:
        return f"{project}: исправлений позиции нет"
    return "\n".join(
        f"{item.id} · версия {item.version} · {item.created_at:%d.%m.%Y %H:%M} · {goods[item.from_good_id].item_index} → "
        f"{goods[item.to_good_id].item_index} · {plain(item.quantity)} · новый ГРН {grn} · {item.actor}: {item.reason}"
        + (f" · отменено {item.undone_at:%d.%m.%Y %H:%M}, {item.undone_by}: {item.undo_reason}" if item.undone_at else "")
        for item, grn in rows)


# ── Запуск ──────────────────────────────────────────────────────────────────────────────────────────────────────


def _key(session: Session, act: AcceptanceAct, target: FinishedGood, quantity: Decimal, reason: str, boxes: dict[int, Decimal],
         shipment: str) -> str:
    """Ключ повтора команды: та же команда второй раз — то же исправление; отменили именно его — новое. Отмена другого
    исправления этого акта ключ не меняет: повтор не исправит те же штуки второй раз."""
    places = ",".join(f"{place}={plain(amount)}" for place, amount in sorted(boxes.items()))
    command = f"cli|{act.id}|{target.id}|{plain(quantity)}|{reason}|{shipment.strip().casefold()}|{places}"
    attempt = 0
    while (row := session.get(FinishedGoodsItemCorrectionRow, correction_id(f"{command}|{attempt}"))) is not None \
            and row.undone_at is not None:
        attempt += 1
    return f"{command}|{attempt}"


def run(args: argparse.Namespace, sessions: Callable[[], Session]) -> str:
    now = moscow_now()
    if args.list:
        if not args.project:
            raise Usage("--list нужен вместе с --project")
        with sessions() as session:
            return history(session, args.project)
    if args.dry_run == args.apply:
        raise Usage("Укажите одно из двух: --dry-run (проверка) или --apply (запись)")
    if not (args.reason or "").strip():
        raise Usage("Укажите --reason")
    if args.apply and not args.actor:
        raise Usage("Для записи укажите --actor: чьё имя пойдёт в журнал")
    with sessions() as session:
        actor = person(session, args.actor) if args.actor else CHECKER
        if args.undo:
            try:
                row = session.get(FinishedGoodsItemCorrectionRow, UUID(args.undo))
            except ValueError as error:
                raise Usage(f"--undo {args.undo}: нужен id исправления (см. --list)") from error
            if row is None:
                raise Usage(f"--undo {args.undo}: такого исправления нет")
            version = row.version
        else:
            missing = [name for name, value in (("--project", args.project), ("--from", args.source), ("--to", args.target),
                                                ("--quantity", args.quantity)) if not value]
            if missing or not (args.receipt_date or args.grn):
                raise Usage("Не хватает: " + ", ".join([*missing, *([] if args.receipt_date or args.grn else ["--receipt-date или --grn"])]))
            source, target = (good_by_index(session, args.project, item) for item in (args.source, args.target))
            for item, good in ((args.source, source), (args.target, target)):
                if good is None:
                    raise Usage(f"{args.project}: {item} нет в готовой продукции")
            act = receipt(session, source, args.receipt_date, (args.grn or "").strip())
            quantity, boxes = _number(args.quantity), boxes_of(args.boxes or "")
            key = _key(session, act, target, quantity, " ".join(args.reason.split()), boxes, args.shipment or "")
    if args.undo:
        return report(undo(UndoCommand(UUID(args.undo), version, args.reason, actor, now), sessions, apply=args.apply))
    # Повтор записанной команды — ответ из записи: её короба прежней КБ уже не держат, искать их нельзя. Проверка говорит
    # то же, что ответит запись, а не показывает перенос, которого не будет.
    done = recorded(correction_id(key), sessions)
    if done is not None:
        head = "" if args.apply else "Проверка: такое исправление уже записано — повтор ничего не изменит.\n"
        return f"{head}{report(done)}\n\n{SECOND_ONE}"
    places = places_of(window(act.grn, sessions), boxes, args.shipment or "")
    return report(correct(CorrectCommand(
        grn=act.grn, to_good_id=target.id, quantity=quantity, reason=args.reason, actor=actor, now=now,
        idempotency_key=key if args.apply else "", places=places,
    ), sessions, apply=args.apply))


def _day(value: str) -> date:
    return date.fromisoformat(value)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Исправить позицию готовой продукции: штуки приняты не на ту КБ",
                                     epilog="Без --apply ничего не записывается.")
    parser.add_argument("--project", help="номер проекта")
    parser.add_argument("--from", dest="source", help="КБ, на которую приняли по ошибке")
    parser.add_argument("--to", dest="target", help="верная КБ")
    parser.add_argument("--quantity", help="сколько штук исправить")
    parser.add_argument("--receipt-date", type=_day, help="дата ошибочной приёмки, ГГГГ-ММ-ДД")
    parser.add_argument("--grn", help="ГРН акта, если приёмок в этот день несколько")
    parser.add_argument("--reason", help="причина — в журнал")
    parser.add_argument("--boxes", help="короба и штуки: 5=15,6=15; без него — с последнего короба")
    parser.add_argument("--shipment", help="№ PL, если штуки акта в нескольких отправках")
    parser.add_argument("--undo", metavar="ID", help="отменить исправление")
    parser.add_argument("--list", action="store_true", help="исправления проекта (только чтение)")
    parser.add_argument("--actor", help="кто исправляет: e-mail, логин или id")
    parser.add_argument("--dry-run", action="store_true", help="проверить и показать, ничего не записывая")
    parser.add_argument("--apply", action="store_true", help="записать одной транзакцией")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    url = os.getenv("ERP_DATABASE_URL", "").strip()
    if not url:
        print("Задайте ERP_DATABASE_URL (та же база, что у приложения)", file=sys.stderr)
        return 2

    from app.database import build_engine

    engine = build_engine(url)
    try:
        print(run(args, sessionmaker(bind=engine, expire_on_commit=False)))
    except Usage as error:
        print(error, file=sys.stderr)
        return 2
    except (ShippingValidationError, ShippingConflict, ConcurrentShippingUpdate) as error:
        print(f"Отказ: {error}. Ничего не записано.", file=sys.stderr)
        return 1
    except (DBAPIError, StaleDataError) as error:
        if not lost_race(error):
            raise
        print("Отказ: эти КБ или отправку в тот же момент меняла другая операция. Ничего не записано — повторите команду.", file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
