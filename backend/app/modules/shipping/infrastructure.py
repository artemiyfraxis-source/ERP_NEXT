"""SQLAlchemy persistence for finished goods and shipments."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, replace

from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
from uuid import UUID, uuid4, uuid5

from sqlalchemy import (
    JSON, Boolean, CheckConstraint, Date, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, LargeBinary, Numeric, String, Text, UniqueConstraint, Uuid,
    and_, delete, func, or_, select, text,
)
from sqlalchemy.orm import Mapped, Session, aliased, mapped_column, sessionmaker, validates

from app.shared.persistence import (
    AuditEventRow, Base, SqlAlchemyAuditRepository, SqlAlchemyOutboxRepository,
    StockVersionConflict, check_read_version, note_written_version, track_read_versions,
)
from app.shared.clock import SHOP_TZ
from app.shared.project_number import normalize_project_number
from app.shared.advisory_lock import lock_key, lock_project_run
from .customers_infrastructure import SqlAlchemyCustomerDirectory
from .domain import (
    ADDRESSEE_CARD_FIELDS, ADDRESSEE_PLAN_FIELDS, ADDRESSEE_REQUISITE_FIELDS, AcceptanceAct, BoxItem, DeliveryTerms, FinishedGood, GoodMove, GoodsState, MOVE_ROUTES, MoveContext, ItemAddressee,
    LineLot, LotOrigin, LotTransfer, MoveKind, MARKS, RECORD_FIELDS, PackPermission, is_pickup, ProjectAddressee, Shipment, ShipmentBox, ShipmentLine, ShipmentStatus, ShippingValidationError,
    StockLot, StoredFile, UpdType, acceptance_act, balance_moves, journal_balance, roll_back_acts,
)
from .item_correction import CorrectionNote


# Остаток ГП по состояниям (0111): принято ≥ упаковано ≥ отгружено ≥ отгружено до ERP ≥ 0.
FINISHED_GOODS_CHECKS = {
    "ck_finished_goods_sent_nonneg": "before_erp >= 0 AND sent >= before_erp",
    "ck_finished_goods_packed_over_sent": "shipped >= sent",
    "ck_finished_goods_accepted_over_packed": "accepted >= shipped",
    # Переданное из запаса без заказа (0233) входит в принятое и не пересекается с отгруженным до ERP.
    "ck_finished_goods_transferred": "transferred >= 0 AND accepted >= before_erp + transferred",
}


class FinishedGoodRow(Base):
    __tablename__ = "finished_goods"
    __table_args__ = (
        ForeignKeyConstraint(["grn_id", "grn_category", "grn"],
                             ["warehouse_grn_registry.id", "warehouse_grn_registry.category", "warehouse_grn_registry.number"],
                             name="fk_finished_goods_grn_identity", ondelete="RESTRICT"),
        ForeignKeyConstraint(["grn_id", "material_owner_id"],
                             ["warehouse_grn_registry.id", "warehouse_grn_registry.owner_id"],
                             name="fk_finished_goods_grn_owner", ondelete="RESTRICT"),
        Index("ux_finished_goods_project_item", "project", "item_index", unique=True),
        *(CheckConstraint(sql, name=name) for name, sql in FINISHED_GOODS_CHECKS.items()),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    project: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    item_index: Mapped[str] = mapped_column(String(255), nullable=False)
    customer: Mapped[str] = mapped_column(String(512), nullable=False)
    article: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(512), nullable=False)
    ordered: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    unit: Mapped[str] = mapped_column(String(64), nullable=False)
    accepted: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    shipped: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    received_at: Mapped[date | None] = mapped_column(Date(), nullable=True)
    grn: Mapped[str | None] = mapped_column(String(32), nullable=True, unique=True)
    grn_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("warehouse_grn_registry.id", name="fk_finished_goods_grn", ondelete="RESTRICT"), index=True)
    grn_category: Mapped[str | None] = mapped_column(String(3))
    grn_context: Mapped[dict | None] = mapped_column(JSON)
    grn_contract_version: Mapped[int | None] = mapped_column(Integer)
    material_owner_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("warehouse_material_owners.id", name="fk_finished_goods_material_owner", ondelete="RESTRICT"))
    quality_state: Mapped[str | None] = mapped_column(String(16))
    quality_basis: Mapped[str | None] = mapped_column(Text)
    quality_decided_by: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    quality_decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    quality_version: Mapped[int | None] = mapped_column(Integer)
    expiry_required: Mapped[bool | None] = mapped_column(Boolean)

    note: Mapped[str] = mapped_column(Text(), nullable=False)
    sent: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False, default=Decimal("0"))
    before_erp: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False, default=Decimal("0"))
    # № проекта для сравнения (`normalize_project_number`): трек проекта читает по индексу; ставится при записи
    # `project`, NULL — строка мимо ORM (читается и сверяется в Python).
    project_key: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    # Место хранения на складе ГП (0122): пусто — не указано.
    location: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    # Передано в КБ из запаса без заказа (0233): часть accepted, ходы «transfer» журнала, строки lot_transfers.
    transferred: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False, default=Decimal("0"), server_default="0")
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}

    @validates("project")
    def _keep_project_key(self, _name: str, value: str) -> str:
        self.project_key = normalize_project_number(value)
        return value


# Кто и когда — вместе или никак (0162): разрешение «без УПД» у отправки, решение «упаковывать» у карточки проекта.
SHIPMENT_NO_UPD_CHECK = (
    "ck_shipments_no_upd_approval",
    "(no_upd_approved_by = '' AND no_upd_approved_at IS NULL)"
    " OR (no_upd_approved_by <> '' AND no_upd_approved_at IS NOT NULL)",
)
ADDRESSEE_PACK_CHECK = (
    "ck_shipping_project_addressees_pack_decision",
    "(pack_decided AND pack_decided_by <> '' AND pack_decided_at IS NOT NULL)"
    " OR (NOT pack_decided AND pack_decided_by = '' AND pack_decided_at IS NULL)",
)


# Откуда в справочнике заказчиков взят текст доставки (0279); показывают и печатают по-прежнему текст.
# Адрес и получатель отправки — того же заказчика (составные ключи), поэтому без заказчика их нет.
SHIPMENT_CUSTOMER_CHECK = (
    "ck_shipments_customer_records", "customer_id IS NOT NULL OR (address_id IS NULL AND contact_id IS NULL)")


def _directory_key(table: str, column: str) -> ForeignKey:
    target = {"customer_id": "shipping_customers", "address_id": "shipping_customer_addresses",
              "contact_id": "shipping_customer_contacts", "address_value_id": "shipping_customer_uses",
              "contact_value_id": "shipping_customer_uses"}[column]
    return ForeignKey(f"{target}.id", name=f"fk_{table}_{column.removesuffix('_id')}", ondelete="RESTRICT")


def _mark_checks(table: str) -> tuple[CheckConstraint, ...]:
    """Отметка разбора (0280) — только рядом со своей ссылкой."""
    return tuple(CheckConstraint(f"{mark} IS NULL OR {key} IS NOT NULL", name=f"ck_{table}_{mark.removesuffix('_id')}")
                 for key, mark in MARKS.items())


class ShipmentRow(Base):
    __tablename__ = "shipments"
    __table_args__ = (
        *_mark_checks("shipments"),
        Index("ix_shipments_created_id", "created_at", "id"),
        CheckConstraint(SHIPMENT_CUSTOMER_CHECK[1], name=SHIPMENT_CUSTOMER_CHECK[0]),
        *(ForeignKeyConstraint([f"{kind}_id", "customer_id"], [f"{table}.id", f"{table}.customer_id"],
                               name=f"fk_shipments_{kind}", ondelete="RESTRICT")
          for kind, table in (("address", "shipping_customer_addresses"), ("contact", "shipping_customer_contacts"))),
        CheckConstraint(SHIPMENT_NO_UPD_CHECK[1], name=SHIPMENT_NO_UPD_CHECK[0]),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    number: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    customer: Mapped[str] = mapped_column(String(512), nullable=False)
    receiver: Mapped[str] = mapped_column(String(512), nullable=False)
    shipping_point: Mapped[str] = mapped_column(Text(), nullable=False)
    contact: Mapped[str] = mapped_column(String(255), nullable=False)
    phone: Mapped[str] = mapped_column(String(128), nullable=False)
    terms: Mapped[str | None] = mapped_column(String(32), nullable=True)
    carrier: Mapped[str] = mapped_column(String(255), nullable=False)
    deadline: Mapped[date | None] = mapped_column(Date(), nullable=True)
    upd_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    upd_number: Mapped[str] = mapped_column(String(255), nullable=False)
    upd_date: Mapped[date | None] = mapped_column(Date(), nullable=True)
    upd_url: Mapped[str] = mapped_column(Text(), nullable=False)
    pl_number: Mapped[str] = mapped_column(String(255), nullable=False)
    dn_number: Mapped[str] = mapped_column(String(255), nullable=False)
    track_number: Mapped[str] = mapped_column(String(255), nullable=False)
    packed_at: Mapped[date | None] = mapped_column(Date(), nullable=True)
    shipped_at: Mapped[date | None] = mapped_column(Date(), nullable=True)
    manager: Mapped[str] = mapped_column(String(255), nullable=False)
    manager_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True, index=True)
    note: Mapped[str] = mapped_column(Text(), nullable=False)
    tk_note: Mapped[str] = mapped_column(Text(), nullable=False, default="")
    # Поля адресата из карточки проекта, через запятую (Shipment.inherited).
    inherited_fields: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    delivery_snapshot_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Разрешение «отгрузить без УПД» (0162): имя разрешившего и время; пусто — нет разрешения.
    no_upd_approved_by: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    no_upd_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    customer_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), _directory_key("shipments", "customer_id"), nullable=True, index=True)
    address_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True, index=True)
    contact_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True, index=True)
    address_value_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), _directory_key("shipments", "address_value_id"), nullable=True, index=True)
    contact_value_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), _directory_key("shipments", "contact_value_id"), nullable=True, index=True)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}


track_read_versions(ShipmentRow)


class ShipmentBoxRow(Base):
    """One place of a shipment (`ОТГРУЗКА.МЕСТА`); composition is JSON [{item_index, quantity}]."""

    __tablename__ = "shipment_boxes"
    shipment_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("shipments.id", ondelete="CASCADE"), primary_key=True)
    place: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(255), nullable=False)
    dims: Mapped[str] = mapped_column(String(255), nullable=False)
    net: Mapped[str] = mapped_column(String(64), nullable=False)
    gross: Mapped[str] = mapped_column(String(64), nullable=False)
    seal: Mapped[str] = mapped_column(String(255), nullable=False)
    composition: Mapped[str] = mapped_column(Text(), nullable=False)


class ShipmentLineRow(Base):
    __tablename__ = "shipment_lines"
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    shipment_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("shipments.id", ondelete="CASCADE"), nullable=False, index=True)
    finished_good_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("finished_goods.id", ondelete="RESTRICT"), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    project: Mapped[str] = mapped_column(String(255), nullable=False)
    item_index: Mapped[str] = mapped_column(String(255), nullable=False)
    article: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(512), nullable=False)
    requested: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    picked: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    unit: Mapped[str] = mapped_column(String(64), nullable=False)
    grn: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Как у FinishedGoodRow: отправки проекта находятся по индексу ключа позиций.
    project_key: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)

    @validates("project")
    def _keep_project_key(self, _name: str, value: str) -> str:
        self.project_key = normalize_project_number(value)
        return value


def composition_text(box: ShipmentBox) -> str:
    """Состав места, как он лежит в `shipment_boxes.composition`."""
    return json.dumps(
        [{"item_index": item.item_index, "quantity": format(item.quantity, "f")} for item in box.items], ensure_ascii=False,
    )


def _in(column: str, values) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


def _route(kind: MoveKind, pairs) -> str:
    return " OR ".join(
        f"(kind = '{kind.value}' AND from_state = '{source.value}' AND to_state = '{target.value}')"
        for source, target in sorted(pairs, key=lambda pair: (pair[0].value, pair[1].value))
    )


# Журнал ГП (0111). Порядок значений в IN важен сеялке CI (tests/migrations/seed_any_revision): она берёт первое —
# 'accept' из 'production' в 'accepted', и такой ход проходит проверку маршрута.
MOVE_STATES_FROM = ("production", "accepted", "packed", "shipped")
MOVE_STATES_TO = ("accepted", "production", "packed", "shipped")
FINISHED_GOODS_MOVE_CHECKS = {
    "ck_finished_goods_moves_kind": _in("kind", [kind.value for kind in MoveKind]),
    "ck_finished_goods_moves_from_state": _in("from_state", MOVE_STATES_FROM),
    "ck_finished_goods_moves_to_state": _in("to_state", MOVE_STATES_TO),
    "ck_finished_goods_moves_quantity": "quantity > 0",
    "ck_finished_goods_moves_route": " OR ".join(
        _route(kind, pairs) for kind, pairs in MOVE_ROUTES.items()
    ),
    "ck_finished_goods_moves_correction_reason": "kind <> 'correction' OR reason <> ''",
    "ck_finished_goods_moves_reassign_reason": "kind <> 'reassign' OR reason <> ''",
}


class FinishedGoodMoveRow(Base):
    """Журнал ГП: ход штук КБ из состояния в состояние. Только дополняется; остаток — счётчики `finished_goods`,
    меняются вместе с ходом в одной транзакции (`SqlAlchemyFinishedGoodsRepository.add`)."""

    __tablename__ = "finished_goods_moves"
    __table_args__ = (
        Index("ix_finished_goods_moves_kb", "project_key", "item_index"),
        *(CheckConstraint(sql, name=name) for name, sql in FINISHED_GOODS_MOVE_CHECKS.items()),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    finished_good_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("finished_goods.id", ondelete="RESTRICT"), nullable=False, index=True,
    )
    project_key: Mapped[str] = mapped_column(String(255), nullable=False)
    item_index: Mapped[str] = mapped_column(String(255), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    from_state: Mapped[str] = mapped_column(String(16), nullable=False)
    to_state: Mapped[str] = mapped_column(String(16), nullable=False)
    shipment_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("shipments.id", ondelete="RESTRICT"), nullable=True, index=True,
    )
    actor: Mapped[str] = mapped_column(String(255), nullable=False)
    actor_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    reason: Mapped[str] = mapped_column(Text(), nullable=False, default="")


def _move(row: FinishedGoodMoveRow) -> GoodMove:
    return GoodMove(
        id=row.id, finished_good_id=row.finished_good_id, project_key=row.project_key, item_index=row.item_index,
        kind=MoveKind(row.kind), quantity=row.quantity, from_state=GoodsState(row.from_state),
        to_state=GoodsState(row.to_state), actor=row.actor, occurred_at=row.occurred_at,
        shipment_id=row.shipment_id, actor_id=row.actor_id, reason=row.reason or "",
    )


class FinishedGoodsActRow(Base):
    """Акт приёмки ГП (0128): один на ход «принято» журнала, свой ГРН. Пишется вместе с ходом
    (`SqlAlchemyFinishedGoodsRepository.record_act`); Σ штук актов КБ = Σ ходов «принято» − отгружено до ERP."""

    __tablename__ = "finished_goods_acts"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_finished_goods_acts_quantity"),
        ForeignKeyConstraint(["grn_id", "grn_category", "grn"],
                             ["warehouse_grn_registry.id", "warehouse_grn_registry.category", "warehouse_grn_registry.number"],
                             name="fk_finished_goods_acts_grn_identity", ondelete="RESTRICT"),
        ForeignKeyConstraint(["grn_id", "material_owner_id"],
                             ["warehouse_grn_registry.id", "warehouse_grn_registry.owner_id"],
                             name="fk_finished_goods_acts_grn_owner", ondelete="RESTRICT"),
        # Цель составного ключа перевода ошибочного прихода (миграция «misreceipt»): штук перевода = штук акта.
        UniqueConstraint("id", "quantity", name="uq_finished_goods_acts_id_quantity"),
        # Цель составных ключей исправления позиции (0272): акт — именно той КБ, что записана в исправлении.
        UniqueConstraint("id", "finished_good_id", name="uq_finished_goods_acts_id_good"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    finished_good_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("finished_goods.id", ondelete="RESTRICT"), nullable=False, index=True,
    )
    move_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("finished_goods_moves.id", ondelete="RESTRICT"), nullable=False, unique=True,
    )
    grn: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    grn_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("warehouse_grn_registry.id", name="fk_finished_goods_acts_grn", ondelete="RESTRICT"), index=True)
    grn_category: Mapped[str | None] = mapped_column(String(3))
    grn_context: Mapped[dict | None] = mapped_column(JSON)
    grn_contract_version: Mapped[int | None] = mapped_column(Integer)
    material_owner_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("warehouse_material_owners.id", name="fk_finished_goods_acts_material_owner", ondelete="RESTRICT"))
    quality_state: Mapped[str | None] = mapped_column(String(16))
    quality_basis: Mapped[str | None] = mapped_column(Text)
    quality_decided_by: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    quality_decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    quality_version: Mapped[int | None] = mapped_column(Integer)
    expiry_required: Mapped[bool | None] = mapped_column(Boolean)

    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    received_at: Mapped[date] = mapped_column(Date(), nullable=False)
    location: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    actor: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


# Перевод ошибочного прихода в ГП (0259, workflows/misreceipt_to_finished.py). Литералы — те же, что в миграции.
MISRECEIPT_CHECKS = {
    "ck_finished_goods_misreceipts_quantity": "quantity > 0",
    "ck_finished_goods_misreceipts_version": "version >= 1",
    "ck_finished_goods_misreceipts_article": "trim(article) <> ''",
    "ck_finished_goods_misreceipts_reason": "trim(reason) <> ''",
    "ck_finished_goods_misreceipts_actor": "trim(actor) <> ''",
    # Отмена записана целиком (когда, кто, почему) или не записана вовсе.
    "ck_finished_goods_misreceipts_undo": (
        "(undone_at IS NULL AND undone_by IS NULL AND undone_by_id IS NULL AND undo_reason IS NULL) OR "
        "(undone_at IS NOT NULL AND undone_by IS NOT NULL AND trim(undone_by) <> '' AND undone_by_id IS NOT NULL "
        "AND undo_reason IS NOT NULL AND trim(undo_reason) <> '')"),
}
MISRECEIPT_LOT_CHECKS = {
    "ck_finished_goods_misreceipt_lots_quantity": "quantity > 0",
    "ck_finished_goods_misreceipt_lots_grn": "trim(grn) <> ''",
    "ck_finished_goods_misreceipt_lots_return": "return_id IS NULL OR return_id <> writeoff_id",
}


class FinishedGoodsMisreceiptRow(Base):
    """Перевод ошибочного прихода в ГП (0259): партии склада, принятые материалом по ошибке, списаны и приняты в КБ
    одним актом. `id` — из ключа повтора: тот же запрос второй раз ничего не пишет. Составной ключ (act_id, quantity)
    на акт: штук перевода ровно столько, сколько принято актом; акт — у одного перевода."""

    __tablename__ = "finished_goods_misreceipts"
    __table_args__ = (
        ForeignKeyConstraint(["act_id", "quantity"], ["finished_goods_acts.id", "finished_goods_acts.quantity"],
                             name="fk_finished_goods_misreceipts_act", ondelete="RESTRICT"),
        UniqueConstraint("act_id", name="uq_finished_goods_misreceipts_act"),
        *(CheckConstraint(sql, name=name) for name, sql in MISRECEIPT_CHECKS.items()),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    finished_good_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("finished_goods.id", name="fk_finished_goods_misreceipts_good",
                                       ondelete="RESTRICT"), nullable=False, index=True)
    act_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    article: Mapped[str] = mapped_column(String(1024), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    reason: Mapped[str] = mapped_column(Text(), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    actor: Mapped[str] = mapped_column(String(255), nullable=False)
    actor_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    undone_by: Mapped[str | None] = mapped_column(String(255))
    undone_by_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    undo_reason: Mapped[str | None] = mapped_column(Text())
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}


class FinishedGoodsMisreceiptLotRow(Base):
    """Партия-источник перевода (0259): одна строка на партию и перевод. Составные ключи на журнал СПИСАНИЯ —
    (writeoff_id, lot_id, quantity) на списание и (return_id, lot_id, quantity) на возврат отмены: списано и возвращено
    с этой партии ровно столько, сколько записано здесь. ГРН и партия поставщика — снимок на момент перевода (их видят
    акт и этикетка ГП)."""

    __tablename__ = "finished_goods_misreceipt_lots"
    __table_args__ = (
        ForeignKeyConstraint(["writeoff_id", "lot_id", "quantity"],
                             ["warehouse_writeoffs.id", "warehouse_writeoffs.lot_id", "warehouse_writeoffs.quantity"],
                             name="fk_finished_goods_misreceipt_lots_writeoff", ondelete="RESTRICT"),
        ForeignKeyConstraint(["return_id", "lot_id", "quantity"],
                             ["warehouse_writeoffs.id", "warehouse_writeoffs.lot_id", "warehouse_writeoffs.quantity"],
                             name="fk_finished_goods_misreceipt_lots_return", ondelete="RESTRICT"),
        UniqueConstraint("misreceipt_id", "lot_id", name="uq_finished_goods_misreceipt_lots_lot"),
        UniqueConstraint("writeoff_id", name="uq_finished_goods_misreceipt_lots_writeoff"),
        UniqueConstraint("return_id", name="uq_finished_goods_misreceipt_lots_return"),
        *(CheckConstraint(sql, name=name) for name, sql in MISRECEIPT_LOT_CHECKS.items()),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    misreceipt_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("finished_goods_misreceipts.id", name="fk_finished_goods_misreceipt_lots_head",
                                       ondelete="RESTRICT"), nullable=False, index=True)
    lot_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("warehouse_lots.id", name="fk_finished_goods_misreceipt_lots_lot",
                                       ondelete="RESTRICT"), nullable=False, index=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    grn: Mapped[str] = mapped_column(String(32), nullable=False)
    series: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    writeoff_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    return_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))


# Исправление позиции «не то изделие» (0272, workflows/goods_item_correction.py). Литералы — те же, что в миграции.
ITEM_CORRECTION_CHECKS = {
    "ck_finished_goods_item_corrections_version": "version >= 1",
    "ck_finished_goods_item_corrections_quantity": "quantity > 0",
    "ck_finished_goods_item_corrections_goods": "from_good_id <> to_good_id",
    "ck_finished_goods_item_corrections_reason": "trim(reason) <> ''",
    "ck_finished_goods_item_corrections_actor": "trim(actor) <> ''",
    # Отмена записана целиком (когда, кто, почему) или не записана вовсе.
    "ck_finished_goods_item_corrections_undo": (
        "(undone_at IS NULL AND undone_by IS NULL AND undone_by_id IS NULL AND undo_reason IS NULL) OR "
        "(undone_at IS NOT NULL AND undone_by IS NOT NULL AND trim(undone_by) <> '' AND undone_by_id IS NOT NULL "
        "AND undo_reason IS NOT NULL AND trim(undo_reason) <> '')"),
}


class FinishedGoodsItemCorrectionRow(Base):
    """Исправление позиции (0272): `quantity` штук акта `from_act_id` были записаны на `from_good_id`, а это
    `to_good_id` того же проекта — там они под новым актом `to_act_id` со своим ГРН. Акты и ходы журнала не
    переписываются; что было и стало в строках отправок, партиях ГРН, коробах и лимитах, лежит в `snapshot` — по нему
    отмена возвращает прежние строки.

    Составные ключи: оба акта — именно этих КБ, новый акт принял ровно `quantity`. `id` — из ключа повтора."""

    __tablename__ = "finished_goods_item_corrections"
    __table_args__ = (
        ForeignKeyConstraint(["from_act_id", "from_good_id"], ["finished_goods_acts.id", "finished_goods_acts.finished_good_id"],
                             name="fk_finished_goods_item_corrections_from_act", ondelete="RESTRICT"),
        ForeignKeyConstraint(["to_act_id", "to_good_id"], ["finished_goods_acts.id", "finished_goods_acts.finished_good_id"],
                             name="fk_finished_goods_item_corrections_to_act", ondelete="RESTRICT"),
        ForeignKeyConstraint(["to_act_id", "quantity"], ["finished_goods_acts.id", "finished_goods_acts.quantity"],
                             name="fk_finished_goods_item_corrections_to_quantity", ondelete="RESTRICT"),
        UniqueConstraint("to_act_id", name="uq_finished_goods_item_corrections_to_act"),
        *(CheckConstraint(sql, name=name) for name, sql in ITEM_CORRECTION_CHECKS.items()),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    from_good_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("finished_goods.id", name="fk_finished_goods_item_corrections_from_good",
                                       ondelete="RESTRICT"), nullable=False, index=True)
    to_good_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("finished_goods.id", name="fk_finished_goods_item_corrections_to_good",
                                       ondelete="RESTRICT"), nullable=False, index=True)
    from_act_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    to_act_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    reason: Mapped[str] = mapped_column(Text(), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSON, nullable=False)
    actor: Mapped[str] = mapped_column(String(255), nullable=False)
    actor_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    undone_by: Mapped[str | None] = mapped_column(String(255))
    undone_by_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    undo_reason: Mapped[str | None] = mapped_column(Text())
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}


class FinishedGoodsItemCorrectionShipmentRow(Base):
    """Отправка, строки и короба которой изменило исправление позиции (0272), и сколько штук в ней: по ней окно отправки
    показывает «исправлено: КБ7 → КБ5, 58 шт, причина». Остальные штуки исправления лежали на складе."""

    __tablename__ = "finished_goods_item_correction_shipments"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_finished_goods_item_correction_shipments_quantity"),
    )

    correction_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("finished_goods_item_corrections.id",
                                       name="fk_finished_goods_item_correction_shipments_head", ondelete="RESTRICT"),
        primary_key=True)
    shipment_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("shipments.id", name="fk_finished_goods_item_correction_shipments_shipment",
                                       ondelete="RESTRICT"), primary_key=True, index=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)


class ShipmentLineLotRow(Base):
    """Партия строки отправки (0173): сколько штук строки взято из акта приёмки ГП. Σ штук строки = набрано
    (`SqlAlchemyShipmentRepository.add` пишет их вместе со строкой, `app.db_integrity` сверяет); `act_id` пуст, только
    когда у КБ нет актов (штуки под ГРН КБ). Возврат на склад и отмена удаляют партии — штуки снова свободны в своём акте."""

    __tablename__ = "shipment_line_lots"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_shipment_line_lots_quantity"),
        UniqueConstraint("line_id", "grn", name="uq_shipment_line_lots_line_grn"),
        # Штуки партии — либо из акта приёмки, либо из передачи запаса в КБ (0233), не из обоих.
        CheckConstraint("act_id IS NULL OR transfer_id IS NULL", name="ck_shipment_line_lots_one_source"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    line_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("shipment_lines.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    act_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("finished_goods_acts.id", ondelete="RESTRICT"), nullable=True, index=True,
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    grn: Mapped[str] = mapped_column(String(32), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    transfer_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("finished_goods_lot_transfers.id", name="fk_shipment_line_lots_transfer",
                                       ondelete="RESTRICT"), nullable=True, index=True,
    )


# Запас ГП без заказа (0233). Литералы — те же, что в миграции 0233_finished_stock_lots.
GRN_CATEGORIES = "'PPM', 'PAM', 'GOS', 'SUB', 'CSM', 'FRX', 'R&D'"
STOCK_LOT_CHECKS = {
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
    "ck_finished_goods_stock_lots_grn_category": f"grn_category IN ({GRN_CATEGORIES})",
    "ck_finished_goods_stock_lots_grn_contract": "grn_contract_version = 1",
    "ck_finished_goods_stock_lots_grn_owner": (
        "(grn_category = 'CSM' AND material_owner_id IS NOT NULL) OR (grn_category <> 'CSM' AND material_owner_id IS NULL)"),
    "ck_finished_goods_stock_lots_quality": "quality_state IN ('IQH', 'QTN', 'RELEASED', 'REJECTED', 'NOT_REQUIRED')",
    "ck_finished_goods_stock_lots_quality_version": "quality_version >= 1",
    "ck_finished_goods_stock_lots_decision": (
        "quality_state IN ('IQH', 'QTN') OR (quality_basis IS NOT NULL AND trim(quality_basis) <> '' "
        "AND quality_decided_by IS NOT NULL AND quality_decided_at IS NOT NULL)"),
}
LOT_TRANSFER_CHECKS = {
    "ck_finished_goods_lot_transfers_quantity": "quantity > 0",
    "ck_finished_goods_lot_transfers_actor": "trim(actor) <> ''",
}


class FinishedGoodsStockLotRow(Base):
    """Партия запаса ГП без заказа (0233): свой ГРН из реестра, «годная» с прихода. `assigned` — передано в КБ заявок
    (Σ `finished_goods_lot_transfers`, сверяет `app.db_integrity`); CHECK не даёт передать больше партии."""

    __tablename__ = "finished_goods_stock_lots"
    __table_args__ = (
        ForeignKeyConstraint(["grn_id", "grn_category", "grn"],
                             ["warehouse_grn_registry.id", "warehouse_grn_registry.category", "warehouse_grn_registry.number"],
                             name="fk_finished_goods_stock_lots_grn_identity", ondelete="RESTRICT"),
        ForeignKeyConstraint(["grn_id", "material_owner_id"],
                             ["warehouse_grn_registry.id", "warehouse_grn_registry.owner_id"],
                             name="fk_finished_goods_stock_lots_grn_owner", ondelete="RESTRICT"),
        UniqueConstraint("grn", name="uq_finished_goods_stock_lots_grn"),
        *(CheckConstraint(sql, name=name) for name, sql in STOCK_LOT_CHECKS.items()),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    origin: Mapped[str] = mapped_column(String(16), nullable=False)
    origin_good_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("finished_goods.id", name="fk_finished_goods_stock_lots_origin_good",
                                       ondelete="RESTRICT"), nullable=True, index=True)
    article: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(512), nullable=False)
    unit: Mapped[str] = mapped_column(String(64), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    assigned: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False, default=Decimal("0"), server_default="0")
    location: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    reason: Mapped[str] = mapped_column(Text(), nullable=False)
    received_at: Mapped[date] = mapped_column(Date(), nullable=False)
    actor: Mapped[str] = mapped_column(String(255), nullable=False)
    actor_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    grn: Mapped[str] = mapped_column(String(32), nullable=False)
    grn_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("warehouse_grn_registry.id", name="fk_finished_goods_stock_lots_grn",
                                       ondelete="RESTRICT"), nullable=False, index=True)
    grn_category: Mapped[str] = mapped_column(String(3), nullable=False)
    grn_context: Mapped[dict] = mapped_column(JSON, nullable=False)
    grn_contract_version: Mapped[int] = mapped_column(Integer, nullable=False)
    material_owner_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("warehouse_material_owners.id", name="fk_finished_goods_stock_lots_material_owner",
                                       ondelete="RESTRICT"))
    quality_state: Mapped[str] = mapped_column(String(16), nullable=False)
    quality_basis: Mapped[str | None] = mapped_column(Text)
    quality_decided_by: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    quality_decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    quality_version: Mapped[int] = mapped_column(Integer, nullable=False)
    expiry_required: Mapped[bool] = mapped_column(Boolean, nullable=False)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}


track_read_versions(FinishedGoodsStockLotRow)


class FinishedGoodsLotTransferRow(Base):
    """Передача штук партии запаса в КБ (0233), только дополняется: ход «transfer» журнала КБ (`move_id`, один на
    передачу), без акта и нового ГРН — штуки КБ остаются под ГРН партии."""

    __tablename__ = "finished_goods_lot_transfers"
    __table_args__ = (
        UniqueConstraint("move_id", name="uq_finished_goods_lot_transfers_move_id"),
        *(CheckConstraint(sql, name=name) for name, sql in LOT_TRANSFER_CHECKS.items()),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    lot_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("finished_goods_stock_lots.id", name="fk_finished_goods_lot_transfers_lot",
                                       ondelete="RESTRICT"), nullable=False, index=True)
    finished_good_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("finished_goods.id", name="fk_finished_goods_lot_transfers_good",
                                       ondelete="RESTRICT"), nullable=False, index=True)
    move_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("finished_goods_moves.id", name="fk_finished_goods_lot_transfers_move",
                                       ondelete="RESTRICT"), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    shipment_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("shipments.id", name="fk_finished_goods_lot_transfers_shipment",
                                       ondelete="RESTRICT"), nullable=True, index=True)
    actor: Mapped[str] = mapped_column(String(255), nullable=False)
    actor_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


STOCK_LOT_GRN_FIELDS = ("grn_id", "grn_category", "grn_context", "grn_contract_version", "material_owner_id",
                        "quality_state", "quality_basis", "quality_decided_by", "quality_decided_at",
                        "quality_version", "expiry_required")


def _stock_lot(row: FinishedGoodsStockLotRow) -> StockLot:
    return StockLot(
        id=row.id, version=row.version, origin=LotOrigin(row.origin), origin_good_id=row.origin_good_id,
        article=row.article, name=row.name, unit=row.unit, quantity=Decimal(row.quantity), reason=row.reason,
        received_at=row.received_at, actor=row.actor, actor_id=row.actor_id, created_at=row.created_at,
        location=row.location or "", assigned=Decimal(row.assigned), grn=row.grn,
        **{name: getattr(row, name) for name in STOCK_LOT_GRN_FIELDS},
    )


class ProjectAddresseeRow(Base):
    """Project card's shipping defaults; a shipment copies them at creation."""

    __tablename__ = "shipping_project_addressees"
    __table_args__ = (CheckConstraint(ADDRESSEE_PACK_CHECK[1], name=ADDRESSEE_PACK_CHECK[0]), *_mark_checks("shipping_project_addressees"))
    project: Mapped[str] = mapped_column(String(255), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    receiver: Mapped[str] = mapped_column(String(512), nullable=False)
    shipping_point: Mapped[str] = mapped_column(Text(), nullable=False)
    contact: Mapped[str] = mapped_column(String(255), nullable=False)
    phone: Mapped[str] = mapped_column(String(128), nullable=False)
    terms: Mapped[str | None] = mapped_column(String(32), nullable=True)
    carrier: Mapped[str] = mapped_column(String(255), nullable=False)
    upd_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    updated_by: Mapped[str] = mapped_column(String(255), nullable=False)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    po: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    contract: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    spec: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    invoice: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    pays: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    customer_address: Mapped[str] = mapped_column(Text(), nullable=False, default="")
    hours: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    # План отгрузки (0122): дата и комментарий, их правят и менеджер, и склад.
    plan_date: Mapped[date | None] = mapped_column(Date(), nullable=True)
    note: Mapped[str] = mapped_column(Text(), nullable=False, default="", server_default="")
    # Бумажная УПД, приложенная к данным отправки заранее (0125); новая отправка с бумажной УПД берёт её себе.
    upd_url: Mapped[str] = mapped_column(String(1024), nullable=False, default="", server_default="")
    # № и дата УПД карточки (0162); решение «упаковывать»: флаг, кто, когда.
    upd_number: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    upd_date: Mapped[date | None] = mapped_column(Date(), nullable=True)
    pack_decided: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=False, server_default="0")
    pack_decided_by: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    pack_decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    address_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), _directory_key("shipping_project_addressees", "address_id"), nullable=True, index=True)
    contact_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), _directory_key("shipping_project_addressees", "contact_id"), nullable=True, index=True)
    address_value_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), _directory_key("shipping_project_addressees", "address_value_id"), nullable=True, index=True)
    contact_value_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), _directory_key("shipping_project_addressees", "contact_value_id"), nullable=True, index=True)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}


