"""«КБ снята с заказа»: где хранится снятие КБ с заказа (владелец 10.12.2026, 663К.3 КБ4 — «совсем»).

Новая таблица `techcard_kit_exclusions`: кто, когда и почему снял КБ с заказа, кто и когда вернул. Ключ — проект
(`project_key`) + индекс КБ, отдельно от JSON сборок в `techcard_kitsets`, поэтому «Обновить из расчёта» снятие не
стирает. Возврат закрывает строку (`restored_by` / `restored_at`), повторное снятие — новая строка: история остаётся
строками. Внешнего ключа нет: проект переименовывается по ключу.

Ограничения: индекс КБ заглавными и не пустой; причина не пустая (без пробелов по краям длина > 0); `restored_by` и
`restored_at` оба пусты или оба заполнены; возврат не раньше снятия; частичный UNIQUE (`project_key`, `item_index`)
WHERE `restored_at IS NULL` — у КБ не больше одного действующего снятия.

Существующие строки не трогаются, таблица создаётся пустой. Печатает сверку: строк в новой таблице (0) и карточек
проектов до / после (равны). Откат удаляет таблицу (снятия теряются — их и некому читать на прежней схеме).
DESTRUCTIVE = False.
"""

import logging
from typing import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0265_kit_exclusions"
down_revision: str | None = "0264_warehouse_receipt_closed"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
DESTRUCTIVE = False

logger = logging.getLogger("alembic.runtime.migration")

TABLE = "techcard_kit_exclusions"
KITSETS = "techcard_kitsets"
LIVE = sa.text("restored_at IS NULL")


def _count(bind, table: str) -> int:
    return int(bind.execute(sa.text(f"SELECT count(*) FROM {table}")).scalar() or 0)


def upgrade() -> None:
    bind = op.get_bind()
    cards = _count(bind, KITSETS)
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_key", sa.String(length=255), nullable=False),
        sa.Column("project", sa.String(length=255), nullable=False),
        sa.Column("item_index", sa.String(length=64), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("excluded_by", sa.String(length=255), nullable=False),
        sa.Column("excluded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("restored_by", sa.String(length=255), nullable=True),
        sa.Column("restored_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "item_index = UPPER(item_index) AND LENGTH(TRIM(item_index)) > 0", name="ck_techcard_kit_exclusions_index",
        ),
        sa.CheckConstraint("LENGTH(TRIM(reason)) > 0", name="ck_techcard_kit_exclusions_reason"),
        sa.CheckConstraint(
            "(restored_by IS NULL AND restored_at IS NULL) OR (restored_by IS NOT NULL AND restored_at IS NOT NULL)",
            name="ck_techcard_kit_exclusions_restored",
        ),
        sa.CheckConstraint(
            "restored_at IS NULL OR restored_at >= excluded_at", name="ck_techcard_kit_exclusions_restored_after",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_techcard_kit_exclusions"),
    )
    op.create_index("ix_techcard_kit_exclusions_project", TABLE, ["project_key"])
    op.create_index(
        "ux_techcard_kit_exclusions_live", TABLE, ["project_key", "item_index"],
        unique=True, sqlite_where=LIVE, postgresql_where=LIVE,
    )
    logger.info(
        "0265 kit exclusions: %s rows=%s; %s before=%s after=%s",
        TABLE, _count(bind, TABLE), KITSETS, cards, _count(bind, KITSETS),
    )


def downgrade() -> None:
    op.drop_index("ux_techcard_kit_exclusions_live", table_name=TABLE)
    op.drop_index("ix_techcard_kit_exclusions_project", table_name=TABLE)
    op.drop_table(TABLE)
