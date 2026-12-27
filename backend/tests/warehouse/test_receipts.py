"""«Приход на склад» (owner 23.10.2026): a delivery header, its lines accepted one by one («Принять» → one lot + a
label job with one copy per bag), the double-count guard against «Приёмка», the autofill of a typed article, the УПД
scan, and the delivery shown on the lot and in «Журнал склада»."""

import sqlite3
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from tests.warehouse.test_api import quick_payload
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.procurement.infrastructure import ProcurementLineRow, SqlAlchemyProcurementUnitOfWork
from app.modules.purchasing.infrastructure import (
    ItemRow, SqlAlchemyPurchasingUnitOfWork, UpdDocumentRow, UpdLineRow,
)
from app.modules.receiving.infrastructure import ReceivingLineRow, SqlAlchemyReceivingUnitOfWork
from app.modules.warehouse import receipt_ocr, receipts_application
from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork, StockLotRow
from app.modules.warehouse.label_jobs import LabelJobRow
from app.modules.warehouse.receipt_scan import NO_TEXT, parse_upd_text
from app.shared.clock import shop_now
from app.shared.http_auth import Principal, authenticated_principal
from app.modules.warehouse.journal import EVENT_KIND_LABELS, event_text
from app.shared.persistence import AuditEventRow, create_schema
from tests.factories import Actor
from tests.pdf_samples import identity_pdf

NOW = datetime(2026, 10, 23, 12, 0)
HEADER = {
    "warehouse": "ЦАР", "supplier": "ООО «Ромашка Электро»", "invoice_number": "СЧ-45", "invoice_date": "2026-10-01",
    "upd_number": "123", "upd_date": "2026-10-20", "purpose": "591К.3",
    "scan_file": "/api/stock/receipts/files/00000000-0000-4000-8000-000000000123",
}
LINE = {"article": "CON-001", "quantity": "10", "unit": "шт", "storage_location": "2A1", "labels": 3,
        "grn_category": "PPM", "item_type": "Соединитель", "name": "Разъём"}
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c63f80f00000101000518d84e0000000049454e44ae426082"
)
_STATE = ("warehouse_uow_factory", "receiving_uow_factory", "procurement_uow_factory", "purchasing_uow_factory")


@pytest.fixture()
def stand():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    saved = {name: getattr(app.state, name) for name in _STATE if hasattr(app.state, name)}
    app.state.warehouse_uow_factory = lambda: SqlAlchemyWarehouseUnitOfWork(sessions)
    app.state.receiving_uow_factory = lambda: SqlAlchemyReceivingUnitOfWork(sessions)
    app.state.procurement_uow_factory = lambda: SqlAlchemyProcurementUnitOfWork(sessions)
    app.state.purchasing_uow_factory = lambda: SqlAlchemyPurchasingUnitOfWork(sessions)
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(name="Кладовщик", department="Склад"), email="warehouse@example.test",
        roles=frozenset({"receiver"}), permissions={"warehouse": "edit", "scan": "edit"},
    )
    app.dependency_overrides[shop_now] = lambda: NOW
    yield TestClient(app), sessions
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(shop_now, None)
    for name in _STATE:
        if name in saved:
            setattr(app.state, name, saved[name])
        elif hasattr(app.state, name):
            delattr(app.state, name)
    engine.dispose()


def _receipt(client, **fields) -> dict:
    response = client.post("/api/stock/receipts", json={**HEADER, **fields})
    assert response.status_code == 200, response.text
    return response.json()


def _accept(client, receipt_id, **fields):
    return client.post(f"/api/stock/receipts/{receipt_id}/accept",
                       json={**LINE, "acceptance_id": str(uuid4()), **fields})


# --- schema -----------------------------------------------------------------------------------------------------