class ShippingSequenceRow(Base):
    __tablename__ = "shipping_sequences"
    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[int] = mapped_column(Integer, nullable=False)


def _good(row: FinishedGoodRow) -> FinishedGood:
    return FinishedGood(
        id=row.id, version=row.version, project=row.project, item_index=row.item_index,
        customer=row.customer, article=row.article, name=row.name, ordered=row.ordered,
        unit=row.unit, accepted=row.accepted, shipped=row.shipped,
        received_at=row.received_at, grn=row.grn, note=row.note, sent=row.sent, before_erp=row.before_erp,
        location=row.location or "",
        transferred=Decimal(row.transferred if row.transferred is not None else 0),
        grn_id=row.grn_id,
        grn_category=row.grn_category,
        grn_context=row.grn_context,
        grn_contract_version=row.grn_contract_version,
        material_owner_id=row.material_owner_id,
        quality_state=row.quality_state,
        quality_basis=row.quality_basis,
        quality_decided_by=row.quality_decided_by,
        quality_decided_at=row.quality_decided_at,
        quality_version=row.quality_version,
        expiry_required=row.expiry_required,
    )


class SqlAlchemyFinishedGoodsRepository:
    def __init__(self, session: Session): self.session = session
    def get(self, good_id: UUID) -> FinishedGood | None:
        row = self.session.get(FinishedGoodRow, good_id)
        return _good(row) if row is not None else None
    def by_key(self, project: str, item_index: str) -> FinishedGood | None:
        row = self.session.scalar(select(FinishedGoodRow).where(and_(FinishedGoodRow.project == project, FinishedGoodRow.item_index == item_index)))
        return _good(row) if row is not None else None
    def list(self, limit: int = 500) -> list[FinishedGood]:
        rows = self.session.scalars(select(FinishedGoodRow).order_by(FinishedGoodRow.project, FinishedGoodRow.item_index).limit(limit))
        return [_good(row) for row in rows]
    def for_project(self, project: str) -> list[FinishedGood]:
        """ГП одного проекта точно по `normalize_project_number` (по индексу ключа), а не первые N всей таблицы."""
        key = normalize_project_number(project)
        if not key:
            return []
        rows = self.session.scalars(select(FinishedGoodRow).where(
            or_(FinishedGoodRow.project_key == key, FinishedGoodRow.project_key.is_(None)),
        ).order_by(FinishedGoodRow.project, FinishedGoodRow.item_index))
        return [_good(row) for row in rows if normalize_project_number(row.project) == key]
    def project_customers(self) -> list[tuple[str, str]]:
        """(проект, заказчик) по каждой КБ с непустым заказчиком: заказчик проекта берётся из его ГП."""
        rows = self.session.execute(select(FinishedGoodRow.project, FinishedGoodRow.customer).where(
            FinishedGoodRow.customer != "").order_by(FinishedGoodRow.project, FinishedGoodRow.item_index))
        return [(project, customer) for project, customer in rows if str(customer or "").strip()]
    def by_project(self, project: str) -> list[FinishedGood]:
        rows = self.session.scalars(select(FinishedGoodRow).where(FinishedGoodRow.project == project).order_by(FinishedGoodRow.item_index))
        return [_good(row) for row in rows]
    def in_shipments(self, good_ids) -> set[UUID]:
        if not good_ids: return set()
        return set(self.session.scalars(select(ShipmentLineRow.finished_good_id).where(ShipmentLineRow.finished_good_id.in_(list(good_ids))).distinct()))
    def remove(self, good_id: UUID) -> None:
        row = self.session.get(FinishedGoodRow, good_id)
        if row is not None: self.session.delete(row)
    def add(self, good: FinishedGood, move: MoveContext | None = None) -> tuple[GoodMove, ...]:
        """Строка ГП и, если её счётчики изменились, ходы журнала в той же транзакции (`balance_moves`): остаток по
        состояниям без записи в журнал не меняется. Версия строки сторожит гонку двух ходов одной КБ."""
        row = self.session.get(FinishedGoodRow, good.id)
        before = _good(row) if row is not None else None
        moves = balance_moves(before, good, move, normalize_project_number(good.project) or good.project.strip())
        if row is None:
            row = FinishedGoodRow(id=good.id); self.session.add(row)
        return self._write(row, good, moves)
    def reassign(self, good: FinishedGood, moves: Sequence[GoodMove]) -> None:
        """Счётчики КБ после исправления позиции (0272) и ходы, которые его объясняют, — одной записью: Σ ходов этой КБ
        равна разнице счётчиков, иначе отказ. Как у `add`, остаток без журнала не меняется."""
        row = self.session.get(FinishedGoodRow, good.id)
        mine = tuple(item for item in moves if item.finished_good_id == good.id)
        totals: dict[tuple[str, str], Decimal] = {}
        for item in mine:
            key = (item.from_state.value, item.to_state.value)
            totals[key] = totals.get(key, Decimal("0")) + item.quantity
        moved = (good.accepted - Decimal(row.accepted), good.shipped - Decimal(row.shipped), good.sent - Decimal(row.sent))
        if journal_balance(totals) != moved or any(item.kind is not MoveKind.REASSIGN for item in mine):
            raise ShippingValidationError(f"{good.item_index}: ходы исправления не объясняют изменение остатка")
        self._write(row, good, mine)
    def _write(self, row: FinishedGoodRow, good: FinishedGood, moves: tuple[GoodMove, ...]) -> tuple[GoodMove, ...]:
        for key in ("version", "project", "item_index", "customer", "article", "name", "ordered", "unit", "accepted", "shipped", "received_at", "grn", "note", "sent", "before_erp", "location", "transferred", 'grn_id', 'grn_category', 'grn_context', 'grn_contract_version', 'material_owner_id', 'quality_state', 'quality_basis', 'quality_decided_by', 'quality_decided_at', 'quality_version', 'expiry_required'):
            setattr(row, key, getattr(good, key))
        for item in moves:
            self.session.add(FinishedGoodMoveRow(
                id=item.id, finished_good_id=item.finished_good_id, project_key=item.project_key,
                item_index=item.item_index, kind=item.kind.value, quantity=item.quantity,
                from_state=item.from_state.value, to_state=item.to_state.value, shipment_id=item.shipment_id,
                actor=item.actor, actor_id=item.actor_id, occurred_at=item.occurred_at, reason=item.reason,
            ))
        return moves
    def prepare_act(self, good, moves):
        from app.workflows.finished_goods import allocate_production_act
        return allocate_production_act(self.session, good, moves)

    def record_act(self, good: FinishedGood, moves: tuple[GoodMove, ...], act=None) -> AcceptanceAct | None:
        from app.workflows.receiving_stock import GRN_FIELDS
        act = act or self.prepare_act(good, moves)
        if act is None:
            return None
        existing = self.session.get(FinishedGoodsActRow, act.id)
        if existing is None:
            self.session.add(FinishedGoodsActRow(
                id=act.id, finished_good_id=act.finished_good_id, move_id=act.move_id, grn=act.grn, quantity=act.quantity,
                received_at=act.received_at, location=act.location, actor=act.actor, created_at=act.created_at,
                **{name: getattr(act, name) for name in GRN_FIELDS},
            ))
        return act
    def acts(self, good_ids) -> dict[UUID, tuple[AcceptanceAct, ...]]:
        """Акты приёмки по КБ, старые первыми, с откатами «принято → в производство» (`roll_back_acts`): `net` —
        сколько штук акта ещё числится принятым."""
        ids = list(good_ids)
        if not ids:
            return {}
        found: dict[UUID, list[AcceptanceAct]] = {}
        for row in self.session.scalars(select(FinishedGoodsActRow).where(
            FinishedGoodsActRow.finished_good_id.in_(ids),
        ).order_by(FinishedGoodsActRow.created_at, FinishedGoodsActRow.grn)):
            found.setdefault(row.finished_good_id, []).append(AcceptanceAct(
                id=row.id, finished_good_id=row.finished_good_id, move_id=row.move_id, grn=row.grn,
                quantity=Decimal(row.quantity), received_at=row.received_at, location=row.location or "",
                actor=row.actor, created_at=row.created_at,
                grn_id=row.grn_id,
                grn_category=row.grn_category,
                grn_context=row.grn_context,
                grn_contract_version=row.grn_contract_version,
                material_owner_id=row.material_owner_id,
                quality_state=row.quality_state,
                quality_basis=row.quality_basis,
                quality_decided_by=row.quality_decided_by,
                quality_decided_at=row.quality_decided_at,
                quality_version=row.quality_version,
                expiry_required=row.expiry_required,

            ))
        rollbacks: dict[UUID, list[tuple[datetime, Decimal]]] = {}
        for good_id, when, quantity in self.session.execute(select(
            FinishedGoodMoveRow.finished_good_id, FinishedGoodMoveRow.occurred_at, FinishedGoodMoveRow.quantity,
        ).where(
            FinishedGoodMoveRow.finished_good_id.in_(list(found)),
            FinishedGoodMoveRow.kind == MoveKind.CORRECTION.value,
            FinishedGoodMoveRow.from_state == GoodsState.ACCEPTED.value,
            FinishedGoodMoveRow.to_state == GoodsState.PRODUCTION.value,
        )):
            rollbacks.setdefault(good_id, []).append((when, Decimal(quantity)))
        reassigned = self._reassigned({act.id for items in found.values() for act in items})
        return {
            good_id: roll_back_acts(tuple(items), tuple(rollbacks.get(good_id, ())), reassigned)
            for good_id, items in found.items()
        }
    def _reassigned(self, act_ids: set[UUID]) -> tuple[tuple[datetime, UUID, Decimal], ...]:
        """Исправления позиции (0272), которые взяли штуки из этих актов [(когда, акт, штук)]: из исправленного акта — при
        исправлении (отмена возвращает), из нового — при отмене. Известно точно, поэтому не по правилу «с самого нового»."""
        row = FinishedGoodsItemCorrectionRow
        events: list[tuple[datetime, UUID, Decimal]] = []
        for from_act, to_act, quantity, created_at, undone_at in self.session.execute(select(
            row.from_act_id, row.to_act_id, row.quantity, row.created_at, row.undone_at,
        ).where(or_(row.from_act_id.in_(list(act_ids)), row.to_act_id.in_(list(act_ids))))):
            events.append((created_at, from_act, Decimal(quantity)))
            if undone_at is not None:
                events += [(undone_at, from_act, -Decimal(quantity)), (undone_at, to_act, Decimal(quantity))]
        return tuple(events)
    def misreceipt_of_act(self, act_id: UUID) -> UUID | None:
        """Неотменённый перевод ошибочного прихода, чей это акт (0259), или None."""
        return self.session.scalar(select(FinishedGoodsMisreceiptRow.id).where(
            FinishedGoodsMisreceiptRow.act_id == act_id, FinishedGoodsMisreceiptRow.undone_at.is_(None)))
    def misreceipt_sources(self, act_ids) -> dict[UUID, list[dict]]:
        """Партии-источники неотменённых переводов по актам: [{grn, series, quantity}] в порядке перевода."""
        ids = list(act_ids)
        if not ids:
            return {}
        found: dict[UUID, list[dict]] = {}
        for act_id, grn, series, quantity in self.session.execute(select(
            FinishedGoodsMisreceiptRow.act_id, FinishedGoodsMisreceiptLotRow.grn, FinishedGoodsMisreceiptLotRow.series,
            FinishedGoodsMisreceiptLotRow.quantity,
        ).join(FinishedGoodsMisreceiptLotRow, FinishedGoodsMisreceiptLotRow.misreceipt_id == FinishedGoodsMisreceiptRow.id)
          .where(FinishedGoodsMisreceiptRow.act_id.in_(ids), FinishedGoodsMisreceiptRow.undone_at.is_(None))
          .order_by(FinishedGoodsMisreceiptLotRow.position)):
            found.setdefault(act_id, []).append({"grn": grn, "series": series, "quantity": Decimal(quantity)})
        return found
    def act_owner(self, grn: str) -> UUID | None:
        """Строка ГП акта приёмки с этим ГРН или None."""
        wanted = str(grn or "").strip()
        if not wanted:
            return None
        return self.session.scalar(select(FinishedGoodsActRow.finished_good_id).where(FinishedGoodsActRow.grn == wanted))
    def lock(self, good_id: UUID) -> int | None:
        """Версия строки ГП под блокировкой записи до конца транзакции (PostgreSQL: SELECT … FOR UPDATE; SQLite пишет по
        одному); строка перечитывается из базы. None — строки нет."""
        row = self.session.scalar(select(FinishedGoodRow).where(FinishedGoodRow.id == good_id).with_for_update()
                                  .execution_options(populate_existing=True))
        return row.version if row is not None else None
    # ── Запас ГП без заказа (0233) ──
    def prepare_stock_lot(self, lot: StockLot, project: str | None = None) -> StockLot:
        """ГРН партии запаса из реестра в этой же транзакции (`workflows.finished_stock.allocate_stock_lot`);
        `project` — проект КБ-источника остатка и излишка (категория FRX или R&D по нему)."""
        from app.workflows.finished_stock import allocate_stock_lot
        return allocate_stock_lot(self.session, lot, project)
    def add_stock_lot(self, lot: StockLot) -> None:
        """Новая партия запаса — только вставка: передача в КБ меняет `assigned` своей командой (T2)."""
        if not lot.grn or lot.grn_id is None:
            raise ShippingValidationError("Партия запаса ГП без ГРН не записывается")
        self.session.add(FinishedGoodsStockLotRow(
            id=lot.id, version=lot.version, origin=lot.origin.value, origin_good_id=lot.origin_good_id,
            article=lot.article, name=lot.name, unit=lot.unit, quantity=lot.quantity, assigned=lot.assigned,
            location=lot.location, reason=lot.reason, received_at=lot.received_at, actor=lot.actor,
            actor_id=lot.actor_id, created_at=lot.created_at, grn=lot.grn,
            **{name: getattr(lot, name) for name in STOCK_LOT_GRN_FIELDS},
        ))
    def stock_lot(self, lot_id: UUID) -> StockLot | None:
        row = self.session.get(FinishedGoodsStockLotRow, lot_id)
        return _stock_lot(row) if row is not None else None
    def stock_lot_by_grn(self, grn: str) -> StockLot | None:
        wanted = str(grn or "").strip()
        row = self.session.scalar(select(FinishedGoodsStockLotRow).where(FinishedGoodsStockLotRow.grn == wanted)) if wanted else None
        return _stock_lot(row) if row is not None else None
    def stock_lots(self, *, free_only: bool = False) -> list[tuple[StockLot, str, str]]:
        """Партии запаса со своей КБ-источником (проект, КБ — по ссылке, не хранимым текстом), старые первыми."""
        query = select(FinishedGoodsStockLotRow, FinishedGoodRow.project, FinishedGoodRow.item_index).outerjoin(
            FinishedGoodRow, FinishedGoodRow.id == FinishedGoodsStockLotRow.origin_good_id,
        ).order_by(FinishedGoodsStockLotRow.received_at, FinishedGoodsStockLotRow.created_at, FinishedGoodsStockLotRow.grn)
        if free_only:
            query = query.where(FinishedGoodsStockLotRow.assigned < FinishedGoodsStockLotRow.quantity)
        return [(_stock_lot(row), project or "", item_index or "") for row, project, item_index in self.session.execute(query)]
    def lock_stock_lot(self, lot_id: UUID) -> StockLot | None:
        """Партия запаса под блокировкой записи до конца транзакции (PostgreSQL: SELECT … FOR UPDATE), перечитанная из
        базы: две заявки за одной партией идут по очереди, вторая видит уже переданное первой."""
        row = self.session.scalar(select(FinishedGoodsStockLotRow).where(FinishedGoodsStockLotRow.id == lot_id)
                                  .with_for_update().execution_options(populate_existing=True))
        if row is None:
            return None
        return _stock_lot(row)
    def assign_stock_lot(self, lot: StockLot) -> None:
        """Передано из партии (`assigned`) и версия — сверка версии, прочитанной этой транзакцией (`lock_stock_lot`),
        и UPDATE … WHERE version = прежняя; остальные поля партии не меняются."""
        row = self.session.get(FinishedGoodsStockLotRow, lot.id)
        if row is None:
            raise ShippingValidationError("Партия запаса ГП не найдена")
        check_read_version(self.session, row, lot.version)
        if lot.version != row.version + 1:
            # Снимок партии не из этой версии: записать его — затереть чужую передачу.
            raise StockVersionConflict(
                f"finished_goods_stock_lots {lot.id}: сейчас версия {row.version}, записывается {lot.version}")
        row.assigned = lot.assigned
        row.version = lot.version
        note_written_version(self.session, row)
    def add_lot_transfer(self, transfer: LotTransfer) -> None:
        """Передача — только вставка (журнал передач не правится)."""
        self.session.add(FinishedGoodsLotTransferRow(
            id=transfer.id, lot_id=transfer.lot_id, finished_good_id=transfer.finished_good_id, move_id=transfer.move_id,
            quantity=transfer.quantity, shipment_id=transfer.shipment_id, actor=transfer.actor,
            actor_id=transfer.actor_id, created_at=transfer.created_at,
        ))
    def transfers(self, good_ids) -> dict[UUID, tuple[LotTransfer, ...]]:
        """Передачи запаса в каждую КБ, старые первыми, с ГРН партии."""
        ids = list(good_ids)
        if not ids:
            return {}
        found: dict[UUID, list[LotTransfer]] = {}
        for row, grn in self.session.execute(select(FinishedGoodsLotTransferRow, FinishedGoodsStockLotRow.grn).join(
            FinishedGoodsStockLotRow, FinishedGoodsStockLotRow.id == FinishedGoodsLotTransferRow.lot_id,
        ).where(FinishedGoodsLotTransferRow.finished_good_id.in_(ids)).order_by(
            FinishedGoodsLotTransferRow.created_at, FinishedGoodsLotTransferRow.id,
        )):
            found.setdefault(row.finished_good_id, []).append(LotTransfer(
                id=row.id, lot_id=row.lot_id, finished_good_id=row.finished_good_id, move_id=row.move_id,
                quantity=Decimal(row.quantity), shipment_id=row.shipment_id, actor=row.actor, actor_id=row.actor_id,
                created_at=row.created_at, grn=grn,
            ))
        return {good_id: tuple(items) for good_id, items in found.items()}
    def surplus_totals(self, good_ids) -> dict[UUID, Decimal]:
        """Σ штук излишка, принятого партиями запаса сверх заказа каждой КБ (входит в предел приёмки из производства)."""
        ids = list(good_ids)
        if not ids:
            return {}
        return {good_id: Decimal(total or 0) for good_id, total in self.session.execute(select(
            FinishedGoodsStockLotRow.origin_good_id, func.sum(FinishedGoodsStockLotRow.quantity),
        ).where(FinishedGoodsStockLotRow.origin_good_id.in_(ids), FinishedGoodsStockLotRow.origin == LotOrigin.SURPLUS.value,
        ).group_by(FinishedGoodsStockLotRow.origin_good_id))}
    def item_history(self) -> list[tuple[str, str, str, str, str, str, date | None]]:
        """(артикул, наименование, ед., проект, КБ, заказчик, когда принимали) по всем КБ готовой продукции."""
        return [tuple(row) for row in self.session.execute(select(
            FinishedGoodRow.article, FinishedGoodRow.name, FinishedGoodRow.unit, FinishedGoodRow.project,
            FinishedGoodRow.item_index, FinishedGoodRow.customer, FinishedGoodRow.received_at,
        ))]
    def in_journal(self, good_ids) -> set[UUID]:
        if not good_ids: return set()
        return set(self.session.scalars(select(FinishedGoodMoveRow.finished_good_id).where(FinishedGoodMoveRow.finished_good_id.in_(list(good_ids))).distinct()))
    def move_exists(self, move_id: UUID) -> bool:
        return self.session.get(FinishedGoodMoveRow, move_id) is not None
    def moves_for_project(self, project: str, limit: int = 2000) -> list[GoodMove]:
        """Журнал ГП проекта (по `normalize_project_number`), новые сверху."""
        key = normalize_project_number(project)
        if not key:
            return []
        rows = self.session.scalars(select(FinishedGoodMoveRow).where(FinishedGoodMoveRow.project_key == key).order_by(
            FinishedGoodMoveRow.occurred_at.desc(), FinishedGoodMoveRow.id,
        ).limit(limit))
        return [_move(row) for row in rows]
    def journal_totals(self, good_ids=None) -> dict[UUID, dict[tuple[str, str], Decimal]]:
        """Σ штук журнала по (из, в) на строку ГП — сверка с её счётчиками."""
        query = select(
            FinishedGoodMoveRow.finished_good_id, FinishedGoodMoveRow.from_state, FinishedGoodMoveRow.to_state,
            func.sum(FinishedGoodMoveRow.quantity),
        ).group_by(FinishedGoodMoveRow.finished_good_id, FinishedGoodMoveRow.from_state, FinishedGoodMoveRow.to_state)
        if good_ids is not None:
            query = query.where(FinishedGoodMoveRow.finished_good_id.in_(list(good_ids)))
        totals: dict[UUID, dict[tuple[str, str], Decimal]] = {}
        for good_id, source, target, total in self.session.execute(query):
            totals.setdefault(good_id, {})[(source, target)] = Decimal(total or 0)
        return totals


