"""Справочник заказчиков в самой базе (0279), на SQLite и на PostgreSQL: каждый CHECK / UNIQUE / FK отказывает плохой строке
именем ограничения, и две операции сразу — за одно название и за «основной» — не оставляют двух.

PostgreSQL — своя схема в loopback-базе erp_stock_test (CI, migrations-pg), ключи проверяются при COMMIT, как на сервере;
без ERP_TEST_POSTGRES_URL эта половина пропускается."""

from __future__ import annotations

import os
import threading
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event, func, insert, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.attributes import set_committed_value
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

import app.main  # noqa: F401 — вся схема
from app.modules.shipping.api import _run
from app.modules.shipping.application import (
    EditHeadCommand, ItemAddresseeChange, QueueProjectCommand, SetProjectAddresseeCommand, SetTkNoteCommand, ShipmentCommand,
    UpdateDocumentsCommand, edit_shipment_head, pack_shipment, queue_project, set_item_addressees, set_project_addressee, set_tk_note,
    update_documents,
)
from app.modules.shipping.customers_api import HISTORY_EVENTS
from app.modules.shipping.customers_application import (
    ADDRESS, CONTACT, By, Decision, add_record, archive_customer, archive_record, claim_customer_name, create_customer, create_from_name,
    dismiss_name, edit_customer, edit_record, loose_and_dismissed, names_without_customer, release_customer_name, reopen_name, return_value,
    set_main_record, sort_value, sort_values,
)
from app.modules.shipping.customers_infrastructure import (
    CustomerAddressRow, CustomerContactRow, CustomerNameRow, CustomerProjectRow, CustomerRow, CustomerUseRow, DismissedNameRow,
    SqlAlchemyCustomerDirectory,
)
from app.modules.shipping.customers_merge import merge_customers, merge_question
from app.modules.shipping.domain import ProjectAssembly
from app.modules.shipping.infrastructure import (
    FinishedGoodRow, ItemAddresseeRow, ProjectAddresseeRow, ShipmentBoxRow, ShipmentLineLotRow, ShipmentLineRow, ShipmentRow,
    ShippingSequenceRow, SqlAlchemyShippingUnitOfWork,
)
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow, Base, OutboxMessageRow

NOW = datetime(2026, 12, 25, 10, 0)
BY = By(Actor(id=UUID(int=1), name="Менеджер", department="Продажи"), NOW)
INN = "7700000016"
# Как `migrations/env.py` после каждого обновления сервера: внешние ключи проверяются при COMMIT.
_DEFER = """
    SELECT format('ALTER TABLE %I.%I ALTER CONSTRAINT %I DEFERRABLE INITIALLY DEFERRED', n.nspname, t.relname, c.conname)
    FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace
    WHERE c.contype = 'f' AND n.nspname = current_schema()
"""


def _create_tables(engine) -> None:
    """Только таблицы справочника, те, что с ним работают, и их родители: вся схема на каждый тест — минуты."""
    needed, queue = set(), [row_class.__table__ for row_class in (
        CustomerRow, CustomerNameRow, CustomerAddressRow, CustomerContactRow, CustomerUseRow, CustomerProjectRow, DismissedNameRow, FinishedGoodRow,
        ShipmentRow, ShipmentLineRow, ShipmentLineLotRow, ShipmentBoxRow, ProjectAddresseeRow, ItemAddresseeRow, AuditEventRow,
        OutboxMessageRow, ShippingSequenceRow)]
    while queue:
        table = queue.pop()
        if table not in needed:
            needed.add(table)
            queue += [key.column.table for key in table.foreign_keys]
    Base.metadata.create_all(engine, tables=list(needed))


@pytest.fixture(params=["sqlite", "postgresql"])
def engine(request, tmp_path):
    if request.param == "sqlite":
        engine = create_engine(f"sqlite+pysqlite:///{(tmp_path / 'erp.db').as_posix()}", poolclass=NullPool, connect_args={"timeout": 20})
        event.listen(engine, "connect", lambda connection, _record: connection.execute("PRAGMA foreign_keys = ON"))
        _create_tables(engine)
        yield engine
        engine.dispose()
        return
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (customers directory not verified on PostgreSQL)")
    url = make_url(raw)
    if url.host not in {"localhost", "127.0.0.1", "::1"} or url.database != "erp_stock_test" or url.query:
        pytest.fail("PostgreSQL tests require loopback database erp_stock_test without URL options")
    url, schema = url.set(drivername="postgresql+psycopg"), f"erp_customers_{uuid4().hex}"
    admin = create_engine(url, poolclass=NullPool)
    engine = create_engine(url, poolclass=NullPool, connect_args={
        "options": f"-cstatement_timeout=30000 -clock_timeout=20000 -csearch_path={schema}"})
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    try:
        _create_tables(engine)
        with engine.begin() as connection:
            for statement in connection.execute(text(_DEFER)).scalars().all():
                connection.execute(text(statement))
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


@pytest.fixture
def sessions(engine):
    return sessionmaker(bind=engine, expire_on_commit=False, class_=Session)


A, B = UUID(int=0xA), UUID(int=0xB)                      # заказчики
A_PLACE, B_PLACE = UUID(int=0xA1), UUID(int=0xB1)
A_PERSON, B_PERSON = UUID(int=0xA2), UUID(int=0xB2)
CUSTOMER = {"name_key": "лютик", "name": "Лютик", "last_project": "", "created_at": NOW, "updated_at": NOW}
PLACE = {"customer_id": A, "text": "г. Тула, ул. Новая, д. 9", "key": "новый", "is_main": False, "created_at": NOW, "version": 1}
PERSON = {"customer_id": A, "person": "Сидоров Сидор", "key": "сидоров|", "is_main": False, "created_at": NOW, "version": 1}
USE = {"customer_id": A, "kind": "address", "key": "k", "value": "v", "extra": "", "uses": 1, "last_used_at": NOW, "last_project": ""}
DECIDED = {"decided_at": NOW, "decided_by": "Менеджер"}
AWAY = {"name_key": "обучение", "inn": "", "name": "Обучение", **DECIDED}
CARD = {"project": "901К.1", "version": 1, **dict.fromkeys(("receiver", "shipping_point", "contact", "phone", "carrier", "updated_by"), "")}
ITEM = {"project_key": "901К.1", "item_index": "КБ1", "version": 1, "override_fields": "", "updated_at": NOW,
        **dict.fromkeys(("receiver", "shipping_point", "contact", "phone", "carrier", "updated_by"), "")}
SHIPMENT = {"version": 1, "created_at": NOW, "status": "Новая", **dict.fromkeys((
    "customer", "receiver", "shipping_point", "contact", "phone", "carrier", "upd_number", "upd_url", "pl_number", "dn_number",
    "track_number", "manager", "note"), "")}


@pytest.fixture
def world(engine):
    """Два заказчика со своими адресом и получателем; у первого — ИНН, основные адрес и получатель."""
    with engine.begin() as db:
        db.execute(insert(CustomerRow), [
            {**CUSTOMER, "id": A, "inn": INN, "name_key": "ромашка", "name": "Ромашка"},
            {**CUSTOMER, "id": B, "inn": None, "name_key": "василек", "name": "Василёк"}])
        db.execute(insert(CustomerNameRow), [{"name_key": "ромашка", "customer_id": A, "name": "Ромашка", "created_at": NOW}])
        db.execute(insert(CustomerAddressRow), [
            {**PLACE, "id": A_PLACE, "key": "мира", "is_main": True}, {**PLACE, "id": B_PLACE, "customer_id": B, "key": "мира", "is_main": True}])
        db.execute(insert(CustomerContactRow), [
            {**PERSON, "id": A_PERSON, "key": "иванов|", "is_main": True}, {**PERSON, "id": B_PERSON, "customer_id": B, "key": "иванов|"}])
        db.execute(insert(DismissedNameRow), [{**AWAY, "id": uuid4()}])
        db.execute(insert(CustomerUseRow), [{**USE, "id": VALUE, "kind": "carrier", "key": "сдэк", "decision": "added", "sets_carrier": True, **DECIDED}])
    return engine


def customer(**values):
    return CustomerRow, {**CUSTOMER, **values}


def place(**values):
    return CustomerAddressRow, {**PLACE, **values}


def person(**values):
    return CustomerContactRow, {**PERSON, **values}


def use(**values):
    return CustomerUseRow, {**USE, **values}


def link(**values):
    return CustomerProjectRow, {"project_key": "901К.1", "customer_id": A, "project": "901К.1", "linked_at": NOW, **values}


def away(**values):
    return DismissedNameRow, {**AWAY, "name_key": "звонок", **values}


def shipment(**values):
    return ShipmentRow, {**SHIPMENT, "number": "ОТГ-1", **values}


VALUE = UUID(int=0xA3)  # накопленное значение первого заказчика
OWN = {"address_id": A_PLACE, "contact_id": A_PERSON}
MARKED = ((ProjectAddresseeRow, CARD), (ItemAddresseeRow, ITEM), (ShipmentRow, {**SHIPMENT, "number": "ОТГ-1", "customer_id": A}))

