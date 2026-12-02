"""«Допущен с отклонением» (владелец 18.11 / 01.12.2026): решение владельца применять СИ до fmax, где измеренный КСВН
выше его нормы не больше чем на 0,10.

`production_instrument_concessions` — допуск на замер: FK на СИ, на файл замера в карточке (по нему решён вердикт) и,
если замер записан с рабочего места ВАЦ, на строку замера сеанса. Замер и его вердикт не меняются. fmax > 0; худшие
КСВН и потери в пределах fmax — для этикетки; кто и когда допустил и отозвал — обязательно парами. Один действующий
допуск на СИ (частичный UNIQUE по `withdrawn_at IS NULL`). Файл замера обязан принадлежать этому же СИ: составной
FK (instrument_id, file_id) → production_instrument_files(instrument_id, id) поверх нового UNIQUE-индекса файлов.

Новая пустая таблица: данные не меняются, не DESTRUCTIVE. Откат отказывает, пока есть записи: это решения владельца.
"""

from alembic import op
import sqlalchemy as sa

revision = "0227_instrument_concessions"
down_revision = "0226_production_passport_documents"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

TABLE = "production_instrument_concessions"
ACTIVE_INDEX = "ux_instrument_concession_active"
FILES = "production_instrument_files"
FILES_OWNER_INDEX = "uq_production_instrument_files_owner"
OWNER_FK = "fk_instrument_concession_file_owner"
# Frozen copy of instrument_concession_infrastructure.CHECKS: never import app code here.
CHECKS = {
    "ck_instrument_concession_fmax": "fmax_ghz > 0 AND fmax_ghz <= 110",
    "ck_instrument_concession_vswr": "worst_vswr >= 1 AND worst_vswr_ghz >= 0",
    "ck_instrument_concession_loss": "max_loss_db >= 0 AND max_loss_ghz >= 0",
    "ck_instrument_concession_granted_by": "granted_by_name <> ''",
    "ck_instrument_concession_withdrawn": "(withdrawn_at IS NULL AND withdrawn_by IS NULL AND withdrawn_by_name IS NULL) OR "
                                          "(withdrawn_at IS NOT NULL AND withdrawn_by IS NOT NULL AND withdrawn_by_name <> '')",
}


def upgrade() -> None:
    op.create_index(FILES_OWNER_INDEX, FILES, ["instrument_id", "id"], unique=True)
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("instrument_id", sa.Uuid(), sa.ForeignKey("production_instruments.id", ondelete="RESTRICT"),
                  nullable=False),
        sa.Column("file_id", sa.Uuid(), nullable=False),
        sa.Column("bench_item_id", sa.Uuid(), sa.ForeignKey("production_vna_bench_items.id", ondelete="RESTRICT"),
                  nullable=True),
        sa.Column("fmax_ghz", sa.Float(), nullable=False),
        sa.Column("worst_vswr", sa.Float(), nullable=False),
        sa.Column("worst_vswr_ghz", sa.Float(), nullable=False),
        sa.Column("max_loss_db", sa.Float(), nullable=False),
        sa.Column("max_loss_ghz", sa.Float(), nullable=False),
        sa.Column("granted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("granted_by", sa.Uuid(), nullable=False),
        sa.Column("granted_by_name", sa.String(200), nullable=False),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("withdrawn_by", sa.Uuid(), nullable=True),
        sa.Column("withdrawn_by_name", sa.String(200), nullable=True),
        *(sa.CheckConstraint(sql, name=name) for name, sql in CHECKS.items()),
        sa.ForeignKeyConstraint(["instrument_id", "file_id"], [f"{FILES}.instrument_id", f"{FILES}.id"],
                                ondelete="RESTRICT", name=OWNER_FK),
    )
    op.create_index(ACTIVE_INDEX, TABLE, ["instrument_id"], unique=True,
                    sqlite_where=sa.text("withdrawn_at IS NULL"), postgresql_where=sa.text("withdrawn_at IS NULL"))


def downgrade() -> None:
    count = op.get_bind().execute(sa.text(f"SELECT count(*) FROM {TABLE}")).scalar_one()
    if count:
        raise RuntimeError(f"{TABLE}: {count} допусков с отклонением (0227) — это решения владельца, откат их потерял бы")
    op.drop_index(ACTIVE_INDEX, table_name=TABLE)
    op.drop_table(TABLE)
    op.drop_index(FILES_OWNER_INDEX, table_name=FILES)