# События исправления позиции (0272) в журнале самой отправки; событие исправления целиком — в сценарии.
SHIPMENT_CORRECTED = "shipping.shipment_item_corrected"
SHIPMENT_CORRECTION_UNDONE = "shipping.shipment_item_correction_undone"


class SqlAlchemyShipmentRepository:
    def __init__(self, session: Session): self.session = session
    def _lots(self, line_ids: list[UUID]) -> dict[UUID, tuple[LineLot, ...]]:
        found: dict[UUID, list[LineLot]] = {}
        if line_ids:
            for lot in self.session.scalars(select(ShipmentLineLotRow).where(
                ShipmentLineLotRow.line_id.in_(line_ids),
            ).order_by(ShipmentLineLotRow.line_id, ShipmentLineLotRow.position)):
                found.setdefault(lot.line_id, []).append(LineLot(lot.grn, Decimal(lot.quantity), lot.act_id, lot.transfer_id))
        return {line_id: tuple(items) for line_id, items in found.items()}
    def taken_from_acts(self, act_ids) -> dict[UUID, Decimal]:
        """Σ штук, взятых строками отправок из каждого акта (набрано, упаковано, уехало — пока строку не вернули)."""
        ids = list(act_ids)
        if not ids:
            return {}
        return {act_id: Decimal(total or 0) for act_id, total in self.session.execute(select(
            ShipmentLineLotRow.act_id, func.sum(ShipmentLineLotRow.quantity),
        ).where(ShipmentLineLotRow.act_id.in_(ids)).group_by(ShipmentLineLotRow.act_id))}
    def shipped_from_acts(self, act_ids) -> dict[UUID, Decimal]:
        """Σ штук каждого акта в отправках «Отгружена» / «Закрыта» — отгруженное не вернуть на склад."""
        ids = list(act_ids)
        if not ids:
            return {}
        return {act_id: Decimal(total or 0) for act_id, total in self.session.execute(select(
            ShipmentLineLotRow.act_id, func.sum(ShipmentLineLotRow.quantity),
        ).join(ShipmentLineRow, ShipmentLineRow.id == ShipmentLineLotRow.line_id)
            .join(ShipmentRow, ShipmentRow.id == ShipmentLineRow.shipment_id)
            .where(ShipmentLineLotRow.act_id.in_(ids), ShipmentRow.status.in_((ShipmentStatus.SHIPPED.value, ShipmentStatus.CLOSED.value)))
            .group_by(ShipmentLineLotRow.act_id))}
    def taken_from_transfers(self, transfer_ids) -> dict[UUID, Decimal]:
        """Σ штук, взятых строками отправок из каждой передачи запаса в КБ (пока строку не вернули)."""
        ids = list(transfer_ids)
        if not ids:
            return {}
        return {transfer_id: Decimal(total or 0) for transfer_id, total in self.session.execute(select(
            ShipmentLineLotRow.transfer_id, func.sum(ShipmentLineLotRow.quantity),
        ).where(ShipmentLineLotRow.transfer_id.in_(ids)).group_by(ShipmentLineLotRow.transfer_id))}
    def _domain(self, row: ShipmentRow) -> Shipment:
        lines = list(self.session.scalars(select(ShipmentLineRow).where(ShipmentLineRow.shipment_id == row.id).order_by(ShipmentLineRow.position)))
        lots = self._lots([line.id for line in lines])
        return Shipment(
            id=row.id, number=row.number, version=row.version, created_at=row.created_at,
            status=ShipmentStatus(row.status), customer=row.customer, receiver=row.receiver,
            shipping_point=row.shipping_point, contact=row.contact, phone=row.phone,
            terms=DeliveryTerms(row.terms) if row.terms else None, carrier=row.carrier, deadline=row.deadline,
            upd_type=UpdType(row.upd_type) if row.upd_type else None, upd_number=row.upd_number, upd_date=row.upd_date,
            upd_url=row.upd_url, pl_number=row.pl_number, dn_number=row.dn_number,
            track_number=row.track_number, packed_at=row.packed_at, shipped_at=row.shipped_at,
            manager=row.manager, note=row.note, manager_id=row.manager_id, tk_note=row.tk_note or "",
            no_upd_approved_by=row.no_upd_approved_by or "", no_upd_approved_at=row.no_upd_approved_at,
            inherited=frozenset(filter(None, (row.inherited_fields or "").split(","))),
            delivery_snapshot_at=row.delivery_snapshot_at,
            customer_id=row.customer_id, **{key: getattr(row, key) for key in RECORD_FIELDS},
            boxes=tuple(ShipmentBox(
                place=box.place, kind=box.kind, dims=box.dims, net=box.net, gross=box.gross, seal=box.seal,
                items=tuple(BoxItem(item["item_index"], Decimal(item["quantity"])) for item in json.loads(box.composition or "[]")),
            ) for box in self.session.scalars(select(ShipmentBoxRow).where(ShipmentBoxRow.shipment_id == row.id).order_by(ShipmentBoxRow.place))),
            lines=tuple(ShipmentLine(
                id=line.id, finished_good_id=line.finished_good_id, project=line.project,
                item_index=line.item_index, article=line.article, name=line.name,
                requested=line.requested, picked=line.picked, unit=line.unit, grn=line.grn, lots=lots.get(line.id, ()),
            ) for line in lines),
        )
    def get(self, shipment_id: UUID) -> Shipment | None:
        row = self.session.get(ShipmentRow, shipment_id)
        return self._domain(row) if row is not None else None
    def list(self, limit: int = 200) -> list[Shipment]:
        # PostgreSQL stores an instant (its shop day: the shop zone named here, not the session's); SQLite keeps the
        # shop wall time written by shop_now.
        created_at = ShipmentRow.created_at
        if self.session.get_bind().dialect.name == "postgresql":
            created_at = func.timezone(SHOP_TZ.key, created_at)
        effective_day = func.coalesce(ShipmentRow.shipped_at, ShipmentRow.deadline, func.date(created_at))
        newest = (effective_day.desc(), ShipmentRow.created_at.desc(), ShipmentRow.id.desc())
        # The limit cuts only the finished ones: an unclosed shipment still waits for somebody, however old it is.
        finished = ShipmentRow.status.in_((ShipmentStatus.CLOSED.value, ShipmentStatus.CANCELLED.value))
        kept = select(ShipmentRow.id).where(finished).order_by(*newest).limit(limit)
        rows = self.session.scalars(select(ShipmentRow).where(or_(~finished, ShipmentRow.id.in_(kept))).order_by(*newest))
        return [self._domain(row) for row in rows]
    def for_project(self, project: str) -> list[Shipment]:
        """Отправки, где есть позиция проекта (точно по `normalize_project_number`, по индексу ключа позиций)."""
        key = normalize_project_number(project)
        if not key:
            return []
        ids = select(ShipmentLineRow.shipment_id).where(
            or_(ShipmentLineRow.project_key == key, ShipmentLineRow.project_key.is_(None)),
        )
        rows = self.session.scalars(
            select(ShipmentRow).where(ShipmentRow.id.in_(ids)).order_by(ShipmentRow.created_at, ShipmentRow.id)
        )
        return [
            shipment for shipment in map(self._domain, rows)
            if any(normalize_project_number(line.project) == key for line in shipment.lines)
        ]
    def open_for_project(self, project: str) -> list[Shipment]:
        """Незакрытые отправки проекта (проект отправки — по первой позиции, `shipHeadEff_`)."""
        project_key = normalize_project_number(project)
        ids = select(ShipmentLineRow.shipment_id).where(ShipmentLineRow.project_key == project_key)
        rows = self.session.scalars(select(ShipmentRow).where(
            ShipmentRow.id.in_(ids), ShipmentRow.status.not_in((ShipmentStatus.CLOSED.value, ShipmentStatus.CANCELLED.value)),
        ).order_by(ShipmentRow.created_at, ShipmentRow.id))
        return [shipment for shipment in map(self._domain, rows)
                if shipment.lines and normalize_project_number(shipment.lines[0].project) == project_key]
    def without_snapshot(self, project: str) -> list[Shipment]:
        """Отправки проекта (по первой позиции — чью карточку и берёт печать) без снимка доставки, в любом статусе, кроме
        отменённых: закрытые тоже перепечатывают."""
        key = normalize_project_number(project)
        ids = select(ShipmentLineRow.shipment_id).where(or_(ShipmentLineRow.project_key == key, ShipmentLineRow.project_key.is_(None)))
        rows = self.session.scalars(select(ShipmentRow).where(
            ShipmentRow.id.in_(ids), ShipmentRow.delivery_snapshot_at.is_(None), ShipmentRow.status != ShipmentStatus.CANCELLED.value,
        ).order_by(ShipmentRow.created_at, ShipmentRow.id))
        return [shipment for shipment in map(self._domain, rows)
                if shipment.lines and normalize_project_number(shipment.lines[0].project) == key]
    def customer_texts(self) -> list[tuple[str, datetime]]:
        """(заказчик, когда заведена) всех отправок, где заказчик написан."""
        rows = self.session.execute(select(ShipmentRow.customer, ShipmentRow.created_at).order_by(ShipmentRow.created_at))
        return [(customer, at) for customer, at in rows if str(customer or "").strip()]
    def created_details(self, shipment_id: UUID) -> dict | None:
        """Подробности события «shipping.created» отправки: в них ключ повтора и отпечаток тела «Отгрузить»."""
        details = self.session.scalar(select(AuditEventRow.details).where(
            AuditEventRow.aggregate_id == shipment_id, AuditEventRow.event_type == "shipping.created",
        ).order_by(AuditEventRow.occurred_at).limit(1))
        return dict(details) if isinstance(details, dict) else None
    def event_details(self, event_id: UUID) -> dict | None:
        """Подробности события журнала по его id (упаковка в отправку: id из ключа повтора)."""
        details = self.session.scalar(select(AuditEventRow.details).where(AuditEventRow.id == event_id))
        return dict(details) if isinstance(details, dict) else None
    def pack_raises(self, shipment_id: UUID) -> list[list[str]]:
        """На сколько отправка подняла лимиты упаковки [[проект, КБ, штук]]: при заведении, упаковкой в неё и пришедшее
        с объединённой с ней отправкой — отмена отдаёт неиспользованное. Исправление позиции (0272) переносит поднятое
        с одной КБ на другую: у первой — с минусом."""
        rows = self.session.scalars(select(AuditEventRow.details).where(
            AuditEventRow.aggregate_id == shipment_id,
            AuditEventRow.event_type.in_(("shipping.created", "shipping.pieces_added", "shipping.merged_in",
                                          SHIPMENT_CORRECTED, SHIPMENT_CORRECTION_UNDONE)),
        ).order_by(AuditEventRow.occurred_at, AuditEventRow.id))
        return [list(item) for details in rows if isinstance(details, dict) for item in details.get("pack_raised") or []]
    def packers(self, shipment_id: UUID) -> list[tuple[UUID, str]]:
        """Кто упаковал, новые первыми: сначала те, кто раскладывал по коробам («shipping.boxes_laid_out»), затем кто
        сформировал PL/DN («shipping.packed»). Имя — из карточки сотрудника на момент действия (actor_name журнала)."""
        found: list[tuple[UUID, str]] = []
        for event_type in ("shipping.boxes_laid_out", "shipping.packed"):
            rows = self.session.execute(select(AuditEventRow.actor_id, AuditEventRow.actor_name).where(
                AuditEventRow.aggregate_id == shipment_id, AuditEventRow.event_type == event_type,
            ).order_by(AuditEventRow.occurred_at.desc(), AuditEventRow.id.desc()))
            found.extend((row[0], row[1]) for row in rows)
        return found
    def reserve_number(self, day: date) -> str:
        stamp = day.strftime("%Y%m%d"); key = f"shipment-{stamp}"
        row = self.session.scalar(select(ShippingSequenceRow).where(ShippingSequenceRow.name == key).with_for_update())
        if row is None:
            row = ShippingSequenceRow(name=key, value=0); self.session.add(row); self.session.flush()
        row.value += 1
        return f"ОТГ-{stamp}-{row.value:02d}"
    def document_sequence(self, project: str) -> int:
        key = "document:" + sha256(project.encode("utf-8")).hexdigest()[:48]
        row = self.session.scalar(select(ShippingSequenceRow).where(ShippingSequenceRow.name == key).with_for_update())
        if row is None:
            row = ShippingSequenceRow(name=key, value=0); self.session.add(row); self.session.flush()
        row.value += 1
        return row.value
    def add(self, shipment: Shipment) -> None:
        row = self.session.get(ShipmentRow, shipment.id)
        if row is None:
            row = ShipmentRow(id=shipment.id); self.session.add(row)
        else:
            check_read_version(self.session, row, shipment.version)
        for key in (
            "number", "version", "created_at", "customer", "receiver", "shipping_point",
            "contact", "phone", "carrier", "deadline", "upd_number", "upd_date", "upd_url",
            "pl_number", "dn_number", "track_number", "packed_at", "shipped_at", "manager", "note",
            "manager_id", "tk_note", "no_upd_approved_by", "no_upd_approved_at", "delivery_snapshot_at",
            "customer_id", *RECORD_FIELDS,
        ):
            setattr(row, key, getattr(shipment, key))
        row.status = shipment.status.value; row.terms = shipment.terms.value if shipment.terms else None
        row.upd_type = shipment.upd_type.value if shipment.upd_type else None
        row.inherited_fields = ",".join(sorted(shipment.inherited))
        note_written_version(self.session, row)
        existing = {line.id: line for line in self.session.scalars(select(ShipmentLineRow).where(ShipmentLineRow.shipment_id == shipment.id))}
        held = self._lots(list(existing))
        for position, line in enumerate(shipment.lines):
            stored = existing.pop(line.id, None)
            if stored is None:
                stored = ShipmentLineRow(id=line.id, shipment_id=shipment.id); self.session.add(stored)
            picked_before = Decimal(stored.picked) if stored.picked is not None else None
            stored.position = position
            for key in ("finished_good_id", "project", "item_index", "article", "name", "requested", "picked", "unit", "grn"):
                setattr(stored, key, getattr(line, key))
            if line.lots != held.get(line.id, ()) or picked_before != line.picked:
                self._write_lots(line)
        boxes = {box.place: box for box in self.session.scalars(select(ShipmentBoxRow).where(ShipmentBoxRow.shipment_id == shipment.id))}
        for box in shipment.boxes:
            stored_box = boxes.pop(box.place, None)
            if stored_box is None:
                stored_box = ShipmentBoxRow(shipment_id=shipment.id, place=box.place); self.session.add(stored_box)
            stored_box.kind = box.kind; stored_box.dims = box.dims; stored_box.net = box.net
            stored_box.gross = box.gross; stored_box.seal = box.seal
            stored_box.composition = composition_text(box)
        for stale in boxes.values():
            self.session.delete(stale)
    def _write_lots(self, line: ShipmentLine) -> None:
        """Партии строки заново, когда они или набранное изменились: Σ штук партий должна равняться набранному."""
        if sum((lot.quantity for lot in line.lots), Decimal("0")) != line.picked:
            raise ShippingValidationError(
                f"{line.item_index}: партии ГРН ({', '.join(line.grns) or 'нет'}) не сходятся с набранным"
            )
        self.session.flush()
        self.session.execute(delete(ShipmentLineLotRow).where(ShipmentLineLotRow.line_id == line.id))
        for position, lot in enumerate(line.lots):
            self.session.add(ShipmentLineLotRow(
                id=uuid4(), line_id=line.id, act_id=lot.act_id, position=position, grn=lot.grn, quantity=lot.quantity,
                transfer_id=lot.transfer_id,
            ))


