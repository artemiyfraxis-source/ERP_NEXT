"""Administrator CLI for «Станки»: the binding of an ОБ to the token and the PC of its agent (production/machines.py).

    deploy/erp.sh cli python -m app.workflows.machines_admin rebind ОБ.019 --token <название или id> --actor <логин>
    deploy/erp.sh cli python -m app.workflows.machines_admin release ОБ.019

`rebind` — a new token for the same machine and PC: the binding, the last snapshot, the commands and the cutting runs stay.
The token is issued before («Доступы», scope `machine:report`) and named here by its name or id, never by its value. From
that moment the old token is refused like a revoked one and never binds again, until `rebind` names it once more; until
the agent is installed with the new token ERP does not see the machine and «Стоп» of the card does not reach it, so a
machine that is cutting is refused. The journal of the machine keeps who, when and both token ids.

`release` — the machine leaves ERP or its PC is replaced. It ERASES with the binding the last snapshot and every command of
the machine, the cutting runs in them included: «Сдать группу» loses the counts of runs closed but not handed in. The speed
history, the corrections and the journal stay. The next report of a `machine:report` token binds that token and its PC."""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.database import build_engine
from app.modules.identity.infrastructure import IdentityApiTokenRow, IdentityUserRow
from app.modules.production import machine_control
from app.modules.production import machine_writes as commands
from app.modules.production import machines as rules
from app.shared.clock import as_utc, shop_now
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.shared.persistence import SqlAlchemyAuditRepository

from .goods_item_correction_cli import Usage, person

# A command queued or taken longer ago than this is only waiting to be marked expired: nobody answers it any more.
ANSWERED_WITHIN = max(commands.RESULT_WAIT, commands.CONTROL_RESULT_WAIT, commands.HMI_RESULT_WAIT)
UNSEEN = "До установки агента с новым токеном ERP станок не видит, «Стоп» с карточки не проходит"


def _token(session: Session, wanted: str, now: datetime) -> IdentityApiTokenRow:
    """The working `machine:report` token with this name or id."""
    text = " ".join(wanted.split())
    if text.startswith("erp_"):
        raise Usage("--token: название или id токена, не сам токен")
    condition = IdentityApiTokenRow.name == text
    try:
        condition = or_(condition, IdentityApiTokenRow.id == UUID(text))
    except ValueError:
        pass
    rows = [row for row, active in session.execute(
        select(IdentityApiTokenRow, IdentityUserRow.active)
        .join(IdentityUserRow, IdentityUserRow.id == IdentityApiTokenRow.created_by).where(condition))
        if active and rules.SCOPE in (row.scopes or ()) and row.revoked_at is None and as_utc(row.expires_at) > as_utc(now)]
    if len(rows) != 1:
        raise Usage(f"--token {text}: нет действующего токена с областью {rules.SCOPE}" if not rows
                    else f"--token {text}: таких токенов несколько, укажите id: " + ", ".join(str(row.id) for row in rows))
    return rows[0]


def rebind(session: Session, inventory: str, token: str, actor: Actor, now: datetime) -> str:
    """Swap the token of a bound machine and journal it, in the caller's transaction. → what was done, in words.
    Refused while the last fresh snapshot says that the machine works: a «Стоп» must have an agent to reach."""
    new = _token(session, token, now)
    link, old_id = rules.rebind(session, inventory=inventory, token_id=new.id)
    # The binding is locked from here.
    snapshot = session.get(rules.MachineSnapshotRow, link.equipment_id, populate_existing=True)
    if link.kind == rules.KIND_OB019 and rules.link_status(snapshot, now) == "ok" \
            and rules.snapshot_words(snapshot).get(766) in machine_control.IN_CYCLE:
        raise rules.MachineRebindRefused(f"{inventory}: станок в работе — дождитесь конца цикла")
    # A command the old agent holds would lose its result with the token.
    waiting = next((row.summary for row in session.scalars(select(commands.MachineWriteRow).where(
        commands.MachineWriteRow.equipment_id == link.equipment_id, commands.MachineWriteRow.status.in_(commands.OPEN)))
        if rules.since(row.taken_at or row.created_at, now) < ANSWERED_WITHIN), None)
    if waiting is not None:
        raise rules.MachineRebindRefused(f"{inventory}: агент ещё не ответил на команду «{waiting}» — повторите через минуту")
    old = session.get(IdentityApiTokenRow, old_id)
    text = f"Токен агента заменён: «{old.name if old is not None else old_id}» → «{new.name}», записи станка сохранены"
    SqlAlchemyAuditRepository(session).add(AuditEvent(
        id=uuid4(), aggregate_id=link.equipment_id, event_type=rules.REBOUND, actor=actor, occurred_at=now,
        details={"text": text, "inventory": inventory, "old_token_id": str(old_id), "new_token_id": str(new.id)}))
    return f"{inventory}: {text}. {UNSEEN}. Установите его, затем отзовите старый токен ({old_id})"


def main() -> None:
    parser = argparse.ArgumentParser(description="ERP «Станки»: bridge bindings")
    subcommands = parser.add_subparsers(dest="command", required=True)
    swap = subcommands.add_parser("rebind", help="give the binding of an ОБ to another token; every record of the machine stays")
    swap.add_argument("inventory", help="ОБ inventory number, e.g. ОБ.019")
    swap.add_argument("--token", required=True, help="name or id of the new machine:report token (never the token itself)")
    swap.add_argument("--actor", required=True, help="who does it: e-mail, login or id; goes to the journal")
    drop = subcommands.add_parser("release", help=(
        "a machine that leaves ERP or gets another PC: ERASES the binding, its last snapshot and all its commands with the "
        "cutting runs in them (counts not handed in are lost); for a new token use rebind"))
    drop.add_argument("inventory", help="ОБ inventory number, e.g. ОБ.019")
    args = parser.parse_args()
    database_url = os.getenv("ERP_DATABASE_URL")
    if not database_url:
        raise SystemExit("Set ERP_DATABASE_URL first")
    inventory = "".join(args.inventory.split()).upper()
    engine = build_engine(database_url)
    try:
        with sessionmaker(bind=engine, class_=Session).begin() as session:
            if args.command == "rebind":
                done = rebind(session, inventory, args.token, person(session, args.actor), shop_now())
            else:
                done = "released" if rules.release(session, inventory) else "no binding"
        print(done)
    except (Usage, rules.MachineRebindRefused) as error:
        print(error, file=sys.stderr)
        raise SystemExit(2) from error
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
