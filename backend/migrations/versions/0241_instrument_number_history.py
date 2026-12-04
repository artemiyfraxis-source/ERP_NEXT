"""История инвентарных номеров реестра СИ (04.12.2026): перенумерация ИО/ВО в свои серии.

До 0240 все записи реестра нумеровались «СИ.NNN»; испытательное (ИО) и вспомогательное (ВО) оборудование получает свои
серии «ИО.NNN» / «ВО.NNN» (скрипт `app.workflows.instrument_renumber`). Прежний номер напечатан на этикетках, записан в
паспортах, сеансах и проверках ВАЦ — поэтому он остаётся псевдонимом записи: поиск по прежнему номеру находит запись,
а прежний номер никогда не выдаётся повторно (следующий номер серии считается и по истории).

Новая таблица `production_instrument_number_history`: запись реестра (FK RESTRICT), прежний номер (UNIQUE — один
номер принадлежал одной записи), новый номер, когда и кто. CHECK: номер действительно изменился, оба непустые, автор
указан.

Только DDL, данные не меняются, не DESTRUCTIVE. Откат отказывает, пока в истории есть записи: без неё прежние номера
перестали бы находить свои записи и могли бы быть выданы повторно.
"""

from alembic import op
import sqlalchemy as sa

revision = "0241_instrument_number_history"
down_revision = "0240_instrument_category"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

TABLE = "production_instrument_number_history"
INSTRUMENT_INDEX = "ix_production_instrument_number_history_instrument_id"
# Frozen copy of instrument_number_history.CHECKS: never import app code here.
CHECKS = {
    "ck_production_instrument_number_history_changed": "old_number <> new_number",
    "ck_production_instrument_number_history_old": "trim(old_number) <> ''",
    "ck_production_instrument_number_history_new": "trim(new_number) <> ''",
    "ck_production_instrument_number_history_actor": "trim(actor) <> ''",
}


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("instrument_id", sa.Uuid(), nullable=False),
        sa.Column("old_number", sa.String(128), nullable=False),
        sa.Column("new_number", sa.String(128), nullable=False),
        sa.Column("renamed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor", sa.String(255), nullable=False),
        sa.ForeignKeyConstraint(["instrument_id"], ["production_instruments.id"], ondelete="RESTRICT",
                                name="fk_production_instrument_number_history_instrument"),
        sa.UniqueConstraint("old_number", name="uq_production_instrument_number_history_old_number"),
        *(sa.CheckConstraint(sql, name=name) for name, sql in CHECKS.items()),
    )
    op.create_index(INSTRUMENT_INDEX, TABLE, ["instrument_id"])


def downgrade() -> None:
    count = op.get_bind().execute(sa.text(f"SELECT count(*) FROM {TABLE}")).scalar_one()
    if count:
        raise RuntimeError(f"{TABLE}: {count} прежних номеров (0241) — без истории они перестали бы находить свои записи "
                           f"и могли бы быть выданы повторно")
    op.drop_index(INSTRUMENT_INDEX, table_name=TABLE)
    op.drop_table(TABLE)