BAD = {
    # заказчик
    "ck_shipping_customers_inn": [customer(inn="77000000"), customer(inn="")],
    "ck_shipping_customers_inn_digits": [customer(inn="77000A0016"), customer(inn="770000001 ")],
    "ck_shipping_customers_kpp": [customer(kpp="770001001"), customer(inn="7700000023", kpp="77000100"), customer(inn="500000000100", kpp="770001001"),
                                  customer(inn="7700000023", kpp="77000100я")],
    "ck_shipping_customers_terms": [customer(default_terms="ПОЧТОЙ")],
    "ck_shipping_customers_carrier": [customer(default_terms="САМОВЫВОЗ", default_carrier="СДЭК")],
    "ck_shipping_customers_verified": [customer(verified_at=NOW), customer(verified_by="Менеджер")],
    "ck_shipping_customers_version": [customer(version=0)],
    "ck_shipping_customers_name": [customer(name=""), customer(name_key="")],
    "ck_shipping_customers_merged_archived": [customer(merged_into_id=A)],
    "ck_shipping_customers_merged_other": [customer(id=B_PLACE, merged_into_id=B_PLACE, archived_at=NOW)],
    "fk_shipping_customers_merged_into": [customer(merged_into_id=uuid4(), archived_at=NOW)],
    "ux_shipping_customers_live_inn": [customer(inn=INN)],
    "ux_shipping_customers_live_name_no_inn": [customer(name_key="василек")],
    # названия
    "shipping_customer_names_pkey": [(CustomerNameRow, {"name_key": "ромашка", "customer_id": A, "name": "Р", "created_at": NOW})],
    "ck_shipping_customer_names_name": [(CustomerNameRow, {"name_key": "", "customer_id": B, "name": "Р", "created_at": NOW}),
                                        (CustomerNameRow, {"name_key": "р", "customer_id": B, "name": "", "created_at": NOW})],
    "fk_shipping_customer_names_customer": [(CustomerNameRow, {"name_key": "р", "customer_id": uuid4(), "name": "Р", "created_at": NOW})],
    # адреса
    "ck_shipping_customer_addresses_text": [place(text="  "), place(key="")],
    "ck_shipping_customer_addresses_main": [place(customer_id=B, is_main=True, archived_at=NOW)],
    "ck_shipping_customer_addresses_version": [place(version=0)],
    "ux_shipping_customer_addresses_live_key": [place(key="мира")],
    "ux_shipping_customer_addresses_main": [place(is_main=True)],
    "fk_shipping_customer_addresses_customer": [place(customer_id=uuid4())],
    # получатели
    "ck_shipping_customer_contacts_person": [person(person=" "), person(key="")],
    "ck_shipping_customer_contacts_main": [person(customer_id=B, is_main=True, archived_at=NOW)],
    "ck_shipping_customer_contacts_version": [person(version=0)],
    "ux_shipping_customer_contacts_live_key": [person(key="иванов|")],
    "ux_shipping_customer_contacts_main": [person(is_main=True)],
    "fk_shipping_customer_contacts_customer": [person(customer_id=uuid4())],
    "fk_shipping_customer_contacts_address": [person(address_id=B_PLACE), person(address_id=uuid4())],
    # решения о накопленном
    "ck_shipping_customer_uses_decision": [use(decision="lost", **DECIDED)],
    "ck_shipping_customer_uses_decided": [use(decision="hidden"), use(**DECIDED), use(decision="hidden", decided_by="Менеджер")],
    "ck_shipping_customer_uses_record": [
        use(address_id=A_PLACE), use(contact_id=A_PERSON), use(decision="hidden", address_id=A_PLACE, **DECIDED),
        use(decision="added", **DECIDED), use(decision="same", contact_id=A_PERSON, **DECIDED),
        use(decision="same", address_id=A_PLACE, contact_id=A_PERSON, **DECIDED),
        use(kind="contact", decision="same", address_id=A_PLACE, **DECIDED), use(kind="carrier", decision="same", **DECIDED),
        use(kind="carrier", decision="added", address_id=A_PLACE, **DECIDED)],
    "ck_shipping_customer_uses_record_version": [use(record_version=1), use(decision="same", address_id=A_PLACE, record_version=1, **DECIDED),
                                                 use(kind="carrier", decision="added", record_version=1, **DECIDED)],
    "ck_shipping_customer_uses_sets_carrier": [use(kind="carrier", sets_carrier=True), use(decision="hidden", sets_carrier=True, **DECIDED),
                                               use(decision="added", address_id=A_PLACE, sets_carrier=True, **DECIDED)],
    "ux_shipping_customer_uses_sets_carrier": [use(kind="carrier", decision="added", sets_carrier=True, **DECIDED)],
    "ck_shipping_customer_uses_version": [use(version=0)],
    "fk_shipping_customer_uses_address": [use(decision="same", address_id=B_PLACE, **DECIDED)],
    "fk_shipping_customer_uses_contact": [use(kind="contact", decision="same", contact_id=B_PERSON, **DECIDED)],
    # связь с проектом и «не заказчик» (0282)
    "ck_shipping_customer_projects_key": [link(project_key="")],
    "ck_shipping_customer_projects_moved_from": [link(moved_from_id=A)],
    "fk_shipping_customer_projects_moved_from": [link(moved_from_id=uuid4())],
    "uq_shipping_dismissed_names_spelling": [away(name_key="обучение")],
    "ck_shipping_dismissed_names_name": [away(name=" "), away(name_key="")],
    "ck_shipping_dismissed_names_inn": [away(inn="77"), away(inn="77000A0016")],
    "ck_shipping_dismissed_names_decided": [away(decided_by="")],
    # откуда текст доставки
    "ck_shipments_customer_records": [shipment(address_id=A_PLACE), shipment(contact_id=A_PERSON)],
    "fk_shipments_customer": [shipment(customer_id=uuid4())],
    "fk_shipments_address": [shipment(customer_id=A, address_id=B_PLACE)],
    "fk_shipments_contact": [shipment(customer_id=A, contact_id=B_PERSON)],
    "fk_shipping_project_addressees_address": [(ProjectAddresseeRow, {**CARD, "address_id": uuid4()})],
    "fk_shipping_project_addressees_contact": [(ProjectAddresseeRow, {**CARD, "contact_id": uuid4()})],
    "fk_shipping_item_addressees_address": [(ItemAddresseeRow, {**ITEM, "address_id": uuid4()})],
    "fk_shipping_item_addressees_contact": [(ItemAddresseeRow, {**ITEM, "contact_id": uuid4()})],
    # кто поставил ссылку (0280): отметка — только рядом со ссылкой и только на имеющееся значение
    **{f"ck_{table.__tablename__}_{mark}": [(table, {**row, f"{mark}_id": VALUE})]
       for table, row in MARKED for mark in ("address_value", "contact_value")},
    **{f"fk_{table.__tablename__}_{mark}": [(table, {**row, **OWN, f"{mark}_id": uuid4()})]
       for table, row in MARKED for mark in ("address_value", "contact_value")},
}
GOOD = [
    customer(inn="7700000023", kpp="770001001"), customer(inn=INN, archived_at=NOW), customer(default_terms="САМОВЫВОЗ"),
    customer(default_carrier="СДЭК"), customer(verified_at=NOW, verified_by="Менеджер"),
    customer(merged_into_id=A, archived_at=NOW),
    customer(name_key="василек", archived_at=NOW), customer(name_key="василек", inn="7700000023"),
    (CustomerNameRow, {"name_key": "ромашка", "customer_id": B, "name": "Р", "created_at": NOW}),
    use(customer_id=B, kind="carrier", decision="added", sets_carrier=True, **DECIDED),
    place(), place(key="мира", archived_at=NOW), person(address_id=A_PLACE), person(key="иванов|", archived_at=NOW),
    link(), link(moved_from_id=B), away(), away(name_key="обучение", inn=INN),
    use(), use(decision="hidden", **DECIDED), use(decision="added", address_id=A_PLACE, record_version=1, **DECIDED),
    use(kind="contact", decision="same", contact_id=A_PERSON, **DECIDED), use(kind="carrier", decision="added", **DECIDED),
    shipment(), shipment(customer_id=A, address_id=A_PLACE, contact_id=A_PERSON),
    (ProjectAddresseeRow, {**CARD, "address_id": A_PLACE, "contact_id": B_PERSON}), (ItemAddresseeRow, {**ITEM, "address_id": A_PLACE}),
    *((table, {**row, **OWN, "address_value_id": VALUE, "contact_value_id": VALUE}) for table, row in MARKED),
]


def _write(engine, row_class, values):
    if "id" in row_class.__table__.c:
        values = {"id": uuid4(), **values}
    with engine.begin() as db:  # внешний ключ на PostgreSQL проверяется при COMMIT — он внутри
        db.execute(insert(row_class), values)


def test_the_database_refuses_every_bad_row(world):
    for name, rows in BAD.items():
        for row_class, values in rows:
            with pytest.raises(IntegrityError) as refusal:
                _write(world, row_class, values)
            answer = str(refusal.value.orig)
            if world.dialect.name == "postgresql":
                assert refusal.value.orig.diag.constraint_name == name, (name, values, answer)
            else:  # SQLite называет только CHECK
                kind = {"c": "CHECK constraint failed: " + name, "f": "FOREIGN KEY", "u": "UNIQUE", "s": "UNIQUE"}[name[0]]
                assert kind in answer, (name, values, answer)


def test_the_database_takes_every_good_row(world):
    for row_class, values in GOOD:
        if "id" in row_class.__table__.c:
            values = {"id": uuid4(), **values}
        with world.connect() as db:
            db.execute(insert(row_class), values)
            if world.dialect.name == "postgresql":
                db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            db.rollback()


def test_every_constraint_of_the_directory_has_its_bad_row():
    """Новое ограничение без плохой строки в `BAD` роняет тест."""
    tables = [row_class.__table__ for row_class in (CustomerRow, CustomerNameRow, CustomerAddressRow, CustomerContactRow, CustomerUseRow, CustomerProjectRow,
                                                    DismissedNameRow)]
    known = {item.name for table in tables for item in (*table.constraints, *(index for index in table.indexes if index.unique)) if item.name}
    before_0279 = {"ck_shipping_customer_uses_kind", "ck_shipping_customer_uses_value", "ux_shipping_customer_uses_key"}
    targets = {"uq_shipping_customer_addresses_owner", "uq_shipping_customer_contacts_owner"}  # цели составных ключей: id и так один
    assert known - before_0279 - targets <= set(BAD)


def test_a_record_in_use_is_not_deleted(world):
    """RESTRICT: на адрес ссылаются отправка, карточка, получатель и решение — удалить его база не даёт."""
    _write(world, ShipmentRow, {**SHIPMENT, "number": "ОТГ-1", "customer_id": A, "address_id": A_PLACE})
    _write(world, ProjectAddresseeRow, {**CARD, "contact_id": B_PERSON})
    for statement in (CustomerAddressRow.__table__.delete().where(CustomerAddressRow.id == A_PLACE),
                      CustomerContactRow.__table__.delete().where(CustomerContactRow.id == B_PERSON),
                      CustomerRow.__table__.delete().where(CustomerRow.id == A)):
        with pytest.raises(IntegrityError), world.begin() as db:
            db.execute(statement)


# ------------------------------------------------------------------ две операции сразу

class _Paused(SqlAlchemyShippingUnitOfWork):
    """Записала всё и ждёт перед COMMIT, пока вторая не дойдёт до своей записи."""

    def __init__(self, sessions, written: threading.Event, go: threading.Event):
        super().__init__(sessions)
        self.written, self.go = written, go

    def commit(self) -> None:
        self.session.flush()
        self.written.set()
        self.go.wait(5)
        super().commit()


def race(sessions, first, second):
    """`first(uow)` пишет и держит транзакцию; `second(uow)` начинается при ней. Ответ — итоги обеих: значение или отказ."""
    written, go, results = threading.Event(), threading.Event(), {}

    def run(name, operation, uow):
        try:
            results[name] = _run(lambda: operation(uow))
        except HTTPException as error:
            results[name] = error
        finally:
            written.set()

    one = threading.Thread(target=run, args=("first", first, _Paused(sessions, written, go)))
    two = threading.Thread(target=run, args=("second", second, SqlAlchemyShippingUnitOfWork(sessions)))
    one.start()
    assert written.wait(20)
    two.start()
    two.join(1)  # вторая либо ждёт замка первой, либо уже отказала
    go.set()
    one.join(30)
    two.join(30)
    assert not one.is_alive() and not two.is_alive()
    return results["first"], results["second"]


