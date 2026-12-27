"""«Обновить из расчёта»: the КБ the calculation no longer has (обход 26.12.2026, MISS-projects-1).

Such a КБ used to vanish from the card without a word while its kit request stayed on the kitting board and its row in
finished goods. Now `refresh_from_calc` keeps it in the card, and `settle_kbs` decides, in the transaction of the refresh
and under its project lock, with the rules of «Снять с заказа» (`kb_exclusion`):

- nothing holds it — it leaves the order as by that command (reason `LEFT_REASON`), its finished-goods row without movement
  goes, a row in the project journal says so; composition, КД and ТК stay in the card;
- a kit request, a shop task or goods hold it, or it is the last КБ of the order — it stays in the order, and the person
  and the journal are told what holds it. Requests and tasks are never cancelled here;
- a person returned it to the order when it was already gone from the calculation, whoever had taken it out — it stays,
  the person is reminded.

Whether a КБ was already gone is read from the project journal (`_calc_marks`): one row when it leaves the calculation, one
when it comes back.

A КБ a refresh took out and the calculation has again goes back into the order by itself: its only reason is gone. A КБ a
person took out («Снять с заказа…») is never touched."""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.modules.fulfillment.domain import FulfillmentStatus, item_index_key
from app.modules.production.infrastructure import SqlAlchemyPlanEventRepository
from app.modules.shipping.application import DropKbCommand, drop_kb
from app.modules.techcards.kitsets import KitAssembly, Kitset, index_key
from app.shared.identity import Actor
from app.workflows.kb_exclusion import (
    EXCLUDED_FIELD, RESTORED_FIELD, _audit, _journal, _obstacles, _shipping,
)

LEFT_REASON = "нет в расчёте (обновление из расчёта)"
# `restored_by` of a row this module closed and `reason` of its journal row: told apart from a person's «Вернуть в заказ».
AUTO_RETURN = "Обновление из расчёта"
# `field` of the journal rows about a КБ the refresh neither took out nor returned: gone from the calculation / there again.
MISSING_FIELD = "kb_missing_in_calc"
BACK_FIELD = "kb_back_in_calc"

# The advice `_obstacles` ends a request or a task with: said once for the КБ, and not in the journal.
_CANCEL_FIRST = re.compile(r" — сначала отмените (?:её|его|их)$")
_GOODS_HOLD = "в готовой продукции уже есть движение"


def _board_word(hold: str) -> str:
    """The state of a kit request as the kitting board names it («Не начата»), not as it is stored («Новая»)."""
    if hold.startswith("заявк"):
        for status in FulfillmentStatus:
            hold = hold.replace(f"({status.value})", f"({status.word})")
    return hold


def _bound_lots(assembly: KitAssembly) -> list[str]:
    return list(dict.fromkeys(
        f"{row.lot.grn} («{row.name or row.article}»)" for row in assembly.components if row.lot is not None))


@dataclass(frozen=True)
class _CalcMark:
    """What the journal says of a КБ: gone from the calculation, and who returned it to the order since, '' — nobody."""

    absent: bool = False
    returned_by: str = ""


def _calc_marks(session, project: str) -> dict[str, _CalcMark]:
    marks: dict[str, _CalcMark] = {}
    for event in SqlAlchemyPlanEventRepository(session).of_project(project):
        key = index_key(event.item_index)
        mark = marks.get(key, _CalcMark())
        if event.field == MISSING_FIELD or (event.field == EXCLUDED_FIELD and event.reason == LEFT_REASON):
            marks[key] = _CalcMark(absent=True)
        elif event.field == BACK_FIELD or (event.field == RESTORED_FIELD and event.reason == AUTO_RETURN):
            marks[key] = _CalcMark()
        elif event.field == EXCLUDED_FIELD:
            marks[key] = replace(mark, returned_by="")
        elif event.field == RESTORED_FIELD and mark.absent:
            marks[key] = replace(mark, returned_by=event.who)
    return marks


def _articles(assembly: KitAssembly) -> frozenset[str]:
    return frozenset(row.article.strip().casefold() for row in assembly.components if row.article.strip())


def _same_kb_note(kitset: Kitset, left: KitAssembly, in_calc: Collection[str]) -> str:
    """«КБ1» became «КБ1А» in the calculation while «КБ1» stays in the order: both are bought, made and shipped. By the
    number (a kit request knows only that), or by the name and the same articles (three КБ named «Жгут» are three
    КБ); whether it is one КБ, only a person can tell."""
    number, name, articles = item_index_key(left.index), left.name.strip().casefold(), _articles(left)
    twins = [
        item.index for item in kitset.live_assemblies
        if index_key(item.index) in in_calc
        and (item_index_key(item.index) == number
             or (name and articles and item.name.strip().casefold() == name and _articles(item) == articles))
    ]
    if not twins:
        return ""
    listed = ", ".join(twins)
    return (f" В расчёте есть {listed}, а {left.index} осталась в заказе: если это одна и та же КБ, потребность и "
            "«Заказано» считаются дважды — снимите одну.")


