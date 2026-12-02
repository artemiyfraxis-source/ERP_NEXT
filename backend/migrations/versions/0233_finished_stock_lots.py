"""Запас ГП без заказа (владелец 02.12.2026): «+ Приход ГП на склад» — остаток, сделанное на склад, излишек цеха.

Готовая продукция жила только в строках КБ заказа (`finished_goods`, проект NOT NULL): штукам без заказа места не
было. Теперь у них своя партия со своим ГРН и этикеткой; позже штуки партии передаются в КБ заявки на отгрузку.

Что делает миграция:
- `finished_goods_stock_lots` — партия запаса: происхождение (CHECK 'leftover' | 'stock' | 'surplus'; остаток и
  излишек ссылаются на КБ-источник FK RESTRICT NOT NULL, «на склад» — без КБ), артикул, наименование, ед., причина —
  непустые (CHECK trim <> ''), штук > 0, передано в КБ 0 ≤ assigned ≤ штук (CHECK), место, дата прихода, кто;
  ГРН NOT NULL UNIQUE из реестра (те же составные FK (id, категория, номер) и (id, владелец), что у актов приёмки),
  контракт ГРН 1 и решение о качестве NOT NULL;
- `finished_goods_lot_transfers` — передачи партии в КБ, только дополняются: партия, КБ, ход журнала (UNIQUE), штук > 0,
  отправка (может быть пусто), кто, когда; все FK RESTRICT;
- `finished_goods.transferred` NUMERIC NOT NULL DEFAULT 0 + CHECK transferred ≥ 0 AND accepted ≥ before_erp + transferred;
- `shipment_line_lots.transfer_id` (FK RESTRICT, индекс) + CHECK: партия строки — из акта ИЛИ из передачи;
- журнал `finished_goods_moves`: новый ход 'transfer' (в производстве → принято), ПОСЛЕДНИМ в CHECK — сеялка CI берёт
  первое значение.

Данные не меняются: прежние строки КБ получают transferred = 0, новые CHECK на них выполняются (before_erp ≤ sent ≤
shipped ≤ accepted уже держат CHECK 0111). DESTRUCTIVE = False.
Откат отказывается, если есть хоть одна партия запаса или ход 'transfer' (иначе потеря штук и ГРН); на пустых таблицах
снимает всё добавленное.
"""

from alembic import op
import sqlalchemy as sa

revision = "0233_finished_stock_lots"
down_revision = "0232_control_instrument_kind"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

LOTS = "finished_goods_stock_lots"
TRANSFERS = "finished_goods_lot_transfers"
GOODS = "finished_goods"
MOVES = "finished_goods_moves"
LINE_LOTS = "shipment_line_lots"

# Frozen contract: migrations do not import live application definitions.
PREFIXES = "'PPM', 'PAM', 'GOS', 'SUB', 'CSM', 'FRX', 'R&D'"
LOT_CHECKS = {
    "ck_finished_goods_stock_lots_version": "version >= 1",
    "ck_finished_goods_stock_lots_origin": "origin IN ('leftover', 'stock', 'surplus')",
    "ck_finished_goods_stock_lots_origin_good": (
        "(origin = 'stock' AND origin_good_id IS NULL) OR (origin <> 'stock' AND origin_good_id IS NOT NULL)"),
    "ck_finished_goods_stock_lots_article": "trim(article) <> ''",
    "ck_finished_goods_stock_lots_name": "trim(name) <> ''",
    "ck_finished_goods_stock_lots_unit": "trim(unit) <> ''",
    "ck_finished_goods_stock_lots_reason": "trim(reason) <> ''",
    "ck_finished_goods_stock_lots_actor": "trim(actor) <> ''",
    "ck_finished_goods_stock_lots_quantity": "quantity > 0",
    "ck_finished_goods_stock_lots_assigned": "assigned >= 0 AND assigned <= quantity",
    "ck_finished_goods_stock_lots_grn_category": f"grn_category IN ({PREFIXES})",
    "ck_finished_goods_stock_lots_grn_contract": "grn_contract_version = 1",
    "ck_finished_goods_stock_lots_grn_owner": (
        "(grn_category = 'CSM' AND material_owner_id IS NOT NULL) OR (grn_category <> 'CSM' AND material_owner_id IS NULL)"),
    "ck_finished_goods_stock_lots_quality": "quality_state IN ('IQH', 'QTN', 'RELEASED', 'REJECTED', 'NOT_REQUIRED')",
    "ck_finished_goods_stock_lots_quality_version": "quality_version >= 1",
    "ck_finished_goods_stock_lots_decision": (
        "quality_state IN ('IQH', 'QTN') OR (quality_basis IS NOT NULL AND trim(quality_basis) <> '' "
        "AND quality_decided_by IS NOT NULL AND quality_decided_at IS NOT NULL)"),
}
TRANSFER_CHECKS = {
    "ck_finished_goods_lot_transfers_quantity": "quantity > 0",
    "ck_finished_goods_lot_transfers_actor": "trim(actor) <> ''",
}
GOODS_CHECK = ("ck_finished_goods_transferred", "transferred >= 0 AND accepted >= before_erp + transferred")
LINE_LOTS_CHECK = ("ck_shipment_line_lots_one_source", "act_id IS NULL OR transfer_id IS NULL")

