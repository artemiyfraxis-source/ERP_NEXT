"""Печать на МФУ — цветная или ч/б (владелец 02.12.2026: «печать цвет/ч-б в максимальном качестве»).

`warehouse_document_print_jobs.color` — как печатать задание: TRUE — цветная, FALSE — ч/б. Агент передаёт это
SumatraPDF (`color` / `monochrome`) или драйверу Windows. Прежние задания и паспорта ОТК — цветные (DEFAULT TRUE):
так их и печатала очередь (цвет по умолчанию драйвера), паспорт всегда цветной.

Новая колонка со значением по умолчанию: данные не меняются, не DESTRUCTIVE. Откат удаляет колонку.
"""

from alembic import op
import sqlalchemy as sa

revision = "0231_document_print_color"
down_revision = "0230_shipping_customers"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

JOBS = "warehouse_document_print_jobs"
PASSPORT_COLOR = "ck_document_print_job_passport_color"


def upgrade() -> None:
    with op.batch_alter_table(JOBS) as batch:
        batch.add_column(sa.Column("color", sa.Boolean(), nullable=False, server_default=sa.true()))
        # Паспорт ОТК — всегда цветной двусторонний лист.
        batch.create_check_constraint(PASSPORT_COLOR, "source <> 'passport' OR color")


def downgrade() -> None:
    with op.batch_alter_table(JOBS) as batch:
        batch.drop_constraint(PASSPORT_COLOR, type_="check")
        batch.drop_column("color")
