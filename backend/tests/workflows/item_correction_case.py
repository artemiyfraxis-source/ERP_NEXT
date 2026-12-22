"""Случай 22.12.2026 для тестов «Исправить позицию»: всё заводится командами самого приложения, числа и порядок — как были.

День 1: приняли КБ5 — 2 шт и КБ7 — 2 шт, обе упаковали в отправку (короб 1). День 2: ещё 58 шт приняли на КБ7 (ошибка:
это КБ5). День 3: 58 упаковали в ту же отправку, короба 5–8 (15 + 15 + 14 + 14) вперемешку с другими КБ. День 4: отправка
уехала и закрыта. Всего 16 строк и 16 коробов. Проект, заказчик и документы — выдуманные."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db_integrity import take_snapshot
from app.modules.production.domain import ProductionOperation, ProductionTask
from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
from app.modules.shipping.application import (
    LayOutCommand, MergeShipmentsCommand, PackPermissionChange, ProjectShipCommand, ProjectShipLine, SetPackPermissionsCommand,
    SetProjectAddresseeCommand, ShipmentCommand, UpdateDocumentsCommand, cancel_shipment, lay_out_shipment, mark_shipped,
    merge_shipments,    set_pack_permissions, set_project_addressee, ship_project, update_documents,
)
from app.modules.shipping.domain import AcceptanceAct, FinishedGood, Shipment, UpdType
from app.modules.shipping.infrastructure import (
    FinishedGoodMoveRow, FinishedGoodRow, FinishedGoodsActRow, FinishedGoodsItemCorrectionRow, PackPermissionRow, ShipmentBoxRow,
    ShipmentLineLotRow, ShipmentLineRow, ShipmentRow, SqlAlchemyShippingUnitOfWork,
)
from app.workflows.finished_goods import (
    AcceptBatchCommand, AcceptLine, SqlAlchemyFinishedGoodsFlowUnitOfWork, accept_batch,
)
from app.shared.project_number import normalize_project_number
from app.workflows.goods_item_correction import CorrectCommand, UndoCommand, correct, undo
from app.workflows.shipped_tasks import dispatch_next_goods_shipped_out
from tests.factories import Actor

PROJECT = "900К.2"
DAY = datetime(2026, 12, 14, 9, 0)
STOREKEEPER = Actor(name="Кладовщик", department="Склад")
HEAD = Actor(id=UUID("10000000-0000-0000-0000-000000000001"), name="Руководитель", department="ERP")
REASON = "приняли КБ5 как КБ7"
# Таблицы, строки которых исправление меняет, а отмена возвращает (версии строк при этом растут).
CHANGED_TABLES = (FinishedGoodRow, ShipmentRow, ShipmentLineRow, ShipmentLineLotRow, ShipmentBoxRow, PackPermissionRow)


@dataclass
class Shop:
    engine: object
    sessions: sessionmaker[Session]
    clock: datetime = DAY
    keys: int = 0

    def factory(self) -> SqlAlchemyShippingUnitOfWork:
        return SqlAlchemyShippingUnitOfWork(self.sessions)

    def flow(self) -> SqlAlchemyFinishedGoodsFlowUnitOfWork:
        return SqlAlchemyFinishedGoodsFlowUnitOfWork(self.sessions)

    def tick(self, **step) -> datetime:
        self.clock += timedelta(**(step or {"minutes": 1}))
        return self.clock

    def _key(self) -> str:
        self.keys += 1
        return f"case-{self.keys}"

    # ── Заведение ──
    def register(self, item: str, ordered, *, project: str = PROJECT, unit: str = "шт") -> FinishedGood:
        good = FinishedGood.create(project=project, item_index=item, customer="ООО «Пример»", article="",
                                   name=f"Жгут {item}", ordered=Decimal(ordered), unit=unit)
        with self.factory() as uow:
            uow.goods.add(good)
            uow.commit()
        return good

    def card(self, project: str = PROJECT) -> None:
        """Самовывоз по ЭДО: отправке хватает № УПД, трек и адрес не нужны."""
        with self.factory() as uow:
            card = uow.addressees.get(project)
        set_project_addressee(SetProjectAddresseeCommand(
            project=project, fields={"receiver": "ООО «Пример»", "phone": "+7 999 000-00-00", "terms": "САМОВЫВОЗ",
                                     "upd_type": "ЭДО"},
            expected_version=card.version if card else 0, actor=STOREKEEPER, now=self.tick()), self.factory())

    def accept(self, *lines: tuple[str, object], project: str = PROJECT) -> None:
        """Приёмка руками: заданий в ERP у КБ нет — «принято до тиража»."""
        now = self.tick()
        accept_batch(AcceptBatchCommand(
            idempotency_key=self._key(), received_at=now.date(), actor=STOREKEEPER, now=now,
            lines=tuple(AcceptLine(project, item, Decimal(quantity), confirm_beyond_tasks=True) for item, quantity in lines),
        ), self.flow)

    def allow(self, limits: dict[str, object], *, project: str = PROJECT) -> None:
        """Разрешение упаковать, которое дал человек, — не поднятое отправкой."""
        key = normalize_project_number(project)
        with self.factory() as uow:
            versions = {item: found.version if (found := uow.pack_permissions.get(key, item)) else 0 for item in limits}
        set_pack_permissions(SetPackPermissionsCommand(project, tuple(
            PackPermissionChange(item, Decimal(quantity), versions[item]) for item, quantity in limits.items()),
            STOREKEEPER, self.tick()), self.factory(), lambda _uow, _project: set(limits))

    def pack(self, *lines: tuple[str, object], into: Shipment | None = None, project: str = PROJECT) -> Shipment:
        with self.factory() as uow:
            card = uow.addressees.get(project)
            goods = {good.item_index: good for good in uow.goods.for_project(project)}
        return ship_project(ProjectShipCommand(
            idempotency_key=self._key(), project=project, addressee_version=card.version if card else 0, addressee_fields={},
            lines=tuple(ProjectShipLine(goods[item].id, goods[item].version, Decimal(quantity)) for item, quantity in lines),
            deadline=None, upd_number="", upd_date=None, upd_file=None, ship=False, as_manager=False, actor=STOREKEEPER,
            now=self.tick(), confirm_beyond_order=True, shipment_id=into.id if into else None,
            shipment_version=into.version if into else None), self.factory()).shipment

    def lay_out(self, shipment: Shipment, boxes: list[dict[str, object]]) -> Shipment:
        return lay_out_shipment(LayOutCommand(
            shipment_id=shipment.id, expected_version=shipment.version, actor=STOREKEEPER, now=self.tick(), tk_note="",
            boxes=tuple({"kind": "Короб", "dims": "40х30х20", "net": "5", "gross": "5,5", "seal": "", "items": [
                {"item_index": item, "quantity": str(quantity)} for item, quantity in box.items()]} for box in boxes),
        ), self.factory())

    def ship(self, shipment: Shipment, *, number: str = "481", close: bool = True) -> Shipment:
        """Уехала; с файлом УПД — сразу «Закрыта»."""
        ready = update_documents(UpdateDocumentsCommand(
            shipment_id=shipment.id, expected_version=shipment.version, actor=STOREKEEPER, now=self.tick(), upd_type=UpdType.EDO,
            upd_number=number, upd_date=self.clock.date(), upd_url="https://edo.example.test/upd" if close else "",
            track_number=""), self.factory())
        return mark_shipped(ShipmentCommand(ready.id, ready.version, STOREKEEPER, self.tick()), self.factory()).shipment

    def cancel(self, shipment: Shipment) -> None:
        current = self.shipment(shipment.id)
        cancel_shipment(ShipmentCommand(current.id, current.version, STOREKEEPER, self.tick()), self.factory())

    def merge(self, shipment: Shipment, into: Shipment) -> Shipment:
        """«Объединить с PL…»: `shipment` целиком переходит в `into`."""
        source, target = self.shipment(shipment.id), self.shipment(into.id)
        return merge_shipments(MergeShipmentsCommand(
            shipment_id=source.id, expected_version=source.version, actor=STOREKEEPER, now=self.tick(), into_id=target.id,
            into_version=target.version), self.factory())

    # ── Задания цеха ──
    def production(self) -> SqlAlchemyProductionUnitOfWork:
        return SqlAlchemyProductionUnitOfWork(self.sessions)

    def launch(self, item: str, number: str, quantity: int = 60, *, days_ago: int = 9) -> UUID:
        """«Запущено» задание на КБ, запущенное `days_ago` дней назад."""
        task = ProductionTask.create(
            number=number, source_idempotency_key=number, source_fingerprint=number, project=PROJECT, item=item, name="Жгут",
            quantity=quantity, fulfillment_request_id=None, deadline=None, launched_by="Мастер",
            created_at=self.clock - timedelta(days=days_ago), operations=(ProductionOperation(
                id=uuid4(), position=1, code="OP-01", stage="Сборка", description="", seconds_per_unit=Decimal(60),
                setup_seconds=Decimal(0), norm_seconds=60),))
        with self.production() as uow:
            uow.production.add(task)
            uow.commit()
        return task.id

    def task(self, task_id: UUID) -> ProductionTask:
        with self.production() as uow:
            return uow.production.get(task_id)

    def reopen(self, task_id: UUID) -> None:
        with self.production() as uow:
            uow.production.add(uow.production.get(task_id).reopen())
            uow.commit()

    def work_queue(self) -> None:
        """Обработчик очереди: «КБ уехала целиком» закрывает её задания."""
        while dispatch_next_goods_shipped_out(self.tick(), self.production):
            pass

    # ── Чтение ──
    def get(self, item: str, project: str = PROJECT) -> FinishedGood:
        with self.factory() as uow:
            return next(good for good in uow.goods.for_project(project) if good.item_index == item)

    def counters(self, item: str) -> tuple[int, int, int]:
        good = self.get(item)
        return int(good.accepted), int(good.shipped), int(good.sent)

    def acts(self, item: str) -> tuple[AcceptanceAct, ...]:
        good = self.get(item)
        with self.factory() as uow:
            return uow.goods.acts([good.id]).get(good.id, ())

    def shipment(self, shipment_id: UUID) -> Shipment:
        with self.factory() as uow:
            return uow.shipments.get(shipment_id)

    def limits(self) -> dict[str, Decimal]:
        with self.sessions() as session:
            return {row.item_index: Decimal(row.quantity) for row in session.scalars(select(PackPermissionRow))}

    def limit_rows(self, *items: str) -> dict[str, dict]:
        """Строки разрешений упаковки этих КБ целиком: сколько, кто и когда разрешил, версия."""
        with self.sessions() as session:
            return {row.item_index: {column.name: getattr(row, column.name) for column in PackPermissionRow.__table__.columns}
                    for row in session.scalars(select(PackPermissionRow)) if row.item_index in items}

    def lines(self, shipment_id: UUID, *items: str) -> dict[str, tuple[int, int, list[tuple[str, int]]]]:
        """КБ → (заказано, набрано, партии ГРН)."""
        return {line.item_index: (int(line.requested), int(line.picked), [(lot.grn, int(lot.quantity)) for lot in line.lots])
                for line in self.shipment(shipment_id).lines if not items or line.item_index in items}

    def boxes(self, shipment_id: UUID) -> dict[int, dict[str, int]]:
        return {box.place: {item.item_index: int(item.quantity) for item in box.items} for box in self.shipment(shipment_id).boxes}

    def rows(self) -> dict[str, list[dict]]:
        """Строки всех таблиц, которые исправление меняет, — целиком, кроме `version` (она только растёт)."""
        with self.sessions() as session:
            return {table.__tablename__: sorted(
                ({column.name: getattr(row, column.name) for column in table.__table__.columns if column.name != "version"}
                 for row in session.scalars(select(table))), key=repr) for table in CHANGED_TABLES}

    def counts(self) -> dict[str, int]:
        with self.sessions() as session:
            return {table.__tablename__: len(session.scalars(select(table)).all()) for table in (
                *CHANGED_TABLES, FinishedGoodMoveRow, FinishedGoodsActRow, FinishedGoodsItemCorrectionRow)}

    def broken(self) -> dict[str, int]:
        """Ненулевые счётчики целостности базы (`app.db_integrity`): пусто — всё сходится."""
        return {key: value for key, value in take_snapshot(self.engine)["counts"].items() if value}

    # ── Команда ──
    def command(self, grn: str, to: str, quantity, *, key: str = "", places=None, token: str = "",
                reason: str = REASON, actor=HEAD, project: str = PROJECT) -> CorrectCommand:
        return CorrectCommand(grn=grn, to_good_id=self.get(to, project).id, quantity=Decimal(quantity), reason=reason, actor=actor,
                              now=self.tick(hours=1), idempotency_key=key, places=places, token=token)

    def correct(self, grn: str, to: str, quantity, *, key: str = "fix-1", apply: bool = True, **options):
        return correct(self.command(grn, to, quantity, key=key, **options), self.sessions, apply=apply)

    def undo(self, correction, *, reason: str = "исправили не то", apply: bool = True, actor=HEAD):
        return undo(UndoCommand(correction.id, correction.version, reason, actor, self.tick(hours=1)), self.sessions, apply=apply)


OTHERS = tuple(f"КБ{number}" for number in (1, 2, 3, 4, 6, 8, 9, 10, 11, 12, 13, 14, 15, 16))


@dataclass(frozen=True)
class Case:
    shop: Shop
    shipment: Shipment
    # Акт ошибочной приёмки: 58 шт на КБ7.
    wrong: str


def real_case(engine, sessions, *, close: bool = True, ship: bool = True, ordered: int = 60) -> Case:
    shop = Shop(engine, sessions)
    for item in ("КБ5", "КБ7"):
        shop.register(item, ordered)
    for item in OTHERS:
        shop.register(item, 40)
    shop.card()
    # День 1: КБ5 и КБ7 по 2 шт и часть остальных — короба 1–4.
    first, second = OTHERS[:6], OTHERS[6:]
    shop.accept(("КБ5", 2), ("КБ7", 2), *((item, 10) for item in first))
    shipment = shop.pack(("КБ5", 2), ("КБ7", 2), *((item, 10) for item in first))
    # День 2: ошибка — 58 шт КБ5 приняли на КБ7.
    shop.tick(days=1)
    shop.accept(("КБ7", 58))
    wrong = shop.acts("КБ7")[-1].grn
    # День 3: они же — в короба 5–8 вперемешку с другими КБ.
    shop.tick(days=1)
    shop.accept(*((item, 10) for item in second))
    shipment = shop.pack(("КБ7", 58), *((item, 10) for item in second), into=shipment)
    shipment = shop.lay_out(shipment, [
        {"КБ5": 2, "КБ7": 2}, {"КБ1": 10, "КБ2": 10}, {"КБ3": 10, "КБ4": 10}, {"КБ6": 10, "КБ8": 10},
        {"КБ9": 5, "КБ7": 15}, {"КБ7": 15, "КБ9": 5}, {"КБ10": 4, "КБ7": 14}, {"КБ7": 14, "КБ10": 6},
        *({item: 5} for item in ("КБ11", "КБ11", "КБ12", "КБ12", "КБ13", "КБ13")), {"КБ14": 10}, {"КБ15": 10, "КБ16": 10}])
    # День 4: уехала и закрыта.
    shop.tick(days=1)
    if ship:
        shipment = shop.ship(shipment, close=close)
    return Case(shop, shipment, wrong)


def day(value: datetime) -> date:
    return value.date()
