"""Справочник заказчиков становится головой (владелец 25.12.2026: «этот справочник должен быть головой, а по итогу это
наоборот свалка, куда падает инфа»): заказчика, его реквизиты, адреса и получателей ведёт человек.

Что добавляется:
- `shipping_customers`: КПП, комментарий, условия доставки и ТК по умолчанию, «проверен» (кто, когда), архив, версия.
  CHECK: ИНН — цифры; КПП — 9 знаков и только при ИНН из 10 цифр; при самовывозе нет ТК; «проверен» — кто и когда вместе.
  UNIQUE ИНН — среди действующих (частичный индекс вместо прежнего ключа): архивный ИНН не держит;
- `shipping_customer_names` — написание названия → заказчик (NULL — чьё оно, не решено);
- `shipping_customer_addresses`, `shipping_customer_contacts` — адреса и получатели заказчика: один действующий ключ и не
  больше одного основного на заказчика (частичные UNIQUE), архивная запись не основная; адрес получателя — того же
  заказчика (составной ключ);
- `shipping_customer_uses` — решение человека о накопленном значении: какая запись, кто, когда (составные ключи — запись
  того же заказчика);
- `shipping_project_addressees`, `shipping_item_addressees` — `address_id`, `contact_id`; `shipments` — ещё и `customer_id`:
  откуда в справочнике взят текст доставки. Пустые; FK RESTRICT; у отправки адрес и получатель — её заказчика.

Данные: одна строка названия на каждое название заказчиков (одно название у нескольких разных ИНН — ничьё, как и раньше
читал поиск). Карточки, отправки, накопленные значения и связи проектов не меняются; из накопленных значений записи не
создаются — их разбирает человек. DESTRUCTIVE = False.

Откат отказывает, пока в справочнике есть введённое человеком: восстановить это не из чего.
"""

from alembic import op
import sqlalchemy as sa

revision = "0279_customers_directory"
down_revision = "0273_evidence_rows_immutable"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

CUSTOMERS, NAMES = "shipping_customers", "shipping_customer_names"
ADDRESSES, CONTACTS, USES = "shipping_customer_addresses", "shipping_customer_contacts", "shipping_customer_uses"
CARDS, ITEMS, SHIPMENTS = "shipping_project_addressees", "shipping_item_addressees", "shipments"
OLD_INN, LIVE_INN = "ux_shipping_customers_inn", "ux_shipping_customers_live_inn"

# Литералы — те же, что в app.modules.shipping.customers_infrastructure (миграция код приложения не тянет).
CUSTOMER_CHECKS = {
    "ck_shipping_customers_inn_digits": "inn IS NULL OR trim(inn, '0123456789') = ''",
    "ck_shipping_customers_kpp": (
        "kpp IS NULL OR (inn IS NOT NULL AND length(inn) = 10 AND length(kpp) = 9 "
        "AND trim(kpp, '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ') = '')"),
    "ck_shipping_customers_terms": "default_terms IS NULL OR default_terms IN ('САМОВЫВОЗ', 'ДОСТАВКА ТК')",
    "ck_shipping_customers_carrier": "default_carrier = '' OR default_terms IS NULL OR default_terms <> 'САМОВЫВОЗ'",
    "ck_shipping_customers_verified": (
        "(verified_at IS NULL AND verified_by = '') OR (verified_at IS NOT NULL AND verified_by <> '')"),
    "ck_shipping_customers_version": "version >= 1",
}
NAME_CHECKS = {"ck_shipping_customer_names_name": "name_key <> '' AND name <> ''"}
ADDRESS_CHECKS = {
    "ck_shipping_customer_addresses_text": "trim(text) <> '' AND key <> ''",
    "ck_shipping_customer_addresses_main": "NOT (is_main AND archived_at IS NOT NULL)",
    "ck_shipping_customer_addresses_version": "version >= 1",
}
CONTACT_CHECKS = {
    "ck_shipping_customer_contacts_person": "trim(person) <> '' AND key <> ''",
    "ck_shipping_customer_contacts_main": "NOT (is_main AND archived_at IS NOT NULL)",
    "ck_shipping_customer_contacts_version": "version >= 1",
}
USE_CHECKS = {
    "ck_shipping_customer_uses_decision": "decision IS NULL OR decision IN ('added', 'same', 'hidden')",
    "ck_shipping_customer_uses_decided": (
        "(decision IS NULL AND decided_at IS NULL AND decided_by = '') OR "
        "(decision IS NOT NULL AND decided_at IS NOT NULL AND decided_by <> '')"),
    "ck_shipping_customer_uses_record": (
        "((decision IS NULL OR decision = 'hidden') AND address_id IS NULL AND contact_id IS NULL) OR "
        "(decision IS NOT NULL AND decision IN ('added', 'same') AND ("
        "(kind = 'address' AND address_id IS NOT NULL AND contact_id IS NULL) OR "
        "(kind = 'contact' AND contact_id IS NOT NULL AND address_id IS NULL))) OR "
        "(decision IS NOT NULL AND decision = 'added' AND kind = 'carrier' AND address_id IS NULL AND contact_id IS NULL)"),
    "ck_shipping_customer_uses_record_version": (
        "record_version IS NULL OR (decision IS NOT NULL AND decision = 'added' AND kind <> 'carrier')"),
    "ck_shipping_customer_uses_version": "version >= 1",
}
SHIPMENT_CHECK = ("ck_shipments_customer_records", "customer_id IS NOT NULL OR (address_id IS NULL AND contact_id IS NULL)")

