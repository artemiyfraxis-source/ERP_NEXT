"""Исправление позиции «не то изделие» (владелец 22.12.2026: 58 шт КБ5 приняли, упаковали и отгрузили как КБ7).

Штуки акта приёмки ГП, записанные не той КБ, переходят на верную КБ того же проекта вместе со всем, где они уже лежат, —
командой `workflows/goods_item_correction.py`, с отменой, которая возвращает прежние строки. Акты и ходы журнала не
переписываются, поэтому исправлению нужны своя запись и свой вид хода.

Что делает миграция:
- `finished_goods_item_corrections` — исправление: КБ и акт, откуда ушли штуки, КБ и новый акт, куда пришли, штук > 0,
  основание, отпечаток тела запроса (повтор), снимок строк до и после (по нему отмена), кто/когда, отмена (когда, кто,
  почему — CHECK: все или ни одного), версия. CHECK: КБ разные. Составные FK (акт, КБ) — оба акта именно этих КБ;
  (новый акт, штук) — новый акт принял ровно столько, сколько исправлено; UNIQUE новый акт — у одного исправления;
- `finished_goods_item_correction_shipments` — какие отправки изменены и сколько штук в каждой (первичный ключ —
  исправление + отправка, штук > 0): по ней окно отправки показывает исправление;
- `finished_goods_acts` — UNIQUE (id, КБ), цель составных ключей. Включает первичный ключ: прежние строки нарушить его не
  могут;
- журнал `finished_goods_moves`: новый ход 'reassign' (между соседними состояниями в обе стороны, всегда с причиной) —
  ПОСЛЕДНИМ в CHECK: сеялка CI берёт первое значение.

Данные не переносятся и не меняются: новые таблицы пустые, прежние ходы новым CHECK удовлетворяют. DESTRUCTIVE = False.
Откат отказывает, пока есть хоть одно исправление или ход 'reassign' (пропала бы связь штук с актами); на пустых таблицах
снимает всё добавленное.
"""

from alembic import op
import sqlalchemy as sa

revision = "0272_item_corrections"
down_revision = "0269_qc_rejected_pieces"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

HEADS = "finished_goods_item_corrections"
SHIPMENTS = "finished_goods_item_correction_shipments"
ACTS = "finished_goods_acts"
MOVES = "finished_goods_moves"
ACTS_KEY = "uq_finished_goods_acts_id_good"

# Литералы — те же, что в app.modules.shipping.infrastructure.ITEM_CORRECTION_CHECKS (миграция код приложения не тянет).
HEAD_CHECKS = {
    "ck_finished_goods_item_corrections_version": "version >= 1",
    "ck_finished_goods_item_corrections_quantity": "quantity > 0",
    "ck_finished_goods_item_corrections_goods": "from_good_id <> to_good_id",
    "ck_finished_goods_item_corrections_reason": "trim(reason) <> ''",
    "ck_finished_goods_item_corrections_actor": "trim(actor) <> ''",
    "ck_finished_goods_item_corrections_undo": (
        "(undone_at IS NULL AND undone_by IS NULL AND undone_by_id IS NULL AND undo_reason IS NULL) OR "
        "(undone_at IS NOT NULL AND undone_by IS NOT NULL AND trim(undone_by) <> '' AND undone_by_id IS NOT NULL "
        "AND undo_reason IS NOT NULL AND trim(undo_reason) <> '')"),
}
SHIPMENT_CHECKS = {"ck_finished_goods_item_correction_shipments_quantity": "quantity > 0"}

# Журнал ГП (0111, 0233): порядок значений важен сеялке CI — 'accept' из 'production' в 'accepted' первыми.
KIND = "ck_finished_goods_moves_kind"
ROUTE = "ck_finished_goods_moves_route"
REASON = ("ck_finished_goods_moves_reassign_reason", "kind <> 'reassign' OR reason <> ''")
OLD_KINDS = ("accept", "pack", "unpack", "ship", "correction", "transfer")
NEW_KINDS = (*OLD_KINDS, "reassign")
OLD_ROUTES = (  # порядок 0233: откат восстанавливает тот же текст CHECK
    ("accept", "production", "accepted"),
    ("correction", "accepted", "production"),
    ("correction", "packed", "accepted"),
    ("correction", "shipped", "packed"),
    ("pack", "accepted", "packed"),
    ("ship", "packed", "shipped"),
    ("unpack", "packed", "accepted"),
    ("transfer", "production", "accepted"),
)
NEW_ROUTES = (
    *OLD_ROUTES,
    ("reassign", "production", "accepted"),
    ("reassign", "accepted", "packed"),
    ("reassign", "packed", "shipped"),
    ("reassign", "shipped", "packed"),
    ("reassign", "packed", "accepted"),
    ("reassign", "accepted", "production"),
)


