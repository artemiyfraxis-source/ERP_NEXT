"""«Закрыть поставку…»: поставка, которую уже не дополнить, закрывается с причиной (обход 10.12.2026, полоса LABEL-REPRINT).

Под правилом #1354 поставка с прочитанным сканом УПД открыта, пока все строки скана не на складе. Строка, принятая в
другом месте, или ошибочно посчитанный скан держали поставку открытой навсегда.

- `warehouse_receipts.closed_at` timestamptz NULL, `closed_by` varchar(255) NULL, `closed_reason` text NULL: кто, когда и
  почему закрыл. CHECK `ck_warehouse_receipts_closed`: все три пусты или все три заполнены, причина не пустая.

Существующие строки: все три NULL (открытыми по правилу #1354 остаются как были), без обратного заполнения. Закрытие
склад не двигает. Печатает сверку: поставок и партий до / после (равны), закрытых после (0). Откат снимает CHECK и три
столбца (причина закрытия остаётся в журнале действий). DESTRUCTIVE = False.
"""

import logging
from typing import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0264_warehouse_receipt_closed"
down_revision: str | None = "0263_production_short_and_rework"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
DESTRUCTIVE = False

logger = logging.getLogger("alembic.runtime.migration")

RECEIPTS = "warehouse_receipts"
LOTS = "warehouse_lots"
CHECK = "ck_warehouse_receipts_closed"
# Frozen copy of the app rule (infrastructure.py RECEIPT_CLOSED_SQL): never import app code.
CHECK_SQL = (
    "(closed_at IS NULL AND closed_by IS NULL AND closed_reason IS NULL) OR "
    "(closed_at IS NOT NULL AND closed_by IS NOT NULL AND closed_reason IS NOT NULL AND trim(closed_reason) <> '')"
)


def _count(table: str, where: str = "") -> int:
    return int(op.get_bind().execute(sa.text(f"SELECT COUNT(*) FROM {table}{where}")).scalar() or 0)


def upgrade() -> None:
    before = {table: _count(table) for table in (RECEIPTS, LOTS)}
    with op.batch_alter_table(RECEIPTS) as batch:
        batch.add_column(sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("closed_by", sa.String(255), nullable=True))
        batch.add_column(sa.Column("closed_reason", sa.Text(), nullable=True))
        batch.create_check_constraint(CHECK, CHECK_SQL)
    after = {table: _count(table) for table in (RECEIPTS, LOTS)}
    closed = _count(RECEIPTS, " WHERE closed_at IS NOT NULL")
    logger.info("warehouse_receipts: до %s, после %s, закрытых %s; warehouse_lots: до %s, после %s",
                before[RECEIPTS], after[RECEIPTS], closed, before[LOTS], after[LOTS])
    if before != after or closed:
        raise RuntimeError(f"0264: было {before}, стало {after}; закрытых поставок {closed}")


def downgrade() -> None:
    with op.batch_alter_table(RECEIPTS) as batch:
        batch.drop_constraint(CHECK, type_="check")
        batch.drop_column("closed_reason")
        batch.drop_column("closed_by")
        batch.drop_column("closed_at")