CUSTOMER_COLUMNS = (
    ("kpp", sa.String(9), None), ("comment", sa.Text(), ""), ("default_terms", sa.String(32), None),
    ("default_carrier", sa.String(255), ""), ("verified_at", sa.DateTime(timezone=True), None),
    ("verified_by", sa.String(255), ""), ("archived_at", sa.DateTime(timezone=True), None), ("version", sa.Integer(), "1"),
)
USE_COLUMNS = (
    ("decision", sa.String(16), None), ("address_id", sa.Uuid(), None), ("contact_id", sa.Uuid(), None),
    ("record_version", sa.Integer(), None), ("decided_at", sa.DateTime(timezone=True), None),
    ("decided_by", sa.String(255), ""), ("version", sa.Integer(), "1"),
)
RECORD_KEYS = (("address_id", ADDRESSES), ("contact_id", CONTACTS))


def _add(batch, columns) -> None:
    for name, kind, default in columns:
        batch.add_column(sa.Column(name, kind, nullable=default is None, server_default=default))


def _checks(checks: dict) -> list:
    return [sa.CheckConstraint(sql, name=name) for name, sql in checks.items()]


def _unique(name: str, table: str, columns: list[str], where: str) -> None:
    op.create_index(name, table, columns, unique=True, sqlite_where=sa.text(where), postgresql_where=sa.text(where))


def _owned(batch, table: str) -> None:
    """Запись справочника — того же заказчика, что и строка."""
    for column, target in RECORD_KEYS:
        batch.create_foreign_key(f"fk_{table}_{column.removesuffix('_id')}", target, [column, "customer_id"],
                                 ["id", "customer_id"], ondelete="RESTRICT")


