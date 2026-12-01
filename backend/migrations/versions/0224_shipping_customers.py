"""Справочник заказчиков отгрузки (владелец 01.12.2026): заказчик, его адреса/получатели/ТК с числом применений и
привязка проектов. Новые пустые таблицы; существующие строки не меняются.

`shipping_customers`: одна строка на заказчика. UNIQUE (inn) — ИНН один на заказчика; частичный UNIQUE (name_key)
там, где ИНН ещё неизвестен, — «ООО "МЕГАТРОН"» и «ооо «мегатрон»» одна запись. CHECK: ИНН из 10 или 12 знаков,
ключ и название непусты.
`shipping_customer_uses`: адрес / получатель (с телефоном) / ТК заказчика; UNIQUE (customer_id, kind, key),
число применений ≥ 1, FK на заказчика с каскадом.
`shipping_customer_projects`: проект → заказчик (один проект — один заказчик).

Заполняются сами при записи данных доставки и разовой командой `python -m app.modules.shipping.customers_backfill`
(не в миграции). Это производные данные: откат просто удаляет таблицы, всё восстанавливается дозаполнением. Не DESTRUCTIVE.
"""

from alembic import op
import sqlalchemy as sa

revision = "0224_shipping_customers"
down_revision = "0222_production_serial_factory_number"
branch_labels = None
depends_on = None
DESTRUCTIVE = False


def upgrade():
    op.create_table(
        "shipping_customers",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("inn", sa.String(12), nullable=True),
        sa.Column("name_key", sa.String(512), nullable=False),
        sa.Column("name", sa.String(512), nullable=False),
        sa.Column("last_project", sa.String(255), nullable=False, server_default=""),
        sa.Column("upd_type", sa.String(32), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("inn", name="ux_shipping_customers_inn"),
        sa.CheckConstraint("inn IS NULL OR length(inn) IN (10, 12)", name="ck_shipping_customers_inn"),
        sa.CheckConstraint("name_key <> '' AND name <> ''", name="ck_shipping_customers_name"),
    )
    op.create_index("ix_shipping_customers_name_key", "shipping_customers", ["name_key"])
    op.create_index(
        "ux_shipping_customers_name_key_no_inn", "shipping_customers", ["name_key"], unique=True,
        sqlite_where=sa.text("inn IS NULL"), postgresql_where=sa.text("inn IS NULL"),
    )
    op.create_table(
        "shipping_customer_uses",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("customer_id", sa.Uuid(), sa.ForeignKey("shipping_customers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("key", sa.String(512), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("extra", sa.String(128), nullable=False, server_default=""),
        sa.Column("uses", sa.Integer(), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_project", sa.String(255), nullable=False, server_default=""),
        sa.UniqueConstraint("customer_id", "kind", "key", name="ux_shipping_customer_uses_key"),
        sa.CheckConstraint("kind IN ('address', 'contact', 'carrier')", name="ck_shipping_customer_uses_kind"),
        sa.CheckConstraint("uses >= 1 AND key <> '' AND value <> ''", name="ck_shipping_customer_uses_value"),
    )
    op.create_index("ix_shipping_customer_uses_customer_id", "shipping_customer_uses", ["customer_id"])
    op.create_table(
        "shipping_customer_projects",
        sa.Column("project_key", sa.String(255), primary_key=True),
        sa.Column("customer_id", sa.Uuid(), sa.ForeignKey("shipping_customers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project", sa.String(255), nullable=False),
        sa.Column("linked_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("project_key <> ''", name="ck_shipping_customer_projects_key"),
    )
    op.create_index("ix_shipping_customer_projects_customer_id", "shipping_customer_projects", ["customer_id"])


def downgrade():
    op.drop_index("ix_shipping_customer_projects_customer_id", table_name="shipping_customer_projects")
    op.drop_table("shipping_customer_projects")
    op.drop_index("ix_shipping_customer_uses_customer_id", table_name="shipping_customer_uses")
    op.drop_table("shipping_customer_uses")
    op.drop_index("ux_shipping_customers_name_key_no_inn", table_name="shipping_customers")
    op.drop_index("ix_shipping_customers_name_key", table_name="shipping_customers")
    op.drop_table("shipping_customers")
