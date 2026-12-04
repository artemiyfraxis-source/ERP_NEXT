"""Честное состояние МФУ (ПК ОТК, 04.12.2026): Windows держит очередь «Canon iR C3326 (UFR II)» и без МФУ на USB.

Агент 2.15.1 сообщает у каждой очереди документов:
- `connected` — видит ли Windows сам аппарат на USB-порту очереди (присутствующее устройство USBPRINT\\…&USB00N);
  NULL — неизвестно (старый агент, сетевой порт, проверка не удалась);
- `queued` — JSON-список id заданий ERP, ещё лежащих в очереди Windows этого ПК (не больше 50).

Только добавление столбцов: строки не меняются, старые получают NULL и '[]'. DESTRUCTIVE = False. Откат удаляет столбцы.
"""

from alembic import op
import sqlalchemy as sa

revision: str = "0244_agent_printer_connected"
down_revision: str | None = "0243_vswr_one_measurement"
branch_labels = None
depends_on = None
DESTRUCTIVE = False


def upgrade() -> None:
    with op.batch_alter_table("warehouse_agent_printers") as batch:
        batch.add_column(sa.Column("connected", sa.Boolean(), nullable=True))
        batch.add_column(sa.Column("queued", sa.Text(), nullable=False, server_default="[]"))


def downgrade() -> None:
    with op.batch_alter_table("warehouse_agent_printers") as batch:
        batch.drop_column("queued")
        batch.drop_column("connected")