def test_migration_adds_receipts_and_keeps_old_lots_unlinked(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "erp.db"
    config = Config(str(Path(__file__).parents[2] / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{path.as_posix()}")
    command.upgrade(config, "0142_production_vswr_measurements")
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO warehouse_lots (id, version, warehouse, grn, package, article, series, name, item_type, purpose,"
            " unit, storage_location, inbound, written_off, reserved, source_receiving_ids, manufacturer, description,"
            " storage_conditions, datasheet, certificate) VALUES (?, 1, 'ЦАР', 'OLD.26.0000001', '', 'A', '', '', '',"
            " 'Склад', 'шт', '1F4', 1, 0, 0, '[]', '', '', '', '', '')",
            ("4" * 32,),
        )
    command.upgrade(config, "head")
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT receipt_id FROM warehouse_lots").fetchall() == [(None,)]
        insert = ("INSERT INTO warehouse_receipts (id, version, warehouse, created_at, created_by, updated_at)"
                  " VALUES (?, 1, ?, '2026-10-23', ?, '2026-10-23')")
        connection.execute(insert, ("1" * 32, "ЖУК", "Кладовщик"))
        row = connection.execute(
            "SELECT supplier, invoice_number, upd_number, purpose, scan_file FROM warehouse_receipts").fetchone()
        assert row == ("", "", "", "", "")
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            connection.execute(insert, ("2" * 32, "СКЛ", "Кладовщик"))
        with pytest.raises(sqlite3.IntegrityError, match="NOT NULL"):
            connection.execute(insert, ("3" * 32, "ЦАР", None))
        with pytest.raises(sqlite3.IntegrityError, match="NOT NULL"):
            connection.execute(
                "INSERT INTO warehouse_receipts (id, version, warehouse, supplier, created_at, created_by, updated_at)"
                " VALUES (?, 1, 'ЦАР', NULL, '2026-10-23', 'x', '2026-10-23')", ("5" * 32,))
    command.downgrade(config, "0142_production_vswr_measurements")
    with sqlite3.connect(path) as connection:
        columns = [row[1] for row in connection.execute("PRAGMA table_info(warehouse_lots)")]
        assert "receipt_id" not in columns
        assert connection.execute("SELECT count(*) FROM warehouse_lots").fetchone() == (1,)


def test_migration_is_followed_only_by_the_scan_queue():
    from alembic.script import ScriptDirectory

    config = Config(str(Path(__file__).parents[2] / "alembic.ini"))
    script = ScriptDirectory.from_config(config)
    assert script.get_revision("0145_warehouse_scan_jobs").down_revision == "0144_warehouse_receipts"


# --- header -----------------------------------------------------------------------------------------------------


def test_header_is_created_edited_under_its_version_and_listed_newest_first(stand):
    client, _ = stand
    first = _receipt(client)
    assert {key: first[key] for key in ("version", "warehouse", "supplier", "invoice_date", "upd_date", "lots_count",
                                        "created_by")} == {
        "version": 1, "warehouse": "ЦАР", "supplier": "ООО «Ромашка Электро»", "invoice_date": "2026-10-01",
        "upd_date": "2026-10-20", "lots_count": 0, "created_by": "Кладовщик",
    }
    edited = client.put(f"/api/stock/receipts/{first['id']}",
                        json={**HEADER, "upd_number": "124", "upd_date": None, "version": 1})
    assert edited.status_code == 200, edited.text
    assert (edited.json()["version"], edited.json()["upd_number"], edited.json()["upd_date"]) == (2, "124", None)

    stale = client.put(f"/api/stock/receipts/{first['id']}", json={**HEADER, "version": 1})
    assert stale.status_code == 409
    assert "изменён другим" in stale.json()["detail"]

    second = _receipt(client, supplier="Второй")
    listed = client.get("/api/stock/receipts?limit=20").json()["receipts"]
    assert {row["id"] for row in listed} == {first["id"], second["id"]}
    assert client.get(f"/api/stock/receipts/{uuid4()}").status_code == 404


@pytest.mark.parametrize("fields,detail", [
    ({"warehouse": "СКЛ"}, "Неизвестный склад «СКЛ»"),
    ({"warehouse": ""}, "Выберите склад прихода"),
    ({"upd_date": "20.10.2026"}, "Дата УПД — дата ГГГГ-ММ-ДД, а не «20.10.2026»"),
    ({"supplier": "х" * 256}, "Поле «Поставщик» длиннее 255 знаков"),
    ({"scan_file": "https://evil.example/x.pdf"}, "Скан УПД — ссылка на файл, загруженный в приход"),
])
def test_bad_header_is_refused_with_a_russian_detail(stand, fields, detail):
    client, _ = stand
    response = client.post("/api/stock/receipts", json={**HEADER, **fields})
    assert response.status_code == 422
    assert response.json()["detail"] == detail


def test_warehouse_of_a_delivery_with_accepted_lines_stays(stand):
    client, _ = stand
    receipt = _receipt(client)
    assert _accept(client, receipt["id"]).status_code == 200
    response = client.put(f"/api/stock/receipts/{receipt['id']}", json={**HEADER, "warehouse": "ЖУК", "version": 1})
    assert response.status_code == 422
    assert response.json()["detail"] == "Склад прихода не меняется: позиции уже приняты на склад ЦАР"


# --- «Принять» --------------------------------------------------------------------------------------------------


def test_accept_puts_one_lot_of_the_delivery_and_one_label_job_with_a_copy_per_bag(stand):
    client, sessions = stand
    receipt = _receipt(client)

    response = _accept(client, receipt["id"], warehouse="ЖУК")

    assert response.status_code == 200, response.text
    body = response.json()
    lot = body["lot"]
    assert (lot["grn"], lot["warehouse"], lot["balance"], lot["purpose"], lot["storage_location"]) == (
        "PPM.26.000001", "ЦАР", "10", "591К.3", "2A1")
    assert len(lot["source_receiving_ids"]) == 1
    assert lot["source_receiving_ids"][0].startswith("warehouse_receipt:")
    assert lot["receipt"] == {"id": receipt["id"], "supplier": "ООО «Ромашка Электро»", "invoice_number": "СЧ-45",
                              "invoice_date": "2026-10-01", "upd_number": "123", "upd_date": "2026-10-20",
                              "prd_number": "", "prd_date": None, "scan_file": HEADER["scan_file"]}
    assert body["label_error"] == ""
    with sessions() as session:
        [job] = session.scalars(select(LabelJobRow)).all()
        stored = session.get(StockLotRow, UUID(lot["id"]))
    assert (str(job.id), job.copies, job.kind, str(job.lot_id), job.status) == (
        body["label_job_id"], 3, "lot", lot["id"], "pending")
    assert str(stored.receipt_id) == receipt["id"]

    detail = client.get(f"/api/stock/receipts/{receipt['id']}").json()
    assert detail["receipt"]["lots_count"] == 1
    assert [row["grn"] for row in detail["lots"]] == ["PPM.26.000001"]


def test_accept_with_no_labels_puts_the_lot_and_no_label_job(stand):
    """«Поставка» (owner 10.12): «Принять» and «Печать» are two actions in the row — the accept sends 0 labels."""
    client, sessions = stand
    receipt = _receipt(client)
    response = _accept(client, receipt["id"], labels=0)
    assert response.status_code == 200, response.text
    assert response.json()["label_job_id"] is None and response.json()["label_error"] == ""
    with sessions() as session:
        assert len(session.scalars(select(StockLotRow)).all()) == 1
        assert session.scalars(select(LabelJobRow)).all() == []
    printed = client.post(f"/api/stock/batches/{response.json()['lot']['id']}/label", json={"copies": 4})
    assert printed.status_code == 200, printed.text
    with sessions() as session:
        [job] = session.scalars(select(LabelJobRow)).all()
    assert (job.copies, str(job.lot_id)) == (4, response.json()["lot"]["id"])


def test_the_same_upd_opens_the_open_delivery_instead_of_a_second_one(stand):
    """Two tabs / two PCs / a reload typing the same paper УПД (fix round of #1346): one delivery, said as found."""
    client, _ = stand
    first = _receipt(client)
    assert first["found"] is False
    assert _accept(client, first["id"], labels=0).status_code == 200
    # the same supplier spelled otherwise, the same № and date: that delivery, with who started it and when
    again = _receipt(client, supplier="ооо  \"Ромашка Электро\"", invoice_number="")
    assert (again["id"], again["found"], again["lots_count"]) == (first["id"], True, 1)
    assert (again["created_by"], again["created_at"], again["supplier"]) == ("Кладовщик", first["created_at"],
                                                                            "ООО «Ромашка Электро»")
    # another date, supplier, warehouse — another paper: a delivery of its own
    others = [_receipt(client, upd_date="2026-10-21"), _receipt(client, supplier="ООО «Другой»"),
              _receipt(client, warehouse="ЖУК")]
    assert all(not other["found"] for other in others)
    assert len({first["id"], *(other["id"] for other in others)}) == 4
    # no № УПД or «—»: nothing identifies the paper — always a new delivery
    dashes = [_receipt(client, upd_number="—", scan_file=""), _receipt(client, upd_number="—", scan_file="")]
    assert dashes[0]["id"] != dashes[1]["id"] and not dashes[1]["found"]
    listed = client.get("/api/stock/receipts?limit=20").json()["receipts"]
    assert len(listed) == 6


def _read_scan(sessions, articles) -> str:
    """A stored УПД scan whose kept reading lists `articles` (one line each)."""
    from dataclasses import replace

    from app.modules.warehouse.infrastructure import WarehouseReceiptFileRow
    from app.modules.warehouse.receipt_scan import RecognisedUpd
    from app.modules.warehouse.scan_reading import ScanReading, reading_json
    from app.modules.warehouse.upd_lines import UpdLine

    line = UpdLine(article="", name="Разъём", quantity=Decimal("10"), unit="шт", invoice_quantity=Decimal("10"),
                   invoice_unit="шт")
    file_id = uuid4()
    with sessions() as session:
        session.add(WarehouseReceiptFileRow(id=file_id, file_name="УПД.pdf", content_type="application/pdf", size=1,
            content=b"%", uploaded_by="Кладовщик", uploaded_at=NOW,
            recognition=reading_json(ScanReading(RecognisedUpd(), tuple(replace(line, article=a) for a in articles)))))
        session.commit()
    return f"/api/stock/receipts/files/{file_id}"


def _at(moment):
    app.dependency_overrides[shop_now] = lambda: moment


def test_an_unfinished_delivery_stays_open_however_old_a_finished_one_does_not(stand):
    """Follow-up of #1346: yesterday's (or last week's) delivery is finished in it, never in a second one of the same
    УПД; a scanned delivery whose every line is on stock is finished — the same УПД again is a new delivery."""
    client, sessions = stand
    scanned = _receipt(client, scan_file=_read_scan(sessions, ["CON-001", "CON-2"]))
    assert _accept(client, scanned["id"], labels=0).status_code == 200  # 1 of 2 lines
    _at(datetime(2026, 10, 26, 12, 0))  # three days later
    again = _receipt(client)
    assert (again["id"], again["found"], again["lots_count"]) == (scanned["id"], True, 1)
    assert {row["id"]: row["continuable"] for row in client.get("/api/stock/receipts").json()["receipts"]}[scanned["id"]]
    assert _accept(client, scanned["id"], labels=0, article="CON-2").status_code == 200  # 2 of 2: finished
    fresh = _receipt(client)
    assert fresh["id"] != scanned["id"] and fresh["found"] is False


def test_a_delivery_without_a_read_scan_is_open_for_a_week_after_its_last_row(stand):
    client, sessions = stand
    unread = _read_scan(sessions, [])  # a scan the model read no lines from: nothing says when the delivery is done
    first = _receipt(client, scan_file=unread)
    _at(datetime(2026, 10, 26, 12, 0))
    assert _accept(client, first["id"], labels=0).status_code == 200  # its last row three days after the start
    _at(datetime(2026, 11, 2, 11, 59))  # 7 days after that row, not after the start
    assert _receipt(client, scan_file=unread)["id"] == first["id"]
    _at(datetime(2026, 11, 2, 12, 1))
    later = _receipt(client, scan_file=unread)
    assert later["id"] != first["id"] and later["found"] is False


def test_the_open_window_compares_aware_moments_never_a_naive_aware_mix():
    """PostgreSQL gives timestamptz back (aware, UTC); a naive moment is the shop wall time ERP writes. Stripping the
    zone off the aware one would shift the week by the shop offset. The week crosses the switch to winter time
    (25.10.2026): it ends at the same UTC instant, one hour earlier on the shop wall clock."""
    from datetime import UTC

    from app.modules.warehouse.receipts_application import delivery_open

    created = datetime(2026, 10, 22, 9, 30, tzinfo=UTC)  # 11:30 shop time (Berlin, summer UTC+2)
    assert delivery_open(upd_lines=0, accepted=0, created_at=created, last_accepted_at=None,
                         now=datetime(2026, 10, 29, 10, 0))  # naive shop time, winter UTC+1: 30 min before the week ends
    assert not delivery_open(upd_lines=0, accepted=0, created_at=created, last_accepted_at=None,
                             now=datetime(2026, 10, 29, 10, 31))
    assert delivery_open(upd_lines=0, accepted=0, created_at=datetime(2026, 10, 22, 11, 30), last_accepted_at=None,
                         now=datetime(2026, 10, 29, 9, 0, tzinfo=UTC))  # the other way round
    assert delivery_open(upd_lines=2, accepted=1, created_at=datetime(2020, 1, 1), last_accepted_at=None,
                         now=datetime(2026, 10, 29, 9, 0, tzinfo=UTC))  # unfinished scan: open however old


def test_continue_offers_open_deliveries_that_are_not_finished(stand):
    """«Продолжить поставку» (re-walk 10.12): a delivery whose scanned УПД lines are all on stock, or one older than a
    day, is not offered; one without a read scan is — nothing says it is finished."""
    from app.modules.warehouse.infrastructure import WarehouseReceiptFileRow
    from app.modules.warehouse.scan_reading import ScanReading, reading_json
    from dataclasses import replace

    from app.modules.warehouse.receipt_scan import RecognisedUpd
    from app.modules.warehouse.upd_lines import UpdLine

    client, sessions = stand
    file_id = uuid4()
    line = UpdLine(article="CON-001", name="Разъём", quantity=Decimal("10"), unit="шт", invoice_quantity=Decimal("10"),
                   invoice_unit="шт")
    with sessions() as session:
        session.add(WarehouseReceiptFileRow(id=file_id, file_name="УПД.pdf", content_type="application/pdf", size=1,
                                            content=b"%", uploaded_by="Кладовщик", uploaded_at=NOW,
                                            recognition=reading_json(ScanReading(RecognisedUpd(), (line, replace(line, article="CON-2"))))))
        session.commit()
    scanned = _receipt(client, scan_file=f"/api/stock/receipts/files/{file_id}")
    typed = _receipt(client, upd_number="—", scan_file="")
    listed = lambda: {row["id"]: row["continuable"] for row in client.get("/api/stock/receipts").json()["receipts"]}  # noqa: E731
    assert _accept(client, scanned["id"], labels=0).status_code == 200
    assert listed() == {scanned["id"]: True, typed["id"]: True}  # 1 of 2 УПД lines on stock
    assert _accept(client, scanned["id"], labels=0, article="CON-2").status_code == 200
    assert listed() == {scanned["id"]: False, typed["id"]: True}  # every line of the УПД is on stock
    _at(datetime(2026, 10, 30, 12, 1))  # past a week: the one without a read scan is not offered any more
    assert listed() == {scanned["id"]: False, typed["id"]: False}


def test_a_lot_label_request_with_a_key_prints_once_on_a_retry(stand):
    """«Печать» in the row of «Поставка»: a lost answer + a retry with the same key never makes a second job."""
    client, sessions = stand
    lot_id = _accept(client, _receipt(client)["id"], labels=0).json()["lot"]["id"]
    key = str(uuid4())
    first = client.post(f"/api/stock/batches/{lot_id}/label", json={"copies": 8, "idempotency_key": key})
    again = client.post(f"/api/stock/batches/{lot_id}/label", json={"copies": 8, "idempotency_key": key})
    assert first.status_code == again.status_code == 200, (first.text, again.text)
    assert first.json()["job_id"] == again.json()["job_id"]
    with sessions() as session:
        assert len(session.scalars(select(LabelJobRow)).all()) == 1
    other = client.post(f"/api/stock/batches/{lot_id}/label", json={"copies": 3, "idempotency_key": key})
    assert other.status_code == 422 and "другие данные" in other.json()["detail"]
    # «Ещё раз…» is a new request: a new key, a second job
    more = client.post(f"/api/stock/batches/{lot_id}/label", json={"copies": 8, "idempotency_key": str(uuid4()),
                                                                   "repeat": True})
    assert more.status_code == 200 and more.json()["job_id"] != first.json()["job_id"]
    third = client.post(f"/api/stock/batches/{lot_id}/label", json={"copies": 8, "idempotency_key": str(uuid4()),
                                                                    "repeat": True})
    assert third.status_code == 200
    with sessions() as session:
        assert len(session.scalars(select(LabelJobRow)).all()) == 3
        events = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "warehouse.lot_label_requested")
                                 .order_by(AuditEventRow.occurred_at)).all()
    assert sorted((event.details["repeat"], event.details["ordinal"]) for event in events) == [
        (False, 1), (True, 2), (True, 3)]
    # the lot's history says it (the owner watches label reprints)
    texts = {event_text("warehouse.lot_label_requested", event.details) for event in events}
    assert texts == {"Этикетки напечатаны: 8 шт · Кладовщик", "Этикетки напечатаны повторно: 8 шт · 2-й раз · Кладовщик",
                     "Этикетки напечатаны повторно: 8 шт · 3-й раз · Кладовщик"}
    assert EVENT_KIND_LABELS["warehouse.lot_label_requested"] == "Этикетки"


def test_two_parallel_prints_with_one_key_answer_the_winners_job_never_a_500(stand, monkeypatch):
    """The loser's journal record collides with the winner's; however the unit of work wraps that error, the loser
    gets the winner's job."""
    from app.modules.warehouse import labels_api

    client, sessions = stand
    lot_id = _accept(client, _receipt(client)["id"], labels=0).json()["lot"]["id"]
    real, calls = labels_api.print_label, []

    def racing(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            real(*args, **kwargs)  # the parallel request with the same key wins and commits first
            raise RuntimeError("wrapped: UNIQUE constraint failed: audit_events.id")
        return real(*args, **kwargs)

    monkeypatch.setattr(labels_api, "print_label", racing)
    key = str(uuid4())
    answer = client.post(f"/api/stock/batches/{lot_id}/label", json={"copies": 2, "idempotency_key": key})
    assert answer.status_code == 200, answer.text
    with sessions() as session:
        [job] = session.scalars(select(LabelJobRow)).all()
    assert answer.json()["job_id"] == str(job.id)


def test_a_label_that_cannot_be_made_never_costs_the_lot(stand, monkeypatch):
    client, sessions = stand
    receipt = _receipt(client)

    def broken(*_args, **_kwargs):
        raise ValueError("код не помещается на этикетку")

    monkeypatch.setattr(receipts_application, "tspl_job", broken)
    response = _accept(client, receipt["id"])

    assert response.status_code == 200, response.text
    assert response.json()["label_job_id"] is None
    assert response.json()["label_error"] == (
        "Партия принята, этикетка не поставлена в очередь: код не помещается на этикетку")
    with sessions() as session:
        assert session.scalars(select(LabelJobRow)).all() == []
        assert len(session.scalars(select(StockLotRow)).all()) == 1


@pytest.mark.parametrize("fields,detail", [
    ({"storage_location": " "}, "Укажите место"),
    ({"item_type": "", "storage_location": ""}, "Укажите тип и место"),
    ({"item_type": "", "name": "", "storage_location": ""}, "Укажите тип, наименование и место"),
    ({"quantity": "0"}, "кол-во должно быть больше нуля"),
    ({"article": "", "name": ""}, "Укажите наименование"),
    ({"labels": -1}, "Этикеток — от 0 до 50"),
    ({"labels": 51}, "Этикеток — от 0 до 50"),
    ({"item_type": " "}, "Укажите тип"),
    ({"name": ""}, "Укажите наименование"),
    ({"item_type": "", "name": ""}, "Укажите тип и наименование"),
    ({"item_type": "Разьемчик"}, "Тип «Разьемчик» не из списка: выберите тип из списка"),
])
def test_a_bad_line_is_422_and_nothing_is_saved(stand, fields, detail):
    client, sessions = stand
    receipt = _receipt(client)
    response = _accept(client, receipt["id"], **fields)
    assert response.status_code == 422
    assert response.json()["detail"] == detail
    with sessions() as session:
        assert session.scalars(select(StockLotRow)).all() == []
        assert session.scalars(select(LabelJobRow)).all() == []


@pytest.mark.parametrize("header,detail", [
    ({"upd_number": ""}, "Укажите № УПД поставки или «—», если УПД нет"),
    ({"scan_file": ""}, "Приложите скан или файл УПД поставки"),
])
def test_bought_material_needs_the_upd_number_and_its_scan(stand, header, detail):
    client, sessions = stand
    response = _accept(client, _receipt(client, **header)["id"])
    assert (response.status_code, response.json()["detail"]) == (422, detail)
    with sessions() as session:
        assert session.scalars(select(StockLotRow)).all() == []


def test_a_dash_upd_needs_no_scan_and_other_routes_need_no_upd(stand):
    client, _ = stand
    assert _accept(client, _receipt(client, upd_number="—", scan_file="")["id"]).status_code == 200
    bare = _receipt(client, upd_number="", scan_file="")
    response = _accept(client, bare["id"], grn_category="GOS", grn_context={"purpose": "Уборка"})
    assert response.status_code == 200, response.text


def test_type_is_kept_as_the_list_spells_it_old_spellings_and_stock_types_count(stand):
    client, sessions = stand
    receipt = _receipt(client)
    assert _accept(client, receipt["id"], item_type="ттк").json()["lot"]["item_type"] == "Термоусадочная трубка"
    assert _accept(client, receipt["id"], item_type="  соединитель ").json()["lot"]["item_type"] == "Соединитель"
    assert _accept(client, receipt["id"], item_type="Инструмент").status_code == 422
    with sessions() as session:
        lot = session.scalars(select(StockLotRow)).first()
        lot.item_type = "Инструмент"  # a type already on the stock stays in the list
        session.commit()
    assert _accept(client, receipt["id"], item_type="инструмент").json()["lot"]["item_type"] == "Инструмент"


def test_a_complete_line_is_accepted_with_type_name_and_place(stand):
    client, _ = stand
    response = _accept(client, _receipt(client)["id"], item_type="Соединитель", name="Вилка", storage_location="1F4")
    assert response.status_code == 200, response.text
    lot = response.json()["lot"]
    assert (lot["item_type"], lot["name"], lot["storage_location"]) == ("Соединитель", "Вилка", "1F4")


def test_line_purpose_falls_back_to_the_delivery_then_to_sklad(stand):
    client, _ = stand
    with_purpose = _receipt(client)
    without = _receipt(client, purpose="", upd_number="124")  # another УПД: the same one reopens its delivery
    assert _accept(client, with_purpose["id"], purpose="ВП-001").json()["lot"]["purpose"] == "ВП-001"
    assert _accept(client, with_purpose["id"]).json()["lot"]["purpose"] == "591К.3"
    assert _accept(client, without["id"]).json()["lot"]["purpose"] == "Склад"


def test_a_row_whose_answer_was_lost_is_found_by_its_acceptance_id_and_a_repeat_makes_no_second_lot(stand):
    client, sessions = stand
    receipt = _receipt(client)
    acceptance = str(uuid4())
    assert client.get(f"/api/stock/receipts/{receipt['id']}/acceptances/{acceptance}").status_code == 404
    first = client.post(f"/api/stock/receipts/{receipt['id']}/accept", json={**LINE, "acceptance_id": acceptance})
    assert first.status_code == 200, first.text
    found = client.get(f"/api/stock/receipts/{receipt['id']}/acceptances/{acceptance}")
    assert found.status_code == 200, found.text
    assert found.json()["lot"]["grn"] == first.json()["lot"]["grn"]
    assert found.json()["label_job_id"] == first.json()["label_job_id"]
    # the same body again: the same lot, nothing new on stock
    again = client.post(f"/api/stock/receipts/{receipt['id']}/accept", json={**LINE, "acceptance_id": acceptance})
    assert again.status_code == 200 and again.json()["lot"]["id"] == first.json()["lot"]["id"]
    # other data under the same id: refused, the lot is still found by the id
    other = client.post(f"/api/stock/receipts/{receipt['id']}/accept", json={**LINE, "quantity": "11", "acceptance_id": acceptance})
    assert other.status_code == 409 and "другие данные" in other.json()["detail"]
    with sessions() as session:
        assert len(session.scalars(select(StockLotRow)).all()) == 1
    # another delivery does not see this row
    second = _receipt(client, upd_number="124")
    assert client.get(f"/api/stock/receipts/{second['id']}/acceptances/{acceptance}").status_code == 404


def test_accept_into_an_unknown_delivery_is_404(stand):
    client, _ = stand
    assert _accept(client, uuid4()).status_code == 404


def _receiving_line(sessions, *, article="CON-001", status="В пути", order_number="СЧ-45", supplier="Другой"):
    with sessions() as session:
        session.add(ReceivingLineRow(
            id=uuid4(), source_event_id=uuid4(), source_idempotency_key=str(uuid4()), procurement_line_id=uuid4(),
            legacy_id="SM-17", status=status, version=1, created_at=NOW, warehouse="ЦАР", article=article, series="",
            name="Разъём", item_type="", purpose="", goal="", source_link="", supplier=supplier,
            ordered_quantity=Decimal("10"), unit="шт", quality_document_required=False, nonconformities=[],
            backorder_quantity=Decimal("0"), package="", warehouse_event_emitted=False, order_number=order_number,
        ))
        session.commit()


def test_a_line_awaited_in_receiving_asks_first_and_is_accepted_on_confirm(stand):
    client, sessions = stand
    _receiving_line(sessions, article="con 001")
    receipt = _receipt(client)

    asked = _accept(client, receipt["id"])
    assert asked.status_code == 409
    assert asked.json()["detail"] == "Позиция ожидается в Приёмке: заказ СЧ-45 (Другой). Принять здесь всё равно?"

    confirmed = _accept(client, receipt["id"], confirm_expected=True)
    assert confirmed.status_code == 200, confirmed.text


def test_guard_matches_the_supplier_too_and_skips_closed_lines(stand):
    client, sessions = stand
    _receiving_line(sessions, order_number="", supplier="ООО Ромашка Электро")
    _receiving_line(sessions, article="CON-002", status="Принято", order_number="СЧ-45")
    receipt = _receipt(client, invoice_number="")
    assert _accept(client, receipt["id"]).status_code == 409
    assert _accept(client, receipt["id"], article="CON-002").status_code == 200


# --- article autofill -------------------------------------------------------------------------------------------


def test_article_info_fills_from_the_last_lot_then_the_reference_db_then_purchasing(stand):
    client, sessions = stand
    with sessions() as session:
        session.add(ItemRow(id=uuid4(), name="Разъём N из номенклатуры", part_number="N-C58P", part_key="NC58P",
                            manufacturer="Амфенол", category="connector", item_type="", unit="шт", created_at=NOW))
        session.commit()

    only_sources = client.get("/api/stock/article-info?q=N-C58P").json()
    assert only_sources["info"]["series"] == "N"  # the code rule, before the nomenclature
    assert only_sources["info"]["name"] == "N-male RG-58"
    assert only_sources["info"]["manufacturer"] == "Амфенол"  # still empty after the rule
    assert only_sources["info"]["source"] == "разбор кода, номенклатура закупок"
    assert only_sources["places"] == [] and only_sources["expected"] is None

    receipt = _receipt(client)
    _accept(client, receipt["id"], article="N-C58P", name="Разъём N на кабель", manufacturer="", series="",
            datasheet="https://ds.example/n.pdf", storage_location="1F4", item_type="Коаксиальный соединитель")
    _accept(client, receipt["id"], article="N-C58P", name="Разъём N на кабель", storage_location="2A1",
            item_type="Коаксиальный соединитель")

    after = client.get("/api/stock/article-info?q=n-c58p&warehouse=ЦАР").json()
    # The last lot wins for the other fields; its «Разъём N на кабель» lacks male/female, so the full name replaces it
    # (owner 27.11: «где папа где мама»).
    assert after["info"]["name"] == "N-male RG-58"
    assert after["info"]["datasheet"] == ""  # the LAST lot had none, the first one is not read
    assert after["info"]["series"] == "N" and after["info"]["manufacturer"] == "Амфенол"
    assert after["info"]["expiry_date"] is None
    assert after["info"]["source"].startswith("партия PPM.26.000002")
    assert after["places"] == ["2A1", "1F4"]
    assert client.get("/api/stock/article-info?q=N-C58P&warehouse=ЖУК").json()["places"] == []


def test_article_info_reads_the_procurement_line_of_the_invoice_and_the_awaited_line(stand):
    client, sessions = stand
    with sessions() as session:
        session.add(ProcurementLineRow(
            id=uuid4(), source_event_id=uuid4(), source_idempotency_key=str(uuid4()), source_request_id=uuid4(),
            legacy_id="SM-20261001-01", revision="1", status="Заказано", version=1, created_at=NOW,
            request_date=date(2026, 10, 1), initiator="", department="", task_type="", designation="591К.3",
            priority="", delivery_point="", planned_date=date(2026, 10, 30), item_type="Кабель", category="cable",
            calculated_name="Кабель RG-58", calculated_quantity=Decimal("5"), calculated_unit="м",
            design_article="RG58-X", invoice_number="СЧ-45", supplier="ООО «Ромашка Электро»",
        ))
        session.commit()
    _receiving_line(sessions, article="RG58-X", order_number="", supplier="Кто-то")

    found = client.get("/api/stock/article-info", params={
        "q": "RG58-X", "supplier": "ООО Ромашка Электро", "invoice_number": "сч 45"}).json()
    assert {key: found["info"][key] for key in ("name", "item_type", "unit", "source")} == {
        "name": "Кабель RG-58", "item_type": "Кабель", "unit": "м", "source": "строка закупки SM-20261001-01"}
    assert found["expected"] is None  # another supplier, no number of this invoice

    _receiving_line(sessions, article="RG58-X", order_number="СЧ-45", supplier="Кто-то")
    found = client.get("/api/stock/article-info", params={"q": "RG58-X", "invoice_number": "СЧ-45"}).json()
    assert found["expected"] == {"order_number": "СЧ-45", "supplier": "Кто-то"}


# --- УПД scan ---------------------------------------------------------------------------------------------------

UPD_TEXT = [
    "Счет-фактура № 123 от 20.10.2026 (1)",
    "Продавец: ООО «Ромашка Электро» (2)",
    "ИНН/КПП продавца: 7701234560/770101001 (2б)",
    "Основание передачи: Счёт № СЧ-45 от 01.10.2026",
    "К платёжно-расчётному документу № 916 от 19.10.2026, № 917 от 20.10.2026 (5)",
]


def _scan(client, name: str, content: bytes, kind: str) -> dict:
    """«Файл…»: the scan is stored with a done job, read after the answer (26.10); the poll gives the result."""
    job = client.post("/api/stock/receipts/scan", files={"file": (name, content, kind)})
    assert job.status_code == 200, job.text
    assert job.json()["status"] == "done" and job.json()["scan_file"].startswith("/api/stock/receipts/files/")
    polled = client.get(f"/api/stock/receipts/scan-jobs/{job.json()['id']}").json()
    assert polled["recognising"] is False
    return polled["result"]


def test_scan_of_a_pdf_with_text_is_stored_and_recognised(stand):
    client, _ = stand
    body = _scan(client, "упд.pdf", identity_pdf(UPD_TEXT), "application/pdf")
    assert body["recognised"] == {
        "supplier": "ООО «Ромашка Электро»", "inn": "7701234560", "upd_number": "123", "upd_date": "2026-10-20",
        "invoice_number": "СЧ-45", "invoice_date": "2026-10-01",
        "prd_number": "916, 917", "prd_date": "2026-10-19",  # the payment document, not the invoice
    }
    assert body["lines"] == [] and body["note"] == "В тексте PDF не нашлось строк таблицы"
    assert body["scan_file"].startswith("/api/stock/receipts/files/")
    served = client.get(body["scan_file"])
    assert served.status_code == 200 and served.headers["content-type"] == "application/pdf"
    assert _receipt(client, scan_file=body["scan_file"])["scan_file"] == body["scan_file"]


def test_scan_of_a_picture_is_stored_and_asks_to_type_the_header(stand, monkeypatch):
    client, _ = stand
    monkeypatch.setattr(receipt_ocr, "ocr_text", lambda content, kind: "")  # OCR read nothing on the picture
    body = _scan(client, "photo.png", PNG, "image/png")
    assert NO_TEXT == "Текст не распознан — заполните вручную" and body["note"] == NO_TEXT + ". На картинке не нашлось текста УПД"
    assert body["recognised"]["upd_number"] == "" and body["recognised"]["upd_date"] is None


def test_scan_refuses_what_is_not_a_pdf_or_a_picture(stand):
    client, _ = stand
    response = client.post("/api/stock/receipts/scan", files={"file": ("x.html", b"<html></html>", "text/html")})
    assert response.status_code == 422
    assert response.json()["detail"] == "Скан УПД — файл PDF, JPG или PNG"
    assert client.post("/api/stock/receipts/scan", json={}).status_code == 422


def test_scan_takes_header_and_lines_of_the_upd_purchasing_already_holds(stand):
    client, sessions = stand
    with sessions() as session:
        session.add(UpdDocumentRow(
            id="edo-1", origin="edo", file_name="x.xml", status="Разобран", number="123", doc_date=date(2026, 10, 21),
            seller_name="ООО \"Ромашка Электро\"", seller_inn="7701234560", synced_at=NOW, created_at=NOW,
            basis="Счёт № СЧ-45 от 01.10.2026",
        ))
        session.flush()
        for seq, (article, quantity) in enumerate((("CON-001", Decimal("10")), ("CON-002", Decimal("2.5")))):
            session.add(UpdLineRow(id=uuid4(), document_id="edo-1", source="google", seq=seq, name=f"Разъём {seq}",
                                   article=article, unit="шт", quantity=quantity))
        session.commit()

    body = _scan(client, "упд.pdf", identity_pdf(UPD_TEXT[:1]), "application/pdf")

    assert body["recognised"]["supplier"] == "ООО \"Ромашка Электро\""
    assert body["recognised"]["upd_date"] == "2026-10-21"
    assert body["recognised"]["invoice_number"] == "СЧ-45"
    assert [{key: row[key] for key in ("article", "name", "quantity", "unit", "upd_name")} for row in body["lines"]] == [
        {"article": "CON-001", "name": "Разъём 0", "quantity": "10", "unit": "шт", "upd_name": "Разъём 0"},
        {"article": "CON-002", "name": "Разъём 1", "quantity": "2.5", "unit": "шт", "upd_name": "Разъём 1"},
    ]
    assert all(row["original"]["learning_eligible"] is False for row in body["lines"])
    assert all(row["source_line_key"].startswith("registry:") for row in body["lines"])


OCR_ROWS = (Path(__file__).parent / "fixtures" / "upd-1788-ocr-rows.txt").read_text(encoding="utf-8")


OCR_CHECK = ("Проверьте количество: 6 строк — кол-во × цена не равно сумме или прочитано не всё")  # made-up sums


def test_scan_without_a_registry_upd_reads_the_rows_off_the_scan_and_snaps_known_articles(stand, monkeypatch):
    """Owner 23.10, the first real scan: the article from the name, the roll length × the rolls (26.10: a tape's
    «9мм*16м» is its size — it stays 2 шт)."""
    client, sessions = stand
    monkeypatch.setattr(app.state, "references_uow_factory", None, raising=False)
    monkeypatch.setattr(receipt_ocr, "ocr_text", lambda content, kind: "\n".join([*UPD_TEXT, OCR_ROWS]))
    with sessions() as session:
        session.add(ItemRow(id=uuid4(), name="Лента самоклеющаяся 12 мм", part_number="TP-I120EW", part_key="TPI120EW",
                            manufacturer="", category="other", item_type="", unit="м", created_at=NOW))
        session.commit()

    body = _scan(client, "скан.png", PNG, "image/png")

    assert body["recognised"]["upd_number"] == "123"
    assert body["note"] == "Строки прочитаны со скана (6) — сверьте артикулы и количество. " + OCR_CHECK
    assert [(line["article"], line["quantity"], line["unit"], line["packs"], line["pack"]) for line in body["lines"]] == [
        ("МТ-2К 6,4/3,2 белая", "300", "м", "3", "100 м"),
        ("МТ-2К 4,8/2,4 белая", "300", "м", "3", "100 м"),
        ("МТ-2К 3,2/1,6 белая", "600", "м", "3", "200 м"),
        ("МТ-2К 2,4/1,2 белая", "600", "м", "3", "200 м"),
        ("Тр-I090EW", "2", "шт", "", ""),
        ("TP-I120EW", "2", "шт", "", ""),
    ]
    assert body["lines"][5]["source"] == "скан УПД, артикул из номенклатуры закупок"
    assert body["lines"][0]["supplier_code"] == "00-00042353" and body["lines"][0]["pack_kind"] == "рул."


def test_scan_rows_come_even_when_the_header_is_not_read(stand, monkeypatch):
    client, _ = stand
    monkeypatch.setattr(app.state, "references_uow_factory", None, raising=False)
    monkeypatch.setattr(receipt_ocr, "ocr_text", lambda content, kind: OCR_ROWS)
    body = _scan(client, "скан.png", PNG, "image/png")
    assert len(body["lines"]) == 6
    assert body["note"] == "Шапка не распознана — заполните вручную. Строки прочитаны со скана (6) — сверьте артикулы и количество. " + OCR_CHECK


def test_upd_text_reads_word_dates_and_a_seller_without_marks():
    found = parse_upd_text("Универсальный передаточный документ № А-77 от 5 октября 2026 г.\nПродавец ООО Альфа")
    assert (found.upd_number, found.upd_date, found.supplier) == ("А-77", date(2026, 10, 5), "ООО Альфа")


# --- read model -------------------------------------------------------------------------------------------------


def test_lot_list_scan_and_journal_show_the_delivery(stand):
    client, _ = stand
    receipt = _receipt(client, invoice_number="", invoice_date=None)
    _accept(client, receipt["id"])
    client.post("/api/stock/batches", json=quick_payload({"items": [{"article": "OLD-1", "quantity": "1", "storage_location": "1F4"}]}))

    lots = {lot["article"]: lot for lot in client.get("/api/stock").json()["lots"]}
    assert lots["CON-001"]["receipt"]["upd_number"] == "123"
    assert lots["OLD-1"]["receipt"] is None
    scanned = client.get("/api/stock/scan?code=PPM.26.000001").json()["lots"]
    assert scanned[0]["receipt"]["id"] == receipt["id"]

    events = [row["event"] for row in client.get("/api/stock/journal").json()["rows"]]
    assert "Внесено вручную: +10 · место 2A1 · Приход: ООО «Ромашка Электро» · УПД 123 от 20.10.2026" in events
    assert "Внесено вручную: +1 · место 1F4" in events
    assert "Поставка заведена: склад ЦАР · Приход: ООО «Ромашка Электро» · УПД 123 от 20.10.2026" in events


def test_journal_text_names_invoice_and_leaves_out_empty_parts():
    from app.modules.warehouse.journal import event_text

    details = {"quantity": "2", "storage_location": "1F4", "receipt_id": "x", "supplier": "", "upd_number": "",
               "upd_date": "", "invoice_number": "С-1", "invoice_date": "2026-10-01"}
    assert event_text("warehouse.manually_received", details) == "Внесено вручную: +2 · место 1F4 · счёт С-1 от 01.10.2026"


def _jpeg(fmt: str = "JPEG") -> bytes:
    from io import BytesIO

    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", (40, 60), "white").save(buffer, fmt)
    return buffer.getvalue()


def test_scan_merge_glues_stored_sheets_into_one_pdf(stand, monkeypatch):
    from io import BytesIO

    from pypdf import PdfReader

    client, _ = stand
    monkeypatch.setattr(receipt_ocr, "ocr_text", lambda content, kind: "")
    first = _scan(client, "упд.pdf", _jpeg("PDF"), "application/pdf")
    second = _scan(client, "лист2.jpg", _jpeg(), "image/jpeg")
    response = client.post("/api/stock/receipts/scan-merge", json={"files": [first["scan_file"], second["scan_file"]]})
    assert response.status_code == 200, response.text
    job = response.json()
    assert (job["status"], job["recognising"]) == ("done", False), "the sheets' readings combined at once"
    body = job["result"]
    assert set(body) == {"scan_file", "recognised", "source_supplier", "lines", "note", "failure"} and body["scan_file"] == job["scan_file"]
    assert body["scan_file"] not in (first["scan_file"], second["scan_file"])
    served = client.get(body["scan_file"])
    assert served.headers["content-type"] == "application/pdf"
    assert len(PdfReader(BytesIO(served.content)).pages) == 2


def test_scan_merge_refuses_a_foreign_link_and_a_wrong_count(stand):
    client, _ = stand
    one = _scan(client, "упд.pdf", _jpeg("PDF"), "application/pdf")["scan_file"]
    ghost = f"/api/stock/receipts/files/{uuid4()}"
    for links in ([one, ghost], [one, "http://evil/x"], [one], [one] * 21):
        response = client.post("/api/stock/receipts/scan-merge", json={"files": links})
        assert response.status_code == 422, links
        assert any("а" <= ch.lower() <= "я" for ch in response.json()["detail"])
    assert response.json()["detail"] == "Листов 21, а склеить можно от 2 до 20"


def test_the_screens_refuse_as_many_sheets_as_the_server():
    from pathlib import Path

    from app.modules.warehouse.receipts_application import SCAN_PAGES_MAX

    screen = (Path(__file__).parents[3] / "frontend" / "src" / "useUpdScan.ts").read_text(encoding="utf-8")
    assert f"export const SHEETS_MAX = {SCAN_PAGES_MAX};" in screen


def _blank_pdf(pages: int) -> bytes:
    from io import BytesIO

    from pypdf import PdfWriter

    writer, buffer = PdfWriter(), BytesIO()
    for _ in range(pages):
        writer.add_blank_page(595, 842)
    writer.write(buffer)
    return buffer.getvalue()


def test_scan_merge_counts_the_pages_of_all_the_sheets(stand, monkeypatch):
    client, _ = stand
    monkeypatch.setattr(receipt_ocr, "ocr_text", lambda content, kind: "")
    long = _scan(client, "упд.pdf", _blank_pdf(150), "application/pdf")["scan_file"]
    short = _scan(client, "лист.pdf", _blank_pdf(50), "application/pdf")["scan_file"]
    assert client.post("/api/stock/receipts/scan-merge", json={"files": [long, short]}).status_code == 200
    refused = client.post("/api/stock/receipts/scan-merge", json={"files": [long, short, short]})
    assert refused.status_code == 422
    assert refused.json()["detail"] == "В склеенном скане больше 200 страниц — склеить можно до 200"


def test_a_scan_picture_with_too_many_pixels_is_refused_not_kept(stand):
    from io import BytesIO

    from PIL import Image

    client, _ = stand
    buffer = BytesIO()
    Image.new("1", (20_000, 10_000)).save(buffer, "PNG")  # 200 million: more than Pillow itself opens
    refused = client.post("/api/stock/receipts/scan", files={"file": ("упд.png", buffer.getvalue(), "image/png")})
    assert refused.status_code == 422, refused.text
    assert "слишком большая" in refused.json()["detail"] and "больше 178 Мп" in refused.json()["detail"]


# --- «Закрыть поставку…» (migration 0264) -----------------------------------------------------------------------


def _scanned_delivery(client, sessions, lines=2):
    from dataclasses import replace

    from app.modules.warehouse.infrastructure import WarehouseReceiptFileRow
    from app.modules.warehouse.receipt_scan import RecognisedUpd
    from app.modules.warehouse.scan_reading import ScanReading, reading_json
    from app.modules.warehouse.upd_lines import UpdLine

    file_id = uuid4()
    line = UpdLine(article="CON-001", name="Разъём", quantity=Decimal("10"), unit="шт", invoice_quantity=Decimal("10"),
                   invoice_unit="шт")
    scanned = tuple(replace(line, article=f"CON-00{index + 1}") for index in range(lines))
    with sessions() as session:
        session.add(WarehouseReceiptFileRow(id=file_id, file_name="УПД.pdf", content_type="application/pdf", size=1,
                                            content=b"%", uploaded_by="Кладовщик", uploaded_at=NOW,
                                            recognition=reading_json(ScanReading(RecognisedUpd(), scanned))))
        session.commit()
    return _receipt(client, scan_file=f"/api/stock/receipts/files/{file_id}")


def test_closing_a_delivery_needs_a_reason_is_journaled_and_takes_it_out_of_the_list(stand):
    client, sessions = stand
    receipt = _scanned_delivery(client, sessions, lines=3)
    assert _accept(client, receipt["id"], labels=0, article="CON-001").status_code == 200
    state = client.get(f"/api/stock/receipts/{receipt['id']}/unaccepted").json()
    assert state == {"lines": 3, "accepted": 1, "missing": ["CON-002 — Разъём", "CON-003 — Разъём"], "finished": False}
    assert client.post(f"/api/stock/receipts/{receipt['id']}/close", json={"reason": "  "}).status_code == 422
    assert client.post(f"/api/stock/receipts/{receipt['id']}/close", json={}).status_code == 422
    listed = lambda: {row["id"]: (row["continuable"], row["closed"])  # noqa: E731
                      for row in client.get("/api/stock/receipts").json()["receipts"]}
    assert listed()[receipt["id"]] == (True, False)
    with sessions() as session:
        lots_before = session.scalars(select(StockLotRow.inbound)).all()
    done = client.post(f"/api/stock/receipts/{receipt['id']}/close", json={"reason": "Две строки приняты отдельно"})
    assert done.status_code == 200, done.text
    assert listed()[receipt["id"]] == (False, True)
    again = client.post(f"/api/stock/receipts/{receipt['id']}/close", json={"reason": "ещё раз"})
    assert again.status_code == 409
    with sessions() as session:
        assert session.scalars(select(StockLotRow.inbound)).all() == lots_before  # no stock moved
        [event] = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "warehouse.receipt_closed")).all()
    assert event.details["reason"] == "Две строки приняты отдельно"
    assert (event.details["lines"], event.details["accepted"]) == (3, 1)
    assert event_text("warehouse.receipt_closed", event.details).startswith(
        "Поставка закрыта: принято 1 из 3; не принята: CON-002 — Разъём; CON-003 — Разъём · причина: Две строки")


