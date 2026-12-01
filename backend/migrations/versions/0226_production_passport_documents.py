"""Архив выданных паспортов качества изделий `production_passport_documents` (решение 27.11.2026 «PDF-архив + бумага»).

Паспорт, выданный по решению ОТК «Годно» (первая печать, «PDF» или электронный паспорт), хранится PDF-ом и больше не
меняется: перепечатка отдаёт те же байты. Строка — изделие (`serial_id`), основание (`basis_key`: id замера КСВН или
«sample:…» — выборка партии «1 из N», тогда `measurement_id` пуст) и версия: новый замер — новая версия, старая остаётся.
UNIQUE (изделие, основание) и (изделие, версия); заводской номер — снимок «FRX.…»; PDF 1 байт … 20 МБ с SHA-256.
UPDATE запрещён триггером (PostgreSQL и SQLite): выданный документ неизменен.

Новая пустая таблица; данные не меняются; не DESTRUCTIVE. Откат отказывает, пока в архиве есть паспорта: это выданные
заказчикам документы.
"""

from alembic import op
import sqlalchemy as sa

revision = "0226_production_passport_documents"
down_revision = "0222_production_serial_factory_number"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

TABLE = "production_passport_documents"
TRIGGER = "trg_production_passport_immutable"
FUNCTION = "production_passport_immutable"
MESSAGE = "Выданный паспорт качества не меняется (0226)"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("serial_id", sa.Uuid(), sa.ForeignKey("production_serials.id", ondelete="RESTRICT",
                                                         name="fk_production_passport_serial"), nullable=False),
        sa.Column("measurement_id", sa.Uuid(), sa.ForeignKey("production_vswr_measurements.id", ondelete="RESTRICT",
                                                              name="fk_production_passport_measurement"), nullable=True),
        sa.Column("basis_key", sa.String(80), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("factory_number", sa.String(128), nullable=False),
        sa.Column("file_name", sa.String(255), nullable=False),
        sa.Column("pdf", sa.LargeBinary(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("issued_by", sa.String(255), nullable=False),
        sa.UniqueConstraint("serial_id", "basis_key", name="uq_production_passport_basis"),
        sa.UniqueConstraint("serial_id", "version", name="uq_production_passport_version"),
        sa.CheckConstraint("version >= 1", name="ck_production_passport_version"),
        sa.CheckConstraint("factory_number LIKE 'FRX._%'", name="ck_production_passport_factory_number"),
        sa.CheckConstraint("length(trim(basis_key)) > 0", name="ck_production_passport_basis"),
        sa.CheckConstraint("measurement_id IS NOT NULL OR basis_key LIKE 'sample:%'",
                           name="ck_production_passport_measurement"),
        sa.CheckConstraint("length(trim(file_name)) > 0", name="ck_production_passport_file_name"),
        sa.CheckConstraint("length(pdf) BETWEEN 1 AND 20971520", name="ck_production_passport_pdf"),
        sa.CheckConstraint("length(sha256) = 64", name="ck_production_passport_sha256"),
        sa.CheckConstraint("length(trim(issued_by)) > 0", name="ck_production_passport_issued_by"),
    )
    op.create_index("ix_production_passport_documents_serial_id", TABLE, ["serial_id"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute(f"""
            CREATE FUNCTION {FUNCTION}() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION '{MESSAGE}'; END $$""")
        op.execute(f"CREATE TRIGGER {TRIGGER} BEFORE UPDATE ON {TABLE} FOR EACH ROW EXECUTE FUNCTION {FUNCTION}()")
    else:
        op.execute(f"CREATE TRIGGER {TRIGGER} BEFORE UPDATE ON {TABLE} BEGIN SELECT RAISE(ABORT, '{MESSAGE}'); END")


def downgrade() -> None:
    count = op.get_bind().execute(sa.text(f"SELECT count(*) FROM {TABLE}")).scalar_one()
    if count:
        raise RuntimeError(f"{TABLE}: в архиве {count} выданных паспортов (0226) — это документы заказчиков; "
                           "откат их потерял бы")
    if op.get_bind().dialect.name == "postgresql":
        op.execute(f"DROP TRIGGER IF EXISTS {TRIGGER} ON {TABLE}")
        op.execute(f"DROP FUNCTION IF EXISTS {FUNCTION}()")
    else:
        op.execute(f"DROP TRIGGER IF EXISTS {TRIGGER}")
    op.drop_index("ix_production_passport_documents_serial_id", table_name=TABLE)
    op.drop_table(TABLE)
