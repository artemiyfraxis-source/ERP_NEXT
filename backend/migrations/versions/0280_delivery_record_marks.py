"""Кто поставил ссылку на справочник: разбор накопленного или человек.

Ссылки карточек проекта, доставки КБ и отправок на адрес и получателя заказчика (0279) ставят двое: человек, который выбрал
запись, и разбор накопленного («добавить в справочник», «это то же, что …») — тем, у кого текст уже такой же. Возврат
решения должен снять ровно свои ссылки и не тронуть выбранного человеком, поэтому рядом с каждой ссылкой — отметка:
- `address_value_id`, `contact_value_id` в `shipping_project_addressees`, `shipping_item_addressees` и `shipments` — какое
  разобранное значение (`shipping_customer_uses`) поставило ссылку; пусто — её выбрал человек. FK RESTRICT;
- CHECK: отметка — только рядом со своей ссылкой.

Все строки начинают с пустых отметок; ничего не переписывается. DESTRUCTIVE = False. Откат отказывает, пока есть хоть одна
отметка: без неё возврат решения не отличил бы свою ссылку от выбранной человеком.
"""

from alembic import op
import sqlalchemy as sa

revision = "0280_delivery_record_marks"
down_revision = "0278_vna_port_cables"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

TABLES = ("shipping_project_addressees", "shipping_item_addressees", "shipments")
MARKS = {"address_id": "address_value_id", "contact_id": "contact_value_id"}
VALUES = "shipping_customer_uses"


def _name(prefix: str, table: str, mark: str) -> str:
    return f"{prefix}_{table}_{mark.removesuffix('_id')}"


def upgrade() -> None:
    for table in TABLES:
        with op.batch_alter_table(table) as batch:
            for key, mark in MARKS.items():
                batch.add_column(sa.Column(mark, sa.Uuid(), nullable=True))
                batch.create_foreign_key(_name("fk", table, mark), VALUES, [mark], ["id"], ondelete="RESTRICT")
                batch.create_check_constraint(_name("ck", table, mark), f"{mark} IS NULL OR {key} IS NOT NULL")
        for mark in MARKS.values():
            op.create_index(f"ix_{table}_{mark}", table, [mark])


def downgrade() -> None:
    marked = " OR ".join(f"{mark} IS NOT NULL" for mark in MARKS.values())

    def count(table: str, where: str = "") -> int:
        return op.get_bind().execute(sa.text(f"SELECT count(*) FROM {table} WHERE ({marked}){where}")).scalar_one()

    held = sum(count(table) for table in TABLES)
    if held:
        gone = count("shipments", " AND (status IN ('Упакована', 'Отгружена', 'Закрыта', 'Отменена') OR pl_number <> '' OR dn_number <> '' "
                                  "OR track_number <> '')")
        raise RuntimeError(
            f"Откат 0280 невозможен: ссылок, поставленных разбором справочника, — {held}, из них в отправках на бумаге и "
            f"отменённых — {gone}. " + ("Такие отправки не меняются и возвратом решений не освобождаются: восстановите копию базы до обновления."
                                       if gone else "Их снимет возврат этих решений в «Не разобрано» на карточках заказчиков."))
    for table in TABLES:
        for mark in MARKS.values():
            op.drop_index(f"ix_{table}_{mark}", table_name=table)
        with op.batch_alter_table(table) as batch:
            for mark in MARKS.values():
                batch.drop_constraint(_name("ck", table, mark), type_="check")
                batch.drop_constraint(_name("fk", table, mark), type_="foreignkey")
                batch.drop_column(mark)