@pytest.mark.parametrize("project_first", [True, False])
def test_a_pickup_and_an_address_of_the_kb_at_once_leave_no_hidden_address(sessions, project_first):
    """Проект переводят на самовывоз, а КБ в это же время вписывают адрес: кто бы ни был первым, спрятанного адреса не остаётся."""
    with sessions() as session:
        session.execute(insert(ProjectAddresseeRow), [{**CARD, "terms": "ДОСТАВКА ТК"}])
        session.execute(insert(ItemAddresseeRow), [{**ITEM, "contact": "Петров Пётр", "override_fields": "contact"}])
        session.commit()
    to_pickup = lambda uow: set_project_addressee(SetProjectAddresseeCommand(  # noqa: E731
        project="901К.1", fields={"terms": "САМОВЫВОЗ"}, expected_version=1, actor=BY.actor, now=NOW, track_directory=False), uow)
    address = lambda uow: set_item_addressees("901К.1", [ItemAddresseeChange("КБ1", 1, {"shipping_point": "г. Тула"})], BY.actor, NOW, uow,  # noqa: E731
                                              lambda _uow, _project: {"КБ1"})
    results = race(sessions, *((to_pickup, address) if project_first else (address, to_pickup)))
    assert not [result for result in results if isinstance(result, HTTPException)], results
    with sessions() as session:
        row = session.scalar(select(ItemAddresseeRow))
        assert session.scalar(select(ProjectAddresseeRow.terms)) == "САМОВЫВОЗ"
        assert (row.shipping_point, row.override_fields, row.contact) == ("", "contact", "Петров Пётр")


def test_two_writers_of_one_name_leave_one_customer(sessions):
    first, second = race(sessions, lambda uow: create_customer({"name": "ООО «Ромашка»"}, BY, uow),
                         lambda uow: create_customer({"name": "Ромашка"}, BY, uow))
    assert first.name == "ООО «Ромашка»"
    assert isinstance(second, HTTPException) and second.status_code == 409 and "уже есть" in second.detail
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(CustomerRow)) == 1
        assert [str(row.customer_id) for row in session.scalars(select(CustomerNameRow))] == [first.id]


def test_two_writers_of_main_leave_one_main(sessions):
    made = create_customer({"name": "ООО «Ромашка»"}, BY, SqlAlchemyShippingUnitOfWork(sessions))
    owner = UUID(made.id)
    for number in (1, 2):
        made = add_record(ADDRESS, owner, {"text": f"г. Тула, ул. Мира, д. {number}"}, BY, SqlAlchemyShippingUnitOfWork(sessions))
    one, two = (UUID(record.id) for record in made.address_records)
    results = race(sessions, lambda uow: set_main_record(ADDRESS, owner, one, 1, True, BY, uow),
                   lambda uow: set_main_record(ADDRESS, owner, two, 1, True, BY, uow))
    with sessions() as session:
        main = list(session.scalars(select(CustomerAddressRow.id).where(CustomerAddressRow.is_main)))
    # Замок заказчика (PostgreSQL) пропускает вторую после первой; без замка её останавливает UNIQUE.
    assert not isinstance(results[0], HTTPException)
    assert main == ([one] if isinstance(results[1], HTTPException) else [two])
    if sessions.kw["bind"].dialect.name == "postgresql":
        assert main == [two]


def test_two_editors_of_one_version(sessions):
    made = create_customer({"name": "ООО «Ромашка»"}, BY, SqlAlchemyShippingUnitOfWork(sessions))
    first, second = race(sessions, lambda uow: edit_customer(UUID(made.id), 1, {"comment": "первый"}, BY, uow),
                         lambda uow: edit_customer(UUID(made.id), 1, {"comment": "второй"}, BY, uow))
    assert first.comment == "первый" and isinstance(second, HTTPException) and second.status_code == 409
    with sessions() as session:
        assert (session.scalar(select(CustomerRow)).comment, session.scalar(select(CustomerRow)).version) == ("первый", 2)


def test_a_customer_archived_meanwhile_takes_no_new_address(sessions):
    made = create_customer({"name": "ООО «Ромашка»"}, BY, SqlAlchemyShippingUnitOfWork(sessions))
    owner = UUID(made.id)
    _first, second = race(sessions, lambda uow: archive_customer(owner, 1, True, BY, uow),
                          lambda uow: add_record(CONTACT, owner, {"person": "Иванов Иван"}, BY, uow))
    if sessions.kw["bind"].dialect.name == "postgresql":  # замок заказчика; у SQLite в работе один писатель
        assert isinstance(second, HTTPException) and "архиве" in second.detail


def _needs_row_locks(sessions):
    if sessions.kw["bind"].dialect.name == "sqlite":
        pytest.skip("SQLite держит одного писателя: вторая запись отказывает «database is locked», а не ждёт строку")


def _remember(uow):
    """Сохранение карточки заказчика, которого уже завели."""
    with uow:
        uow.customers.ensure("Ромашка", NOW)
        uow.customers.remember(project="901К.1", customer="Ромашка", now=NOW, address="г. Тула, ул. Мира, д. 1", contact="Иванов Иван")
        uow.commit()


def test_a_card_saved_while_its_customer_is_created_is_not_refused(sessions):
    """Заказчика ещё не видно — карточка сохраняется без него; заказчик один, следующее сохранение пишет ему."""
    _needs_row_locks(sessions)

    def save(uow):
        with uow:
            assert uow.customers.remember(project="901К.1", customer="Ромашка", now=NOW, contact="Иванов Иван") is None
            uow.commit()

    results = race(sessions, lambda uow: create_customer({"name": "ООО «Ромашка»"}, BY, uow), save)
    assert not any(isinstance(result, HTTPException) for result in results), results
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(CustomerRow)) == 1
        assert session.scalar(select(func.count()).select_from(CustomerUseRow)) == 0


def _project(sessions, name, project="901К.1"):
    with sessions() as session:
        session.add(FinishedGoodRow(
            id=uuid4(), version=1, project=project, item_index="КБ1", customer=name, article="A", name="Жгут", ordered=5, unit="шт",
            accepted=0, shipped=0, note=""))
        session.commit()


@pytest.mark.parametrize("on_a_project", [True, False])  # название только на отправке — запирать нечего, кроме него самого
@pytest.mark.parametrize("source", ["ООО «Клевер»", "Клевер завод, ИНН 7700000016"])
def test_two_managers_settle_one_name(sessions, source, on_a_project):
    """Кто первый, тот и решил: второй получает 409 с именем заказчика — заводил он, относил к своему или правил название."""
    if on_a_project:
        _project(sessions, source)
    mine = create_customer({"name": "ООО «Ромашка»"}, BY, SqlAlchemyShippingUnitOfWork(sessions))
    other = create_customer({"name": "АО «Василёк»"}, BY, SqlAlchemyShippingUnitOfWork(sessions))
    results = race(sessions, lambda uow: create_from_name(source, {}, BY, uow), lambda uow: create_from_name(source, {}, BY, uow))
    assert results[1].status_code == 409 and results[1].detail == f"Название уже отнесено к заказчику «{results[0].name}»"
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(CustomerRow)) == 3
        for table in (CustomerProjectRow, CustomerNameRow):
            session.execute(table.__table__.delete().where(table.customer_id == UUID(results[0].id)))
        session.execute(CustomerRow.__table__.delete().where(CustomerRow.id == UUID(results[0].id)))
        session.commit()
    if "ИНН" in source:  # «это тот же» — только у кого этот ИНН уже записан; второй менеджер его и заводит
        mine = edit_customer(UUID(mine.id), 1, {"inn": INN}, BY, SqlAlchemyShippingUnitOfWork(sessions))
    results = race(sessions, lambda uow: claim_customer_name(UUID(mine.id), source, BY, uow),
                   lambda uow: claim_customer_name(UUID(other.id), source, BY, uow))
    assert results[1].status_code == 409 and results[1].detail == "Название уже отнесено к заказчику «ООО «Ромашка»»"
    with sessions() as session:
        links = {str(row.customer_id) for row in session.scalars(select(CustomerProjectRow))}
        assert links == ({mine.id} if on_a_project else set())


def test_a_customer_returns_while_its_name_is_given_away(sessions):
    """Архивного возвращают, пока из его названия заводят нового: действующий с этим названием остаётся один."""
    gone = create_customer({"name": "ООО «Клевер»"}, BY, SqlAlchemyShippingUnitOfWork(sessions))
    archive_customer(UUID(gone.id), 1, True, BY, SqlAlchemyShippingUnitOfWork(sessions))
    mine = create_customer({"name": "ООО «Ромашка»"}, BY, SqlAlchemyShippingUnitOfWork(sessions))
    results = race(sessions, lambda uow: archive_customer(UUID(gone.id), 2, False, BY, uow),
                   lambda uow: claim_customer_name(UUID(mine.id), "Клевер", BY, uow))
    assert results[0].archived_at is None
    assert results[1].status_code == 409 and results[1].detail == "Название уже отнесено к заказчику «ООО «Клевер»»"


def test_a_name_typed_by_hand_meets_the_same_name_from_a_project(sessions):
    """Один заводит «Клевер» в справочнике с ИНН, другой — из названия без ИНН: двух действующих не бывает."""
    _project(sessions, "Клевер")
    results = race(sessions, lambda uow: create_customer({"name": "ООО «Клевер»", "inn": INN}, BY, uow),
                   lambda uow: create_from_name("Клевер", {}, BY, uow))
    assert results[1].status_code == 409 and "ООО «Клевер»" in results[1].detail
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(CustomerRow)) == 1


# ------------------------------------------------------------------ решение о названии и его отмена (0282)

def _alone(sessions, command, *args, **fields):
    return command(*args, BY, SqlAlchemyShippingUnitOfWork(sessions), **fields)


def _count(sessions, table):
    with sessions() as session:
        return session.scalar(select(func.count()).select_from(table))


def test_two_managers_put_one_name_away(sessions):
    _project(sessions, "Обучение")
    first, second = race(sessions, lambda uow: dismiss_name("Обучение", BY, uow), lambda uow: dismiss_name("ОБУЧЕНИЕ", BY, uow))
    assert first.projects == ("901К.1",) and isinstance(second, HTTPException) and second.status_code == 409
    assert "уже убрано" in second.detail and _count(sessions, DismissedNameRow) == 1
    back = race(sessions, lambda uow: reopen_name(UUID(first.id), BY, uow), lambda uow: reopen_name(UUID(first.id), BY, uow))
    assert back[0] is None and back[1].status_code == 404 and _count(sessions, DismissedNameRow) == 0


@pytest.mark.parametrize("customer_first", [True, False])
def test_a_name_put_away_while_it_gets_its_customer(sessions, customer_first):
    """Один заводит заказчика из названия, другой в это же время говорит «не заказчик»: проект — у заказчика, решения не остаётся."""
    _project(sessions, "Приборы")
    make, away_ = (lambda uow: create_from_name("Приборы", {}, BY, uow)), (lambda uow: dismiss_name("Приборы", BY, uow))
    results = race(sessions, *((make, away_) if customer_first else (away_, make)))
    assert not isinstance(results[0], HTTPException), results
    if customer_first:
        assert results[1].status_code == 409 and results[1].detail == "Название уже отнесено к заказчику «Приборы»"
    else:
        assert not isinstance(results[1], HTTPException), results
    assert _stands(sessions) == (["Приборы"], []) and _count(sessions, DismissedNameRow) == 0


