"""«Не заказчик» и отмена «это тот же, что …» в справочнике заказчиков (27.12.2026).

- `shipping_dismissed_names` — названия на проектах и отправках, про которые человек сказал «это не заказчик» («звонок с сайта»):
  написание (ключ и ИНН), кто и когда. UNIQUE: одно решение на написание. Вернули название в список — строки нет, след — в журнале;
- `shipping_customer_projects.moved_from_id` — у кого проект забрал человек словами «это тот же, что …»: отмена вернёт его туда же.
  FK SET NULL; CHECK: не тот же самый заказчик.

Таблица новая и пустая, у прежних связей отметка пустая: ни одна строка не переписывается. DESTRUCTIVE = False. Откат отказывает,
пока есть хоть одно решение или отметка: взять их больше неоткуда.
"""

from alembic import op
import sqlalchemy as sa

revision = "0282_customer_name_decisions"
down_revision = "0280_delivery_record_marks"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

NAMES, LINKS, CUSTOMERS = "shipping_dismissed_names", "shipping_customer_projects", "shipping_customers"
KEY, CHECK = "fk_shipping_customer_projects_moved_from", "ck_shipping_customer_projects_moved_from"
# Копия CHECK модели (`customers_infrastructure.DISMISSED_CHECKS`): код приложения миграция не читает.
CHECKS = {
    "ck_shipping_dismissed_names_name": "trim(name) <> '' AND name_key <> ''",
    "ck_shipping_dismissed_names_inn": "inn = '' OR (length(inn) IN (10, 12) AND trim(inn, '0123456789') = '')",
    "ck_shipping_dismissed_names_decided": "decided_by <> ''",
}


def upgrade() -> None:
    op.create_table(
        NAMES,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name_key", sa.String(512), nullable=False),
        sa.Column("inn", sa.String(12), nullable=False, server_default=""),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_by", sa.String(255), nullable=False),
        sa.UniqueConstraint("name_key", "inn", name="uq_shipping_dismissed_names_spelling"),
        *(sa.CheckConstraint(expression, name=name) for name, expression in CHECKS.items()),
    )
    with op.batch_alter_table(LINKS) as batch:
        batch.add_column(sa.Column("moved_from_id", sa.Uuid(), nullable=True))
        batch.create_foreign_key(KEY, CUSTOMERS, ["moved_from_id"], ["id"], ondelete="SET NULL")
        batch.create_check_constraint(CHECK, "moved_from_id IS NULL OR moved_from_id <> customer_id")
    op.create_index(f"ix_{LINKS}_moved_from_id", LINKS, ["moved_from_id"])


def downgrade() -> None:
    def count(table: str, where: str = "") -> int:
        return op.get_bind().execute(sa.text(f"SELECT count(*) FROM {table}{where}")).scalar_one()

    dismissed, moved = count(NAMES), count(LINKS, " WHERE moved_from_id IS NOT NULL")
    if dismissed or moved:
        raise RuntimeError(f"Откат 0282 невозможен: решений «не заказчик» — {dismissed}, проектов, отданных другому заказчику, — {moved}. "
                           "Верните названия в список и отмените передачу или восстановите копию базы до обновления.")
    op.drop_index(f"ix_{LINKS}_moved_from_id", table_name=LINKS)
    with op.batch_alter_table(LINKS) as batch:
        batch.drop_constraint(CHECK, type_="check")
        batch.drop_constraint(KEY, type_="foreignkey")
        batch.drop_column("moved_from_id")
    op.drop_table(NAMES)