# ── Исправление позиции (0272): строки как лежат в базе ─────────────────────────────────────────────────────────


def _stored(value):
    """Значение колонки для снимка (JSON): число — текстом без хвостовых нулей, дата и время — ISO, id — текстом."""
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value) if isinstance(value, UUID) else value


def _loaded(column, value):
    """Обратно из снимка — в тип колонки."""
    if value is None:
        return None
    if isinstance(column.type, Numeric):
        return Decimal(value)
    if isinstance(column.type, DateTime):
        return datetime.fromisoformat(value)
    if isinstance(column.type, Date):
        return date.fromisoformat(value)
    return UUID(value) if isinstance(column.type, Uuid) else value


def stored_row(row) -> dict:
    """Строка таблицы целиком, как её хранит снимок исправления."""
    return {column.name: _stored(getattr(row, column.name)) for column in row.__table__.columns}


def restore_row(row, values: dict) -> None:
    """Вернуть строке значения снимка; одинаковые не трогаются (UPDATE без изменений не пишется)."""
    for column in row.__table__.columns:
        if column.name in values and _stored(getattr(row, column.name)) != values[column.name]:
            setattr(row, column.name, _loaded(column, values[column.name]))


class SqlAlchemyItemCorrectionRepository:
    """Исправления позиции (0272) и строки отправок, которые они меняют. Правила — `item_correction`, команда и сверка —
    `workflows/goods_item_correction.py`."""

    def __init__(self, session: Session):
        self.session = session

    def get(self, correction_id: UUID, *, lock: bool = False) -> FinishedGoodsItemCorrectionRow | None:
        query = select(FinishedGoodsItemCorrectionRow).where(FinishedGoodsItemCorrectionRow.id == correction_id)
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        return self.session.scalar(query)

    def shipment_ids(self, correction_id: UUID) -> list[UUID]:
        row = FinishedGoodsItemCorrectionShipmentRow
        return list(self.session.scalars(select(row.shipment_id).where(row.correction_id == correction_id)
                                         .order_by(row.shipment_id)))

    def _notes(self, condition) -> list[tuple[FinishedGoodsItemCorrectionRow, CorrectionNote, UUID | None, Decimal | None]]:
        head, part = FinishedGoodsItemCorrectionRow, FinishedGoodsItemCorrectionShipmentRow
        source, target = aliased(FinishedGoodRow), aliased(FinishedGoodRow)
        old_act, new_act = aliased(FinishedGoodsActRow), aliased(FinishedGoodsActRow)
        found = []
        for row, from_item, unit, to_item, from_grn, to_grn, shipment_id, quantity in self.session.execute(select(
            head, source.item_index, source.unit, target.item_index, old_act.grn, new_act.grn, part.shipment_id, part.quantity,
        ).join(source, source.id == head.from_good_id).join(target, target.id == head.to_good_id)
          .join(old_act, old_act.id == head.from_act_id).join(new_act, new_act.id == head.to_act_id)
          .outerjoin(part, part.correction_id == head.id).where(condition).order_by(head.created_at, head.id)):
            found.append((row, CorrectionNote(
                id=row.id, version=row.version, from_item=from_item, to_item=to_item, from_grn=from_grn, to_grn=to_grn,
                quantity=Decimal(quantity if quantity is not None else row.quantity), total=Decimal(row.quantity), unit=unit,
                reason=row.reason, actor=row.actor, created_at=row.created_at, undone_at=row.undone_at,
                undone_by=row.undone_by or "", undo_reason=row.undo_reason or "",
            ), shipment_id, quantity))
        return found

    def notes_of_shipments(self, shipment_ids) -> dict[UUID, tuple[CorrectionNote, ...]]:
        """Исправления каждой отправки, старые первыми, со штуками именно этой отправки — одним запросом на список."""
        ids = list(shipment_ids)
        if not ids:
            return {}
        found: dict[UUID, list[CorrectionNote]] = {}
        for _row, note, shipment_id, _quantity in self._notes(FinishedGoodsItemCorrectionShipmentRow.shipment_id.in_(ids)):
            found.setdefault(shipment_id, []).append(note)
        return {shipment_id: tuple(notes) for shipment_id, notes in found.items()}

    def notes_of_acts(self, act_ids) -> dict[UUID, tuple[CorrectionNote, ...]]:
        """Исправления, которые взяли штуки из акта или создали его: у старого акта — куда ушли, у нового — откуда."""
        ids = set(act_ids)
        if not ids:
            return {}
        head = FinishedGoodsItemCorrectionRow
        found: dict[UUID, dict[UUID, CorrectionNote]] = {}
        for row, note, _shipment, _quantity in self._notes(or_(head.from_act_id.in_(list(ids)), head.to_act_id.in_(list(ids)))):
            for act_id in {row.from_act_id, row.to_act_id} & ids:
                found.setdefault(act_id, {})[row.id] = replace(note, quantity=note.total)
        return {act_id: tuple(notes.values()) for act_id, notes in found.items()}

    def add(self, row: FinishedGoodsItemCorrectionRow, shares: Sequence[tuple[UUID, Decimal]]) -> None:
        self.session.add(row)
        self.session.flush()  # SQLite проверяет ключ сразу: сначала исправление, потом его отправки
        for shipment_id, quantity in shares:
            self.session.add(FinishedGoodsItemCorrectionShipmentRow(
                correction_id=row.id, shipment_id=shipment_id, quantity=quantity))
        self.session.flush()

    def good_state(self, good_id: UUID) -> dict:
        """Строка КБ целиком, как её отдаёт база, — `before` / `after` снимка."""
        self.session.flush()
        row = self.session.get(FinishedGoodRow, good_id)
        self.session.refresh(row)
        return stored_row(row)

    @staticmethod
    def good_of(state: dict) -> FinishedGood:
        """КБ из снимка: поля, которые отмена сверяет с нынешними."""
        return _good(FinishedGoodRow(**{
            column.name: _loaded(column, state.get(column.name)) for column in FinishedGoodRow.__table__.columns}))

    def limit_state(self, project_key: str, item_index: str) -> dict | None:
        """Строка лимита упаковки КБ (0169) как есть; None — её нет."""
        self.session.flush()
        row = self.session.get(PackPermissionRow, (project_key, item_index))
        if row is None:
            return None
        self.session.refresh(row)
        return stored_row(row)

    def restore_limit(self, state: dict) -> None:
        """Прежний лимит с тем, кто и когда его ставил; версия растёт."""
        row = self.session.get(PackPermissionRow, (state["project_key"], state["item_index"]))
        restore_row(row, {key: value for key, value in state.items() if key != "version"})
        row.version = row.version + 1
        self.session.flush()

    def _with_merged(self, shipment_id: UUID) -> list[UUID]:
        """Отправка и все, что с ней объединили (и с ними — раньше): события исправлений остались у тех отправок."""
        found = [shipment_id]
        for current in found:  # список растёт, пока находятся объединённые
            for details in self.session.scalars(select(AuditEventRow.details).where(
                    AuditEventRow.aggregate_id == current, AuditEventRow.event_type == "shipping.merged_in")):
                merged = UUID(details["from_id"]) if isinstance(details, dict) and details.get("from_id") else None
                if merged is not None and merged not in found:
                    found.append(merged)
        return found

    def raised_with_acts(self, shipment_id: UUID, project_key: str, item_index: str) -> dict[str, tuple[Decimal, Decimal]]:
        """ГРН акта, который эта КБ получила исправлением, → (сколько поднятого отправкой пришло со штуками этого акта и ещё
        при них; сколько из этого записано на лимит самой КБ). У КБ без строки лимита второе — ноль, но штуки помнят, с чем
        пришли (`raised_with`). Из событий исправлений этой отправки и объединённых с ней."""
        events = [details for details in self.session.scalars(select(AuditEventRow.details).where(
            AuditEventRow.aggregate_id.in_(self._with_merged(shipment_id)),
            AuditEventRow.event_type.in_((SHIPMENT_CORRECTED, SHIPMENT_CORRECTION_UNDONE)),
        )) if isinstance(details, dict)]
        found = {details["to_grn"]: (Decimal("0"), Decimal("0")) for details in events if details.get("to") == item_index}
        for details in events:
            arrived = details.get("to") == item_index
            grn = details.get("to_grn") if arrived else details.get("from_grn")
            if grn not in found or (not arrived and details.get("from") != item_index):
                continue
            moved = Decimal(details.get("raised_with") or 0)
            written = sum((Decimal(amount) for project, item, amount in details.get("pack_raised") or []
                           if project == project_key and item == item_index), Decimal("0"))
            found[grn] = (found[grn][0] + (moved if arrived else -moved), found[grn][1] + written)
        return found

    def lock_shipments(self, shipment_ids) -> None:
        """Строки отправок под блокировкой записи до конца транзакции (по порядку id), перечитанные из базы. До замка
        отправку читали, только чтобы узнать, что запирать: сверяется версия, прочитанная под замком, — по ней и решают."""
        for row in self.session.scalars(select(ShipmentRow).where(ShipmentRow.id.in_(list(shipment_ids))).order_by(ShipmentRow.id)
                                        .with_for_update().execution_options(populate_existing=True)).all():
            note_written_version(self.session, row)

    def _lines(self, shipment_id: UUID, good_ids) -> list[ShipmentLineRow]:
        return list(self.session.scalars(select(ShipmentLineRow).where(
            ShipmentLineRow.shipment_id == shipment_id, ShipmentLineRow.finished_good_id.in_(list(good_ids)),
        ).order_by(ShipmentLineRow.id)))

    def _line_lots(self, line_ids) -> list[ShipmentLineLotRow]:
        return list(self.session.scalars(select(ShipmentLineLotRow).where(
            ShipmentLineLotRow.line_id.in_(list(line_ids))).order_by(ShipmentLineLotRow.id)))

    def _boxes(self, shipment_id: UUID) -> list[ShipmentBoxRow]:
        return list(self.session.scalars(select(ShipmentBoxRow).where(
            ShipmentBoxRow.shipment_id == shipment_id).order_by(ShipmentBoxRow.place)))

    def shipment_state(self, shipment_id: UUID, good_ids) -> dict:
        """Строки двух КБ отправки, их партии ГРН и состав мест — как лежат в базе: `before` / `after` снимка."""
        self.session.flush()
        lines = self._lines(shipment_id, good_ids)
        return {
            "lines": [stored_row(line) for line in lines],
            "lots": [stored_row(lot) for lot in self._line_lots([line.id for line in lines])],
            "boxes": [[box.place, box.composition] for box in self._boxes(shipment_id)],
        }

    def write_shipment(self, before: Shipment, after: Shipment, good_ids, lot_seed: UUID) -> None:
        """Строки двух КБ, их партии и состав коробов из `before` в `after`; остальные строки отправки не трогаются.
        Прежние партии остаются теми же записями (id), меняется только число; версия отправки — сверка и +1."""
        row = self.session.get(ShipmentRow, before.id)
        check_read_version(self.session, row, after.version)
        if after.version != row.version + 1:
            raise StockVersionConflict(f"shipments {before.id}: сейчас версия {row.version}, записывается {after.version}")
        row.version = after.version
        note_written_version(self.session, row)
        stored = {line.id: line for line in self._lines(before.id, good_ids)}
        lots = {line_id: [] for line_id in stored}
        for lot in self._line_lots(stored):
            lots[lot.line_id].append(lot)
        wanted = {line.id: line for line in after.lines if line.finished_good_id in set(good_ids)}
        gone = [stored[line_id] for line_id in stored if line_id not in wanted]
        for line in gone:
            for lot in lots[line.id]:
                self.session.delete(lot)
        self.session.flush()
        for line in gone:
            self.session.delete(line)
        self.session.flush()
        last = self.session.scalar(select(func.max(ShipmentLineRow.position)).where(ShipmentLineRow.shipment_id == before.id))
        for line in wanted.values():
            held = stored.get(line.id)
            if held is None:
                held = ShipmentLineRow(
                    id=line.id, shipment_id=before.id, finished_good_id=line.finished_good_id, project=line.project,
                    item_index=line.item_index, article=line.article, name=line.name, unit=line.unit,
                    position=gone[0].position if gone else (last if last is not None else -1) + 1,
                    requested=line.requested, picked=line.picked, grn=line.grn)
                self.session.add(held)
                self.session.flush()
            else:
                held.requested, held.picked, held.grn = line.requested, line.picked, line.grn
            self._write_line_lots(line, lots.get(line.id, []), lot_seed)
        written = {box.place: box for box in self._boxes(before.id)}
        previous = {box.place: box for box in before.boxes}
        for box in after.boxes:
            if box != previous.get(box.place):
                written[box.place].composition = composition_text(box)
        self.session.flush()

    def _write_line_lots(self, line: ShipmentLine, stored: list[ShipmentLineLotRow], seed: UUID) -> None:
        if sum((lot.quantity for lot in line.lots), Decimal("0")) != line.picked:
            raise ShippingValidationError(f"{line.item_index}: партии ГРН не сходятся с набранным")
        wanted = {lot.grn: lot for lot in line.lots}
        for lot in [lot for lot in stored if lot.grn not in wanted]:
            self.session.delete(lot)
        self.session.flush()
        held = {lot.grn: lot for lot in stored if lot.grn in wanted}
        position = max((lot.position for lot in held.values()), default=-1)
        for lot in line.lots:
            row = held.get(lot.grn)
            if row is not None:
                row.quantity = lot.quantity
                continue
            position += 1
            self.session.add(ShipmentLineLotRow(
                id=uuid5(seed, f"lot:{line.id}:{lot.grn}"), line_id=line.id, act_id=lot.act_id, position=position,
                grn=lot.grn, quantity=lot.quantity, transfer_id=lot.transfer_id))
        self.session.flush()

    def restore_shipment(self, shipment_id: UUID, good_ids, state: dict) -> None:
        """Прежние строки, партии и состав коробов из снимка — теми же записями (id); версия отправки растёт на 1."""
        lines = {str(line.id): line for line in self._lines(shipment_id, good_ids)}
        lots = {str(lot.id): lot for lot in self._line_lots([line.id for line in lines.values()])}
        kept_lines = {item["id"] for item in state["lines"]}
        kept_lots = {item["id"] for item in state["lots"]}
        for lot_id, lot in lots.items():
            if lot_id not in kept_lots:
                self.session.delete(lot)
        self.session.flush()
        for line_id, line in lines.items():
            if line_id not in kept_lines:
                self.session.delete(line)
        self.session.flush()
        for table, current, wanted in ((ShipmentLineRow, lines, state["lines"]), (ShipmentLineLotRow, lots, state["lots"])):
            for values in wanted:
                row = current.get(values["id"])
                if row is None:
                    row = table(**{column.name: _loaded(column, values[column.name]) for column in table.__table__.columns})
                    self.session.add(row)
                else:
                    restore_row(row, values)
            self.session.flush()
        texts = dict((int(place), composition) for place, composition in state["boxes"])
        for box in self._boxes(shipment_id):
            if box.place in texts and box.composition != texts[box.place]:
                box.composition = texts[box.place]
        row = self.session.get(ShipmentRow, shipment_id)
        row.version = row.version + 1
        note_written_version(self.session, row)
        self.session.flush()


