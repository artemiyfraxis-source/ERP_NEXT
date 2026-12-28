"""«Монтажные провода»: одна марка и цвет — одна строка, правило самой базы (координатор 27.12.2026).

До сих пор вторую строку не пускал только код: замок марки (#1765, #1768) и проверка под ним. Запись мимо замка — новый путь в коде,
скрипт — могла завести второй «АУД 0.5» синий рядом с «АУД 0,5» синий.

`wire_records` получает два хранимых столбца:
- `mark_twin_key` — ключ марки (`domain.cable_twin_key`: без регистра, пробелов и дефисов, размер одним знаком: «2×0,5» = «2x0.5»);
  NOT NULL, CHECK <> '';
- `color_key` — ключ цвета (`domain.color_key`: без регистра, «ё» = «е», лишних пробелов нет); NOT NULL DEFAULT '' — «без цвета» тоже значение;
- UNIQUE (mark_twin_key, color_key). Не частичный: архивная строка тоже занимает марку и цвет (отметка архива — в `reference_entries`,
  индекс её не видит), как и в коде.
Марка строки — «Марка», пустая — `display_text`, как её читает приложение (`cables.cable_mark`). Ключ длиннее 200 знаков кончается отпечатком.

Ключи считает Python, поэтому здесь их замороженная копия (`_keys`); приложение не импортируется. Правило в приложении поменяли — тест
`tests/migrations/test_0284_wire_mark_colour_unique.py` падает: нужна новая миграция, которая заполнит столбцы заново.

Проверка до первой записи: строка без марки или две строки одной марки и цвета — миграция останавливается и называет их, ничего не изменив.
Выбирать между ними она не может. На рабочей базе 27.12.2026: 1529 строк, без марки 0, пар 0. Печатает сверку.

DESTRUCTIVE = False: строки и их поля не меняются. Откат снимает ограничения и удаляет оба столбца.
"""

from __future__ import annotations

from collections import defaultdict
from hashlib import sha256
import re

from alembic import op
import sqlalchemy as sa

revision = "0284_wire_mark_colour_unique"
down_revision = "0283_customer_merged_into"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

TABLE = "wire_records"
MARK, COLOR = "mark_twin_key", "color_key"
UNIQUE, CHECK = "uq_wire_records_mark_color", "ck_wire_records_mark_twin_key"
LENGTH = 240
SHOWN = 10

# --- A frozen copy of `references.domain.wire_row_keys` and `references.cables.cable_mark` at this revision ---
_TIMES = re.compile(r"(?<=\d)[xх×](?=[\d(])")
_COMMA = re.compile(r"(?<=\d),(?=\d)")


def _short(key: str) -> str:
    return key if len(key) <= 200 else f"{key[:135]}#{sha256(key.encode('utf-8')).hexdigest()}"


def _mark(fields: dict, display_text: str) -> str:
    return str(fields.get("Марка") or display_text or "").strip()


def _keys(fields: dict, mark: str) -> tuple[str, str]:
    key = re.sub(r"[\s-]", "", mark.lower())
    color = " ".join(str(fields.get("Цвет") or "").casefold().replace("ё", "е").split())
    return _short(_COMMA.sub(".", _TIMES.sub("x", key.replace("×", "x")))), _short(color)


def _shown(items: list[str]) -> str:
    return "; ".join(items[:SHOWN]) + (f" и ещё {len(items) - SHOWN}" if len(items) > SHOWN else "")


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":  # nobody writes a wire between the reading and the constraint
        bind.exec_driver_sql(f"LOCK TABLE {TABLE} IN ACCESS EXCLUSIVE MODE")
    table = sa.table(TABLE, sa.column("id", sa.Uuid(as_uuid=True)), sa.column("display_text", sa.String), sa.column("fields", sa.JSON),
                     sa.column(MARK, sa.String), sa.column(COLOR, sa.String))
    keys, nameless, owners = {}, [], defaultdict(list)
    for row in bind.execute(sa.select(table.c.id, table.c.display_text, table.c.fields).order_by(table.c.id)).all():
        fields = row.fields if isinstance(row.fields, dict) else {}
        mark = _mark(fields, row.display_text)
        keys[row.id] = _keys(fields, mark)
        if not keys[row.id][0]:
            nameless.append(str(row.id))
        color = str(fields.get("Цвет") or "").strip()
        owners[keys[row.id]].append(f"«{mark}» " + (f"цвета «{color}»" if color else "без цвета") + f" ({row.id})")
    twins = sorted(" и ".join(named) for key, named in owners.items() if key[0] and len(named) > 1)
    print(f"0284: {TABLE}: строк {len(keys)}, без марки {len(nameless)}, пар одной марки и цвета {len(twins)}")
    problems = ([f"строки без марки — {_shown(nameless)}"] if nameless else []) + ([f"у одной марки и цвета несколько строк — {_shown(twins)}"] if twins else [])
    if problems:
        raise RuntimeError("0284: в «Монтажных проводах» " + "; ".join(problems) + ". Впишите марку, у лишней строки исправьте марку или цвет либо"
                           " удалите её («База данных» → «Монтажные провода», архивные тоже считаются) и повторите обновление; ничего не изменено")

    with op.batch_alter_table(TABLE) as batch:
        batch.add_column(sa.Column(MARK, sa.String(LENGTH), nullable=True))
        batch.add_column(sa.Column(COLOR, sa.String(LENGTH), nullable=False, server_default=""))
    if keys:
        bind.execute(table.update().where(table.c.id == sa.bindparam("of_id")).values({MARK: sa.bindparam("mark"), COLOR: sa.bindparam("color")}),
                     [{"of_id": row_id, "mark": mark, "color": color} for row_id, (mark, color) in keys.items()])
    with op.batch_alter_table(TABLE) as batch:
        batch.alter_column(MARK, existing_type=sa.String(LENGTH), nullable=False)
        batch.create_check_constraint(CHECK, f"{MARK} <> ''")
        batch.create_unique_constraint(UNIQUE, [MARK, COLOR])


def downgrade() -> None:
    with op.batch_alter_table(TABLE) as batch:
        batch.drop_constraint(UNIQUE, type_="unique")
        batch.drop_constraint(CHECK, type_="check")
        batch.drop_column(COLOR)
        batch.drop_column(MARK)
