"""Категория записи реестра СИ (03.12.2026): «СИ» — средство измерений, «ИО» — испытательное оборудование,
«ВО» — вспомогательное оборудование (переходы, кабели, нагрузки, меры без поверки, средства контроля).

Новый столбец `production_instruments.category`, NOT NULL, CHECK на три значения и согласование с видом
(`ck_production_instruments_category_kind`): СИ и ИО — вид «Средство измерений» (номер и даты в полях поверки: у СИ —
поверка, у ИО — аттестация), ВО — «Принадлежность» или «Средство контроля» (поверки нет — прежние ограничения вида).

Заполнение существующих строк — по виду: принадлежность и средство контроля → ВО; средство измерений, у которого тип
или наименование называют испытательное оборудование (разрывная машина, испытательная установка, стенд, климатическая
камера, пробойная установка) → ИО; остальные средства измерений → СИ. Инвентарные номера не меняются: переходник
«СИ.035» остаётся «СИ.035» с категорией ВО; своя последовательность номеров у категории — только для новых записей.

Строки не добавляются и не удаляются; не DESTRUCTIVE. Откат удаляет столбец и отказывает, если категорию какой-либо
записи изменили вручную (она не совпадает с правилом заполнения) — иначе ручной выбор потерялся бы.
"""

from alembic import op
import sqlalchemy as sa

revision = "0240_instrument_category"
down_revision = "0237_std_figures_sto003_codes"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

TABLE = "production_instruments"
COLUMN = "category"
CATEGORY = "ck_production_instruments_category"
CATEGORY_KIND = "ck_production_instruments_category_kind"
CATEGORY_SQL = "category IN ('СИ', 'ИО', 'ВО')"
CATEGORY_KIND_SQL = (
    "(kind = 'Средство измерений' AND category IN ('СИ', 'ИО')) OR (kind <> 'Средство измерений' AND category = 'ВО')"
)
MEASURING = "Средство измерений"
# Слова типа или наименования, которые называют испытательное оборудование (ГОСТ 16504-81 п. 52), а не средство измерений.
TEST_EQUIPMENT_WORDS = ("разрывн", "испытательн", "стенд", "климатическ", "термокамер", "пробойн")


def category_for(kind: str, instrument_type: str, name: str) -> str:
    if kind != MEASURING:
        return "ВО"
    text = f"{instrument_type or ''} {name or ''}".casefold()
    return "ИО" if any(word in text for word in TEST_EQUIPMENT_WORDS) else "СИ"


def _rows(bind, *columns: str):
    return bind.execute(sa.text(f"SELECT id, kind, instrument_type, name{''.join(', ' + c for c in columns)} FROM {TABLE}")).all()


def _sqlite_rewrite(old: str, new: str) -> None:
    """SQLite: правка текста CREATE TABLE на месте, как в 0232 — пересборка таблицы (batch) переносит встроенное
    ограничение `custom_fields` (0217) в табличное, и старые откаты перестают работать."""
    bind = op.get_bind()
    sql = bind.execute(sa.text("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = :t"), {"t": TABLE}).scalar()
    if sql.count(old) != 1:
        raise RuntimeError(f"0240: в схеме {TABLE} не найден ожидаемый фрагмент")
    version = bind.exec_driver_sql("PRAGMA schema_version").scalar()
    bind.exec_driver_sql("PRAGMA writable_schema = ON")
    bind.execute(sa.text("UPDATE sqlite_master SET sql = :sql WHERE type = 'table' AND name = :t"),
                 {"sql": sql.replace(old, new), "t": TABLE})
    bind.exec_driver_sql(f"PRAGMA schema_version = {int(version) + 1}")
    bind.exec_driver_sql("PRAGMA writable_schema = OFF")


ANCHOR = "\tUNIQUE (inventory_number)"
CHECKS_SQL = f"\tCONSTRAINT {CATEGORY} CHECK ({CATEGORY_SQL}), \n\tCONSTRAINT {CATEGORY_KIND} CHECK ({CATEGORY_KIND_SQL}), \n"


def upgrade() -> None:
    bind = op.get_bind()
    op.add_column(TABLE, sa.Column(COLUMN, sa.String(2), nullable=True))
    updates = [{"id": row.id, "category": category_for(row.kind, row.instrument_type, row.name)} for row in _rows(bind)]
    if updates:
        bind.execute(sa.text(f"UPDATE {TABLE} SET {COLUMN} = :category WHERE id = :id"), updates)
    if bind.dialect.name == "sqlite":
        column = bind.execute(sa.text("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = :t"),
                              {"t": TABLE}).scalar()
        added = "category VARCHAR(2)"
        if column.count(added) != 1:
            raise RuntimeError("0240: в схеме не найден добавленный столбец category")
        _sqlite_rewrite(added, added + " NOT NULL")
        _sqlite_rewrite(ANCHOR, CHECKS_SQL + ANCHOR)
        return
    op.alter_column(TABLE, COLUMN, existing_type=sa.String(2), nullable=False)
    op.create_check_constraint(CATEGORY, TABLE, CATEGORY_SQL)
    op.create_check_constraint(CATEGORY_KIND, TABLE, CATEGORY_KIND_SQL)


def downgrade() -> None:
    bind = op.get_bind()
    changed = sorted(row.id for row in _rows(bind, COLUMN)
                     if row.category != category_for(row.kind, row.instrument_type, row.name))
    if changed:
        raise RuntimeError(f"Нельзя отменить миграцию: категория изменена вручную у {len(changed)} записей реестра СИ.")
    if bind.dialect.name == "sqlite":
        _sqlite_rewrite(CHECKS_SQL + ANCHOR, ANCHOR)
        _sqlite_rewrite("category VARCHAR(2) NOT NULL", "category VARCHAR(2)")
    else:
        op.drop_constraint(CATEGORY_KIND, TABLE, type_="check")
        op.drop_constraint(CATEGORY, TABLE, type_="check")
    op.drop_column(TABLE, COLUMN)
