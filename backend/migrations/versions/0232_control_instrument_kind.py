"""Средство контроля без поверки (владелец 02.12.2026): линейка, рулетка, штангенциркуль в реестре СИ.

Новый вид «Средство контроля» в `production_instruments.kind`: поверки нет и быть не должно (ограничение
`ck_production_instruments_control`), годится только для проверки «Размеры» в ОТК. Данные не меняются, не DESTRUCTIVE.
Откат невозможен, пока есть записи этого вида.
"""

from alembic import op
import sqlalchemy as sa

revision = "0232_control_instrument_kind"
down_revision = "0231_document_print_color"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

TABLE = "production_instruments"
KIND = "ck_production_instruments_kind"
CONTROL = "ck_production_instruments_control"
OLD = "kind IN ('Средство измерений', 'Принадлежность')"
NEW = "kind IN ('Средство измерений', 'Принадлежность', 'Средство контроля')"
EVIDENCE = (
    "kind <> 'Средство контроля' OR (verification_number IS NULL AND verified_at IS NULL "
    "AND verification_due IS NULL AND status IN ('Действует', 'Не используется'))"
)


def upgrade() -> None:
    with op.batch_alter_table(TABLE) as batch:
        batch.drop_constraint(KIND, type_="check")
        batch.create_check_constraint(KIND, NEW)
        batch.create_check_constraint(CONTROL, EVIDENCE)


def downgrade() -> None:
    if op.get_bind().execute(sa.text(f"SELECT count(*) FROM {TABLE} WHERE kind = 'Средство контроля'")).scalar():
        raise RuntimeError("Нельзя отменить миграцию: есть средства контроля без поверки.")
    with op.batch_alter_table(TABLE) as batch:
        batch.drop_constraint(CONTROL, type_="check")
        batch.drop_constraint(KIND, type_="check")
        batch.create_check_constraint(KIND, OLD)
