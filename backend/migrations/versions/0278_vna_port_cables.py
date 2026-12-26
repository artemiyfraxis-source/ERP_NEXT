"""Какой кабель и какой постоянный переход стоят на портах ВАЦ — со слов человека (владелец, 25.12.2026).

До сих пор порт кабеля решал инвентарный номер: меньший — на порт 1. На стенде кабели стоят наоборот. `production_vna_port_cables`
— одна строка на ВАЦ: кабель и постоянный переход порта 1 и порта 2, версия, кто и когда указал. Строки нет — порядок по
номерам, как раньше. Прежняя расстановка остаётся в журнале действий (`production.vna_port_cables_stated`: было → стало).

CHECK: одна карточка не стоит в двух местах; кабель — не переход и не сам ВАЦ; переходы указаны оба или ни одного. Что карточки
— принадлежности этого ВАЦ, базе не выразить: проверяет команда, а если карточку потом заменили, порядок этой пары снова по
номерам, и схема стенда об этом говорит.

Строки других таблиц не меняются. DESTRUCTIVE = False. Откат удаляет таблицу: порядок снова по номерам, история — в журнале.
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0278_vna_port_cables"
down_revision = "0279_customers_directory"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

TABLE = "production_vna_port_cables"
# A frozen copy of `vna_port_cables.PORT_CHECKS`: never import app code here.
PORT_CHECKS = {
    "ck_vna_port_cables_version": "version >= 1",
    "ck_vna_port_cables_stated": "length(trim(stated_by_name)) > 0",
    "ck_vna_port_cables_cables": "cable1_id <> cable2_id AND cable1_id <> vna_id AND cable2_id <> vna_id",
    "ck_vna_port_cables_adapters": "(adapter1_id IS NULL AND adapter2_id IS NULL) OR (adapter1_id IS NOT NULL AND adapter2_id IS NOT NULL "
                                   "AND adapter1_id <> adapter2_id AND adapter1_id <> vna_id AND adapter2_id <> vna_id "
                                   "AND adapter1_id <> cable1_id AND adapter1_id <> cable2_id "
                                   "AND adapter2_id <> cable1_id AND adapter2_id <> cable2_id)",
}


def _card(name: str, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.Uuid(), sa.ForeignKey("production_instruments.id", ondelete="RESTRICT"), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        TABLE, _card("vna_id"), sa.Column("version", sa.Integer(), nullable=False),
        _card("cable1_id"), _card("cable2_id"), _card("adapter1_id", True), _card("adapter2_id", True),
        sa.Column("stated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("stated_by", sa.Uuid(), sa.ForeignKey("identity_users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("stated_by_name", sa.String(255), nullable=False),
        sa.PrimaryKeyConstraint("vna_id"),
        *(sa.CheckConstraint(sql, name=name) for name, sql in PORT_CHECKS.items()))


def downgrade() -> None:
    op.drop_table(TABLE)
