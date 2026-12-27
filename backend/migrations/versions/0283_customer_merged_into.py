"""«Объединить с …» в справочнике заказчиков (27.12.2026): с какой карточкой объединили эту.

`shipping_customers.merged_into_id` — карточка, в которой теперь всё; пусто — карточку не объединяли. FK RESTRICT: остающуюся не удалить.
CHECK: объединённая — в архиве (вернуть её отдельно не даёт сама база) и не сама с собой.

Только колонка, индекс и ограничения: ни одна строка не переписывается, объединённых ещё нет. DESTRUCTIVE = False. Откат отказывает,
пока есть хоть одна объединённая карточка: без отметки её можно было бы вернуть, а её отправки на бумаге потеряли бы хозяина.
"""

from alembic import op
import sqlalchemy as sa

revision = "0283_customer_merged_into"
down_revision = "0282_customer_name_decisions"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

CUSTOMERS, COLUMN = "shipping_customers", "merged_into_id"
KEY, INDEX = "fk_shipping_customers_merged_into", "ix_shipping_customers_merged_into_id"
# Копия CHECK модели (`customers_infrastructure.CUSTOMER_CHECKS`): код приложения миграция не читает.
CHECKS = {
    "ck_shipping_customers_merged_archived": "merged_into_id IS NULL OR archived_at IS NOT NULL",
    "ck_shipping_customers_merged_other": "merged_into_id IS NULL OR merged_into_id <> id",
}


def upgrade() -> None:
    with op.batch_alter_table(CUSTOMERS) as batch:
        batch.add_column(sa.Column(COLUMN, sa.Uuid(), nullable=True))
        batch.create_foreign_key(KEY, CUSTOMERS, [COLUMN], ["id"], ondelete="RESTRICT")
        for name, expression in CHECKS.items():
            batch.create_check_constraint(name, expression)
    op.create_index(INDEX, CUSTOMERS, [COLUMN])


def downgrade() -> None:
    merged = op.get_bind().execute(sa.text(f"SELECT count(*) FROM {CUSTOMERS} WHERE {COLUMN} IS NOT NULL")).scalar_one()
    if merged:
        raise RuntimeError(f"Откат 0283 невозможен: объединённых карточек заказчиков — {merged}. Восстановите копию базы до обновления.")
    op.drop_index(INDEX, table_name=CUSTOMERS)
    with op.batch_alter_table(CUSTOMERS) as batch:
        for name in CHECKS:
            batch.drop_constraint(name, type_="check")
        batch.drop_constraint(KEY, type_="foreignkey")
        batch.drop_column(COLUMN)
