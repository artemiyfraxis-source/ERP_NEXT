"""Паспорт любого изделия, принятого ОТК (владелец 03.12.2026: «всё, что сделали, должно получить номер и типа паспорт»).

Архив выданных паспортов `production_passport_documents` (0226) знал два основания: замер КСВН (`measurement_id`) и
выборку партии «1 из N» (`basis_key` «sample:…», без замера). Паспорт изделия без замера КСВН (жгут, провод, сборка с
«Контроль КСВН: не проверять» или принятая без замера) выдаётся по решению ОТК: основание — принятая попытка ОТК изделия
(«review:<id попытки>», ОТК по изделиям) или коробка ОТК, принявшая изделие партией («box:<id коробки>»).

Что делает миграция: CHECK `ck_production_passport_measurement` пересоздаётся как
`measurement_id IS NOT NULL OR basis_key LIKE 'sample:%' OR basis_key LIKE 'review:%' OR basis_key LIKE 'box:%'`
(PostgreSQL — снять и добавить; SQLite — пересборка таблицы, после неё заново ставится триггер запрета UPDATE 0226: при
пересборке SQLite удаляет триггеры старой таблицы). Данные не меняются (CHECK только шире), DESTRUCTIVE = False.
Откат отказывается, если в архиве уже есть паспорт с основанием «review:» или «box:» — это выданные документы.
"""

from alembic import op
import sqlalchemy as sa

revision = "0234_item_passport_basis"
down_revision = "0233_finished_stock_lots"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

TABLE = "production_passport_documents"
CHECK = "ck_production_passport_measurement"
WIDE = ("measurement_id IS NOT NULL OR basis_key LIKE 'sample:%' OR basis_key LIKE 'review:%' "
        "OR basis_key LIKE 'box:%'")
NARROW = "measurement_id IS NOT NULL OR basis_key LIKE 'sample:%'"
TRIGGER = "trg_production_passport_immutable"
MESSAGE = "Выданный паспорт качества не меняется (0226)"


def _replace(condition: str) -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.drop_constraint(CHECK, TABLE, type_="check")
        op.create_check_constraint(CHECK, TABLE, condition)
        return
    with op.batch_alter_table(TABLE, recreate="always") as batch:
        batch.drop_constraint(CHECK, type_="check")
        batch.create_check_constraint(CHECK, condition)
    op.execute(f"DROP TRIGGER IF EXISTS {TRIGGER}")
    op.execute(f"CREATE TRIGGER {TRIGGER} BEFORE UPDATE ON {TABLE} BEGIN SELECT RAISE(ABORT, '{MESSAGE}'); END")


def upgrade() -> None:
    _replace(WIDE)


def downgrade() -> None:
    issued = op.get_bind().execute(sa.text(
        f"SELECT count(*) FROM {TABLE} WHERE basis_key LIKE 'review:%' OR basis_key LIKE 'box:%'")).scalar_one()
    if issued:
        raise RuntimeError(f"{TABLE}: {issued} паспортов изделий без замера КСВН (0234) — это выданные документы; "
                           "откат их потерял бы")
    _replace(NARROW)
