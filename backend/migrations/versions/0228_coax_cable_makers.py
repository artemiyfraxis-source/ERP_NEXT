"""Карточки коаксиальных кабелей по изготовителю и артикулу (владелец 01.12.2026: «надо учесть, чтобы выбирать какой
провод; я же просил заполнять БД как раз для этого»).

`coax_cables` получает:
- `maker`, `article` — изготовитель и его артикул («Baltic Signal», «BS1889»); оба пустые — карточка типа («RG-58»),
  оба заданы — карточка изготовителя; одно без другого невозможно (CHECK). Пара (изготовитель, артикул) уникальна
  среди карточек изготовителей (частичный UNIQUE-индекс по `article <> ''`).
- `base_type` — карточка типа, к которой относится карточка изготовителя (её название): запасной вариант, когда
  изготовитель не выбран. У карточки типа пусто; у карточки изготовителя обязательно (CHECK).
- `min_operating_mhz` — нижняя граница рабочего диапазона по документу изготовителя (верхняя — `max_operating_ghz`).
- `return_loss_db` — обратные потери кабеля по документу, дБ (≥ …).
- `documents` — документы изготовителя [{title, url, kind}] (kind: passport / datasheet / page).

Существующие 19 карточек типа остаются как есть (пустые значения по умолчанию); новые карточки приходят из
`backend/data/cables/coax-cables.json` загрузкой `load_cables` (`deploy/update.sh`). Данные не меняются; не DESTRUCTIVE.
Откат снимает столбцы; карточки изготовителей перед этим удаляются (без них таблица — та же, что до ревизии).
"""

from alembic import op
import sqlalchemy as sa

revision = "0228_coax_cable_makers"
down_revision = "0222_production_serial_factory_number"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

TABLE = "coax_cables"
UNIQUE = "ux_coax_cables_maker_article"
CHECKS = {
    "ck_coax_cables_maker_article": "(maker = '') = (article = '')",
    "ck_coax_cables_maker_type": "maker = '' OR base_type <> ''",
    "ck_coax_cables_min_operating_positive": "min_operating_mhz IS NULL OR min_operating_mhz >= 0",
    "ck_coax_cables_operating_order": "min_operating_mhz IS NULL OR max_operating_ghz IS NULL "
                                      "OR min_operating_mhz < max_operating_ghz * 1000",
    "ck_coax_cables_return_loss_positive": "return_loss_db IS NULL OR return_loss_db > 0",
}


def upgrade() -> None:
    with op.batch_alter_table(TABLE) as batch:
        batch.add_column(sa.Column("maker", sa.String(255), nullable=False, server_default=""))
        batch.add_column(sa.Column("article", sa.String(255), nullable=False, server_default=""))
        batch.add_column(sa.Column("base_type", sa.String(255), nullable=False, server_default=""))
        batch.add_column(sa.Column("min_operating_mhz", sa.Numeric(12, 3), nullable=True))
        batch.add_column(sa.Column("return_loss_db", sa.Numeric(6, 2), nullable=True))
        batch.add_column(sa.Column("documents", sa.JSON(), nullable=True))
        for name, condition in CHECKS.items():
            batch.create_check_constraint(name, condition)
    op.create_index(UNIQUE, TABLE, ["maker", "article"], unique=True,
                    postgresql_where=sa.text("article <> ''"), sqlite_where=sa.text("article <> ''"))


def downgrade() -> None:
    makers = f"SELECT id FROM {TABLE} WHERE maker <> ''"
    for child in ("coax_cable_aliases", "coax_cable_attenuation", "coax_cable_markers", "coax_cable_connectors",
                  "coax_cable_layers"):  # the FK cascades on PostgreSQL only
        op.execute(sa.text(f"DELETE FROM {child} WHERE cable_id IN ({makers})"))
    op.execute(sa.text(f"DELETE FROM {TABLE} WHERE maker <> ''"))
    op.drop_index(UNIQUE, table_name=TABLE)
    with op.batch_alter_table(TABLE) as batch:
        for name in CHECKS:
            batch.drop_constraint(name, type_="check")
        for column in ("documents", "return_loss_db", "min_operating_mhz", "base_type", "article", "maker"):
            batch.drop_column(column)