def test_one_claim_is_undone_once(sessions):
    _project(sessions, "Приборы")
    mine = UUID(_alone(sessions, create_customer, {"name": "ООО «Ромашка»"}).id)
    _alone(sessions, claim_customer_name, mine, "Приборы")
    results = race(sessions, *[lambda uow: release_customer_name(mine, "Приборы", BY, uow)] * 2)
    assert results[0].projects == () and results[1].status_code == 409 and "уже не за заказчиком" in results[1].detail
    assert _stands(sessions) == ([], ["Приборы"]) and _count(sessions, CustomerProjectRow) == 0


@pytest.mark.parametrize("save_first", [True, False])
def test_a_card_saved_while_the_claim_is_undone(sessions, save_first):
    """Карточку проекта сохраняют, пока отменяют «это тот же»: проект — в списке, вписанное не остаётся у чужого заказчика."""
    _project(sessions, "Приборы")
    mine = UUID(_alone(sessions, create_customer, {"name": "ООО «Ромашка»"}).id)
    _alone(sessions, claim_customer_name, mine, "Приборы")
    undo, save = (lambda uow: release_customer_name(mine, "Приборы", BY, uow)), _saved()
    results = race(sessions, *((save, undo) if save_first else (undo, save)))
    assert not isinstance(results[0], HTTPException), results
    if isinstance(results[1], HTTPException):
        assert results[1].status_code == 409, results[1].detail
        (undo if save_first else save)(SqlAlchemyShippingUnitOfWork(sessions))
    assert _stands(sessions) == ([], ["Приборы"])
    assert (_count(sessions, CustomerProjectRow), _count(sessions, CustomerUseRow)) == (0, 0)


@pytest.mark.parametrize("undo_first", [True, False])
@pytest.mark.parametrize("step", ["archive", "rename"])
def test_a_claim_undone_while_its_customer_is_archived_or_renamed(sessions, step, undo_first):
    """Одни замки у обеих команд: проигравшая либо видит решение первой, либо отказывает; проект — ровно в одном месте."""
    _project(sessions, "Приборы")
    mine = UUID(_alone(sessions, create_customer, {"name": "ООО «Ромашка»"}).id)
    _alone(sessions, claim_customer_name, mine, "Приборы")

    def undo(uow):
        return release_customer_name(mine, "Приборы", BY, uow)

    def change(uow):
        return archive_customer(mine, 1, True, BY, uow) if step == "archive" else edit_customer(mine, 1, {"name": "ООО «Лютик»"}, BY, uow)

    results = race(sessions, *((undo, change) if undo_first else (change, undo)))
    assert not isinstance(results[0], HTTPException), results
    if isinstance(results[1], HTTPException):
        assert results[1].status_code == 409, results[1].detail
        if undo_first:
            change(SqlAlchemyShippingUnitOfWork(sessions))
    archived_first = step == "archive" and not undo_first
    assert isinstance(results[1], HTTPException) or not archived_first  # в архиве не меняется ничего, кроме возврата
    assert _stands(sessions) == ([], ["Приборы"])
    with sessions() as session:
        assert [row.customer_id for row in session.scalars(select(CustomerProjectRow))] == ([mine] if archived_first else [])
        assert session.get(CustomerRow, mine).version == 2


@pytest.mark.parametrize("undo_first", [True, False])
def test_a_shipment_packed_while_the_claim_is_undone(sessions, undo_first):
    """Отправку упаковывают, пока отменяют «это он». Отмена первой — ссылка разбора снята; упаковка первой — это уже бумага, она
    остаётся как напечатана. Текст в обоих случаях прежний."""
    _project(sessions, "Приборы")
    mine = UUID(_alone(sessions, create_customer, {"name": "ООО «Ромашка»"}).id)
    _alone(sessions, claim_customer_name, mine, "Приборы")
    _saved()(SqlAlchemyShippingUnitOfWork(sessions))
    shipment_id = uuid4()
    with sessions() as session:
        good = session.scalar(select(FinishedGoodRow))
        good.accepted = 5
        session.add(ShipmentRow(**{**SHIPMENT, "id": shipment_id, "number": "ОТГ-1", "contact": "Иванов Иван", "tk_note": ""}))
        session.flush()
        session.add(ShipmentLineRow(id=uuid4(), shipment_id=shipment_id, finished_good_id=good.id, position=0, project="901К.1", item_index="КБ1",
                                    article="A", name="Жгут", requested=1, picked=0, unit="шт"))
        value = session.scalar(select(CustomerUseRow.id).where(CustomerUseRow.kind == "contact"))
        session.commit()
    sort_value(mine, value, 1, "added", BY, SqlAlchemyShippingUnitOfWork(sessions))

    def pack(uow):
        with uow:  # как упаковка: под замком проекта, по прочитанной заново строке
            uow.lock_projects(["901К.1"])
            row = uow.session.get(ShipmentRow, shipment_id, populate_existing=True)
            row.status, row.version = "Упакована", row.version + 1
            uow.commit()

    def undo(uow):
        return release_customer_name(mine, "Приборы", BY, uow)

    results = race(sessions, *((undo, pack) if undo_first else (pack, undo)))
    assert not any(isinstance(result, HTTPException) for result in results), results
    with sessions() as session:
        row = session.get(ShipmentRow, shipment_id)
        assert (row.status, row.contact, row.customer_id, row.contact_id is None) == ("Упакована", "Иванов Иван", None if undo_first else mine, undo_first)
        assert session.scalar(select(ProjectAddresseeRow.contact_id)) is None
    assert _stands(sessions) == ([], ["Приборы"])


@pytest.mark.parametrize("save_first", [True, False])
@pytest.mark.parametrize("known", [True, False])
def test_a_shipment_packed_while_its_project_is_saved_for_another_customer(sessions, known, save_first):
    """На проекте уже другой заказчик: карточку просто сохраняют, а отправку в это время упаковывают. Сохранение первым — ссылки нет ни у
    карточки, ни у отправки; упаковка первой — отправка уже бумага и остаётся как есть. Текст прежний."""
    mine = UUID(_alone(sessions, create_customer, {"name": "ООО «Ромашка»"}).id)
    _project(sessions, "Ромашка")
    _saved()(SqlAlchemyShippingUnitOfWork(sessions))
    shipment_id = uuid4()
    with sessions() as session:
        good = session.scalar(select(FinishedGoodRow))
        good.accepted = 5
        session.add(ShipmentRow(**{**SHIPMENT, "id": shipment_id, "number": "ОТГ-1", "customer": "", "contact": "Иванов Иван", "tk_note": ""}))
        session.flush()
        session.add(ShipmentLineRow(id=uuid4(), shipment_id=shipment_id, finished_good_id=good.id, position=0, project="901К.1", item_index="КБ1",
                                    article="A", name="Жгут", requested=1, picked=0, unit="шт"))
        value = session.scalar(select(CustomerUseRow.id).where(CustomerUseRow.kind == "contact"))
        session.commit()
    sort_value(mine, value, 1, "added", BY, SqlAlchemyShippingUnitOfWork(sessions))
    if known:
        _alone(sessions, create_customer, {"name": "АО «Василёк»"})
    with sessions() as session:
        assert session.get(ShipmentRow, shipment_id).contact_id is not None
        session.scalar(select(FinishedGoodRow)).customer = "АО «Василёк»"
        version = session.get(ProjectAddresseeRow, "901К.1").version
        session.commit()

    def pack(uow):
        with uow:  # как упаковка: под замком проекта, по прочитанной заново строке
            uow.lock_projects(["901К.1"])
            row = uow.session.get(ShipmentRow, shipment_id, populate_existing=True)
            row.status, row.version = "Упакована", row.version + 1
            uow.commit()

    def save(uow):
        return set_project_addressee(SetProjectAddresseeCommand("901К.1", {"note": "комментарий"}, version, BY.actor, NOW), uow)

    results = race(sessions, *((save, pack) if save_first else (pack, save)))
    assert not any(isinstance(result, HTTPException) for result in results), results
    with sessions() as session:
        row, card = session.get(ShipmentRow, shipment_id), session.get(ProjectAddresseeRow, "901К.1")
        assert (row.status, row.contact, row.customer_id, row.contact_id is None) == ("Упакована", "Иванов Иван", None if save_first else mine, save_first)
        assert (card.contact, card.contact_id) == ("Иванов Иван", None)


def test_two_twins_take_one_project(sessions):
    """Проект подходит двоим, и двое менеджеров отдают его разным: чей первый — тот и держит, второму — отказ с именем."""
    first, second = [UUID(_alone(sessions, create_customer, {"name": "ООО «Ирис»", "inn": inn}).id) for inn in (INN, "7700000023")]
    _project(sessions, "Ирис")  # раньше тёзок он встал бы к первому из них
    results = race(sessions, lambda uow: claim_customer_name(first, "Ирис", BY, uow, ["901К.1"]),
                   lambda uow: claim_customer_name(second, "Ирис", BY, uow, ["901К.1"]))
    assert results[0].undo.projects == ("901К.1",) and results[1].status_code == 409 and "Проект 901К.1 уже у заказчика" in results[1].detail
    with sessions() as session:
        assert [(row.customer_id, row.moved_from_id) for row in session.scalars(select(CustomerProjectRow))] == [(first, None)]


def test_the_list_and_the_decisions_are_read_together(sessions):
    _project(sessions, "Обучение")
    _alone(sessions, dismiss_name, "Обучение")
    with SqlAlchemyShippingUnitOfWork(sessions) as uow:
        loose, away_ = loose_and_dismissed(uow)
    assert loose == [] and [(row.name, row.projects, row.decided_by) for row in away_] == [("Обучение", ("901К.1",), "Менеджер")]


def _stands(sessions, project="901К.1"):
    """Где проект виден в справочнике: у кого в карточке, и есть ли его название в «Названиях без заказчика»."""
    with SqlAlchemyShippingUnitOfWork(sessions) as uow:
        return [row.name for row in uow.customers.summaries() if project in row.projects and row.archived_at is None], [
            item.name for item in names_without_customer(uow) if project in item.projects]


def _saved(contact="Иванов Иван", version=0):
    return lambda uow: set_project_addressee(SetProjectAddresseeCommand("901К.1", {"contact": contact}, version, BY.actor, NOW), uow)


def _queued(uow):
    return queue_project(QueueProjectCommand("901К.1", "Клевер", (ProjectAssembly("КБ1", "Жгут", Decimal(5), "A-1"),), BY.actor, NOW), uow)