class PackPermissionRow(Base):
    __tablename__ = "shipping_pack_permissions"
    __table_args__ = (
        CheckConstraint("quantity >= 0", name="ck_shipping_pack_permissions_quantity"),
        CheckConstraint("version >= 1", name="ck_shipping_pack_permissions_version"),
        CheckConstraint("project_key <> '' AND item_index <> ''", name="ck_shipping_pack_permissions_key"),
    )
    project_key: Mapped[str] = mapped_column(String(255), primary_key=True)
    item_index: Mapped[str] = mapped_column(String(255), primary_key=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_by: Mapped[str] = mapped_column(String(255), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}


class SqlAlchemyPackPermissionRepository:
    def __init__(self, session: Session):
        self.session = session

    def get(self, project: str, item_index: str) -> PackPermission | None:
        row = self.session.get(PackPermissionRow, (normalize_project_number(project), item_index))
        return self._domain(row) if row else None

    def for_project(self, project: str) -> list[PackPermission]:
        rows = self.session.scalars(select(PackPermissionRow).where(
            PackPermissionRow.project_key == normalize_project_number(project),
        ).order_by(PackPermissionRow.item_index))
        return [self._domain(row) for row in rows]

    @staticmethod
    def _domain(row: PackPermissionRow) -> PackPermission:
        return PackPermission(row.project_key, row.item_index, row.quantity, row.version, row.updated_by, row.updated_at)

    def add(self, permission: PackPermission) -> None:
        key = (normalize_project_number(permission.project), permission.item_index)
        row = self.session.get(PackPermissionRow, key)
        if row is None:
            row = PackPermissionRow(project_key=key[0], item_index=key[1])
            self.session.add(row)
        for field in ("quantity", "version", "updated_by", "updated_at"):
            setattr(row, field, getattr(permission, field))


class ItemAddresseeRow(Base):
    __tablename__ = "shipping_item_addressees"
    __table_args__ = (
        CheckConstraint("version >= 1", name="ck_shipping_item_addressees_version"), *_mark_checks("shipping_item_addressees"),
        CheckConstraint("project_key <> '' AND item_index <> ''", name="ck_shipping_item_addressees_key"),
    )
    project_key: Mapped[str] = mapped_column(String(255), primary_key=True)
    item_index: Mapped[str] = mapped_column(String(255), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    receiver: Mapped[str] = mapped_column(String(512), nullable=False)
    shipping_point: Mapped[str] = mapped_column(Text(), nullable=False)
    contact: Mapped[str] = mapped_column(String(255), nullable=False)
    phone: Mapped[str] = mapped_column(String(128), nullable=False)
    terms: Mapped[str | None] = mapped_column(String(32), nullable=True)
    carrier: Mapped[str] = mapped_column(String(255), nullable=False)
    upd_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    override_fields: Mapped[str] = mapped_column(String(255), nullable=False)
    updated_by: Mapped[str] = mapped_column(String(255), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    address_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), _directory_key("shipping_item_addressees", "address_id"), nullable=True, index=True)
    contact_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), _directory_key("shipping_item_addressees", "contact_id"), nullable=True, index=True)
    address_value_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), _directory_key("shipping_item_addressees", "address_value_id"), nullable=True, index=True)
    contact_value_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), _directory_key("shipping_item_addressees", "contact_value_id"), nullable=True, index=True)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}


