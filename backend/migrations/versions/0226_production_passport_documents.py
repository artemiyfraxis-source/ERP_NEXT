"""Архив выданных паспортов качества изделий `production_passport_documents` (решение 27.11.2026 «PDF-архив + бумага»).

Паспорт, выданный по решению ОТК «Годно» (первая печать, «PDF» или электронный паспорт), хранится PDF-ом и больше не
меняется: перепечатка отдаёт те же байты. Строка — изделие (`serial_id`), основание (`basis_key`: id замера КСВН или
«sample:…» — выборка партии «1 из N», тогда `measurement_id` пуст) и версия: новый замер — новая версия, старая остаётся.
UNIQUE (изделие, основание) и (изделие, версия); заводской номер — снимок «FRX.…»; PDF 1 байт … 20 МБ с SHA-256.
UPDATE запрещён триггером (PostgreSQL и SQLite): выданный документ неизменен.

Затухание сборки (владелец 01.12.2026: «так же по затуханию») — у замера КСВН свой записанный результат, рядом с
решением по КСВН, не вместо него (`ck_production_vswr_auto_verdict` не меняется): наибольшие вносимые потери по S21 / S12
`loss_peak_db` на `loss_peak_mhz`, норма `loss_norm_db` (нет — NULL) и решение `loss_verdict` pass / fail / undefined.
CHECK `ck_production_vswr_loss`: пик и его частота — вместе; норма > 0; нормы или пика нет — только undefined; иначе
pass ⇔ пик ≤ нормы, fail ⇔ пик > нормы. Готовность изделия — худшее из КСВН и затухания; undefined не мешает.

Новая пустая таблица и четыре колонки замеров; существующие замеры — undefined (server default), их данные не меняются;
не DESTRUCTIVE. Откат отказывает, пока в архиве есть паспорта (выданные заказчикам документы) или у замеров записано
затухание.
"""

from alembic import op
import sqlalchemy as sa

revision = "0226_production_passport_documents"
down_revision = "0225_coax_cable_makers"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

TABLE = "production_passport_documents"
TRIGGER = "trg_production_passport_immutable"
FUNCTION = "production_passport_immutable"
MESSAGE = "Выданный паспорт качества не меняется (0226)"
MEASUREMENTS = "production_vswr_measurements"
LOSS_CHECK = (
    "(loss_peak_db IS NULL) = (loss_peak_mhz IS NULL) AND (loss_norm_db IS NULL OR loss_norm_db > 0) AND ("
    "(loss_verdict = 'undefined' AND (loss_norm_db IS NULL OR loss_peak_db IS NULL))"
    " OR (loss_verdict = 'pass' AND loss_peak_db IS NOT NULL AND loss_norm_db IS NOT NULL AND loss_peak_db <= loss_norm_db)"
    " OR (loss_verdict = 'fail' AND loss_peak_db IS NOT NULL AND loss_norm_db IS NOT NULL AND loss_peak_db > loss_norm_db))"
)


def upgrade() -> None:
    with op.batch_alter_table(MEASUREMENTS) as batch:
        batch.add_column(sa.Column("loss_peak_db", sa.Numeric(9, 3), nullable=True))
        batch.add_column(sa.Column("loss_peak_mhz", sa.Numeric(12, 3), nullable=True))
        batch.add_column(sa.Column("loss_norm_db", sa.Numeric(9, 3), nullable=True))
        batch.add_column(sa.Column("loss_verdict", sa.String(16), nullable=False, server_default="undefined"))
        batch.create_check_constraint("ck_production_vswr_loss", LOSS_CHECK)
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
    recorded = op.get_bind().execute(sa.text(
        f"SELECT count(*) FROM {MEASUREMENTS} WHERE loss_peak_db IS NOT NULL")).scalar_one()
    if recorded:
        raise RuntimeError(f"{MEASUREMENTS}: у {recorded} замеров записано затухание (0226) — откат его потерял бы")
    if op.get_bind().dialect.name == "postgresql":
        op.execute(f"DROP TRIGGER IF EXISTS {TRIGGER} ON {TABLE}")
        op.execute(f"DROP FUNCTION IF EXISTS {FUNCTION}()")
    else:
        op.execute(f"DROP TRIGGER IF EXISTS {TRIGGER}")
    op.drop_index("ix_production_passport_documents_serial_id", table_name=TABLE)
    op.drop_table(TABLE)
    with op.batch_alter_table(MEASUREMENTS) as batch:
        batch.drop_constraint("ck_production_vswr_loss", type_="check")
        batch.drop_column("loss_verdict")
        batch.drop_column("loss_norm_db")
        batch.drop_column("loss_peak_mhz")
        batch.drop_column("loss_peak_db")