@pytest.mark.parametrize("project_first", [True, False])
@pytest.mark.parametrize("known", [True, False])  # проект уже есть, его карточку сохраняют; проекта ещё нет, его заводит расчёт
@pytest.mark.parametrize("way", ["create", "rename", "inn", "restore", "from_name"])
def test_a_project_written_while_its_customer_appears_is_not_lost(sessions, way, known, project_first):
    """Проект и его заказчик появляются сразу: кто бы ни был первым, проект стоит у заказчика или в списке, но не «нигде»."""
    def alone(command, *args):
        return command(*args, BY, SqlAlchemyShippingUnitOfWork(sessions))

    if way in ("create", "from_name"):
        def appear(uow):
            return create_customer({"name": "ООО «Клевер»"}, BY, uow) if way == "create" else create_from_name("Клевер", {}, BY, uow)
    else:
        made = alone(create_customer, {"name": "АО «Василёк»" if way == "rename" else "ООО «Клевер»", **({"inn": INN} if way == "inn" else {})})
        if way == "restore":
            alone(archive_customer, UUID(made.id), 1, True)

        def appear(uow):
            return archive_customer(UUID(made.id), 2, False, BY, uow) if way == "restore" else edit_customer(
                UUID(made.id), 1, {"name": "ООО «Клевер»"} if way == "rename" else {"inn": "7700000023"}, BY, uow)
    if known:
        _project(sessions, "Клевер, ИНН 7700000023" if way == "inn" else "Клевер")
    write = _saved() if known else _queued
    results = race(sessions, *((write, appear) if project_first else (appear, write)))
    assert not isinstance(results[0], HTTPException), results
    if isinstance(results[1], HTTPException):  # проигравшему — «повторите»; повтор и проходит
        assert results[1].status_code == 409, results[1].detail
        (appear if project_first else write)(SqlAlchemyShippingUnitOfWork(sessions))
    at, loose = _stands(sessions)
    assert (len(at), len(loose)) == (1, 0) and "Клевер" in at[0]
    if known:
        with sessions() as session:
            assert [str(row.customer_id) for row in session.scalars(select(CustomerProjectRow))] == [
                str(row.id) for row in session.scalars(select(CustomerRow))]
            assert session.scalar(select(CustomerUseRow.uses).where(CustomerUseRow.kind == "contact")) == 1  # не дважды


@pytest.mark.parametrize("save_first", [True, False])
@pytest.mark.parametrize("step", ["archive", "restore"])
def test_a_card_saved_while_its_customer_is_archived_or_back_stays_his(sessions, step, save_first):
    """У A есть тёзка B. Карточку проекта A сохраняют, пока A убирают в архив или возвращают: связь — у A, у B ничего не
    накопилось; A вернули — вписанное у него, один раз."""
    def alone(command, *args):
        return command(*args, BY, SqlAlchemyShippingUnitOfWork(sessions))

    first = UUID(alone(create_customer, {"name": "ООО «Клевер»", "inn": INN}).id)
    _project(sessions, "Клевер")
    _saved()(SqlAlchemyShippingUnitOfWork(sessions))
    alone(create_customer, {"name": "ООО «Клевер»", "inn": "7700000023"})
    if step == "restore":
        alone(archive_customer, first, 1, True)

    def turn(uow):
        return archive_customer(first, 1 if step == "archive" else 2, step == "archive", BY, uow)

    results = race(sessions, *((_saved("Петров Пётр", 1), turn) if save_first else (turn, _saved("Петров Пётр", 1))))
    assert not isinstance(results[0], HTTPException), results
    if isinstance(results[1], HTTPException):
        assert results[1].status_code == 409, results[1].detail
        (turn if save_first else _saved("Петров Пётр", 1))(SqlAlchemyShippingUnitOfWork(sessions))
    if step == "archive":
        alone(archive_customer, first, 2, False)
    with sessions() as session:
        assert [row.customer_id for row in session.scalars(select(CustomerProjectRow))] == [first]
        assert {(row.customer_id, row.value, row.uses) for row in session.scalars(select(CustomerUseRow))} >= {(first, "Петров Пётр", 1)}
        assert {row.customer_id for row in session.scalars(select(CustomerUseRow))} == {first}
    assert _stands(sessions) == (["ООО «Клевер»"], [])


@pytest.mark.parametrize("save_first", [True, False])
def test_counters_are_set_while_a_card_adds_to_them(sessions, save_first):
    """Команда задаёт счётчики, карточка того же заказчика к ним прибавляет: ни взаимной блокировки, ни потерянного значения."""
    _project(sessions, "Клевер")
    _project(sessions, "Клевер завод", "902К.1")
    made = create_from_name("Клевер", {}, BY, SqlAlchemyShippingUnitOfWork(sessions))
    _saved()(SqlAlchemyShippingUnitOfWork(sessions))
    set_project_addressee(SetProjectAddresseeCommand("902К.1", {"contact": "Сидоров Сидор"}, 0, BY.actor, NOW), SqlAlchemyShippingUnitOfWork(sessions))

    def claim(uow):
        return claim_customer_name(UUID(made.id), "Клевер завод", BY, uow)

    results = race(sessions, *((_saved("Петров Пётр", 1), claim) if save_first else (claim, _saved("Петров Пётр", 1))))
    assert not any(isinstance(result, HTTPException) for result in results), results
    with sessions() as session:
        assert {row.value for row in session.scalars(select(CustomerUseRow))} == {"Иванов Иван", "Петров Пётр", "Сидоров Сидор"}
        assert session.scalar(select(func.count()).select_from(CustomerProjectRow)) == 2


def test_two_names_become_one_customers_only_once(sessions):
    """Один переименовывает своего в «Клевер», другой в то же время возвращает «Клевер» из архива: действующий останется один."""
    _project(sessions, "Клевер")
    gone = create_customer({"name": "ООО «Клевер»"}, BY, SqlAlchemyShippingUnitOfWork(sessions))
    archive_customer(UUID(gone.id), 1, True, BY, SqlAlchemyShippingUnitOfWork(sessions))
    mine = create_customer({"name": "АО «Василёк»"}, BY, SqlAlchemyShippingUnitOfWork(sessions))
    results = race(sessions, lambda uow: edit_customer(UUID(mine.id), 1, {"name": "Клевер"}, BY, uow),
                   lambda uow: archive_customer(UUID(gone.id), 2, False, BY, uow))
    assert results[1].status_code == 409 and "уже есть" in results[1].detail
    assert _stands(sessions) == (["Клевер"], [])


@pytest.mark.parametrize("kind", [ADDRESS, CONTACT])
def test_the_heir_of_the_main_record_is_archived_meanwhile(sessions, kind):
    """Основную убирают в архив, а вторую, которая ею станет, — тоже: основной в архиве не бывает, двух — тем более."""
    made = create_customer({"name": "ООО «Ромашка»"}, BY, SqlAlchemyShippingUnitOfWork(sessions))
    owner = UUID(made.id)
    for number in (1, 2):
        text = {"text": f"г. Тула, ул. Мира, д. {number}"} if kind == ADDRESS else {"person": f"Иванов {'И' * number}"}
        made = add_record(kind, owner, {**text, "main": number == 1}, BY, SqlAlchemyShippingUnitOfWork(sessions))
    one, two = (UUID(record.id) for record in sorted(made.address_records if kind == ADDRESS else made.contact_records,
                                                      key=lambda record: not record.is_main))
    first, second = race(sessions, lambda uow: archive_record(kind, owner, one, 1, True, BY, uow),
                         lambda uow: archive_record(kind, owner, two, 1, True, BY, uow))
    assert not isinstance(first, HTTPException) and isinstance(second, HTTPException) and second.status_code == 409
    row_class = CustomerAddressRow if kind == ADDRESS else CustomerContactRow
    with sessions() as session:
        assert [row.id for row in session.scalars(select(row_class).where(row_class.is_main))] == [two]


def _owned_place(sessions):
    """Заказчик с адресом и карточка его проекта, где тот же адрес вписан руками и накоплен."""
    made = create_customer({"name": "ООО «Ромашка»"}, BY, SqlAlchemyShippingUnitOfWork(sessions))
    owner = UUID(made.id)
    made = add_record(ADDRESS, owner, {"text": "г. Тула, ул. Мира, д. 1"}, BY, SqlAlchemyShippingUnitOfWork(sessions))
    _project(sessions, "Ромашка")
    return owner, UUID(made.address_records[0].id)


@pytest.mark.parametrize("card_first", [True, False])
def test_a_record_edited_while_a_card_takes_it(sessions, card_first):
    """Карточка берёт запись, пока её правят: ссылка и текст всегда из одного и того же — кто бы ни был первым."""
    owner, place = _owned_place(sessions)

    def take(uow):
        return set_project_addressee(SetProjectAddresseeCommand("901К.1", {"address_id": place}, 0, BY.actor, NOW), uow)

    def change(uow):
        return edit_record(ADDRESS, owner, place, 1, {"text": "г. Тула, ул. Мира, д. 2"}, BY, uow)

    results = race(sessions, *((take, change) if card_first else (change, take)))
    assert not isinstance(results[0], HTTPException)
    with sessions() as session:
        card, record = session.get(ProjectAddresseeRow, "901К.1"), session.get(CustomerAddressRow, place)
        if card is not None:  # проигравшая отказывает целиком («повторите»), а не оставляет старый текст с новой записью
            assert (card.address_id, card.shipping_point) == (place, record.text)


@pytest.mark.parametrize("card_first", [True, False])
def test_a_card_retyped_while_its_value_is_sorted(sessions, card_first):
    """Карточку переписывают, пока её прежний текст разбирают: ссылка бывает только у того же текста."""
    owner, place = _owned_place(sessions)
    set_project_addressee(SetProjectAddresseeCommand("901К.1", {"shipping_point": "г Тула ,ул Мира, д 1"}, 0, BY.actor, NOW),
                          SqlAlchemyShippingUnitOfWork(sessions))
    with sessions() as session:
        value = session.scalar(select(CustomerUseRow))
    assert value.customer_id == owner

    def retype(uow):
        return set_project_addressee(SetProjectAddresseeCommand("901К.1", {"shipping_point": "г. Тула, ул. Другая, д. 4"}, 1, BY.actor, NOW), uow)

    def settle(uow):
        return sort_value(owner, value.id, 1, "same", BY, uow, record_id=place)

    race(sessions, *((retype, settle) if card_first else (settle, retype)))
    with sessions() as session:
        card = session.get(ProjectAddresseeRow, "901К.1")
        assert card.shipping_point == "г. Тула, ул. Другая, д. 4" or isinstance(card.address_id, UUID)
        if "Другая" in card.shipping_point:
            assert (card.address_id, card.address_value_id) == (None, None)


def _gathered_two(sessions):
    """Заказчик накопил адрес и получателя одной карточкой: (заказчик, решения «добавить» об обоих)."""
    owner = UUID(create_customer({"name": "ООО «Ромашка»"}, BY, SqlAlchemyShippingUnitOfWork(sessions)).id)
    _project(sessions, "Ромашка")
    set_project_addressee(SetProjectAddresseeCommand("901К.1", {"shipping_point": "г. Тула, ул. Мира, д. 1", "contact": "Иванов Иван"}, 0, BY.actor, NOW),
                          SqlAlchemyShippingUnitOfWork(sessions))
    with sessions() as session:
        values = list(session.scalars(select(CustomerUseRow).order_by(CustomerUseRow.kind)))
    assert [(row.customer_id, row.kind) for row in values] == [(owner, "address"), (owner, "contact")]
    return owner, [Decision(row.id, 1, "added", fields={"main": True}) for row in values]


def _settled(sessions):
    with sessions() as session:
        card = session.get(ProjectAddresseeRow, "901К.1")
        return (sorted(session.scalars(select(CustomerUseRow.version))), len(list(session.scalars(select(CustomerAddressRow)))),
                (card.address_id is not None, card.contact_id is not None))