def _kinds(values) -> str:
    return f"kind IN ({', '.join(repr(value) for value in values)})"


def _routes(routes) -> str:
    return " OR ".join(
        f"(kind = '{kind}' AND from_state = '{source}' AND to_state = '{target}')" for kind, source, target in routes
    )


def upgrade() -> None:
    with op.batch_alter_table(MOVES) as batch:
        batch.drop_constraint(KIND, type_="check")
        batch.drop_constraint(ROUTE, type_="check")
        batch.create_check_constraint(KIND, _kinds(NEW_KINDS))
        batch.create_check_constraint(ROUTE, _routes(NEW_ROUTES))
        batch.create_check_constraint(*REASON)
    with op.batch_alter_table(ACTS) as batch:
        batch.create_unique_constraint(ACTS_KEY, ["id", "finished_good_id"])
    op.create_table(
        HEADS,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("from_good_id", sa.Uuid(), sa.ForeignKey(
            "finished_goods.id", name="fk_finished_goods_item_corrections_from_good", ondelete="RESTRICT"), nullable=False),
        sa.Column("to_good_id", sa.Uuid(), sa.ForeignKey(
            "finished_goods.id", name="fk_finished_goods_item_corrections_to_good", ondelete="RESTRICT"), nullable=False),
        sa.Column("from_act_id", sa.Uuid(), nullable=False),
        sa.Column("to_act_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", sa.Numeric(18, 6), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("actor", sa.String(255), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("undone_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("undone_by", sa.String(255), nullable=True),
        sa.Column("undone_by_id", sa.Uuid(), nullable=True),
        sa.Column("undo_reason", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["from_act_id", "from_good_id"], [f"{ACTS}.id", f"{ACTS}.finished_good_id"],
                                name="fk_finished_goods_item_corrections_from_act", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["to_act_id", "to_good_id"], [f"{ACTS}.id", f"{ACTS}.finished_good_id"],
                                name="fk_finished_goods_item_corrections_to_act", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["to_act_id", "quantity"], [f"{ACTS}.id", f"{ACTS}.quantity"],
                                name="fk_finished_goods_item_corrections_to_quantity", ondelete="RESTRICT"),
        sa.UniqueConstraint("to_act_id", name="uq_finished_goods_item_corrections_to_act"),
        *(sa.CheckConstraint(sql, name=name) for name, sql in HEAD_CHECKS.items()),
    )
    for column in ("from_good_id", "to_good_id", "from_act_id"):
        op.create_index(f"ix_finished_goods_item_corrections_{column}", HEADS, [column])
    op.create_table(
        SHIPMENTS,
        sa.Column("correction_id", sa.Uuid(), sa.ForeignKey(
            f"{HEADS}.id", name="fk_finished_goods_item_correction_shipments_head", ondelete="RESTRICT"), primary_key=True),
        sa.Column("shipment_id", sa.Uuid(), sa.ForeignKey(
            "shipments.id", name="fk_finished_goods_item_correction_shipments_shipment", ondelete="RESTRICT"),
            primary_key=True),
        sa.Column("quantity", sa.Numeric(18, 6), nullable=False),
        *(sa.CheckConstraint(sql, name=name) for name, sql in SHIPMENT_CHECKS.items()),
    )
    op.create_index("ix_finished_goods_item_correction_shipments_shipment_id", SHIPMENTS, ["shipment_id"])


def downgrade() -> None:
    held = op.get_bind().execute(sa.text(
        f"SELECT (SELECT count(*) FROM {HEADS}) + (SELECT count(*) FROM {MOVES} WHERE kind = 'reassign')"
    )).scalar_one()
    if held:
        raise RuntimeError(
            "Откат 0272 невозможен: записаны исправления позиции ГП; откат потерял бы, какой КБ и какому акту принадлежат "
            "штуки. Восстановите копию базы до обновления."
        )
    op.drop_index("ix_finished_goods_item_correction_shipments_shipment_id", table_name=SHIPMENTS)
    op.drop_table(SHIPMENTS)
    for column in ("from_act_id", "to_good_id", "from_good_id"):
        op.drop_index(f"ix_finished_goods_item_corrections_{column}", table_name=HEADS)
    op.drop_table(HEADS)
    with op.batch_alter_table(ACTS) as batch:
        batch.drop_constraint(ACTS_KEY, type_="unique")
    with op.batch_alter_table(MOVES) as batch:
        batch.drop_constraint(REASON[0], type_="check")
        batch.drop_constraint(KIND, type_="check")
        batch.drop_constraint(ROUTE, type_="check")
        batch.create_check_constraint(KIND, _kinds(OLD_KINDS))
        batch.create_check_constraint(ROUTE, _routes(OLD_ROUTES))