def upgrade() -> None:
    with op.batch_alter_table(CUSTOMERS) as batch:
        _add(batch, CUSTOMER_COLUMNS)
        batch.drop_constraint(OLD_INN, type_="unique")
        for name, sql in CUSTOMER_CHECKS.items():
            batch.create_check_constraint(name, sql)
    _unique(LIVE_INN, CUSTOMERS, ["inn"], "archived_at IS NULL")

    op.create_table(
        NAMES,
        sa.Column("name_key", sa.String(512), primary_key=True),
        sa.Column("customer_id", sa.Uuid(), sa.ForeignKey(
            f"{CUSTOMERS}.id", name="fk_shipping_customer_names_customer", ondelete="CASCADE"), nullable=True),
        sa.Column("name", sa.String(512), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        *_checks(NAME_CHECKS),
    )
    op.create_index(f"ix_{NAMES}_customer_id", NAMES, ["customer_id"])
    op.create_table(
        ADDRESSES,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("customer_id", sa.Uuid(), sa.ForeignKey(
            f"{CUSTOMERS}.id", name="fk_shipping_customer_addresses_customer", ondelete="RESTRICT"), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("key", sa.String(512), nullable=False),
        sa.Column("consignee", sa.String(512), nullable=False, server_default=""),
        sa.Column("comment", sa.Text(), nullable=False, server_default=""),
        sa.Column("is_main", sa.Boolean(), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.UniqueConstraint("id", "customer_id", name="uq_shipping_customer_addresses_owner"),
        *_checks(ADDRESS_CHECKS),
    )
    op.create_table(
        CONTACTS,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("customer_id", sa.Uuid(), sa.ForeignKey(
            f"{CUSTOMERS}.id", name="fk_shipping_customer_contacts_customer", ondelete="RESTRICT"), nullable=False),
        sa.Column("person", sa.String(255), nullable=False),
        sa.Column("phone", sa.String(128), nullable=False, server_default=""),
        sa.Column("key", sa.String(512), nullable=False),
        sa.Column("address_id", sa.Uuid(), nullable=True),
        sa.Column("is_main", sa.Boolean(), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.UniqueConstraint("id", "customer_id", name="uq_shipping_customer_contacts_owner"),
        sa.ForeignKeyConstraint(["address_id", "customer_id"], [f"{ADDRESSES}.id", f"{ADDRESSES}.customer_id"],
                                name="fk_shipping_customer_contacts_address", ondelete="RESTRICT"),
        *_checks(CONTACT_CHECKS),
    )
    op.create_index(f"ix_{CONTACTS}_address_id", CONTACTS, ["address_id"])
    for table in (ADDRESSES, CONTACTS):
        op.create_index(f"ix_{table}_customer_id", table, ["customer_id"])
        _unique(f"ux_{table}_live_key", table, ["customer_id", "key"], "archived_at IS NULL")
        _unique(f"ux_{table}_main", table, ["customer_id"], "is_main")

    with op.batch_alter_table(USES) as batch:
        _add(batch, USE_COLUMNS)
        _owned(batch, USES)
        for name, sql in USE_CHECKS.items():
            batch.create_check_constraint(name, sql)
    for table in (CARDS, ITEMS):
        with op.batch_alter_table(table) as batch:
            for column, target in RECORD_KEYS:
                batch.add_column(sa.Column(column, sa.Uuid(), nullable=True))
                batch.create_foreign_key(f"fk_{table}_{column.removesuffix('_id')}", target, [column], ["id"], ondelete="RESTRICT")
    with op.batch_alter_table(SHIPMENTS) as batch:
        for column in ("customer_id", "address_id", "contact_id"):
            batch.add_column(sa.Column(column, sa.Uuid(), nullable=True))
        batch.create_foreign_key("fk_shipments_customer", CUSTOMERS, ["customer_id"], ["id"], ondelete="RESTRICT")
        _owned(batch, SHIPMENTS)
        batch.create_check_constraint(*SHIPMENT_CHECK)
    op.create_index("ix_shipments_customer_id", SHIPMENTS, ["customer_id"])
    for table in (USES, CARDS, ITEMS, SHIPMENTS):
        for column, _target in RECORD_KEYS:
            op.create_index(f"ix_{table}_{column}", table, [column])
    _fill_names(op.get_bind())


def _fill_names(connection) -> None:
    """Строка на каждое название; чьё оно — тем же правилом, каким заказчика по названию находили до сих пор."""
    customers = sa.table(CUSTOMERS, sa.column("id", sa.Uuid()), sa.column("inn"), sa.column("name_key"), sa.column("name"),
                         sa.column("created_at", sa.DateTime(timezone=True)))
    names = sa.table(NAMES, sa.column("name_key"), sa.column("customer_id", sa.Uuid()), sa.column("name"),
                     sa.column("created_at", sa.DateTime(timezone=True)))
    by_key: dict[str, list] = {}
    for row in connection.execute(sa.select(customers).order_by(customers.c.created_at, customers.c.id)):
        by_key.setdefault(row.name_key, []).append(row)
    rows = []
    for key, holders in by_key.items():
        without = [row for row in holders if row.inn is None]
        owner = without[0] if len(without) == 1 else holders[0] if len(holders) == 1 else None
        shown = owner or holders[0]
        rows.append({"name_key": key, "customer_id": owner.id if owner else None, "name": shown.name, "created_at": shown.created_at})
    if rows:
        connection.execute(names.insert(), rows)


ENTERED = {  # введённое человеком: из карточек и отправок не восстановить
    "адреса": f"SELECT count(*) FROM {ADDRESSES}",
    "получатели": f"SELECT count(*) FROM {CONTACTS}",
    "разобранные значения": f"SELECT count(*) FROM {USES} WHERE decision IS NOT NULL",
    "реквизиты, проверка или архив заказчика": (
        f"SELECT count(*) FROM {CUSTOMERS} WHERE kpp IS NOT NULL OR comment <> '' OR default_terms IS NOT NULL "
        "OR default_carrier <> '' OR verified_at IS NOT NULL OR archived_at IS NOT NULL"),
    "прежние названия заказчиков": (
        f"SELECT count(*) FROM {NAMES} WHERE NOT EXISTS "
        f"(SELECT 1 FROM {CUSTOMERS} WHERE {CUSTOMERS}.name_key = {NAMES}.name_key)"),
    "ссылки отправок и карточек": " + ".join(
        [f"SELECT (SELECT count(*) FROM {SHIPMENTS} WHERE customer_id IS NOT NULL)",
         *(f"(SELECT count(*) FROM {table} WHERE address_id IS NOT NULL OR contact_id IS NOT NULL)" for table in (CARDS, ITEMS))]),
}


def downgrade() -> None:
    connection = op.get_bind()
    held = [f"{what} — {count}" for what, sql in ENTERED.items() if (count := connection.execute(sa.text(sql)).scalar_one())]
    if held:
        raise RuntimeError("Откат 0279 невозможен: в справочнике заказчиков есть введённое людьми (" + ", ".join(held)
                           + "). Восстановите копию базы до обновления.")
    for table in (USES, CARDS, ITEMS, SHIPMENTS):
        for column, _target in RECORD_KEYS:
            op.drop_index(f"ix_{table}_{column}", table_name=table)
    op.drop_index("ix_shipments_customer_id", table_name=SHIPMENTS)
    with op.batch_alter_table(SHIPMENTS) as batch:
        batch.drop_constraint(SHIPMENT_CHECK[0], type_="check")
        for name in ("customer", "address", "contact"):
            batch.drop_constraint(f"fk_shipments_{name}", type_="foreignkey")
        for column in ("customer_id", "address_id", "contact_id"):
            batch.drop_column(column)
    for table in (CARDS, ITEMS):
        with op.batch_alter_table(table) as batch:
            for column, _target in RECORD_KEYS:
                batch.drop_constraint(f"fk_{table}_{column.removesuffix('_id')}", type_="foreignkey")
                batch.drop_column(column)
    with op.batch_alter_table(USES) as batch:
        for name in USE_CHECKS:
            batch.drop_constraint(name, type_="check")
        for column, _target in RECORD_KEYS:
            batch.drop_constraint(f"fk_{USES}_{column.removesuffix('_id')}", type_="foreignkey")
        for name, _kind, _default in USE_COLUMNS:
            batch.drop_column(name)
    op.drop_table(CONTACTS)
    op.drop_table(ADDRESSES)
    op.drop_table(NAMES)
    op.drop_index(LIVE_INN, table_name=CUSTOMERS)
    with op.batch_alter_table(CUSTOMERS) as batch:
        for name in CUSTOMER_CHECKS:
            batch.drop_constraint(name, type_="check")
        for name, _kind, _default in CUSTOMER_COLUMNS:
            batch.drop_column(name)
        batch.create_unique_constraint(OLD_INN, ["inn"])
