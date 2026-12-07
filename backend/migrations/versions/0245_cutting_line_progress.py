"""Сводное задание резки (владелец 07.12.2026): сколько отрезков сделано по строке КБ.

Строка — один провод / трубка / метка ПФ участника группы (`row_snapshot.lines`, ключ `line_key`). Прогресс держится
отдельной таблицей, не в снимке строки. Только новая таблица: существующие строки не меняются. DESTRUCTIVE = False.
Откат удаляет таблицу, пока в ней нет истории.
"""

from alembic import op
import sqlalchemy as sa

revision: str = "0245_cutting_line_progress"
down_revision: str | None = "0244_agent_printer_connected"
branch_labels = None
depends_on = None
DESTRUCTIVE = False


def upgrade() -> None:
    op.create_table("production_cutting_line_progress",
        sa.Column("member_id", sa.Uuid(), sa.ForeignKey("production_cutting_members.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("line_key", sa.String(64), primary_key=True),
        sa.Column("done", sa.Numeric(18, 6), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("done >= 0", name="ck_cutting_line_progress_done"))


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM production_cutting_line_progress LIMIT 1")).first():
        raise RuntimeError("Cannot remove cutting line progress history")
    op.drop_table("production_cutting_line_progress")
