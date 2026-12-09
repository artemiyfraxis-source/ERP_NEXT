"""«Закрыть остаток» оставляет след (обход склада 09.12.2026: КБ 20 → 5 без следа, архив «5 из 5», проект «КБ набрана»).

- `fulfillment_requests.remainder_closed_kb` / `_by` / `_at` / `_reason` (все NULL): количество КБ до закрытия остатка,
  кто, когда и почему закрыл. CHECK `ck_fulfillment_requests_remainder_closed`: либо все четыре пусты, либо все заданы,
  причина не пустая, а КБ до закрытия больше нынешнего `kb_quantity` (исходная потребность не теряется).
- Заполнение: заявки, у которых остаток уже закрыт до этой миграции, берут КБ «до» из события журнала
  `fulfillment.remainder_closed` (поле `kb_quantity` «20 → 5»), кто и когда — из того же события, причина — «причина не
  записана (закрыто до 09.12.2026)». Событие с непонятным текстом или КБ «до» не больше нынешнего — пропускается и
  печатается.

Печатает сверку: заявок всего до / после (равны), заявок с закрытым остатком по журналу, заполнено, пропущено.
Откат: столбцы и CHECK удаляются (след в журнале остаётся). DESTRUCTIVE = False: ни одна строка не удаляется и не
меняется, кроме новых столбцов.
"""

from datetime import datetime
import logging
import re
from typing import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0261_fulfillment_remainder_closed"
down_revision: str | None = "0260_consumable_records"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
DESTRUCTIVE = False

logger = logging.getLogger("alembic.runtime.migration")

CANCELLED = "Отменена"
LIVE_KIT_WHERE = f"kind = 'main' AND status <> '{CANCELLED}' AND project_key IS NOT NULL AND item_index IS NOT NULL"
CHECK_NAME = "ck_fulfillment_requests_remainder_closed"
CHECK = (
    "(remainder_closed_kb IS NULL AND remainder_closed_by IS NULL AND remainder_closed_at IS NULL"
    " AND remainder_closed_reason IS NULL)"
    " OR (remainder_closed_kb IS NOT NULL AND kb_quantity IS NOT NULL AND remainder_closed_kb > kb_quantity"
    " AND remainder_closed_by IS NOT NULL AND remainder_closed_at IS NOT NULL"
    " AND remainder_closed_reason IS NOT NULL AND remainder_closed_reason <> '')"
)
EVENT = "fulfillment.remainder_closed"
OLD_REASON = "причина не записана (закрыто до 09.12.2026)"
_BEFORE = re.compile(r"^\s*(\d+)\s*→")

requests_table = sa.table(
    "fulfillment_requests",
    sa.column("id", sa.Uuid()),
    sa.column("number", sa.String()),
    sa.column("kb_quantity", sa.Integer()),
    sa.column("remainder_closed_kb", sa.Integer()),
    sa.column("remainder_closed_by", sa.String()),
    sa.column("remainder_closed_at", sa.DateTime(timezone=True)),
    sa.column("remainder_closed_reason", sa.Text()),
)
events_table = sa.table(
    "audit_events",
    sa.column("aggregate_id", sa.Uuid()),
    sa.column("event_type", sa.String()),
    sa.column("actor_name", sa.String()),
    sa.column("occurred_at", sa.DateTime(timezone=True)),
    sa.column("details", sa.JSON()),
)


def _backfill(connection) -> None:
    total = connection.execute(sa.select(sa.func.count()).select_from(requests_table)).scalar_one()
    kb_of = {row.id: (row.number, row.kb_quantity) for row in connection.execute(
        sa.select(requests_table.c.id, requests_table.c.number, requests_table.c.kb_quantity))}
    latest: dict = {}
    for event in connection.execute(
        sa.select(events_table.c.aggregate_id, events_table.c.actor_name, events_table.c.occurred_at,
                  events_table.c.details)
        .where(events_table.c.event_type == EVENT).order_by(events_table.c.occurred_at)
    ):
        latest[event.aggregate_id] = event  # the last close of a request wins
    filled, skipped = 0, []
    for request_id, event in latest.items():
        number, kb_now = kb_of.get(request_id, (None, None))
        found = _BEFORE.match(str((event.details or {}).get("kb_quantity") or ""))
        before = int(found.group(1)) if found else None
        if number is None or kb_now is None or before is None or before <= kb_now:
            skipped.append(f"{number or request_id}: «{(event.details or {}).get('kb_quantity')}», КБ сейчас {kb_now}")
            continue
        at = event.occurred_at if isinstance(event.occurred_at, datetime) else None
        if at is None:
            skipped.append(f"{number}: нет времени события")
            continue
        connection.execute(
            requests_table.update().where(requests_table.c.id == request_id).values(
                remainder_closed_kb=before, remainder_closed_by=event.actor_name or "—",
                remainder_closed_at=at, remainder_closed_reason=OLD_REASON,
            )
        )
        filled += 1
    after = connection.execute(sa.select(sa.func.count()).select_from(requests_table)).scalar_one()
    if after != total:
        raise RuntimeError(f"0261: заявок было {total}, стало {after}")
    logger.info("0261: заявок до %d, после %d; закрытий остатка в журнале %d, заполнено %d, пропущено %d",
                total, after, len(latest), filled, len(skipped))
    for line in skipped:
        logger.warning("0261: пропущено — %s", line)


def upgrade() -> None:
    connection = op.get_bind()
    # SQLite rebuilds the table in batch mode and would lose the partial UNIQUE index: drop it, put it back after.
    op.drop_index("uq_fulfillment_requests_live_kit", table_name="fulfillment_requests")
    with op.batch_alter_table("fulfillment_requests") as batch:
        batch.add_column(sa.Column("remainder_closed_kb", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("remainder_closed_by", sa.String(255), nullable=True))
        batch.add_column(sa.Column("remainder_closed_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("remainder_closed_reason", sa.Text(), nullable=True))
    op.create_index(
        "uq_fulfillment_requests_live_kit", "fulfillment_requests", ["project_key", "item_index"], unique=True,
        postgresql_where=sa.text(LIVE_KIT_WHERE), sqlite_where=sa.text(LIVE_KIT_WHERE),
    )
    _backfill(connection)
    op.drop_index("uq_fulfillment_requests_live_kit", table_name="fulfillment_requests")
    with op.batch_alter_table("fulfillment_requests") as batch:
        batch.create_check_constraint(CHECK_NAME, CHECK)
    op.create_index(
        "uq_fulfillment_requests_live_kit", "fulfillment_requests", ["project_key", "item_index"], unique=True,
        postgresql_where=sa.text(LIVE_KIT_WHERE), sqlite_where=sa.text(LIVE_KIT_WHERE),
    )


def downgrade() -> None:
    op.drop_index("uq_fulfillment_requests_live_kit", table_name="fulfillment_requests")
    with op.batch_alter_table("fulfillment_requests") as batch:
        batch.drop_constraint(CHECK_NAME, type_="check")
        batch.drop_column("remainder_closed_reason")
        batch.drop_column("remainder_closed_at")
        batch.drop_column("remainder_closed_by")
        batch.drop_column("remainder_closed_kb")
    op.create_index(
        "uq_fulfillment_requests_live_kit", "fulfillment_requests", ["project_key", "item_index"], unique=True,
        postgresql_where=sa.text(LIVE_KIT_WHERE), sqlite_where=sa.text(LIVE_KIT_WHERE),
    )
