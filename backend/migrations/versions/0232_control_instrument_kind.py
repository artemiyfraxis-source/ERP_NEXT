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


def _sqlite_rewrite(old: str, new: str) -> None:
    """SQLite: правка текста CREATE TABLE на месте. Пересборка таблицы (batch) переносит встроенное ограничение
    `custom_fields` (миграция 0217) в табличное, и старый откат `DROP COLUMN custom_fields` перестаёт работать."""
    bind = op.get_bind()
    sql = bind.execute(sa.text("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = :t"), {"t": TABLE}).scalar()
    if sql.count(old) != 1:
        raise RuntimeError(f"0232: в схеме {TABLE} не найден ожидаемый фрагмент")
    version = bind.exec_driver_sql("PRAGMA schema_version").scalar()
    bind.exec_driver_sql("PRAGMA writable_schema = ON")
    bind.execute(sa.text("UPDATE sqlite_master SET sql = :sql WHERE type = 'table' AND name = :t"),
                 {"sql": sql.replace(old, new), "t": TABLE})
    bind.exec_driver_sql(f"PRAGMA schema_version = {int(version) + 1}")
    bind.exec_driver_sql("PRAGMA writable_schema = OFF")


KIND_SQL = f"CONSTRAINT {KIND} CHECK ({OLD})"
KIND_NEW_SQL = f"CONSTRAINT {KIND} CHECK ({NEW})"
CONTROL_SQL = f"\tCONSTRAINT {CONTROL} CHECK ({EVIDENCE}), \n"
ANCHOR = "\tUNIQUE (inventory_number)"


def upgrade() -> None:
    if op.get_bind().dialect.name == "sqlite":
        _sqlite_rewrite(KIND_SQL, KIND_NEW_SQL)
        _sqlite_rewrite(ANCHOR, CONTROL_SQL + ANCHOR)
        return
    op.drop_constraint(KIND, TABLE, type_="check")
    op.create_check_constraint(KIND, TABLE, NEW)
    op.create_check_constraint(CONTROL, TABLE, EVIDENCE)


def downgrade() -> None:
    if op.get_bind().execute(sa.text(f"SELECT count(*) FROM {TABLE} WHERE kind = 'Средство контроля'")).scalar():
        raise RuntimeError("Нельзя отменить миграцию: есть средства контроля без поверки.")
    if op.get_bind().dialect.name == "sqlite":
        _sqlite_rewrite(CONTROL_SQL + ANCHOR, ANCHOR)
        _sqlite_rewrite(KIND_NEW_SQL, KIND_SQL)
        return
    op.drop_constraint(CONTROL, TABLE, type_="check")
    op.drop_constraint(KIND, TABLE, type_="check")
    op.create_check_constraint(KIND, TABLE, OLD)
