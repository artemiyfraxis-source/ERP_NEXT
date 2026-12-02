"""«Обновить норму ОТК» задания (владелец 02.12.2026): ревизия ЭТК, по которой ОТК судит изделия.

Задание с начатой резкой закреплено на своей ревизии ЭТК и не перезакрепляется. Когда новая выданная ревизия
отличается только нормой приёмки (КСВН, полоса, затухание, «Контроль КСВН»), мастер или ОТК переводят на неё только
приёмку: `production_tasks.qc_norm_revision`. Резка, состав и нормы времени остаются на `techcard_revision`.

CHECK: норма ОТК только у задания с закреплённой ревизией и только новее неё. Новая колонка пустая — данные не
меняются, не DESTRUCTIVE. Откат отказывает, пока у заданий есть норма ОТК: это решения мастера/ОТК (журнал аудита).
"""

from alembic import op
import sqlalchemy as sa

revision = "0228_production_qc_norm_revision"
down_revision = "0227_instrument_concessions"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

TABLE = "production_tasks"
COLUMN = "qc_norm_revision"
CHECK = "ck_production_tasks_qc_norm_revision"
# Frozen copy of the app rule (infrastructure.py): never import app code here.
CHECK_SQL = "qc_norm_revision IS NULL OR (techcard_revision IS NOT NULL AND qc_norm_revision > techcard_revision)"


def upgrade() -> None:
    with op.batch_alter_table(TABLE) as batch:
        batch.add_column(sa.Column(COLUMN, sa.Integer(), nullable=True))
        batch.create_check_constraint(CHECK, CHECK_SQL)


def downgrade() -> None:
    count = op.get_bind().execute(sa.text(f"SELECT count(*) FROM {TABLE} WHERE {COLUMN} IS NOT NULL")).scalar_one()
    if count:
        raise RuntimeError(f"{TABLE}: у {count} заданий норма ОТК из новой ревизии ЭТК (0228) — откат вернул бы им прежнюю")
    with op.batch_alter_table(TABLE) as batch:
        batch.drop_constraint(CHECK, type_="check")
        batch.drop_column(COLUMN)
