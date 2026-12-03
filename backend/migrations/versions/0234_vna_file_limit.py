"""Файл замера КСВН и трасса сеанса ВАЦ — до 6 МиБ (было 2 МиБ; СТО ФРАК-002-2026 ред. 3, прил. А.2, 03.12.2026).

Владелец 03.12.2026: если по прил. А.2 нужно больше точек, чем подтверждено в карточке ВАЦ, замер не блокируется и идёт
на максимуме прибора. Чтобы такая развёртка реально сохранялась, файл Touchstone четырёх трасс (~224 байта на точку)
должен помещаться в лимит: 6 МиБ — до ~28000 точек (S50180 — до 200001, на практике до 20001 ≈ 4,3 МиБ).

Меняются только две CHECK-границы: `ck_production_vswr_file_size` (production_vswr_measurements.content) и
`ck_vna_artifacts_size` (production_vna_artifacts.content) — 2097152 → 6291456. Данные не меняются, не DESTRUCTIVE.
Откат возвращает 2 МиБ и отказывает, если уже записан файл больше 2 МиБ (он бы нарушил старую границу).
"""

from alembic import op
import sqlalchemy as sa

revision = "0234_vna_file_limit"
down_revision = "0233_finished_stock_lots"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

OLD, NEW = 2097152, 6291456
CHECKS = (("production_vswr_measurements", "ck_production_vswr_file_size"),
          ("production_vna_artifacts", "ck_vna_artifacts_size"))


def _check(name: str, limit: int) -> str:
    return f"CONSTRAINT {name} CHECK (length(content) BETWEEN 1 AND {limit})"


def _sqlite_rewrite(table: str, old: str, new: str) -> None:
    """SQLite: правка текста CREATE TABLE на месте, как в 0232 — пересборка таблицы (batch) не нужна ради одной границы."""
    bind = op.get_bind()
    sql = bind.execute(sa.text("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = :t"), {"t": table}).scalar()
    if sql.count(old) != 1:
        raise RuntimeError(f"0234: в схеме {table} не найден ожидаемый фрагмент")
    version = bind.exec_driver_sql("PRAGMA schema_version").scalar()
    bind.exec_driver_sql("PRAGMA writable_schema = ON")
    bind.execute(sa.text("UPDATE sqlite_master SET sql = :sql WHERE type = 'table' AND name = :t"),
                 {"sql": sql.replace(old, new), "t": table})
    bind.exec_driver_sql(f"PRAGMA schema_version = {int(version) + 1}")
    bind.exec_driver_sql("PRAGMA writable_schema = OFF")


def _set(old: int, new: int) -> None:
    sqlite = op.get_bind().dialect.name == "sqlite"
    for table, name in CHECKS:
        if sqlite:
            _sqlite_rewrite(table, _check(name, old), _check(name, new))
        else:
            op.drop_constraint(name, table, type_="check")
            op.create_check_constraint(name, table, f"length(content) BETWEEN 1 AND {new}")


def upgrade() -> None:
    _set(OLD, NEW)


def downgrade() -> None:
    bind = op.get_bind()
    for table, _ in CHECKS:
        big = bind.execute(sa.text(f"SELECT count(*) FROM {table} WHERE length(content) > {OLD}")).scalar_one()
        if big:
            raise RuntimeError(f"0234: в {table} {big} файл(ов) больше 2 МиБ — откат к 2 МиБ невозможен")
    _set(NEW, OLD)
