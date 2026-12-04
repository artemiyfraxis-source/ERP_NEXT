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
- применённая версия состава бывает только у проекта, взятого на ведение (adopted_at);
- `our_project_key` — НАШ проект (ключ набора), к которому привязан проект партнёра: у взятого на ведение он есть,
  один наш проект привязан не больше чем к одному проекту партнёра (UNIQUE). Переименование нашего проекта
  (`rename_project`) переписывает его, а `project_key`/`partner_number` — номер партнёра — не трогает: связь
  важнее совпадения номеров, дубль проекта после переименования не заводится.

Рядом — `techcard_partner_feed_state`, состояние ленты в одну строку (id = 1): размер последней непустой ленты
(`previous_size` ≥ 0 — защита от «пропало больше 30 % разом»), время и итог последнего опроса, время последней непустой
ленты.

DESTRUCTIVE = False: создаются пустые таблицы, данные не меняются. Откат удаляет только эти таблицы.
"""

from typing import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0242_techcard_partner_projects"
down_revision: str | None = "0241_instrument_number_history"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DESTRUCTIVE = False

TABLE = "techcard_partner_projects"
STATE_TABLE = "techcard_partner_feed_state"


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
        sa.Column("our_project_key", sa.String(255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("project_key", name="uq_techcard_partner_projects_project_key"),
        sa.UniqueConstraint("our_project_key", name="uq_techcard_partner_projects_our_project_key"),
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
        sa.CheckConstraint(
            "adopted_at IS NULL OR (our_project_key IS NOT NULL AND our_project_key <> '')",
            name="ck_techcard_partner_projects_adopted_ours",
        ),
    )
    op.create_table(
        STATE_TABLE,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("previous_size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_poll_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.Text(), nullable=False, server_default=""),
        sa.Column("last_nonempty_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("id = 1", name="ck_techcard_partner_feed_state_single_row"),
        sa.CheckConstraint("previous_size >= 0", name="ck_techcard_partner_feed_state_previous_size"),
    )
    op.create_table(
        STATE_TABLE,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("previous_size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_poll_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.Text(), nullable=False, server_default=""),
        sa.Column("last_nonempty_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("id = 1", name="ck_techcard_partner_feed_state_single_row"),
        sa.CheckConstraint("previous_size >= 0", name="ck_techcard_partner_feed_state_previous_size"),
    )


def downgrade() -> None:
    op.drop_table(STATE_TABLE)
    op.drop_table(TABLE)
