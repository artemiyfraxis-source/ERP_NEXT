"""Печать паспортов ОТК через ERP на принтер ПК ОТК (владелец 02.12.2026: Canon iR C3326 у ПК ОТК, печать — как
сегодня, сразу после замера).

- `warehouse_document_print_jobs.source` += 'passport': задание паспорта изделия (агент печатает его двусторонним
  цветным листом); прежние источники не меняются.
- `warehouse_passport_printer` — одна строка (id = 1): какая очередь документов какого ПК печатает паспорта ОТК и
  печатать ли паспорт сразу после годного замера (по умолчанию да). Нет строки — паспорта через ERP не печатаются.

Данные не меняются, не DESTRUCTIVE. Откат: таблица удаляется; CHECK источника возвращается, только когда заданий
паспортов в очереди нет (иначе — отказ: это история печати).
"""

from alembic import op
import sqlalchemy as sa

revision = "0229_passport_printing"
down_revision = "0228_production_qc_norm_revision"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

JOBS = "warehouse_document_print_jobs"
SOURCE_CHECK = "ck_document_print_job_source"
TABLE = "warehouse_passport_printer"


def upgrade() -> None:
    with op.batch_alter_table(JOBS) as batch:
        batch.drop_constraint(SOURCE_CHECK, type_="check")
        batch.create_check_constraint(SOURCE_CHECK, "source IN ('upload', 'test', 'scan', 'passport')")
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("machine_id", sa.String(80), sa.ForeignKey("warehouse_scan_agents.machine_id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("printer", sa.String(255), nullable=False),
        sa.Column("auto_print", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("updated_by", sa.String(255), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_passport_printer_single_row"),
        sa.CheckConstraint("trim(printer) <> ''", name="ck_passport_printer_name"),
        sa.CheckConstraint("trim(updated_by) <> ''", name="ck_passport_printer_by"),
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.execute(sa.text(f"SELECT count(*) FROM {JOBS} WHERE source = 'passport'")).scalar():
        raise RuntimeError("В очереди печати есть задания паспортов ОТК — откат 0229 отменён")
    op.drop_table(TABLE)
    with op.batch_alter_table(JOBS) as batch:
        batch.drop_constraint(SOURCE_CHECK, type_="check")
        batch.create_check_constraint(SOURCE_CHECK, "source IN ('upload', 'test', 'scan')")