def test_two_managers_save_one_sorting(sessions):
    """Оба прислали весь разбор: записан один, второму — отказ целиком."""
    owner, decisions = _gathered_two(sessions)
    first, second = race(sessions, lambda uow: sort_values(owner, decisions, BY, uow), lambda uow: sort_values(owner, decisions, BY, uow))
    assert not isinstance(first, HTTPException) and isinstance(second, HTTPException) and second.status_code == 409, (first, second)
    assert _settled(sessions) == ([2, 2], 1, (True, True))


@pytest.mark.parametrize("sorting_first", [True, False])
@pytest.mark.parametrize("other", ["one_value", "card", "archive"])
def test_a_sorting_meets_another_writer(sessions, other, sorting_first):
    """Пока сохраняют разбор, одно из значений убирают, карточку переписывают или заказчика убирают в архив: взаимной блокировки нет, а
    проигравший разбор не записан и наполовину."""
    owner, decisions = _gathered_two(sessions)

    def settle(uow):
        return sort_values(owner, decisions, BY, uow)

    def meet(uow):
        return {"one_value": lambda: sort_value(owner, decisions[1].value_id, 1, "hidden", BY, uow), "archive": lambda: archive_customer(owner, 1, True, BY, uow),
                "card": lambda: set_project_addressee(SetProjectAddresseeCommand("901К.1", {"shipping_point": "г. Тула, ул. Другая, д. 4"}, 1, BY.actor, NOW), uow)}[other]()

    results = race(sessions, *((settle, meet) if sorting_first else (meet, settle)))
    assert not isinstance(results[0], HTTPException), results
    assert not isinstance(results[1], HTTPException) or results[1].status_code == 409, results[1].detail
    done = not isinstance(results[0 if sorting_first else 1], HTTPException)
    with sessions() as session:
        decided = {row.kind: row.decision for row in session.scalars(select(CustomerUseRow)) if row.value != "г. Тула, ул. Другая, д. 4"}
        records = len(list(session.scalars(select(CustomerAddressRow))))
        card = session.get(ProjectAddresseeRow, "901К.1")
        assert "Другая" not in card.shipping_point or card.address_id is None
    assert (decided["address"], records) == (("added", 1) if done else (None, 0)), (other, results)


@pytest.mark.parametrize("head_first", [True, False])
@pytest.mark.parametrize("way", ["rename", "inn", "archive", "twin", "claim"])
def test_a_shipment_takes_an_address_while_its_customer_changes(sessions, way, head_first):
    """В отправке выбирают адрес заказчика, а его в это время переименовывают, меняют ему ИНН, убирают в архив, заводят тёзку или
    относят его название к другому. Ни взаимной блокировки, ни половины правки: ссылка стоит с текстом записи и с её заказчиком, а
    проект — у кого-то одного."""
    def alone(command, *args, **kwargs):
        return command(*args, BY, SqlAlchemyShippingUnitOfWork(sessions), **kwargs)

    made = alone(create_customer, {"name": "ООО «Клевер»", "inn": INN})
    owner = UUID(made.id)
    place = UUID(alone(add_record, ADDRESS, owner, {"text": "г. Тула, ул. Мира, д. 1"}).address_records[0].id)
    _project(sessions, "Клевер")
    _saved()(SqlAlchemyShippingUnitOfWork(sessions))
    other = alone(create_customer, {"name": "ООО «Клевер»", "inn": "7700000023"}) if way == "claim" else None
    if other is not None:
        alone(edit_customer, owner, 1, {"name": "ООО «Лютик»"})
    shipment_id = uuid4()
    with sessions() as session:
        good = session.scalar(select(FinishedGoodRow))
        session.add(ShipmentRow(**{**SHIPMENT, "id": shipment_id, "number": "ОТГ-1", "customer": "Клевер", "receiver": "Склад", "tk_note": "",
                                   "inherited_fields": "", "delivery_snapshot_at": NOW}))
        session.flush()
        session.add(ShipmentLineRow(id=uuid4(), shipment_id=shipment_id, finished_good_id=good.id, position=0, project="901К.1", item_index="КБ1",
                                    article="A", name="Жгут", requested=1, picked=0, unit="шт"))
        session.commit()

    def head(uow):
        return edit_shipment_head(EditHeadCommand(shipment_id, 1, BY.actor, NOW, {"address_id": place, "contact": "Петров Пётр"}), uow)

    def change(uow):
        return {"rename": lambda: edit_customer(owner, 1, {"name": "ООО «Лютик»"}, BY, uow),
                "inn": lambda: edit_customer(owner, 1, {"inn": "500000000100"}, BY, uow),
                "archive": lambda: archive_customer(owner, 1, True, BY, uow),
                "twin": lambda: create_customer({"name": "Клевер", "inn": "7700000023"}, BY, uow),
                "claim": lambda: claim_customer_name(UUID(other.id), "Клевер", BY, uow)}[way]()

    results = race(sessions, *((head, change) if head_first else (change, head)))
    assert not isinstance(results[0], HTTPException), results
    assert not isinstance(results[1], HTTPException) or results[1].status_code in (409, 422), results[1].detail
    with sessions() as session:
        row = session.get(ShipmentRow, shipment_id)
        taken = not isinstance(results[0 if head_first else 1], HTTPException)
        assert (row.address_id, row.customer_id, row.shipping_point) == (
            (place, owner, "г. Тула, ул. Мира, д. 1") if taken else (None, None, ""))
        assert taken or way in ("archive", "claim") or sessions.kw["bind"].dialect.name == "sqlite"  # чужой адрес — отказ, свой — нет
    at, loose = _stands(sessions)
    assert len(at) + len(loose) == 1


@pytest.mark.parametrize("snapshot", [True, False])
@pytest.mark.parametrize("pack_first", [True, False])
def test_a_shipment_packed_while_its_record_is_edited(sessions, pack_first, snapshot):
    """Упаковка и правка записи сразу: упаковалась первой — на бумаге прежний адрес, ссылка на исправленную запись снята;
    первой была правка — упаковка отказывает («изменилась»), и собранная отправка берёт новый адрес. Между ними ничего нет."""
    owner, place = _owned_place(sessions)
    set_project_addressee(SetProjectAddresseeCommand("901К.1", {"address_id": place}, 0, BY.actor, NOW), SqlAlchemyShippingUnitOfWork(sessions))
    old, new, shipment_id = "г. Тула, ул. Мира, д. 1", "г. Тула, ул. Мира, д. 2", uuid4()
    with sessions() as session:
        good = session.scalar(select(FinishedGoodRow))
        session.add(ShipmentRow(**{**SHIPMENT, "id": shipment_id, "number": "ОТГ-1", "status": "Собрана", "customer": "Ромашка", "receiver": "Склад",
                                   "shipping_point": old, "tk_note": "", "customer_id": owner, "address_id": place,
                                   "inherited_fields": "" if snapshot else "shipping_point", "delivery_snapshot_at": NOW if snapshot else None}))
        session.flush()
        session.add(ShipmentLineRow(id=uuid4(), shipment_id=shipment_id, finished_good_id=good.id, position=0, project="901К.1", item_index="КБ1",
                                    article="A", name="Жгут", requested=1, picked=1, unit="шт"))
        session.commit()

    def pack(uow):
        return pack_shipment(ShipmentCommand(shipment_id, 1, BY.actor, NOW), uow)

    def change(uow):
        return edit_record(ADDRESS, owner, place, 1, {"text": new}, BY, uow)

    results = race(sessions, *((pack, change) if pack_first else (change, pack)))
    done = [not isinstance(result, HTTPException) for result in results]
    assert done[0], results
    packed, edited = done if pack_first else reversed(done)
    with sessions() as session:
        row = session.get(ShipmentRow, shipment_id)
        text = (row.status, row.shipping_point, row.address_id)
    if packed:
        assert text == ("Упакована", old, None if edited else place)
        if edited:
            assert "PL901К.1-1" in results[1 if pack_first else 0].notice
    else:
        assert text == ("Собрана", new, place) and results[1].status_code == 409


@pytest.mark.parametrize("back", [False, True])  # разбор ставит ссылку; возврат её снимает
@pytest.mark.parametrize("sort_first", [True, False])
@pytest.mark.parametrize("step", ["documents", "tk_note"])
def test_a_shipment_worked_on_while_a_value_is_sorted_loses_no_reference(sessions, step, sort_first, back):
    """Документы или комментарий ТК пишут вместе с разбором: чужая запись не стирает ссылку и не возвращает снятую."""
    owner, place = _owned_place(sessions)
    shipment_id = uuid4()
    with sessions() as session:
        good = session.scalar(select(FinishedGoodRow))
        session.add(ShipmentRow(**{**SHIPMENT, "id": shipment_id, "number": "ОТГ-1", "customer": "Ромашка", "receiver": "Склад",
                                   "shipping_point": "г Тула, ул Мира, д 1", "tk_note": "", "inherited_fields": "", "delivery_snapshot_at": NOW}))
        session.flush()
        session.add(ShipmentLineRow(id=uuid4(), shipment_id=shipment_id, finished_good_id=good.id, position=0, project="901К.1", item_index="КБ1",
                                    article="A", name="Жгут", requested=1, picked=0, unit="шт"))
        value = CustomerUseRow(id=uuid4(), customer_id=owner, kind="address", key="г тула ул мира д 1", value="г Тула, ул Мира, д 1",
                               uses=1, last_used_at=NOW, version=1)
        session.add(value)
        session.commit()
    if back:
        sort_value(owner, value.id, 1, "same", BY, SqlAlchemyShippingUnitOfWork(sessions), record_id=place)

    def settle(uow):
        return return_value(owner, value.id, 2, BY, uow) if back else sort_value(owner, value.id, 1, "same", BY, uow, record_id=place)

    def work(uow):
        common = {"shipment_id": shipment_id, "expected_version": 1, "actor": BY.actor, "now": NOW}
        if step == "tk_note":
            return set_tk_note(SetTkNoteCommand(**common, tk_note="Позвонить"), uow)
        return update_documents(UpdateDocumentsCommand(**common, upd_type=None, upd_number="77", upd_date=None, upd_url="", track_number=""), uow)

    results = race(sessions, *((settle, work) if sort_first else (work, settle)))
    done = [not isinstance(result, HTTPException) for result in results]
    assert done[0], results
    settled, worked = done if sort_first else reversed(done)
    with sessions() as session:
        row = session.get(ShipmentRow, shipment_id)
        assert (row.upd_number, row.tk_note) == (("77", "") if step == "documents" else ("", "Позвонить")) or not worked
        linked = settled is not back
        assert (row.address_id, row.address_value_id, row.customer_id) == ((place, value.id, owner) if linked else (None, None, None))


