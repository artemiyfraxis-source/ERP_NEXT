"""Права наладчика (владелец 20.11.2026, Слава): «Наладка оборудования» — свой раздел «Доступов».

Новые ключи матрицы (identity/domain.py LEVEL_SECTION_LABELS): `eqsetup` «Наладка оборудования», `erprefadd`
«Справочник: добавление (без переименования и удаления)», `etksizes` «ЭТК: правка размеров». Таблицы не меняются:
`identity_level_access` / `identity_user_level_access` хранят любой ключ раздела (mode String(8), миграция 0086).

Что пишется — только клетки `eqsetup` уровней в `identity_level_access`, чтобы наладку никто не потерял:
- до этой ревизии «Наладку» открывал любой вошедший сотрудник (queries.read_viewer), а что он в ней может, решали
  внутренние правила — мастер площадки, назначенный наладчик, полный уровень;
- поэтому `eqsetup` = edit каждому уровню ниже полного: commercial, tech_lead, pm, storekeeper, foreman, operator
  (решение координатора 03.12.2026) — поведение то же, что сегодня; владелец сужает его в «Доступах»;
- суперадминистратор и режим админа и без клетки видят всё.
Только недостающие клетки (`ON CONFLICT DO NOTHING`): записанная не трогается, повторный запуск ничего не меняет. Личные
исключения не добавляются и не меняются; печатается сверка — строк матрицы было → стало, добавлено клеток, и сколько
активных сотрудников каждого уровня получают «Наладку» через эту раздачу. `erprefadd` и `etksizes` не заполняются — их
выдают личным исключением.

DESTRUCTIVE = False. Откат удаляет клетки уровней `section = 'eqsetup'` — старый код раздела не знает.

Ревизия встаёт после 0236; при слиянии с параллельной 0237 меняется только `down_revision`.
"""

from typing import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0238_access_setter_sections"
down_revision: str | None = "0236_batch_passport_documents"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DESTRUCTIVE = False

EQSETUP = "eqsetup"
# Every level below the full ones (identity/domain.py LEVEL_SEED); superadmin / admin pass every gate without a cell.
LEVELS = ("commercial", "tech_lead", "pm", "storekeeper", "foreman", "operator")


def _scalar(connection, sql: str, **params) -> int:
    return int(connection.execute(sa.text(sql).bindparams(**params)).scalar() or 0)


def _seeded(connection) -> set[str]:
    rows = connection.execute(sa.text("SELECT level FROM identity_level_access WHERE section = :eqsetup")
                              .bindparams(eqsetup=EQSETUP))
    return {level for (level,) in rows}


def upgrade() -> None:
    connection = op.get_bind()
    rows_before = _scalar(connection, "SELECT COUNT(*) FROM identity_level_access")
    stored = _seeded(connection)

    values = ", ".join(f"(:level{index}, :eqsetup, 'edit')" for index in range(len(LEVELS)))
    connection.execute(sa.text(f"""
        INSERT INTO identity_level_access (level, section, mode) VALUES {values}
        ON CONFLICT (level, section) DO NOTHING
    """).bindparams(eqsetup=EQSETUP, **{f"level{index}": level for index, level in enumerate(LEVELS)}))

    added = [level for level in LEVELS if level not in stored]
    # Active people whose level got its cell now — they keep «Наладка» through this seed.
    people = {level: _scalar(connection, "SELECT COUNT(*) FROM identity_users WHERE active = :active AND "
                             "access_level = :level", active=True, level=level) for level in added}
    rows_after = _scalar(connection, "SELECT COUNT(*) FROM identity_level_access")
    by_level = ", ".join(f"{level} {count}" for level, count in people.items()) or "нет"
    print(f"0238_access_setter_sections: строк матрицы было {rows_before}, стало {rows_after}; добавлено клеток "
          f"eqsetup edit {len(added)}; активных сотрудников с «Наладкой» по этой раздаче: {by_level}")


def downgrade() -> None:
    connection = op.get_bind()
    removed = connection.execute(sa.text("DELETE FROM identity_level_access WHERE section = :eqsetup")
                                 .bindparams(eqsetup=EQSETUP)).rowcount
    print(f"0238_access_setter_sections откат: удалено клеток eqsetup {removed}")