class SqlAlchemyItemAddresseeRepository:
    def __init__(self, session: Session):
        self.session = session

    @staticmethod
    def _domain(row: ItemAddresseeRow) -> ItemAddressee:
        return ItemAddressee(
            project=row.project_key, item_index=row.item_index, version=row.version,
            **{key: getattr(row, key) for key in ADDRESSEE_CARD_FIELDS if key not in {"terms", "upd_type"}},
            terms=DeliveryTerms(row.terms) if row.terms else None, upd_type=UpdType(row.upd_type) if row.upd_type else None,
            overridden=frozenset(filter(None, row.override_fields.split(","))),
            updated_by=row.updated_by, updated_at=row.updated_at,
            **{key: getattr(row, key) for key in RECORD_FIELDS},
        )

    def get(self, project: str, item_index: str) -> ItemAddressee | None:
        row = self.session.get(ItemAddresseeRow, (normalize_project_number(project), item_index))
        return self._domain(row) if row else None

    def for_project(self, project: str) -> list[ItemAddressee]:
        return [self._domain(row) for row in self.session.scalars(select(ItemAddresseeRow).where(
            ItemAddresseeRow.project_key == normalize_project_number(project),
        ).order_by(ItemAddresseeRow.item_index))]

    def add(self, item: ItemAddressee) -> None:
        key = (normalize_project_number(item.project), item.item_index)
        row = self.session.get(ItemAddresseeRow, key)
        if row is None:
            row = ItemAddresseeRow(project_key=key[0], item_index=key[1])
            self.session.add(row)
        for field in (*ADDRESSEE_CARD_FIELDS, *RECORD_FIELDS, "version", "updated_by", "updated_at"):
            value = getattr(item, field)
            setattr(row, field, value.value if isinstance(value, (DeliveryTerms, UpdType)) else value)
        row.override_fields = ",".join(sorted(item.overridden))


