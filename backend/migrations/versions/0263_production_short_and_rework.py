"""Задание закрывается с недостачей, доработанный брак сдаётся обратно (обход 08.12.2026, полоса PB-2a часть B).

- `production_tasks.finished_short` int NOT NULL DEFAULT 0: сколько изделий тиража финальный этап цеха не сдал годными,
  когда задание закрыли «Выполнено» с подтверждённой недостачей. CHECK `ck_production_tasks_finished_short`:
  0 ≤ finished_short ≤ quantity, и не 0 — только у «Выполнено» по этапам (`finish_basis = 'stages'`).
- `production_outputs.rework_of_defect_id` (NULL, FK `production_defects`): сдача после доработки — годные той же
  операции по записи брака с решением «Доработка», без входов. CHECK `ck_production_outputs_rework`: у такой сдачи брака
  нет, годных больше нуля и нет сессии работы. Индекс по столбцу — сумма доработанного по браку.

Существующие строки: `finished_short` = 0 у всех (DEFAULT). Так и было по смыслу: до 0263 «Выполнено» по этапам
закрывалось только при сданном тираже, и КБ считала выполненное задание сделанным целиком (`max(сдано, тираж)`); с 0
она и дальше берёт `тираж − finished_short` = тираж — «сделано» по каждой КБ не меняется. `rework_of_defect_id` пуст —
сдач после доработки до 0263 не было.

Печатает сверку: строк в обеих таблицах до / после (равны), заданий с недостачей после (0). Откат снимает CHECK,
индекс и столбцы (недостача и связь с браком остаются в журнале действий). DESTRUCTIVE = False.
"""

import logging
from typing import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0263_production_short_and_rework"
down_revision: str | None = "0262_notification_link"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
DESTRUCTIVE = False

logger = logging.getLogger("alembic.runtime.migration")

TASKS = "production_tasks"
OUTPUTS = "production_outputs"
SHORT_CHECK = "ck_production_tasks_finished_short"
# Frozen copy of the app rule (infrastructure.py TASK_SHORT_CHECK / OUTPUT_REWORK_CHECK): never import app code.
SHORT_SQL = (
    "finished_short >= 0 AND finished_short <= quantity "
    "AND (finished_short = 0 OR (status = 'Выполнено' AND finish_basis = 'stages'))"
)
REWORK_CHECK = "ck_production_outputs_rework"
REWORK_SQL = (
    "rework_of_defect_id IS NULL OR (defect_quantity = 0 AND good_quantity > 0 AND session_id IS NULL)"
)
REWORK_FK = "fk_production_outputs_rework_of_defect"
REWORK_INDEX = "ix_production_outputs_rework_of_defect_id"


def _count(table: str, where: str = "") -> int:
    return int(op.get_bind().execute(sa.text(f"SELECT COUNT(*) FROM {table}{where}")).scalar() or 0)


def upgrade() -> None:
    before = {table: _count(table) for table in (TASKS, OUTPUTS)}
    with op.batch_alter_table(TASKS) as batch:
        batch.add_column(sa.Column("finished_short", sa.Integer(), nullable=False, server_default="0"))
        batch.create_check_constraint(SHORT_CHECK, SHORT_SQL)
    with op.batch_alter_table(OUTPUTS) as batch:
        batch.add_column(sa.Column("rework_of_defect_id", sa.Uuid(), nullable=True))
        batch.create_foreign_key(REWORK_FK, "production_defects", ["rework_of_defect_id"], ["id"])
        batch.create_check_constraint(REWORK_CHECK, REWORK_SQL)
        batch.create_index(REWORK_INDEX, ["rework_of_defect_id"])
    after = {table: _count(table) for table in (TASKS, OUTPUTS)}
    short = _count(TASKS, " WHERE finished_short <> 0")
    reworked = _count(OUTPUTS, " WHERE rework_of_defect_id IS NOT NULL")
    logger.info(
        "production_tasks: до %s, после %s, с недостачей %s; production_outputs: до %s, после %s, после доработки %s",
        before[TASKS], after[TASKS], short, before[OUTPUTS], after[OUTPUTS], reworked,
    )
    if before != after or short or reworked:
        raise RuntimeError(f"0263: было {before}, стало {after}; с недостачей {short}, после доработки {reworked}")


def downgrade() -> None:
    with op.batch_alter_table(OUTPUTS) as batch:
        batch.drop_index(REWORK_INDEX)
        batch.drop_constraint(REWORK_CHECK, type_="check")
        batch.drop_constraint(REWORK_FK, type_="foreignkey")
        batch.drop_column("rework_of_defect_id")
    with op.batch_alter_table(TASKS) as batch:
        batch.drop_constraint(SHORT_CHECK, type_="check")
        batch.drop_column("finished_short")
