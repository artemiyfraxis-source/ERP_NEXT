"""«Обновить из расчёта»: the КБ the calculation no longer has (обход 26.12.2026, MISS-projects-1).

Such a КБ used to vanish from the card without a word while its kit request stayed on the kitting board and its row in
finished goods. Now `refresh_from_calc` keeps it in the card, and `settle_kbs` decides, in the transaction of the refresh
and under its project lock, with the rules of «Снять с заказа» (`kb_exclusion`):

- nothing holds it — it leaves the order as by that command (reason `LEFT_REASON`), its finished-goods row without movement
  goes, a row in the project journal says so; composition, КД and ТК stay in the card;
- a kit request, a shop task or goods hold it, or it is the last КБ of the order — it stays in the order, and the person
  and the journal are told what holds it. Requests and tasks are never cancelled here;
- a person returned it to the order after a refresh had taken it out — it stays, the person is reminded.

A КБ a refresh took out and the calculation has again goes back into the order by itself: its only reason is gone. A КБ a
person took out («Снять с заказа…») is never touched."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import replace
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.modules.production.infrastructure import SqlAlchemyPlanEventRepository
from app.modules.shipping.application import DropKbCommand, drop_kb
from app.modules.techcards.kitsets import Kitset, index_key
from app.shared.identity import Actor
from app.workflows.kb_exclusion import (
    EXCLUDED_FIELD, RESTORED_FIELD, _audit, _journal, _obstacles, _shipping,
)

LEFT_REASON = "нет в расчёте (обновление из расчёта)"
# `restored_by` of a row this module closed: told apart from a person's «Вернуть в заказ».
AUTO_RETURN = "Обновление из расчёта"
# `field` of the journal rows about a КБ that stayed in the order: gone from the calculation / there again.
MISSING_FIELD = "kb_missing_in_calc"
BACK_FIELD = "kb_back_in_calc"

_GOODS_HOLD = "в готовой продукции уже есть движение"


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
    last_mark: dict[str, str] | None = None

    def journal(index: str, words: str, field: str, reason: str = "") -> None:
        nonlocal wrote
        _journal(uow.session, kitset, index, words, field, actor, now, reason=reason)
        wrote = True

    def marked(index: str) -> str:
        """The last journal mark «missing» / «back» of the КБ, '' — none."""
        nonlocal last_mark
        if last_mark is None:
            last_mark = {
                index_key(event.item_index): event.field
                for event in SqlAlchemyPlanEventRepository(uow.session).of_project(kitset.project)
                if event.field in (MISSING_FIELD, BACK_FIELD)
            }
        return last_mark.get(index_key(index), "")

    for assembly in current.assemblies:
        index = assembly.index
        taken_out = kitset.exclusion(index)
        if index_key(index) in in_calc:
            if taken_out is not None and taken_out.reason == LEFT_REASON:
                kitset = kitset.restored(index, who=AUTO_RETURN, now=now)
                words = f"{index} снова есть в расчёте — возвращена в заказ"
                journal(index, words, RESTORED_FIELD)
                _audit(uow, kitset.project, "techcards.kb_restored", actor, now, {"index": index, "why": "calc"})
                notes.append(words + ".")
            elif taken_out is None and marked(index) == MISSING_FIELD:
                journal(index, f"{index} снова есть в расчёте", BACK_FIELD)
            continue
        if taken_out is not None:
            continue
        shipping = _shipping(uow.session)
        holds = _obstacles(uow.session, kitset, index, shipping)
        rows = [item for item in kitset.exclusions if item.item_index == index_key(index)]
        returned = bool(rows) and rows[-1].reason == LEFT_REASON and rows[-1].restored_by not in (None, AUTO_RETURN)
        dropped = False
        if not holds and not returned and len(kitset.live_assemblies) > 1:
            free, dropped = _drop_goods(uow, kitset, index, shipping, actor, now)
            if not free:
                holds = [_GOODS_HOLD]
        if holds:
            words = f"{index} больше нет в расчёте, в заказе оставлена: {'; '.join(holds)}"
            # Goods that moved keep the КБ for good; requests and tasks a person can cancel.
            tail = (" Если она не нужна, после этого снимите её: «Состав» → «Снять с заказа…»."
                    if all("сначала отмен" in hold for hold in holds) else "")
        elif returned:
            words, tail = f"{index} больше нет в расчёте, в заказе оставлена: её вернул в заказ {rows[-1].restored_by}", ""
        elif len(kitset.live_assemblies) <= 1:
            words, tail = f"{index} больше нет в расчёте, в заказе оставлена: это последняя КБ проекта в заказе", ""
        else:
            kitset = kitset.excluded(index, reason=LEFT_REASON, who=actor.name, now=now)
            journal(index, f"{index} снята с заказа: {LEFT_REASON}", EXCLUDED_FIELD, reason=LEFT_REASON)
            _audit(uow, kitset.project, "techcards.kb_excluded", actor, now, {
                "index": index, "reason": LEFT_REASON, "goods_dropped": str(dropped).lower(),
            })
            notes.append(f"{index} больше нет в расчёте — снята с заказа. Состав, КД и ТК остались в карточке; "
                         "нужна — «Состав» → «Вернуть в заказ…».")
            continue
        notes.append(f"{words}.{tail}")
        if marked(index) != MISSING_FIELD:  # one row per departure, not one per refresh
            journal(index, words, MISSING_FIELD)
    return replace(kitset, version=current.version + 1, updated_at=now, updated_by=actor.name), notes, wrote
