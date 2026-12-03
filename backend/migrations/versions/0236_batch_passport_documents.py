"""Паспорт на партию (владелец 03.12.2026: «… будем опционально делать проверку выборочно одной шт из всех или из 50, как
я решу в генераторе, или вообще проверки не будет; и соответственно на основе этого выдавать паспорт на партию»).

Задание (партия) с «Контролем ОТК» 1 шт. на партию, 1 из N или без проверки получает один паспорт на партию вместо
паспортов изделий. Архив выданных паспортов на партию `production_batch_passport_documents` — как архив паспортов
изделий 0226: строка — задание (`task_id`, FK RESTRICT), основание (`basis_key` «batch:» + отпечаток принятых изделий
и вердиктов образцов), версия (новое основание — новая версия, прежняя остаётся), номер «ПС.<проект>.<КБ>.П<n>»
(закрепляется первой выдачей), количество в партии и первый / последний заводской номер; PDF 1 байт … 20 МБ с SHA-256.
UNIQUE (задание, основание) и (задание, версия); номер первой выдачи (версия 1) UNIQUE — n = наибольший выданный n
проекта и изделия + 1, двух заданий с одним номером не бывает; UPDATE запрещён триггером (PostgreSQL и SQLite).

Новая пустая таблица, данные не меняются; не DESTRUCTIVE. Откат отказывает, пока в архиве есть паспорта на партию —
это выданные заказчикам документы.
"""

from alembic import op
import sqlalchemy as sa

revision = "0236_batch_passport_documents"
down_revision = "0235_item_passport_basis"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

TABLE = "production_batch_passport_documents"
TRIGGER = "trg_production_batch_passport_immutable"
FUNCTION = "production_batch_passport_immutable"
MESSAGE = "Выданный паспорт на партию не меняется (0236)"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("task_id", sa.Uuid(), sa.ForeignKey("production_tasks.id", ondelete="RESTRICT",
                                                       name="fk_production_batch_passport_task"), nullable=False),
        sa.Column("number", sa.String(160), nullable=False),
        sa.Column("basis_key", sa.String(80), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("first_factory_number", sa.String(128), nullable=False),
        sa.Column("last_factory_number", sa.String(128), nullable=False),
        sa.Column("file_name", sa.String(255), nullable=False),
        sa.Column("pdf", sa.LargeBinary(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("issued_by", sa.String(255), nullable=False),
        sa.UniqueConstraint("task_id", "basis_key", name="uq_production_batch_passport_basis"),
        sa.UniqueConstraint("task_id", "version", name="uq_production_batch_passport_version"),
        sa.CheckConstraint("version >= 1", name="ck_production_batch_passport_version"),
        sa.CheckConstraint("number LIKE 'ПС.%'", name="ck_production_batch_passport_number"),
        sa.CheckConstraint("basis_key LIKE 'batch:_%'", name="ck_production_batch_passport_basis"),
        sa.CheckConstraint("quantity >= 1", name="ck_production_batch_passport_quantity"),
        sa.CheckConstraint("first_factory_number LIKE 'FRX._%' AND last_factory_number LIKE 'FRX._%'",
                           name="ck_production_batch_passport_factory_number"),
        sa.CheckConstraint("length(trim(file_name)) > 0", name="ck_production_batch_passport_file_name"),
        sa.CheckConstraint("length(pdf) BETWEEN 1 AND 20971520", name="ck_production_batch_passport_pdf"),
        sa.CheckConstraint("length(sha256) = 64", name="ck_production_batch_passport_sha256"),
        sa.CheckConstraint("length(trim(issued_by)) > 0", name="ck_production_batch_passport_issued_by"),
    )
    op.create_index("ix_production_batch_passport_documents_task_id", TABLE, ["task_id"])
    op.create_index("uq_production_batch_passport_number", TABLE, ["number"], unique=True,
                    sqlite_where=sa.text("version = 1"), postgresql_where=sa.text("version = 1"))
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
        raise RuntimeError(f"{TABLE}: в архиве {count} выданных паспортов на партию (0236) — это документы заказчиков; "
                           "откат их потерял бы")
    if op.get_bind().dialect.name == "postgresql":
        op.execute(f"DROP TRIGGER IF EXISTS {TRIGGER} ON {TABLE}")
        op.execute(f"DROP FUNCTION IF EXISTS {FUNCTION}()")
    else:
        op.execute(f"DROP TRIGGER IF EXISTS {TRIGGER}")
    op.drop_index("uq_production_batch_passport_number", table_name=TABLE)
    op.drop_index("ix_production_batch_passport_documents_task_id", table_name=TABLE)
    op.drop_table(TABLE)