def _drop_goods(uow, kitset: Kitset, index: str, shipping, actor: Actor, now: datetime) -> tuple[bool, bool]:
    """→ (nothing holds the finished-goods row any more, a row was dropped). In a savepoint: a row `_obstacles` does not
    read may still refer to it (ON DELETE RESTRICT) — that keeps the КБ, never fails the refresh."""
    session = uow.session
    postgres = session.get_bind().dialect.name == "postgresql"
    if not postgres and not session.connection().connection.driver_connection.in_transaction:
        session.execute(text("BEGIN IMMEDIATE"))  # else releasing the savepoint would commit it on SQLite
    try:
        with session.begin_nested():
            if postgres:  # foreign keys are INITIALLY DEFERRED there: check them here, not at COMMIT
                session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            dropped = drop_kb(DropKbCommand(project=kitset.project, item_index=index, actor=actor, now=now), shipping)
            if postgres:
                session.execute(text("SET CONSTRAINTS ALL DEFERRED"))
    except IntegrityError:
        return False, False
    return dropped.kept is None, dropped.deleted


def settle_kbs(
    uow, current: Kitset, kitset: Kitset, in_calc: Collection[str], *, actor: Actor, now: datetime,
) -> tuple[Kitset, list[str], bool]:
    """`kitset` — `current` refreshed from a calculation whose КБ are `in_calc` (`index_key`). → (the card with its
    exclusions settled, what to tell the person, whether the journal got a row). Commits nothing."""
    notes: list[str] = []
    wrote = False
    marks = _calc_marks(uow.session, current.project)

    def journal(index: str, words: str, field: str, reason: str = "") -> None:
        nonlocal wrote
        _journal(uow.session, kitset, index, words, field, actor, now, reason=reason)
        wrote = True

    # The КБ of the calculation first: a КБ it returns to the order counts when the last one is looked for.
    for assembly in sorted(current.assemblies, key=lambda item: index_key(item.index) not in in_calc):
        index = assembly.index
        taken_out, mark = kitset.exclusion(index), marks.get(index_key(index), _CalcMark())
        if index_key(index) in in_calc:
            if taken_out is not None and taken_out.reason == LEFT_REASON:
                kitset = kitset.restored(index, who=AUTO_RETURN, now=now)
                words = f"{index} снова есть в расчёте — возвращена в заказ"
                journal(index, words, RESTORED_FIELD, reason=AUTO_RETURN)
                _audit(uow, kitset.project, "techcards.kb_restored", actor, now, {"index": index, "why": "calc"})
                # The reserve resync after the refresh goes by the rows that hold one; these gave theirs back.
                bound = any(row.lot is not None for row in kitset.assembly(index).components)
                notes.append(words + "." + (" Резерв её ГРН не вернулся: партии займёт отправка на комплектацию." if bound else ""))
            elif mark.absent:
                words = f"{index} снова есть в расчёте" + (", но снята с заказа" if taken_out is not None else "")
                journal(index, words, BACK_FIELD)
                if taken_out is not None:
                    notes.append(words + ".")
            continue
        if taken_out is not None:
            if not mark.absent:  # a person took it out; from now on returning it is a decision against the calculation
                words = f"{index} (снята с заказа) больше нет в расчёте"
                journal(index, words, MISSING_FIELD)
                notes.append(words + ".")
            continue
        shipping = _shipping(uow.session)
        named = [_board_word(hold) for hold in _obstacles(uow.session, kitset, index, shipping)]
        holds = [_CANCEL_FIRST.sub("", hold) for hold in named]
        # Requests and tasks a person can cancel; goods that moved keep the КБ for good.
        cancellable = all(_CANCEL_FIRST.search(hold) for hold in named)
        dropped = False
        if not holds and not mark.returned_by and len(kitset.live_assemblies) > 1:
            free, dropped = _drop_goods(uow, kitset, index, shipping, actor, now)
            if not free:
                holds, cancellable = [_GOODS_HOLD], False
        if holds:
            words = f"{index} больше нет в расчёте, в заказе оставлена: {'; '.join(holds)}"
            tail = (" Если КБ не нужна, отмените это и снимите её: «Состав» → «Снять с заказа…»." if cancellable else "")
        elif mark.returned_by:
            words, tail = f"{index} больше нет в расчёте, в заказе оставлена: её вернул в заказ {mark.returned_by}", ""
        elif len(kitset.live_assemblies) <= 1:
            words, tail = f"{index} больше нет в расчёте, в заказе оставлена: это последняя КБ проекта в заказе", ""
        else:
            kitset = kitset.excluded(index, reason=LEFT_REASON, who=actor.name, now=now)
            journal(index, f"{index} снята с заказа: {LEFT_REASON}", EXCLUDED_FIELD, reason=LEFT_REASON)
            _audit(uow, kitset.project, "techcards.kb_excluded", actor, now, {
                "index": index, "reason": LEFT_REASON, "goods_dropped": str(dropped).lower(),
            })
            lots = _bound_lots(assembly)
            notes.append(f"{index} больше нет в расчёте — снята с заказа. Состав, КД и ТК остались в карточке; "
                         "нужна — «Состав» → «Вернуть в заказ…»."
                         + (f" Резерв за ней больше не держится: {', '.join(lots)}." if lots else ""))
            continue
        notes.append(f"{words}.{tail}{_same_kb_note(kitset, assembly, in_calc)}")
        if not mark.absent:  # one row per departure, not one per refresh
            journal(index, words, MISSING_FIELD)
    return replace(kitset, version=current.version + 1, updated_at=now, updated_by=actor.name), notes, wrote