def test_a_shipment_saved_while_its_value_is_sorted_keeps_both(sessions):
    _needs_row_locks(sessions)
    _remember(SqlAlchemyShippingUnitOfWork(sessions))
    with sessions() as session:
        row = session.scalar(select(CustomerUseRow).where(CustomerUseRow.kind == "address"))
    race(sessions, lambda uow: sort_value(row.customer_id, row.id, 1, "hidden", BY, uow), _remember)
    with sessions() as session:
        row = session.get(CustomerUseRow, row.id)
        assert (row.decision, row.uses, row.version) == ("hidden", 2, 2)


def test_the_retry_reads_the_customer_again(sessions):
    """Заказчика прочитали до чужой правки, а гонку проиграли за ключ значения: повтор идёт уже по новой версии."""
    _needs_row_locks(sessions)
    _remember(SqlAlchemyShippingUnitOfWork(sessions))
    with sessions() as session:
        owner = session.scalar(select(CustomerRow.id))
    place = {"project": "901К.1", "customer": "Ромашка", "now": NOW, "address": "г. Тула, ул. Новая, д. 9"}

    def edited(uow):
        with uow:
            uow.customers.remember(**place)
            row = uow.customers.locked_customer(owner)
            row.comment, row.version = "Звонить заранее", row.version + 1
            uow.commit()

    def saved(uow):
        with uow:
            known = uow.customers.for_project("901К.1")
            assert known.version == 1  # устаревший к моменту записи
            assert uow.customers.remember(**place) is not None
            uow.commit()

    results = race(sessions, edited, saved)
    assert not any(isinstance(result, HTTPException) for result in results), results
    with sessions() as session:
        assert (session.get(CustomerRow, owner).comment, session.get(CustomerRow, owner).version) == ("Звонить заранее", 2)
        assert session.scalar(select(CustomerUseRow.uses).where(CustomerUseRow.key == "г тула ул новая д 9")) == 2


def test_a_real_deadlock_loses_no_accumulation(sessions):
    """Накопление держит значение и ждёт заказчика, а соперник — наоборот: база снимает одного, накопление всё равно на месте."""
    _needs_row_locks(sessions)
    _remember(SqlAlchemyShippingUnitOfWork(sessions))
    held, done = threading.Event(), {}

    def rival():
        with sessions() as session:
            try:
                session.execute(update(CustomerRow).values(comment="соперник"))
                held.set()
                threading.Event().wait(1)
                session.execute(update(CustomerUseRow).values(last_project="902К.1"))
                session.commit()
            except OperationalError as error:
                done["rival"] = error.orig.sqlstate

    thread = threading.Thread(target=rival)
    thread.start()
    assert held.wait(20)
    _remember(SqlAlchemyShippingUnitOfWork(sessions))  # не отказывает
    thread.join(30)
    assert not thread.is_alive() and done.get("rival") in (None, "40P01")
    with sessions() as session:
        assert {row.uses for row in session.scalars(select(CustomerUseRow))} == {2}


@pytest.mark.parametrize("sqlstate,tries,kept", [("40P01", 2, True), ("40001", 2, True), ("57014", 1, False)])
def test_a_deadlock_is_retried_once_and_other_failures_refuse_nobody(sessions, monkeypatch, sqlstate, tries, kept):
    class Stopped(Exception):
        pass

    Stopped.sqlstate = sqlstate
    calls, real = [], SqlAlchemyCustomerDirectory._remember

    def once_stopped(self, **values):
        calls.append(1)
        if len(calls) == 1:
            raise OperationalError("UPDATE", {}, Stopped())
        return real(self, **values)

    monkeypatch.setattr(SqlAlchemyCustomerDirectory, "_remember", once_stopped)
    _remember(SqlAlchemyShippingUnitOfWork(sessions))  # сохранение проходит в любом случае
    with sessions() as session:
        assert (len(calls), session.scalar(select(func.count()).select_from(CustomerUseRow)) > 0) == (tries, kept)


def test_a_lost_race_with_a_stale_customer_still_accumulates(sessions, monkeypatch):
    """То же, что на PostgreSQL выше, но на обеих базах: первая попытка проиграла за ключ, а заказчик в руках — старый."""
    _remember(SqlAlchemyShippingUnitOfWork(sessions))
    real, calls = SqlAlchemyCustomerDirectory._remember, []

    def lost_first(self, **values):
        calls.append(1)
        if len(calls) == 1:
            raise IntegrityError("INSERT", {}, Exception("duplicate key"))
        return real(self, **values)

    with SqlAlchemyShippingUnitOfWork(sessions) as uow:
        known = uow.customers.for_project("901К.1")
        uow.session.rollback()  # SQLite: не держать чтение, пока пишет другой; строка в руках остаётся прочитанной
        assert known.version == 1
        with sessions() as other:
            other.execute(update(CustomerRow).values(version=2, comment="чужой"))
            other.commit()
        set_committed_value(known, "version", 1)
        monkeypatch.setattr(SqlAlchemyCustomerDirectory, "_remember", lost_first)
        assert uow.customers.remember(project="901К.1", customer="Ромашка", now=NOW, contact="Петров Пётр") is not None
        uow.commit()
    with sessions() as session:
        row = session.scalar(select(CustomerRow))
        assert (row.version, row.comment, len(calls)) == (2, "чужой", 2)
        assert session.scalar(select(func.count()).select_from(CustomerUseRow)) == 3


def test_the_customers_shipments_and_history_are_read(sessions):
    """Число и последняя отгрузка — у списка, сами отправки — у карточки: UNION, max(день) и порядок на обеих базах."""
    first = create_customer({"name": "ООО «Ромашка»"}, BY, SqlAlchemyShippingUnitOfWork(sessions))
    second = create_customer({"name": "АО «Василёк»"}, BY, SqlAlchemyShippingUnitOfWork(sessions))
    with sessions() as session:
        good = FinishedGoodRow(id=uuid4(), version=1, project="901К.1", item_index="КБ1", customer="", article="", name="Жгут", ordered=1,
                               unit="шт", accepted=0, shipped=0, note="")
        session.add_all([good, CustomerProjectRow(project_key="901К.1", customer_id=UUID(first.id), project="901К.1", linked_at=NOW)])
        for number, day, owner, status in (("ОТГ-1", 1, None, "Отгружена"), ("ОТГ-2", 2, None, "Закрыта"),
                                           ("ОТГ-3", 3, UUID(second.id), "Отгружена"), ("ОТГ-4", 4, None, "Отменена")):
            row = ShipmentRow(**{**SHIPMENT, "id": uuid4(), "number": number, "status": status, "customer_id": owner,
                                 "created_at": datetime(2026, 12, day), "shipped_at": date(2026, 12, day)})
            session.add(row)
            session.flush()
            session.add_all([ShipmentLineRow(id=uuid4(), shipment_id=row.id, finished_good_id=good.id, position=position, project="901К.1",
                                             item_index="КБ1", article="", name="Жгут", requested=1, picked=1, unit="шт") for position in (0, 1)])
        session.commit()
        directory = SqlAlchemyCustomerDirectory(session)
        assert {row.name: (row.shipments_count, row.last_shipped_at, row.shipments) for row in directory.summaries()} == {
            "ООО «Ромашка»": (2, date(2026, 12, 2), None), "АО «Василёк»": (1, date(2026, 12, 3), None)}
        card = directory.summary(UUID(first.id))
        assert ([item.number for item in card.shipments], card.shipments_count, card.last_shipped_at) == (["ОТГ-2", "ОТГ-1"], 2, date(2026, 12, 2))
        rows, more = directory.history(UUID(first.id), HISTORY_EVENTS, 200)
        assert ([row.event_type for row in rows], more) == (["shipping.customer_created"], False)
        assert directory.history(uuid4(), HISTORY_EVENTS, 200) is None


def test_versions_are_guarded_by_the_update_itself(sessions):
    """Запись по строке, прочитанной до чужой правки, отвергает сам UPDATE."""
    made = create_customer({"name": "ООО «Ромашка»"}, BY, SqlAlchemyShippingUnitOfWork(sessions))
    with sessions() as session:
        directory = SqlAlchemyCustomerDirectory(session)
        row = directory.find("Ромашка")
        with sessions() as other:
            other.execute(update(CustomerRow).where(CustomerRow.id == UUID(made.id)).values(version=2, comment="чужой"))
            other.commit()
        row.comment, row.version = "мой", 2
        with pytest.raises(HTTPException) as refusal:
            _run(session.commit)
        assert refusal.value.status_code == 409


# ------------------------------------------------------------------ две карточки одной организации

def _two_cards(sessions):
    """«Берёзка» и «Гвоздика» с проектом, карточкой, накопленным и адресом, который выбран в карточке и в отправке: (остаётся, уйдёт)."""
    _project(sessions, "Гвоздика")
    kept, gone = (UUID(_alone(sessions, create_customer, {"name": name}).id) for name in ("ООО «Берёзка»", "ООО «Гвоздика»"))
    place = UUID(add_record(ADDRESS, gone, {"text": "г. Тула, ул. Мира, д. 1"}, BY, SqlAlchemyShippingUnitOfWork(sessions)).address_records[0].id)
    _saved()(SqlAlchemyShippingUnitOfWork(sessions))
    set_project_addressee(SetProjectAddresseeCommand("901К.1", {"address_id": place}, 1, BY.actor, NOW), SqlAlchemyShippingUnitOfWork(sessions))
    with sessions() as session:
        good = session.scalar(select(FinishedGoodRow))
        good.accepted = 5
        row = ShipmentRow(**{**SHIPMENT, "id": uuid4(), "number": "ОТГ-1", "receiver": "Склад", "shipping_point": "г. Тула, ул. Мира, д. 1", "tk_note": "", "customer_id": gone, "address_id": place})
        session.add(row)
        session.flush()
        session.add(ShipmentLineRow(id=uuid4(), shipment_id=row.id, finished_good_id=good.id, position=0, project="901К.1", item_index="КБ1",
                                    article="A", name="Жгут", requested=1, picked=0, unit="шт"))
        session.commit()
    return kept, gone


def _merging(sessions, kept, gone):
    """Нажатие «Объединить» — с отпечатком вопроса, который прочитали сейчас."""
    token = _alone(sessions, merge_question, kept, gone).token
    return lambda uow: merge_customers(kept, gone, token, BY, uow)


def _in_one_card(sessions, kept, gone):
    with sessions() as session:
        directory = SqlAlchemyCustomerDirectory(session)
        assert {row.customer_id for row in session.scalars(select(CustomerProjectRow))} == {kept}
        assert session.get(CustomerRow, gone).archived_at is not None and session.get(CustomerRow, kept).archived_at is None
        assert directory.successor(session.get(CustomerRow, gone)).id == kept
        texts = sorted(row.text for row in session.scalars(select(CustomerAddressRow).where(CustomerAddressRow.customer_id == kept)))
        card, shipment = session.get(ProjectAddresseeRow, "901К.1"), session.scalar(select(ShipmentRow))
        assert session.get(CustomerAddressRow, card.address_id).customer_id == kept
        return texts, shipment