# Журнал ГП (0111) — порядок значений важен сеялке CI: 'accept' из 'production' в 'accepted' первыми.
KIND = "ck_finished_goods_moves_kind"
ROUTE = "ck_finished_goods_moves_route"
OLD_KINDS = ("accept", "pack", "unpack", "ship", "correction")
NEW_KINDS = (*OLD_KINDS, "transfer")
OLD_ROUTES = (  # порядок 0111: откат восстанавливает тот же текст CHECK
    ("accept", "production", "accepted"),
    ("correction", "accepted", "production"),
    ("correction", "packed", "accepted"),
    ("correction", "shipped", "packed"),
    ("pack", "accepted", "packed"),
    ("ship", "packed", "shipped"),
    ("unpack", "packed", "accepted"),
)
NEW_ROUTES = (*OLD_ROUTES, ("transfer", "production", "accepted"))


def _kinds(values) -> str:
    return f"kind IN ({', '.join(repr(value) for value in values)})"


def _routes(routes) -> str:
    return " OR ".join(
        f"(kind = '{kind}' AND from_state = '{source}' AND to_state = '{target}')" for kind, source, target in routes
    )


def _moves_checks(kinds, routes) -> None:
    with op.batch_alter_table(MOVES) as batch:
        batch.drop_constraint(KIND, type_="check")
        batch.drop_constraint(ROUTE, type_="check")
        batch.create_check_constraint(KIND, _kinds(kinds))
        batch.create_check_constraint(ROUTE, _routes(routes))