def test_a_closed_delivery_is_not_joined_again_and_takes_no_lines(stand):
    client, sessions = stand
    receipt = _scanned_delivery(client, sessions)
    assert client.post(f"/api/stock/receipts/{receipt['id']}/close", json={"reason": "Скан посчитан неверно"}).status_code == 200
    refused = _accept(client, receipt["id"], labels=0)
    assert refused.status_code == 409 and refused.json()["detail"] == (
        "Поставка закрыта (Скан посчитан неверно). Чтобы принять оставшееся, начните новую поставку с тем же УПД.")
    again = client.post("/api/stock/receipts", json={**HEADER, "scan_file": receipt["scan_file"]}).json()
    assert again["found"] is False and again["id"] != receipt["id"]  # the same УПД opens a new delivery


def test_a_finished_delivery_cannot_be_closed_and_a_closed_one_keeps_its_header(stand):
    client, sessions = stand
    done = _scanned_delivery(client, sessions, lines=1)
    assert _accept(client, done["id"], labels=0, article="CON-001").status_code == 200
    assert client.get(f"/api/stock/receipts/{done['id']}/unaccepted").json()["finished"] is True
    refused = client.post(f"/api/stock/receipts/{done['id']}/close", json={"reason": "лишнее"})
    assert refused.status_code == 409 and refused.json()["detail"] == "Поставка принята целиком — закрывать нечего"
    other = _scanned_delivery(client, sessions, lines=2)
    assert client.post(f"/api/stock/receipts/{other['id']}/close", json={"reason": "Строку приняли отдельно"}).status_code == 200
    edited = client.put(f"/api/stock/receipts/{other['id']}", json={**HEADER, "version": 2})
    assert edited.status_code == 409 and "Поставка закрыта (Строку приняли отдельно)" in edited.json()["detail"]


