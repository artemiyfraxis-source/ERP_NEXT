"""Перевод ошибочного прихода в ГП (08.12.2026): партии склада, принятые материалом по ошибке, одной командой
списываются и принимаются в КБ актом ГП (workflows/misreceipt_to_finished.py). Обратная ссылка партия → акт.

- `finished_goods_misreceipts` — перевод: КБ, акт, артикул, штук, основание, отпечаток тела запроса (повтор), кто/когда,
  отмена (когда, кто, почему — CHECK: все или ни одного), версия. FK (act_id, quantity) → `finished_goods_acts` (id,
  quantity): штук перевода ровно столько, сколько принято актом; UNIQUE act_id — акт у одного перевода.
- `finished_goods_misreceipt_lots` — партия-источник: ГРН и партия поставщика (снимок), штук, позиция. FK lot_id →
  `warehouse_lots`; FK (writeoff_id, lot_id, quantity) и (return_id, lot_id, quantity) → `warehouse_writeoffs` (id,
  lot_id, quantity): списание и возврат отмены — строки журнала этой партии ровно на эти штуки; UNIQUE (перевод,
  партия), UNIQUE writeoff_id, UNIQUE return_id.
- Цели составных ключей: UNIQUE (id, quantity) на `finished_goods_acts` и UNIQUE (id, lot_id, quantity) на
  `warehouse_writeoffs`. Обе включают первичный ключ — существующие строки нарушить их не могут.

Данные не переносятся и не меняются: новые таблицы пустые. Откат отказывает, пока есть хоть один перевод (обратные
ссылки потерялись бы). DESTRUCTIVE = False.
"""

from typing import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0257_misreceipt_to_finished"
down_revision: str | None = "0254_coax_connector_records"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
DESTRUCTIVE = False

HEADS = "finished_goods_misreceipts"
LINES = "finished_goods_misreceipt_lots"
ACTS_KEY = "uq_finished_goods_acts_id_quantity"
JOURNAL_KEY = "uq_warehouse_writeoffs_id_lot_quantity"

# Литералы — те же, что в app.modules.shipping.infrastructure.MISRECEIPT_CHECKS / MISRECEIPT_LOT_CHECKS.
HEAD_CHECKS = {
    "ck_finished_goods_misreceipts_quantity": "quantity > 0",
    "ck_finished_goods_misreceipts_version": "version >= 1",
    "ck_finished_goods_misreceipts_article": "trim(article) <> ''",
    "ck_finished_goods_misreceipts_reason": "trim(reason) <> ''",
    "ck_finished_goods_misreceipts_actor": "trim(actor) <> ''",
    "ck_finished_goods_misreceipts_undo": (
        "(undone_at IS NULL AND undone_by IS NULL AND undone_by_id IS NULL AND undo_reason IS NULL) OR "
        "(undone_at IS NOT NULL AND undone_by IS NOT NULL AND trim(undone_by) <> '' AND undone_by_id IS NOT NULL "
        "AND undo_reason IS NOT NULL AND trim(undo_reason) <> '')"),
}
LINE_CHECKS = {
    "ck_finished_goods_misreceipt_lots_quantity": "quantity > 0",
    "ck_finished_goods_misreceipt_lots_grn": "trim(grn) <> ''",
    "ck_finished_goods_misreceipt_lots_return": "return_id IS NULL OR return_id <> writeoff_id",
}


