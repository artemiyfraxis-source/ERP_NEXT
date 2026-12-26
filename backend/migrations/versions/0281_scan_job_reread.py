"""«Прочитать заново» и сканы без ответа (26.12.2026): что задание сканирования помнит о чтении своего файла.

- `warehouse_scan_jobs.reread` — задание создано, чтобы прочитать уже сохранённый файл ещё раз. Частичный UNIQUE по файлу: пока
  такое задание ждёт ответа, второго нет — два нажатия и два человека дают одно платное чтение.
- `warehouse_scan_jobs.attempts` — сколько чтений начато. Пишется ДО чтения: файл, на котором процесс умирает, после второй
  попытки получает ответ об ошибке, а не читается без конца.

CHECK: и то и другое бывает только у готового задания на УПД, попыток не больше двух. Прежние строки получают false и 0, ничего
не удаляется и не переписывается. DESTRUCTIVE = False. Откат убирает обе колонки: задания и ответы остаются.
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0281_scan_job_reread"
down_revision = "0278_vna_port_cables"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

TABLE = "warehouse_scan_jobs"
INDEX = "uq_warehouse_scan_jobs_reread_waiting"
WAITING = "reread AND result = ''"
# A frozen copy of the model's CHECKs (`scan_jobs.ScanJobRow`): never import app code here.
CHECKS = {
    "ck_warehouse_scan_jobs_reread": "NOT reread OR (status = 'done' AND purpose = 'upd')",
    "ck_warehouse_scan_jobs_attempts": "attempts BETWEEN 0 AND 2 AND (attempts = 0 OR (status = 'done' AND purpose = 'upd'))",
}


def upgrade() -> None:
    with op.batch_alter_table(TABLE) as batch:
        batch.add_column(sa.Column("reread", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column("attempts", sa.SmallInteger(), nullable=False, server_default="0"))
        for name, expression in CHECKS.items():
            batch.create_check_constraint(name, expression)
    op.create_index(INDEX, TABLE, ["file_id"], unique=True, sqlite_where=sa.text(WAITING), postgresql_where=sa.text(WAITING))


def downgrade() -> None:
    op.drop_index(INDEX, table_name=TABLE)
    with op.batch_alter_table(TABLE) as batch:
        for name in CHECKS:
            batch.drop_constraint(name, type_="check")
        batch.drop_column("attempts")
        batch.drop_column("reread")