def test_closing_needs_the_edit_right_a_known_delivery_and_a_reason_of_sane_length(stand):
    client, sessions = stand
    receipt = _scanned_delivery(client, sessions)
    assert client.post(f"/api/stock/receipts/{uuid4()}/close", json={"reason": "x"}).status_code == 404
    assert client.get(f"/api/stock/receipts/{uuid4()}/unaccepted").status_code == 404
    long = client.post(f"/api/stock/receipts/{receipt['id']}/close", json={"reason": "я" * 501})
    assert long.status_code == 422 and long.json()["detail"] == "Причина закрытия — не длиннее 500 знаков"
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(name="Наблюдатель", department="Склад"), email="viewer@example.test",
        roles=frozenset({"viewer"}), permissions={"warehouse": "view"})
    assert client.post(f"/api/stock/receipts/{receipt['id']}/close", json={"reason": "Нет прав"}).status_code == 403


def test_one_lot_closes_only_one_scan_line_and_a_repeated_article_counts_twice(stand):
    from dataclasses import replace

    from app.modules.warehouse.infrastructure import WarehouseReceiptFileRow
    from app.modules.warehouse.receipt_scan import RecognisedUpd
    from app.modules.warehouse.scan_reading import ScanReading, reading_json
    from app.modules.warehouse.upd_lines import UpdLine

    client, sessions = stand
    file_id = uuid4()
    line = UpdLine(article="CON-001", name="Разъём", quantity=Decimal("10"), unit="шт", invoice_quantity=Decimal("10"),
                   invoice_unit="шт", supplier_code="SUP-1")
    scanned = (line, replace(line), replace(line, article="CON-002", name="Клемма"))  # CON-001 twice
    with sessions() as session:
        session.add(WarehouseReceiptFileRow(id=file_id, file_name="УПД.pdf", content_type="application/pdf", size=1,
                                            content=b"%", uploaded_by="Кладовщик", uploaded_at=NOW,
                                            recognition=reading_json(ScanReading(RecognisedUpd(), scanned))))
        session.commit()
    receipt = _receipt(client, scan_file=f"/api/stock/receipts/files/{file_id}")
    assert _accept(client, receipt["id"], labels=0, article="CON-001").status_code == 200
    state = client.get(f"/api/stock/receipts/{receipt['id']}/unaccepted").json()
    assert (state["accepted"], state["missing"]) == (1, ["CON-001 — Разъём", "CON-002 — Клемма"])