class SqlAlchemyProjectAddresseeRepository:
    def __init__(self, session: Session): self.session = session
    def _domain(self, row: ProjectAddresseeRow) -> ProjectAddressee:
        return ProjectAddressee(
            project=row.project, version=row.version, receiver=row.receiver,
            shipping_point=row.shipping_point, contact=row.contact, phone=row.phone,
            terms=DeliveryTerms(row.terms) if row.terms else None, carrier=row.carrier,
            upd_type=UpdType(row.upd_type) if row.upd_type else None,
            updated_by=row.updated_by, updated_at=row.updated_at,
            **{key: getattr(row, key) or "" for key in ADDRESSEE_REQUISITE_FIELDS},
            plan_date=row.plan_date, note=row.note or "", upd_url=row.upd_url or "",
            upd_number=row.upd_number or "", upd_date=row.upd_date,
            pack_decided_by=row.pack_decided_by or "", pack_decided_at=row.pack_decided_at,
            **{key: getattr(row, key) for key in RECORD_FIELDS},
        )
    def get(self, project: str) -> ProjectAddressee | None:
        project_key = normalize_project_number(project)
        matches = [name for name in self.session.scalars(select(ProjectAddresseeRow.project))
                   if normalize_project_number(name) == project_key]
        if len(matches) > 1:
            raise ShippingValidationError(f"У проекта {project} несколько адресных карточек: требуется сверка адресата")
        row = self.session.get(ProjectAddresseeRow, matches[0]) if matches else None
        return self._domain(row) if row is not None else None
    def list(self, projects: Sequence[str] | None = None) -> list[ProjectAddressee]:
        if projects is not None and not projects:
            return []
        query = select(ProjectAddresseeRow).order_by(ProjectAddresseeRow.project)
        if projects is not None:
            keys = {normalize_project_number(project) for project in projects}
            names = [name for name in self.session.scalars(select(ProjectAddresseeRow.project))
                     if normalize_project_number(name) in keys]
            if len({normalize_project_number(name) for name in names}) != len(names):
                raise ShippingValidationError("У проекта несколько адресных карточек: требуется сверка адресата")
            query = query.where(ProjectAddresseeRow.project.in_(names))
        return [self._domain(row) for row in self.session.scalars(query)]
    def add(self, addressee: ProjectAddressee) -> None:
        row = self.session.get(ProjectAddresseeRow, addressee.project)
        if row is None:
            row = ProjectAddresseeRow(project=addressee.project); self.session.add(row)
        for key in (
            "version", "receiver", "shipping_point", "contact", "phone", "carrier", "updated_by", "updated_at",
            *ADDRESSEE_REQUISITE_FIELDS, *ADDRESSEE_PLAN_FIELDS, *RECORD_FIELDS, "pack_decided_by", "pack_decided_at",
        ):
            setattr(row, key, getattr(addressee, key))
        row.pack_decided = addressee.pack_decided
        row.terms = addressee.terms.value if addressee.terms else None
        row.upd_type = addressee.upd_type.value if addressee.upd_type else None