def upgrade() -> None:
    _moves_checks(NEW_KINDS, NEW_ROUTES)
    with op.batch_alter_table(GOODS) as batch:
        batch.add_column(sa.Column("transferred", sa.Numeric(18, 6), nullable=False, server_default="0"))
        batch.create_check_constraint(*GOODS_CHECK)
    op.create_table(
        LOTS,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("origin", sa.String(16), nullable=False),
        sa.Column("origin_good_id", sa.Uuid(), nullable=True),
        sa.Column("article", sa.String(255), nullable=False),
        sa.Column("name", sa.String(512), nullable=False),
        sa.Column("unit", sa.String(64), nullable=False),
        sa.Column("quantity", sa.Numeric(18, 6), nullable=False),
        sa.Column("assigned", sa.Numeric(18, 6), nullable=False, server_default="0"),
        sa.Column("location", sa.String(255), nullable=False, server_default=""),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("received_at", sa.Date(), nullable=False),
        sa.Column("actor", sa.String(255), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("grn", sa.String(32), nullable=False),
        sa.Column("grn_id", sa.Uuid(), nullable=False),
        sa.Column("grn_category", sa.String(3), nullable=False),
        sa.Column("grn_context", sa.JSON(), nullable=False),
        sa.Column("grn_contract_version", sa.Integer(), nullable=False),
        sa.Column("material_owner_id", sa.Uuid(), nullable=True),
        sa.Column("quality_state", sa.String(16), nullable=False),
        sa.Column("quality_basis", sa.Text(), nullable=True),
        sa.Column("quality_decided_by", sa.Uuid(), nullable=True),
        sa.Column("quality_decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("quality_version", sa.Integer(), nullable=False),
        sa.Column("expiry_required", sa.Boolean(), nullable=False),
        sa.UniqueConstraint("grn", name="uq_finished_goods_stock_lots_grn"),
        sa.ForeignKeyConstraint(["origin_good_id"], [f"{GOODS}.id"], name="fk_finished_goods_stock_lots_origin_good",
                                ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["grn_id"], ["warehouse_grn_registry.id"], name="fk_finished_goods_stock_lots_grn",
                                ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["grn_id", "grn_category", "grn"],
                                ["warehouse_grn_registry.id", "warehouse_grn_registry.category",
                                 "warehouse_grn_registry.number"],
                                name="fk_finished_goods_stock_lots_grn_identity", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["grn_id", "material_owner_id"],
                                ["warehouse_grn_registry.id", "warehouse_grn_registry.owner_id"],
                                name="fk_finished_goods_stock_lots_grn_owner", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["material_owner_id"], ["warehouse_material_owners.id"],
                                name="fk_finished_goods_stock_lots_material_owner", ondelete="RESTRICT"),
        *(sa.CheckConstraint(sql, name=name) for name, sql in LOT_CHECKS.items()),
    )
    op.create_index("ix_finished_goods_stock_lots_article", LOTS, ["article"])
    op.create_index("ix_finished_goods_stock_lots_origin_good_id", LOTS, ["origin_good_id"])
    op.create_index("ix_finished_goods_stock_lots_grn_id", LOTS, ["grn_id"])
    op.create_table(
        TRANSFERS,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("lot_id", sa.Uuid(), nullable=False),
        sa.Column("finished_good_id", sa.Uuid(), nullable=False),
        sa.Column("move_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", sa.Numeric(18, 6), nullable=False),
        sa.Column("shipment_id", sa.Uuid(), nullable=True),
        sa.Column("actor", sa.String(255), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("move_id", name="uq_finished_goods_lot_transfers_move_id"),
        sa.ForeignKeyConstraint(["lot_id"], [f"{LOTS}.id"], name="fk_finished_goods_lot_transfers_lot", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["finished_good_id"], [f"{GOODS}.id"], name="fk_finished_goods_lot_transfers_good",
                                ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["move_id"], [f"{MOVES}.id"], name="fk_finished_goods_lot_transfers_move",
                                ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["shipment_id"], ["shipments.id"], name="fk_finished_goods_lot_transfers_shipment",
                                ondelete="RESTRICT"),
        *(sa.CheckConstraint(sql, name=name) for name, sql in TRANSFER_CHECKS.items()),
    )
    op.create_index("ix_finished_goods_lot_transfers_lot_id", TRANSFERS, ["lot_id"])
    op.create_index("ix_finished_goods_lot_transfers_finished_good_id", TRANSFERS, ["finished_good_id"])
    op.create_index("ix_finished_goods_lot_transfers_shipment_id", TRANSFERS, ["shipment_id"])
    with op.batch_alter_table(LINE_LOTS) as batch:
        batch.add_column(sa.Column("transfer_id", sa.Uuid(), nullable=True))
        batch.create_foreign_key("fk_shipment_line_lots_transfer", TRANSFERS, ["transfer_id"], ["id"], ondelete="RESTRICT")
        batch.create_check_constraint(*LINE_LOTS_CHECK)
        batch.create_index("ix_shipment_line_lots_transfer_id", ["transfer_id"])


def downgrade() -> None:
    connection = op.get_bind()
    held = connection.execute(sa.text(
        f"SELECT (SELECT count(*) FROM {LOTS}) + (SELECT count(*) FROM {TRANSFERS})"
        f" + (SELECT count(*) FROM {MOVES} WHERE kind = 'transfer')"
    )).scalar_one()
    if held:
        raise RuntimeError("Cannot erase finished-goods stock lots or transfers; restore a prior copy instead.")
    with op.batch_alter_table(LINE_LOTS) as batch:
        batch.drop_index("ix_shipment_line_lots_transfer_id")
        batch.drop_constraint(LINE_LOTS_CHECK[0], type_="check")
        batch.drop_constraint("fk_shipment_line_lots_transfer", type_="foreignkey")
        batch.drop_column("transfer_id")
    op.drop_index("ix_finished_goods_lot_transfers_shipment_id", table_name=TRANSFERS)
    op.drop_index("ix_finished_goods_lot_transfers_finished_good_id", table_name=TRANSFERS)
    op.drop_index("ix_finished_goods_lot_transfers_lot_id", table_name=TRANSFERS)
    op.drop_table(TRANSFERS)
    op.drop_index("ix_finished_goods_stock_lots_grn_id", table_name=LOTS)
    op.drop_index("ix_finished_goods_stock_lots_origin_good_id", table_name=LOTS)
    op.drop_index("ix_finished_goods_stock_lots_article", table_name=LOTS)
    op.drop_table(LOTS)
    with op.batch_alter_table(GOODS) as batch:
        batch.drop_constraint(GOODS_CHECK[0], type_="check")
        batch.drop_column("transferred")
    _moves_checks(OLD_KINDS, OLD_ROUTES)