def test_a_new_delivery_of_the_same_upd_gets_the_lots_of_the_closed_one(stand):
    client, sessions = stand
    receipt = _scanned_delivery(client, sessions, lines=3)
    assert _accept(client, receipt["id"], labels=0, article="CON-001").status_code == 200
    assert client.post(f"/api/stock/receipts/{receipt['id']}/close", json={"reason": "Остальное пришло отдельно"}).status_code == 200
    again = client.post("/api/stock/receipts", json={**HEADER, "scan_file": receipt["scan_file"]}).json()
    assert again["found"] is False and again["id"] != receipt["id"]
    assert [(lot["article"], bool(lot["delivery_closed_at"])) for lot in again["earlier"]] == [("CON-001", True)]
    shown = client.get(f"/api/stock/receipts/{again['id']}").json()
    assert [lot["article"] for lot in shown["earlier"]] == ["CON-001"]
    assert client.get(f"/api/stock/receipts/{receipt['id']}").json()["earlier"] == []  # the new one has no lots yet


def test_close_takes_the_delivery_lock_and_counts_in_the_same_transaction(stand, monkeypatch):
    from app.modules.warehouse import receipt_learning, receipts_application

    client, sessions = stand
    receipt = _scanned_delivery(client, sessions)
    order: list[str] = []
    real_lock, real_count = receipt_learning.lock_acceptance, receipts_application._unaccepted_in

    def lock(session, receipt_id):
        order.append("lock")
        return real_lock(session, receipt_id)

    def count(uow, found):
        order.append("count")
        return real_count(uow, found)

    monkeypatch.setattr(receipt_learning, "lock_acceptance", lock)
    monkeypatch.setattr(receipts_application, "_unaccepted_in", count)
    assert client.post(f"/api/stock/receipts/{receipt['id']}/close", json={"reason": "Две строки лишние"}).status_code == 200
    assert order == ["lock", "count"]


