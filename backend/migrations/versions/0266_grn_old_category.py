"""Категория ГРН «OLD · старые остатки (без документов)» (владелец 17.12.2026).

Склад заводит в «Поставке» старые остатки без документов поставщика с номером OLD.ГГ.NNNNNNN — продолжением ручной
очереди `manual:{год}` (`warehouse_sequences`), из которой уже идут перенесённые при запуске остатки. Меняются только
CHECK-ограничения:

- `ck_grn_counter_category` (`warehouse_grn_counters`), `ck_grn_category` (`warehouse_grn_registry`),
  `ck_warehouse_lots_grn_category` (`warehouse_lots`), `ck_label_jobs_grn_category` (`warehouse_label_jobs`):
  в списке категорий появляется 'OLD';
- `ck_grn_serial` и `ck_grn_canonical_number` (`warehouse_grn_registry`): номер нового ГРН — КАТ.ГГ.NNNNNN (6 цифр), и
  только OLD — OLD.ГГ.NNNNNNN (7 цифр, до 9999999), как у перенесённых остатков.

Существующие строки не меняются (перенесённые OLD остаются историческими: `is_legacy`, без категории). На SQLite
таблица пересоздаётся (batch) — её триггеры неизменяемости (`grn_registry_immutable_*`, `grn_print_immutable`)
переносятся как были. Печатает сверку: строк в четырёх таблицах до / после (равны), OLD-номера по годам (наибольший
и очередь `manual:{год}`). Откат возвращает прежние CHECK и отказывается, если OLD уже выдавался по новому договору.
DESTRUCTIVE = False.
"""

import logging
import re
from typing import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0266_grn_old_category"
down_revision: str | None = "0265_kit_exclusions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
DESTRUCTIVE = False

logger = logging.getLogger("alembic.runtime.migration")

# Frozen contract: migrations must not import live application definitions.
BEFORE = "'PPM', 'PAM', 'GOS', 'SUB', 'CSM', 'FRX', 'R&D'"
AFTER = "'PPM', 'PAM', 'GOS', 'SUB', 'CSM', 'FRX', 'R&D', 'OLD'"
SIX = "substr('000000', 1, 6 - length(CAST(serial AS VARCHAR))) || CAST(serial AS VARCHAR)"
SEVEN = "substr('0000000', 1, 7 - length(CAST(serial AS VARCHAR))) || CAST(serial AS VARCHAR)"
HEAD = "number = category || '.' || substr(CAST(full_year AS VARCHAR), 3, 2) || '.' || "
NUMBER_BEFORE = f"is_legacy OR ({HEAD}{SIX})"
NUMBER_AFTER = f"is_legacy OR ({HEAD}(CASE WHEN category = 'OLD' THEN {SEVEN} ELSE {SIX} END))"
SERIAL_BEFORE = "serial IS NULL OR serial BETWEEN 1 AND 999999"
SERIAL_AFTER = "serial IS NULL OR serial BETWEEN 1 AND 999999 OR (category = 'OLD' AND serial BETWEEN 1 AND 9999999)"
OLD_NUMBER = re.compile(r"^OLD\.(\d{2})\.(\d{7})$")

TABLES = ("warehouse_grn_counters", "warehouse_grn_registry", "warehouse_lots", "warehouse_label_jobs")


def _checks(prefixes: str, number: str, serial: str) -> dict[str, list[tuple[str, str]]]:
    return {
        "warehouse_grn_counters": [("ck_grn_counter_category", f"category IN ({prefixes})")],
        "warehouse_grn_registry": [("ck_grn_category", f"category IS NULL OR category IN ({prefixes})"),
                                   ("ck_grn_serial", serial), ("ck_grn_canonical_number", number)],
        "warehouse_lots": [("ck_warehouse_lots_grn_category", f"grn_category IS NULL OR grn_category IN ({prefixes})")],
        "warehouse_label_jobs": [("ck_label_jobs_grn_category", f"grn_category IS NULL OR grn_category IN ({prefixes})")],
    }


def _count(bind, table: str) -> int:
    return int(bind.execute(sa.text(f"SELECT count(*) FROM {table}")).scalar() or 0)


def _old_report(bind) -> None:
    """OLD numbers per year (the highest one anybody has) against the `manual:{year}` queue: new OLD numbers start
    above both, whichever is higher (the allocator takes the maximum)."""
    highest: dict[int, int] = {}
    for table, column in (("warehouse_grn_registry", "number"), ("warehouse_lots", "grn")):
        for (value,) in bind.execute(sa.text(f"SELECT {column} FROM {table} WHERE {column} LIKE 'OLD.%'")):
            match = OLD_NUMBER.fullmatch(str(value or "").strip())
            if match:
                year = 2000 + int(match.group(1))
                highest[year] = max(highest.get(year, 0), int(match.group(2)))
    queues = {str(name): int(value) for name, value in
              bind.execute(sa.text("SELECT name, value FROM warehouse_sequences WHERE name LIKE 'manual:%'"))}
    for year in sorted(set(highest) | {int(name.split(":", 1)[1]) for name in queues if name.split(":", 1)[1].isdigit()}):
        queue = queues.get(f"manual:{year}")
        logger.info("0266 OLD %s: наибольший номер %s, очередь manual:%s = %s, следующий OLD — %s",
                    year, highest.get(year, 0), year, queue, max(highest.get(year, 0), queue or 0) + 1)


def _replace(checks_from: dict, checks_to: dict) -> None:
    bind = op.get_bind()
    sqlite = bind.dialect.name == "sqlite"
    for table in TABLES:
        # SQLite rebuilds the table in batch mode and drops its triggers with it: bring them back exactly as they were.
        triggers = [sql for (sql,) in bind.execute(sa.text(
            "SELECT sql FROM sqlite_master WHERE type = 'trigger' AND tbl_name = :table"), {"table": table})] if sqlite else []
        with op.batch_alter_table(table) as batch:
            for name, _sql in checks_from[table]:
                batch.drop_constraint(name, type_="check")
            for name, sql in checks_to[table]:
                batch.create_check_constraint(name, sql)
        for sql in triggers:
            bind.exec_driver_sql(sql)


def upgrade() -> None:
    bind = op.get_bind()
    before = {table: _count(bind, table) for table in TABLES}
    _replace(_checks(BEFORE, NUMBER_BEFORE, SERIAL_BEFORE), _checks(AFTER, NUMBER_AFTER, SERIAL_AFTER))
    after = {table: _count(bind, table) for table in TABLES}
    for table in TABLES:
        logger.info("0266 %s: до %s, после %s", table, before[table], after[table])
    if before != after:
        raise RuntimeError(f"0266: строки изменились: {before} → {after}")
    _old_report(bind)


def downgrade() -> None:
    bind = op.get_bind()
    used = {table: int(bind.execute(sa.text(f"SELECT count(*) FROM {table} WHERE {column} = 'OLD'")).scalar() or 0)
            for table, column in (("warehouse_grn_registry", "category"), ("warehouse_grn_counters", "category"),
                                  ("warehouse_lots", "grn_category"), ("warehouse_label_jobs", "grn_category"))}
    if any(used.values()):
        raise RuntimeError(f"0266 downgrade refused: категория OLD уже выдана по новому договору ГРН: {used}")
    _replace(_checks(AFTER, NUMBER_AFTER, SERIAL_AFTER), _checks(BEFORE, NUMBER_BEFORE, SERIAL_BEFORE))