OPEN_SHIPMENTS = (ShipmentStatus.NEW.value, ShipmentStatus.ASSEMBLED.value, ShipmentStatus.PACKED.value)


@dataclass(frozen=True)
class DeliveryText:
    """Текст доставки, который ещё в работе: карточка проекта, своя доставка КБ или неотгруженная отправка."""

    place: str  # card | item | shipment
    project: str  # проект карточки, ключ проекта у КБ, проект первой строки отправки
    projects: tuple[str, ...]  # что запирать перед записью
    customer: str  # название заказчика отправки; пусто — взять у проекта
    item_index: str
    shipment_id: UUID | None
    shipping_point: str
    contact: str
    phone: str
    address_id: UUID | None
    contact_id: UUID | None
    pickup: bool
    marked: frozenset[str] = frozenset()  # какие ссылки поставил разбор накопленного, а не человек (`*_value_id`)
    on_paper: bool = False  # отправка упакована, с выданным документом или треком: разбор её не трогает


class SqlAlchemyDirectoryReferences:
    """Где в карточках, доставке КБ и отправках стоит текст и записи справочника заказчиков."""

    def __init__(self, session: Session): self.session = session

    def _finished(self) -> set[str]:
        """Проекты, у которых уехало всё заказанное: их карточка больше не в работе. КБ без заказа (0) ничего не ждёт."""
        waiting: dict[str, bool] = {}
        for project, ordered, sent in self.session.execute(select(
                FinishedGoodRow.project, FinishedGoodRow.ordered, FinishedGoodRow.sent).where(FinishedGoodRow.ordered > 0)):
            key = normalize_project_number(project)
            waiting[key] = waiting.get(key, False) or sent < ordered
        return {key for key, waits in waiting.items() if not waits}

    def in_work(self) -> list[DeliveryText]:
        finished = self._finished()
        return [text for text in self._texts() if text.place == "shipment" or normalize_project_number(text.project) not in finished]

    def holding(self, column: str, value: UUID) -> list[DeliveryText]:
        """Все тексты с этой ссылкой (или отметкой разбора), карточки завершённых проектов тоже, — кроме уехавших отправок."""
        return self._texts(lambda row_class: getattr(row_class, column) == value)

    def everywhere(self) -> list[DeliveryText]:
        """Все карточки и доставка КБ, у завершённых проектов тоже, и все отправки, которые ещё не уехали."""
        return self._texts()

    def _texts(self, where=None) -> list[DeliveryText]:
        def rows(row_class, *order, **_):
            query = select(row_class).order_by(*order)
            return list(self.session.scalars(query if where is None else query.where(where(row_class))))

        cards = {normalize_project_number(project): terms for project, terms in self.session.execute(
            select(ProjectAddresseeRow.project, ProjectAddresseeRow.terms))}
        found = [self._text("card", row, row.project, (row.project,)) for row in rows(ProjectAddresseeRow, ProjectAddresseeRow.project)]
        for row in rows(ItemAddresseeRow, ItemAddresseeRow.project_key, ItemAddresseeRow.item_index):
            own = "terms" in (row.override_fields or "").split(",")
            found.append(self._text("item", row, row.project_key, (row.project_key,), item_index=row.item_index,
                                    terms=row.terms if own else cards.get(row.project_key)))
        shipments = [row for row in rows(ShipmentRow, ShipmentRow.created_at, ShipmentRow.id) if row.status in OPEN_SHIPMENTS]
        projects: dict[UUID, list[str]] = {}
        for shipment_id, project in self.session.execute(select(ShipmentLineRow.shipment_id, ShipmentLineRow.project).where(
                ShipmentLineRow.shipment_id.in_([row.id for row in shipments])).order_by(ShipmentLineRow.position)):
            projects.setdefault(shipment_id, []).append(project)
        return found + [self._text("shipment", row, projects[row.id][0], tuple(dict.fromkeys(projects[row.id])), customer=row.customer,
                                   shipment_id=row.id) for row in shipments if row.id in projects]

    @staticmethod
    def _text(place: str, row, project: str, projects: tuple[str, ...], *, customer: str = "", item_index: str = "",
              shipment_id: UUID | None = None, terms: str | None = None) -> DeliveryText:
        terms = terms or row.terms
        return DeliveryText(place=place, project=project, projects=projects, customer=customer, item_index=item_index,
                            shipment_id=shipment_id, shipping_point=row.shipping_point or "", contact=row.contact or "",
                            phone=row.phone or "", address_id=row.address_id, contact_id=row.contact_id,
                            pickup=is_pickup(DeliveryTerms(terms) if terms else None, row.carrier or ""),
                            marked=frozenset(column for column, mark in MARKS.items() if getattr(row, mark) is not None),
                            on_paper=place == "shipment" and (row.status == ShipmentStatus.PACKED.value or bool(
                                row.pl_number or row.dn_number or (row.track_number or "").strip())))

    def _row(self, text: DeliveryText):
        if text.place == "card":
            return self.session.get(ProjectAddresseeRow, text.project)
        if text.place == "item":
            return self.session.get(ItemAddresseeRow, (text.project, text.item_index))
        return self.session.get(ShipmentRow, text.shipment_id)

    def refer(self, text: DeliveryText, column: str, record_id: UUID, customer_id: UUID, value_id: UUID) -> bool:
        """Ссылка к тексту, который уже стоит, с отметкой, какое значение её поставило. Текст не меняется — и версия тоже:
        открытая у кого-то форма сохранится."""
        row = self._row(text)
        if text.place == "shipment":
            if row.customer_id not in (None, customer_id):
                return False
            row.customer_id = customer_id
        setattr(row, column, record_id)
        setattr(row, MARKS[column], value_id)
        self.session.flush()
        return True

    def release(self, text: DeliveryText, column: str) -> bool:
        """Снять ссылку вместе с её отметкой."""
        row = self._row(text)
        setattr(row, MARKS[column], None)
        setattr(row, column, None)
        if text.place == "shipment" and row.address_id is None and row.contact_id is None:
            row.customer_id = None
        self.session.flush()
        return True

    def used(self, column: str, record_id: UUID) -> bool:
        return any(self.session.scalar(select(func.count()).select_from(row_class).where(getattr(row_class, column) == record_id))
                   for row_class in (ProjectAddresseeRow, ItemAddresseeRow, ShipmentRow))


class ShippingFileRow(Base):
    """Файл УПД отправки (`shipUpdAttach_` клал его в папку Drive «Отгрузочные документы/УПД») или данных отправки
    проекта (0125: приложен заранее, отправки ещё нет — тогда `project`)."""

    __tablename__ = "shipping_files"
    __table_args__ = (CheckConstraint("shipment_id IS NOT NULL OR project <> ''", name="ck_shipping_files_owner"),)
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    shipment_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), ForeignKey("shipments.id", ondelete="CASCADE"), nullable=True, index=True)
    project: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    file_name: Mapped[str] = mapped_column(String(512), nullable=False)
    content_type: Mapped[str] = mapped_column(String(255), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    uploaded_by: Mapped[str] = mapped_column(String(255), nullable=False)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SqlAlchemyUpdFileRepository:
    def __init__(self, session: Session): self.session = session
    def add(self, stored: StoredFile, content: bytes) -> None:
        self.session.add(ShippingFileRow(
            id=stored.id, shipment_id=stored.shipment_id, project=stored.project, file_name=stored.file_name,
            content_type=stored.content_type, size=stored.size, content=content, uploaded_by=stored.uploaded_by,
            uploaded_at=stored.uploaded_at,
        ))
    def get(self, file_id: UUID) -> tuple[StoredFile, bytes] | None:
        row = self.session.get(ShippingFileRow, file_id)
        if row is None:
            return None
        return StoredFile(
            id=row.id, shipment_id=row.shipment_id, file_name=row.file_name, content_type=row.content_type,
            size=row.size, uploaded_by=row.uploaded_by, uploaded_at=row.uploaded_at, project=row.project or "",
        ), row.content
    def names(self, file_ids) -> dict[UUID, str]:
        """Имена файлов без содержимого — подпись ссылки «УПД: имя файла»."""
        ids = tuple(dict.fromkeys(file_ids))
        if not ids:
            return {}
        return dict(self.session.execute(select(ShippingFileRow.id, ShippingFileRow.file_name).where(ShippingFileRow.id.in_(ids))).all())


class SqlAlchemyShippingUnitOfWork:
    def packing_order(self, project: str) -> dict[str, Decimal]:
        from app.workflows.production_intake_packing import read_packing_order
        return read_packing_order(self, project)

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory; self.session: Session | None = None; self.committed = False
    def __enter__(self):
        self.committed = False; self.session = self.session_factory()
        self._locked_projects: set[str] = set()
        self.goods = SqlAlchemyFinishedGoodsRepository(self.session)
        self.shipments = SqlAlchemyShipmentRepository(self.session)
        self.addressees = SqlAlchemyProjectAddresseeRepository(self.session)
        self.item_addressees = SqlAlchemyItemAddresseeRepository(self.session)
        self.pack_permissions = SqlAlchemyPackPermissionRepository(self.session)
        self.corrections = SqlAlchemyItemCorrectionRepository(self.session)
        self.files = SqlAlchemyUpdFileRepository(self.session)
        self.customers = SqlAlchemyCustomerDirectory(self.session)
        self.references = SqlAlchemyDirectoryReferences(self.session)
        self.audit = SqlAlchemyAuditRepository(self.session)
        self.outbox = SqlAlchemyOutboxRepository(self.session)
        return self
    def lock_projects(self, projects: Sequence[str]) -> None:
        """Serialize order/cap edits and packing, including missing kitset and permission rows."""
        if self.session is None:
            raise RuntimeError("Unit of Work has not been entered")
        requested = {normalize_project_number(project) for project in projects}
        if requested <= self._locked_projects:
            return
        if self._locked_projects:
            raise RuntimeError("All packing projects must be locked together before writes")
        connection = self.session.connection()
        if connection.dialect.name == "sqlite":
            if not connection.connection.driver_connection.in_transaction:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
        elif connection.dialect.name == "postgresql":
            # Catalog writers use the run lock too; take all of them before permission/stock locks.
            for project in sorted(requested):
                lock_project_run(self.session, project)
            for project in sorted(requested):
                self.session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {
                    "key": lock_key("shipping-pack-permission", project),
                })
        # A caller may have read a shipment to discover its projects before obtaining the lock.
        self.session.expire_all()
        self._locked_projects.update(requested)
    def __exit__(self, exc_type, exc, traceback) -> None:
        if self.session is None: return
        if exc_type is not None or not self.committed: self.session.rollback()
        self.session.close()
    def commit(self) -> None:
        if self.session is None: raise RuntimeError("Unit of Work has not been entered")
        self.session.commit(); self.committed = True
