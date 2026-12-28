"""«Партнёр изменил КБ, по которой уже работали»: вопрос человеку, а не запись поверх (координатор 28.12.2026).

Первая сверка проекта с ERP партнёра наложила его список КБ на наш по индексу: у выданных и отгруженных КБ сменились названия и обнулился
состав. С #1794 такое изменение не применяется, но видно его только в журнале. Новая таблица `techcard_partner_questions` держит его, пока
человек не решит в карточке проекта: «Принять вариант партнёра» или «Оставить наш».

Строка — один вопрос: проект (`project_key`), КБ (`item_index`; у новой КБ партнёра — его индекс), что сделал партнёр (`kind`: changed —
изменил, dropped — убрал из списка, new — прислал новую, а индекс у нас занят), КБ партнёра как пришла (`partner`), наша КБ, как она была
(`ours`), отпечаток варианта партнёра (`digest`), почему не применено (`why`). Решение — `decision` с именем и временем: accepted, kept или
withdrawn (расхождение пропало само). Прислал другое — прежний вопрос закрывается, встаёт новая строка: история остаётся строками.
Внешнего ключа нет: проект переименовывается по ключу (как `techcard_kit_exclusions`).

Ограничения: вид и решение — из списка; у dropped нет КБ партнёра, у new — нашей, у остальных есть обе; решение, кто и когда — вместе или
никак; решение не раньше вопроса; индекс заглавными и не пустой; отпечаток — 64 знака; частичные UNIQUE — у КБ не больше одного открытого
вопроса, у новой КБ партнёра — тоже.

Существующие строки не трогаются, таблица создаётся пустой: вопросы поставит первый же опрос. Печатает сверку: строк в новой таблице (0),
карточек проектов и связей с партнёром до / после (равны). Откат удаляет таблицу вместе с решениями: «оставить наш» спросят снова.
DESTRUCTIVE = False.
"""

import logging
from typing import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0285_partner_questions"
down_revision: str | None = "0284_wire_mark_colour_unique"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
DESTRUCTIVE = False

logger = logging.getLogger("alembic.runtime.migration")

TABLE = "techcard_partner_questions"
STANDING = ("techcard_kitsets", "techcard_partner_projects")
OPEN_OURS = sa.text("decision IS NULL AND kind <> 'new'")
OPEN_NEW = sa.text("decision IS NULL AND kind = 'new'")


def _count(bind, table: str) -> int:
    return int(bind.execute(sa.text(f"SELECT count(*) FROM {table}")).scalar() or 0)


def upgrade() -> None:
    bind = op.get_bind()
    before = {name: _count(bind, name) for name in STANDING}
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_key", sa.String(length=255), nullable=False),
        sa.Column("project", sa.String(length=255), nullable=False),
        sa.Column("item_index", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("partner_number", sa.String(length=255), nullable=False),
        sa.Column("partner", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("ours", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column("why", sa.Text(), nullable=False),
        sa.Column("asked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decision", sa.String(length=16), nullable=True),
        sa.Column("decided_by", sa.String(length=255), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("kind IN ('changed', 'dropped', 'new')", name="ck_techcard_partner_questions_kind"),
        sa.CheckConstraint(
            "(kind = 'dropped') = (partner IS NULL) AND (kind = 'new') = (ours IS NULL)",
            name="ck_techcard_partner_questions_sides",
        ),
        sa.CheckConstraint(
            "decision IS NULL OR decision IN ('accepted', 'kept', 'withdrawn')", name="ck_techcard_partner_questions_decision",
        ),
        sa.CheckConstraint(
            "(decision IS NULL AND decided_by IS NULL AND decided_at IS NULL) OR "
            "(decision IS NOT NULL AND decided_by IS NOT NULL AND decided_at IS NOT NULL)",
            name="ck_techcard_partner_questions_decided",
        ),
        sa.CheckConstraint(
            "decided_at IS NULL OR decided_at >= asked_at", name="ck_techcard_partner_questions_decided_after",
        ),
        sa.CheckConstraint(
            "project_key <> '' AND item_index = UPPER(item_index) AND LENGTH(TRIM(item_index)) > 0",
            name="ck_techcard_partner_questions_index",
        ),
        sa.CheckConstraint("LENGTH(digest) = 64", name="ck_techcard_partner_questions_digest"),
        sa.PrimaryKeyConstraint("id", name="pk_techcard_partner_questions"),
    )
    op.create_index("ix_techcard_partner_questions_project", TABLE, ["project_key"])
    op.create_index("ux_techcard_partner_questions_open", TABLE, ["project_key", "item_index"], unique=True,
                    sqlite_where=OPEN_OURS, postgresql_where=OPEN_OURS)
    op.create_index("ux_techcard_partner_questions_open_new", TABLE, ["project_key", "item_index"], unique=True,
                    sqlite_where=OPEN_NEW, postgresql_where=OPEN_NEW)
    logger.info("0285 partner questions: %s rows=%s; %s", TABLE, _count(bind, TABLE), "; ".join(
        f"{name} before={count} after={_count(bind, name)}" for name, count in before.items()))


def downgrade() -> None:
    op.drop_index("ux_techcard_partner_questions_open_new", table_name=TABLE)
    op.drop_index("ux_techcard_partner_questions_open", table_name=TABLE)
    op.drop_index("ix_techcard_partner_questions_project", table_name=TABLE)
    op.drop_table(TABLE)
