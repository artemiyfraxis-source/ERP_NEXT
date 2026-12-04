"""Мост с ERP партнёра (04.12.2026): таблица связей проектов `techcard_partner_projects`.

Опросчик ленты партнёра (GET …/integration/production/projects, полный список каждый раз) держит здесь по строке на
проект партнёра: № проекта для сравнения (`project_key`, как `kitsets.project_key` — «708К.» = «708К.1»), № как его пишет
партнёр, отпечаток версии состава, стадию, дату счёта и момент оплаты, когда проект видели в ленте последний раз,
сколько опросов подряд его в ленте нет и с какого момента, когда ERP взяла проект на ведение из ленты и какую версию
состава применила последней. Связи с `techcard_kitsets` внешним ключом нет: строка появляется при первом опросе, раньше
набора (проект «только у партнёра»), а набор сопоставляется по тому же `project_key`.

Что держит база, а не код:
- строка на проект одна: UNIQUE (project_key); № сравнения, № партнёра и версия не пустые;
- счётчик пропусков не отрицательный, и «нет в ленте с …» стоит тогда и только тогда, когда счётчик больше нуля;
- применённая версия состава бывает только у проекта, взятого на ведение (adopted_at).

DESTRUCTIVE = False: создаётся пустая таблица, данные не меняются. Откат удаляет только эту таблицу.
"""

from typing import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0242_techcard_partner_projects"
down_revision: str | None = "0240_instrument_category"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DESTRUCTIVE = False

TABLE = "techcard_partner_projects"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_key", sa.String(255), nullable=False),
        sa.Column("partner_number", sa.String(255), nullable=False),
        sa.Column("version", sa.String(255), nullable=False),
        sa.Column("stage", sa.String(255), nullable=False, server_default=""),
        sa.Column("invoiced_at", sa.Date(), nullable=True),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("missing_polls", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("missing_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("adopted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_applied_version", sa.String(255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("project_key", name="uq_techcard_partner_projects_project_key"),
        sa.CheckConstraint(
            "project_key <> '' AND partner_number <> '' AND version <> ''",
            name="ck_techcard_partner_projects_identity",
        ),
        sa.CheckConstraint("missing_polls >= 0", name="ck_techcard_partner_projects_missing_polls"),
        sa.CheckConstraint(
            "(missing_polls = 0 AND missing_since IS NULL) OR (missing_polls > 0 AND missing_since IS NOT NULL)",
            name="ck_techcard_partner_projects_missing_since",
        ),
        sa.CheckConstraint(
            "last_applied_version IS NULL OR adopted_at IS NOT NULL",
            name="ck_techcard_partner_projects_applied_adopted",
        ),
    )


def downgrade() -> None:
    op.drop_table(TABLE)