# --- OLD · старые остатки (без документов), 0266 ---------------------------------------------------------------


def test_an_old_balance_needs_no_upd_continues_the_old_numbers_and_says_it_was_not_inspected(stand):
    client, sessions = stand
    with sessions() as session:
        # A lot carried over at the start (no registry row after 0218) and the manual queue behind it.
        session.add(StockLotRow(id=uuid4(), version=1, warehouse="ЦАР", grn="OLD.26.0000041", package="", article="X",
                                series="", name="Перенесённый", item_type="Соединитель", purpose="Склад", unit="шт",
                                storage_location="1A1", inbound=1, written_off=0, reserved=0, source_receiving_ids=[]))
        session.commit()
    bare = _receipt(client, upd_number="", upd_date=None, supplier="", invoice_number="", invoice_date=None, scan_file="")
    first = _accept(client, bare["id"], grn_category="OLD")
    second = _accept(client, bare["id"], grn_category="OLD", article="CON-002")
    assert (first.status_code, second.status_code) == (200, 200), first.text
    lots = [first.json()["lot"], second.json()["lot"]]
    assert [lot["grn"] for lot in lots] == ["OLD.26.0000042", "OLD.26.0000043"]
    assert {(lot["grn_category"], lot["quality_state"]) for lot in lots} == {("OLD", "NOT_REQUIRED")}
    with sessions() as session:
        stored = session.scalars(select(StockLotRow).where(StockLotRow.grn == "OLD.26.0000042")).one()
        assert stored.quality_basis == "Без ВК: старый остаток, документов поставщика нет"
    # A «—» delivery is fine too.
    assert _accept(client, _receipt(client, upd_number="—", invoice_number="", scan_file="")["id"],
                   grn_category="OLD").status_code == 200