@pytest.mark.parametrize("way", ["the_same", "towards_each_other", "the_kept_goes_on", "into_two"])
def test_two_merges_at_once_leave_one_card(sessions, way):
    kept, gone = _two_cards(sessions)
    third = UUID(_alone(sessions, create_customer, {"name": "ООО «Лютик»"}).id)
    first = _merging(sessions, kept, gone)
    second = _merging(sessions, *{"the_same": (kept, gone), "towards_each_other": (gone, kept), "the_kept_goes_on": (third, kept), "into_two": (third, gone)}[way])
    results = race(sessions, first, second)
    assert not isinstance(results[0], HTTPException), results
    assert isinstance(results[1], HTTPException) and results[1].status_code == 409, results
    assert way == "the_kept_goes_on" or "объединена с «ООО «Берёзка»»" in results[1].detail
    texts, shipment = _in_one_card(sessions, kept, gone)
    assert texts == ["г. Тула, ул. Мира, д. 1"] and shipment.customer_id == kept
    assert _count(sessions, CustomerRow) == 3 and _stands(sessions) == (["ООО «Берёзка»"], [])


@pytest.mark.parametrize("merge_first", [True, False])
@pytest.mark.parametrize("step", ["card", "pack", "sorting", "new_address", "edited_address", "archive", "new_project"])
def test_a_merge_meets_another_writer(sessions, step, merge_first):
    """Пока объединяют, второй карточкой пользуются. Объединение первым — остальное видит уже остающуюся или отказывает; вторым — вопрос
    устарел: 409, новый вопрос, и вписанное в это время тоже переходит. Не теряется ничего, и взаимной блокировки нет."""
    kept, gone = _two_cards(sessions)
    with sessions() as session:
        value = session.scalar(select(CustomerUseRow).where(CustomerUseRow.customer_id == gone, CustomerUseRow.kind == "contact"))
        place = session.scalar(select(CustomerAddressRow).where(CustomerAddressRow.customer_id == gone))
        version = session.get(CustomerRow, gone).version
        card = session.get(ProjectAddresseeRow, "901К.1").version

    def pack(uow):
        with uow:  # как упаковка: под замком проекта, по прочитанной заново строке
            uow.lock_projects(["901К.1"])
            row = uow.session.scalar(select(ShipmentRow).execution_options(populate_existing=True))
            row.status, row.version = "Упакована", row.version + 1
            uow.commit()

    other = {
        "card": _saved("Петров Пётр", card), "pack": pack, "sorting": lambda uow: sort_values(gone, [Decision(value.id, value.version, "added")], BY, uow),
        "new_address": lambda uow: add_record(ADDRESS, gone, {"text": "г. Клин, ул. Своя, д. 2"}, BY, uow),
        "edited_address": lambda uow: edit_record(ADDRESS, gone, place.id, place.version, {"text": "г. Клин, ул. Своя, д. 2"}, BY, uow),
        "archive": lambda uow: archive_customer(gone, version, True, BY, uow),
        "new_project": lambda uow: queue_project(QueueProjectCommand("902К.1", "Гвоздика", (ProjectAssembly("КБ1", "Жгут", Decimal(5), "A-1"),), BY.actor, NOW), uow),
    }[step]
    merging = _merging(sessions, kept, gone)
    results = race(sessions, *((merging, other) if merge_first else (other, merging)))
    assert not isinstance(results[0], HTTPException), results
    if merge_first:
        refused = step in ("sorting", "new_address", "edited_address", "archive")
        if refused and sessions.kw["bind"].dialect.name == "sqlite":  # в работе у SQLite один писатель; строку она не запирает
            refused = isinstance(results[1], HTTPException)
        assert isinstance(results[1], HTTPException) is refused, results
        assert not refused or results[1].status_code == 409 and ("объединена" in results[1].detail or "изменил" in results[1].detail)
    else:
        if step == "new_project" and not isinstance(results[1], HTTPException):
            pass  # проекта ещё не видно: его привязали ко второй уже после — и стоит он у остающейся
        else:
            assert isinstance(results[1], HTTPException) and results[1].status_code == 409, results
            if step == "archive":
                assert "в архиве" in results[1].detail
                return
            _merging(sessions, kept, gone)(SqlAlchemyShippingUnitOfWork(sessions))
    with sessions() as session:
        assert session.get(CustomerRow, gone).archived_at is not None
        directory = SqlAlchemyCustomerDirectory(session)
        summary = directory.summary(kept)
        assert set(summary.projects) == {"901К.1", *(["902К.1"] if step == "new_project" else [])}
        texts = {item.text for item in summary.address_records}
        assert texts == ({"г. Клин, ул. Своя, д. 2"} if step == "edited_address" and not merge_first else {"г. Тула, ул. Мира, д. 1", "г. Клин, ул. Своя, д. 2"}
                         if step == "new_address" and not merge_first else {"г. Тула, ул. Мира, д. 1"})
        people = {item.usage.value for item in summary.values if item.kind == "contact"}
        assert people == {"Иванов Иван", *(["Петров Пётр"] if step == "card" else [])}
        shipment = session.scalar(select(ShipmentRow))
        on_paper_first = step == "pack" and not merge_first
        assert shipment.customer_id == (gone if on_paper_first else kept) and summary.shipments_count == 1
        assert session.get(CustomerAddressRow, shipment.address_id).customer_id == shipment.customer_id
        assert session.get(CustomerAddressRow, session.get(ProjectAddresseeRow, "901К.1").address_id).customer_id == kept
    assert _stands(sessions) == (["ООО «Берёзка»"], [])


def test_the_database_keeps_a_merged_card_in_the_archive(sessions):
    """Вернуть объединённую или объединить с самой собой не даёт сама база; заново посчитанный ключ названия и строка названия её не
    оживляют."""
    kept, gone = _two_cards(sessions)
    _merging(sessions, kept, gone)(SqlAlchemyShippingUnitOfWork(sessions))
    for values, name in (({"archived_at": None}, "ck_shipping_customers_merged_archived"), ({"merged_into_id": gone}, "ck_shipping_customers_merged_other")):
        with pytest.raises(IntegrityError, match=name), sessions() as session:
            session.execute(update(CustomerRow).where(CustomerRow.id == gone).values(**values))
            session.commit()
    with pytest.raises(IntegrityError), sessions() as session:
        session.execute(CustomerRow.__table__.delete().where(CustomerRow.id == kept))
        session.commit()
    with sessions() as session:
        row = session.get(CustomerRow, gone)
        assert row.name_key == "гвоздика"  # ключ прежний: пересчёт названий его не меняет
        session.add(CustomerNameRow(customer_id=gone, name_key="гвоздика", name="Гвоздика", created_at=NOW))
        session.commit()
        for directory in (SqlAlchemyCustomerDirectory(session), SqlAlchemyCustomerDirectory(session).loaded()):
            assert [found.id for found in directory.claimants("гвоздика")] == [kept] and directory.find("Гвоздика").id == kept
    assert _stands(sessions) == (["ООО «Берёзка»"], [])


@pytest.mark.parametrize("merge_first", [True, False])
def test_a_merge_meets_the_real_packing(sessions, merge_first):
    """Настоящая команда упаковки: первой — отправка на бумаге, и её ссылка остаётся у второй карточки; второй — уже у остающейся."""
    kept, gone = _two_cards(sessions)
    with sessions() as session:
        shipment = session.scalar(select(ShipmentRow))
        line = session.scalar(select(ShipmentLineRow))
        session.scalar(select(FinishedGoodRow)).packed = 1
        shipment.status, shipment.terms, shipment.carrier, shipment.contact, shipment.phone, shipment.upd_type, line.picked, line.grn = (
            "Собрана", "ДОСТАВКА ТК", "СДЭК", "Иванов Иван", "+7 900 000-00-01", "ЭДО", 1, "")
        shipment.delivery_snapshot_at = NOW
        session.commit()
        shipment_id = shipment.id
    pack = lambda uow: pack_shipment(ShipmentCommand(shipment_id=shipment_id, expected_version=1, actor=BY.actor, now=NOW), uow)  # noqa: E731
    merging = _merging(sessions, kept, gone)
    results = race(sessions, *((merging, pack) if merge_first else (pack, merging)))
    assert not isinstance(results[0], HTTPException), results
    if merge_first:
        assert not isinstance(results[1], HTTPException), results
    else:
        assert isinstance(results[1], HTTPException) and results[1].status_code == 409, results
        _merging(sessions, kept, gone)(SqlAlchemyShippingUnitOfWork(sessions))
    with sessions() as session:
        row = session.get(ShipmentRow, shipment_id)
        assert (row.status, bool(row.pl_number), row.customer_id) == ("Упакована", True, kept if merge_first else gone)
        assert session.get(CustomerAddressRow, row.address_id).customer_id == row.customer_id
    assert _stands(sessions) == (["ООО «Берёзка»"], [])


@pytest.mark.parametrize("merge_first", [True, False])
def test_the_kept_address_is_edited_while_a_packed_shipment_joins_it(sessions, merge_first):
    """У обеих карточек один адрес, на адрес второй ссылается упакованная отправка. Адрес остающейся правят во время объединения: правка,
    которая прошла после него, отправку называет, а в ней не меняется ничего."""
    kept, gone = _two_cards(sessions)
    place = UUID(_alone(sessions, add_record, ADDRESS, kept, {"text": "г. Тула, ул. Мира, д. 1"}).address_records[0].id)
    with sessions() as session:
        row = session.scalar(select(ShipmentRow))
        row.status, row.pl_number, row.delivery_snapshot_at, old = "Упакована", "PL-1", NOW, row.address_id
        session.commit()
    edit = lambda uow: edit_record(ADDRESS, kept, place, 1, {"text": "г. Клин, ул. Своя, д. 2"}, BY, uow)  # noqa: E731
    merging = _merging(sessions, kept, gone)
    results = race(sessions, *((merging, edit) if merge_first else (edit, merging)))
    assert not isinstance(results[0], HTTPException), results
    if merge_first:
        if isinstance(results[1], HTTPException):  # отправки второй карточки ещё не были заперты: «повторите действие»
            assert results[1].status_code == 409, results
            results = results[0], edit(SqlAlchemyShippingUnitOfWork(sessions))
        assert "PL-1" in results[1].notice
    else:
        assert isinstance(results[1], HTTPException) and results[1].status_code == 409, results  # вопрос устарел
    with sessions() as session:
        row = session.scalar(select(ShipmentRow))
        assert (row.shipping_point, row.address_id, row.customer_id, row.version) == ("г. Тула, ул. Мира, д. 1", old, gone, 1)


def test_the_question_waits_for_nobody_and_leaves_no_locks(sessions):
    """Вопрос проделывает всё под замками и откатывает: после него ни строки, ни замка."""
    kept, gone = _two_cards(sessions)
    before = _count(sessions, AuditEventRow), _count(sessions, CustomerAddressRow), _count(sessions, CustomerUseRow)
    first = _alone(sessions, merge_question, kept, gone)
    assert first == _alone(sessions, merge_question, kept, gone)
    assert (_count(sessions, AuditEventRow), _count(sessions, CustomerAddressRow), _count(sessions, CustomerUseRow)) == before
    assert _alone(sessions, edit_customer, gone, 1, {"comment": "после вопроса"}).comment == "после вопроса"