def upgrade() -> None:
    with op.batch_alter_table("finished_goods_acts") as batch:
        batch.create_unique_constraint(ACTS_KEY, ["id", "quantity"])
    with op.batch_alter_table("warehouse_writeoffs") as batch:
        batch.create_unique_constraint(JOURNAL_KEY, ["id", "lot_id", "quantity"])
    op.create_table(
        HEADS,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("finished_good_id", sa.Uuid(), sa.ForeignKey(
            "finished_goods.id", name="fk_finished_goods_misreceipts_good", ondelete="RESTRICT"), nullable=False),
        sa.Column("act_id", sa.Uuid(), nullable=False),
        sa.Column("article", sa.String(1024), nullable=False),
        sa.Column("quantity", sa.Numeric(18, 6), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("actor", sa.String(255), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("undone_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("undone_by", sa.String(255), nullable=True),
        sa.Column("undone_by_id", sa.Uuid(), nullable=True),
        sa.Column("undo_reason", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["act_id", "quantity"], ["finished_goods_acts.id", "finished_goods_acts.quantity"],
                                name="fk_finished_goods_misreceipts_act", ondelete="RESTRICT"),
        sa.UniqueConstraint("act_id", name="uq_finished_goods_misreceipts_act"),
        *(sa.CheckConstraint(sql, name=name) for name, sql in HEAD_CHECKS.items()),
    )
    op.create_index("ix_finished_goods_misreceipts_finished_good_id", HEADS, ["finished_good_id"])
    op.create_table(
        LINES,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("misreceipt_id", sa.Uuid(), sa.ForeignKey(
            f"{HEADS}.id", name="fk_finished_goods_misreceipt_lots_head", ondelete="RESTRICT"), nullable=False),
        sa.Column("lot_id", sa.Uuid(), sa.ForeignKey(
            "warehouse_lots.id", name="fk_finished_goods_misreceipt_lots_lot", ondelete="RESTRICT"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("grn", sa.String(32), nullable=False),
        sa.Column("series", sa.String(255), nullable=False, server_default=""),
        sa.Column("quantity", sa.Numeric(18, 6), nullable=False),
        sa.Column("writeoff_id", sa.Uuid(), nullable=False),
        sa.Column("return_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(["writeoff_id", "lot_id", "quantity"],
                                ["warehouse_writeoffs.id", "warehouse_writeoffs.lot_id", "warehouse_writeoffs.quantity"],
                                name="fk_finished_goods_misreceipt_lots_writeoff", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["return_id", "lot_id", "quantity"],
                                ["warehouse_writeoffs.id", "warehouse_writeoffs.lot_id", "warehouse_writeoffs.quantity"],
                                name="fk_finished_goods_misreceipt_lots_return", ondelete="RESTRICT"),
        sa.UniqueConstraint("misreceipt_id", "lot_id", name="uq_finished_goods_misreceipt_lots_lot"),
        sa.UniqueConstraint("writeoff_id", name="uq_finished_goods_misreceipt_lots_writeoff"),
        sa.UniqueConstraint("return_id", name="uq_finished_goods_misreceipt_lots_return"),
        *(sa.CheckConstraint(sql, name=name) for name, sql in LINE_CHECKS.items()),
    )
    op.create_index("ix_finished_goods_misreceipt_lots_misreceipt_id", LINES, ["misreceipt_id"])
    op.create_index("ix_finished_goods_misreceipt_lots_lot_id", LINES, ["lot_id"])


def downgrade() -> None:
    count = op.get_bind().execute(sa.text(f"SELECT count(*) FROM {HEADS}")).scalar_one()
    if count:
        raise RuntimeError(
            f"Откат 0257 невозможен: записано переводов ошибочного прихода в ГП — {count}; откат потерял бы связь "
            "партий с актами. Восстановите копию базы до обновления."
        )
    op.drop_index("ix_finished_goods_misreceipt_lots_lot_id", table_name=LINES)
    op.drop_index("ix_finished_goods_misreceipt_lots_misreceipt_id", table_name=LINES)
    op.drop_table(LINES)
    op.drop_index("ix_finished_goods_misreceipts_finished_good_id", table_name=HEADS)
    op.drop_table(HEADS)
    with op.batch_alter_table("warehouse_writeoffs") as batch:
        batch.drop_constraint(JOURNAL_KEY, type_="unique")
    with op.batch_alter_table("finished_goods_acts") as batch:
        batch.drop_constraint(ACTS_KEY, type_="unique")