def test_an_old_balance_is_refused_on_a_delivery_with_a_upd(stand):
    client, sessions = stand
    response = _accept(client, _receipt(client)["id"], grn_category="OLD")
    assert response.status_code == 422
    assert response.json()["detail"].startswith("У поставки есть УПД № 123: это покупка, а не старый остаток")
    invoice = _accept(client, _receipt(client, upd_number="", scan_file="")["id"], grn_category="OLD")
    assert invoice.json()["detail"].startswith("У поставки есть счёт № СЧ-45: это покупка")
    with sessions() as session:
        assert session.scalars(select(StockLotRow)).all() == []


def test_a_line_awaited_in_receiving_is_never_an_old_balance_even_confirmed(stand):
    client, sessions = stand
    _receiving_line(sessions, article="con 001")  # ordered from «Другой»
    bare = _receipt(client, upd_number="", upd_date=None, supplier="Другой", invoice_number="", invoice_date=None, scan_file="")
    for confirm in (False, True):
        response = _accept(client, bare["id"], grn_category="OLD", confirm_expected=confirm)
        assert response.status_code == 422, response.text
        assert response.json()["detail"] == "Позиция ожидается в Приёмке по заказу СЧ-45: закупку не принять как старый остаток (OLD)"


def test_an_old_balance_of_an_article_on_order_asks_naming_the_order_and_leaves_the_order_waiting(stand):
    """Empty header (no supplier, no invoice): the article alone finds the awaited line. Refused until confirmed; the
    confirmation is «это старый остаток, а не эта поставка» — the «Приёмка» line stays as it was."""
    client, sessions = stand
    _receiving_line(sessions, article="con 001")
    with sessions() as session:
        before = session.execute(select(ReceivingLineRow.status, ReceivingLineRow.version)).one()
    bare = _receipt(client, upd_number="", upd_date=None, supplier="", invoice_number="", invoice_date=None, scan_file="")
    asked = _accept(client, bare["id"], grn_category="OLD")
    assert asked.status_code == 409
    assert asked.json()["detail"] == ("Позиция ожидается в Приёмке: заказ СЧ-45 (Другой), 10 шт. Это старый остаток, а не "
                                      "эта поставка? Подтвердите — поставка из Приёмки останется ждать")
    with sessions() as session:
        assert session.scalars(select(StockLotRow)).all() == []
    confirmed = _accept(client, bare["id"], grn_category="OLD", confirm_expected=True)
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["lot"]["grn"].startswith("OLD.26.")
    with sessions() as session:
        assert session.execute(select(ReceivingLineRow.status, ReceivingLineRow.version)).one() == before


def test_a_delivery_with_old_lots_takes_no_upd_or_invoice_afterwards(stand):
    client, _ = stand
    bare = _receipt(client, upd_number="", upd_date=None, supplier="", invoice_number="", invoice_date=None, scan_file="")
    assert _accept(client, bare["id"], grn_category="OLD").status_code == 200
    header = {**HEADER, "upd_number": "", "upd_date": None, "supplier": "", "invoice_number": "", "invoice_date": None,
              "scan_file": ""}
    for change, word in (({"upd_number": "777"}, "УПД № 777"), ({"invoice_number": "СЧ-9"}, "счёт № СЧ-9")):
        refused = client.put(f"/api/stock/receipts/{bare['id']}", json={**header, **change, "version": bare["version"]})
        assert refused.status_code == 422
        assert refused.json()["detail"] == (f"В поставке уже приняты старые остатки (OLD) без документов: {word} ей не "
                                            "добавить — оформите покупку отдельной поставкой")
    # The rest of the header stays editable; «—» is no document.
    edited = client.put(f"/api/stock/receipts/{bare['id']}", json={**header, "upd_number": "—", "version": bare["version"]})
    assert edited.status_code == 200, edited.text
