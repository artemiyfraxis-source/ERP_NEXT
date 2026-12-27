"""«Обновить из расчёта»: КБ, которой в расчёте больше нет (обход 26.12.2026, MISS-projects-1), и молчание о прочем.

Расчёт — подставной (`FakeSheets`), обновление идёт через `POST /load`, как с экрана."""

import base64
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select, update
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.fulfillment.application import VersionedFulfillmentCommand, active_kit_reserves, cancel_fulfillment
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.production.infrastructure import ProductionArchiveItemRow, SqlAlchemyProductionUnitOfWork
from app.modules.requests.google_sheets import NOT_CONFIGURED
from app.modules.requests.application import CalcSheetError
from app.modules.shipping.infrastructure import FinishedGoodRow, SqlAlchemyShippingUnitOfWork
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.kitsets import KitLot
from app.modules.warehouse.domain import StockLot
from app.shared.clock import shop_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import AuditEventRow, create_schema
from app.workflows import project_kitset as flow
from app.workflows.kitset_refresh import LEFT_REASON
from tests.factories import Actor
from tests.techcards.calc_sheets import FakeSheets, calc_sheets

PROJECT = "708К.4"
URL = f"/api/techcards/kitsets/{PROJECT}"
CALC = "https://docs.google.com/spreadsheets/d/1AbC-calc_id/edit#gid=0"
NOW = datetime(2026, 12, 26, 10, 0)
ACTOR = Actor(id=UUID("40000000-0000-0000-0000-000000000001"), name="Технолог", department="Производство")
STATE = ("production_uow_factory", "techcards_uow_factory", "fulfillment_uow_factory", "shipping_uow_factory")


def _sheets(*kbs, per="2", run="10", customer="ООО Заказчик"):
    """Расчёт с включёнными `kbs` («Вкл. в расчет?» = 1), остальные — 0."""
    sheets = calc_sheets(customer=customer)
    for row in sheets["ЗКЗ"][5:]:
        row[4] = "1" if row[1].upper() in kbs else "0"
        if row[1] == "кб1":
            row[3] = run
    for row in sheets["СПЯ"]:
        if row[1] == "43025-0400":
            row[4] = per
    return FakeSheets(sheets)


@pytest.fixture()
def stand():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    event.listen(engine, "connect", lambda connection, _record: connection.execute("PRAGMA foreign_keys=ON"))
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    app.state.production_uow_factory = lambda: SqlAlchemyProductionUnitOfWork(sessions)
    app.state.techcards_uow_factory = lambda: SqlAlchemyTechcardsUnitOfWork(sessions)
    app.state.fulfillment_uow_factory = lambda: SqlAlchemyFulfillmentUnitOfWork(sessions)
    app.state.shipping_uow_factory = lambda: SqlAlchemyShippingUnitOfWork(sessions)
    app.state.kitset_sheets_reader = _sheets("КБ1", "КБ2")
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=ACTOR, email="engineer@example.test", roles=frozenset({"engineer"}), permissions={"projects": "edit"})
    app.dependency_overrides[shop_now] = lambda: NOW
    client = TestClient(app)
    assert client.post("/api/techcards/kitsets/load", json={"url": CALC}).status_code == 200
    yield client, sessions
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(shop_now, None)
    for name in (*STATE, "kitset_sheets_reader"):
        delattr(app.state, name)
    engine.dispose()


def _refresh(client, *kbs, **cells):
    app.state.kitset_sheets_reader = _sheets(*kbs, **cells)
    answer = client.post("/api/techcards/kitsets/load", json={"url": CALC, "number": PROJECT})
    assert answer.status_code == 200, answer.text
    return answer.json()["res"]


def _stored():
    with app.state.techcards_uow_factory() as uow:
        return uow.kitsets.get(PROJECT)


def _goods():
    with app.state.shipping_uow_factory() as uow:
        return sorted(good.item_index for good in uow.goods.for_project(PROJECT))


def _journal():
    with app.state.production_uow_factory() as uow:
        return [(item.item_index, item.field, item.text) for item in uow.plan_events.list(project=PROJECT)]


def _send(index):
    flow.issue_from_kitset(_stored(), date(2027, 1, 15), ACTOR, NOW, app.state.fulfillment_uow_factory, indexes=[index])


def test_a_kb_nothing_holds_leaves_the_order_and_stays_in_the_card(stand):
    client, _sessions = stand
    attached = client.post(f"{URL}/documents", json={
        "index": "КБ2", "file_name": "Чертёж.pdf", "content_b64": base64.b64encode(b"%PDF-1.4").decode()})
    assert attached.status_code == 201

    res = _refresh(client, "КБ1")

    assert res["notes"] == ["КБ2 больше нет в расчёте — снята с заказа. Состав, КД и ТК остались в карточке; "
                            "нужна — «Где сейчас» → «⋯» → «Вернуть в заказ…»."]
    assert res["assemblies"] == 1
    card = client.get(URL).json()
    kb2 = next(item for item in card["assemblies"] if item["index"] == "КБ2")
    assert kb2["excluded"]["reason"] == LEFT_REASON and kb2["excluded"]["who"] == "Технолог"
    assert [row["art"] for row in kb2["components"]] == ["43030-0007"] and len(kb2["kd"]) == 1
    assert _goods() == ["КБ1"]
    assert _journal() == [("КБ2", "kb_excluded", f"КБ2 снята с заказа: {LEFT_REASON}")]


def test_a_second_refresh_says_and_writes_nothing(stand):
    client, sessions = stand
    _refresh(client, "КБ1")
    version, journal = _stored().version, _journal()

    def audited():
        with sessions() as session:
            return session.scalar(select(func.count()).select_from(AuditEventRow))

    before = audited()
    assert _refresh(client, "КБ1")["notes"] == []
    assert (_stored().version, _journal(), audited()) == (version, journal, before)


def test_a_kit_request_keeps_the_kb_in_the_order_and_is_named(stand):
    client, _sessions = stand
    _send("КБ2")

    first, second = _refresh(client, "КБ1"), _refresh(client, "КБ1")

    words = ("КБ2 больше нет в расчёте, в заказе оставлена: "
             "заявка на комплектацию REQ.26.0000001 (Не начата)")
    assert first["notes"] == second["notes"] == [
        f"{words}. Если КБ не нужна, отмените это и снимите её: «Где сейчас» → «⋯» → «Снять с заказа…»."]
    assert [item.index for item in _stored().live_assemblies] == ["КБ1", "КБ2"] and _goods() == ["КБ1", "КБ2"]
    assert _journal() == [("КБ2", "kb_missing_in_calc", words)]  # one row per departure, not per refresh
    with app.state.fulfillment_uow_factory() as uow:
        [request] = uow.fulfillment.list(limit=5)
    assert request.status.value == "Новая"  # never cancelled by the refresh

    # The request is cancelled by a person: the next refresh takes the КБ out of the order.
    cancel_fulfillment(VersionedFulfillmentCommand(request.id, request.version, ACTOR, NOW), app.state.fulfillment_uow_factory())
    assert "снята с заказа" in _refresh(client, "КБ1")["notes"][0]
    assert [item.index for item in _stored().live_assemblies] == ["КБ1"]


def test_a_kept_kb_that_is_in_the_calculation_again_closes_the_journal_pair(stand):
    client, _sessions = stand
    _send("КБ2")
    _refresh(client, "КБ1")
    assert _refresh(client, "КБ1", "КБ2")["notes"] == []
    _refresh(client, "КБ1")
    assert [field for _kb, field, _text in _journal()] == ["kb_missing_in_calc", "kb_back_in_calc", "kb_missing_in_calc"]


@pytest.mark.parametrize("values", [{"accepted": Decimal("2")}, {"accepted": Decimal("2"), "shipped": Decimal("2"), "sent": Decimal("2")}],
                         ids=["принята", "отгружена"])
def test_accepted_or_shipped_goods_keep_the_kb_for_good(stand, values):
    client, sessions = stand
    with sessions() as session:
        session.execute(update(FinishedGoodRow).where(FinishedGoodRow.item_index == "КБ2").values(**values))
        session.commit()

    [note] = _refresh(client, "КБ1")["notes"]

    assert note.startswith("КБ2 больше нет в расчёте, в заказе оставлена: в готовой продукции уже есть движение: принято 2 шт")
    assert "снимите" not in note  # goods that moved never leave the order
    assert [item.index for item in _stored().live_assemblies] == ["КБ1", "КБ2"] and _goods() == ["КБ1", "КБ2"]


def test_a_goods_row_held_by_a_row_the_check_does_not_read_keeps_the_kb_and_never_fails_the_refresh(stand):
    client, sessions = stand
    with sessions() as session:
        good_id = session.scalar(select(FinishedGoodRow.id).where(FinishedGoodRow.item_index == "КБ2"))
        session.add(ProductionArchiveItemRow(
            id=good_id, finished_good_id=good_id, project=PROJECT, item_index="КБ2", product_designation="ABC",
            item_serial=1, factory_number="FRX.2612.ABC.1", status="Сдано на ГП",
            reason="Отгружено до заводских номеров", created_at=NOW,
        ))
        session.commit()

    res = _refresh(client, "КБ1", run="25")

    assert res["notes"] == [
        "КБ2 больше нет в расчёте, в заказе оставлена: в готовой продукции уже есть движение.",
        "КБ1: тираж 10 → 25 по расчёту.",
    ]
    assert _goods() == ["КБ1", "КБ2"] and _stored().assembly("КБ1").run == Decimal("25")


def test_a_kb_back_in_the_calculation_returns_to_the_order_by_itself(stand):
    client, _sessions = stand
    _refresh(client, "КБ1")
    assert _refresh(client, "КБ1", "КБ2")["notes"] == ["КБ2 снова есть в расчёте — возвращена в заказ."]
    assert [item.index for item in _stored().live_assemblies] == ["КБ1", "КБ2"] and _goods() == ["КБ1", "КБ2"]
    # …and a later departure takes it out again: that return was not a person's.
    assert "снята с заказа" in _refresh(client, "КБ1")["notes"][0]


@pytest.mark.parametrize(("shelf", "held", "words"), [
    ("100", "32", "Резерв ГРН взят снова: FRX.26.0000001 (32 шт)."),
    ("10", "10", "Резерв ГРН взят снова: FRX.26.0000001 (10 шт). Резерв взят не весь: «43030-0007» — не хватает 22 шт."),
    ("0", "0", "Резерв не взят: «43030-0007» — в FRX.26.0000001 свободного нет."),
    (None, "0", "Резерв не взят: «43030-0007» — партии FRX.26.0000001 нет на складе."),
])
def test_a_returned_kb_takes_its_reserve_again_and_says_what_it_got(stand, shelf, held, words):
    """Пока КБ не было в расчёте, партию могли занять под другой заказ (`shelf` — сколько свободно осталось)."""
    client, sessions = stand
    stock = StockLot.create(
        warehouse="ЦАР", grn="FRX.26.0000001", package="", name="Контакт 43030", item_type="Комплектующие", purpose="Склад",
        unit="шт", quantity=Decimal("100"), storage_location="1F5", source_receiving_ids=("receiving",), article="43030-0007")
    if shelf is not None:
        with app.state.fulfillment_uow_factory() as uow:
            uow.warehouse.add(stock if shelf == "100" else stock.reserve(Decimal("100") - Decimal(shelf)))
            uow.commit()
    with app.state.techcards_uow_factory() as uow:
        card = uow.kitsets.get(PROJECT)
        lot = KitLot(lot_id=None, warehouse="ЦАР", grn="FRX.26.0000001")
        uow.kitsets.save(replace(card, version=card.version + 1, assemblies=(card.assemblies[0], replace(
            card.assemblies[1], components=(replace(card.assemblies[1].components[0], lot=lot),)))))
        uow.commit()
    # A КБ taken out names every lot it held (on main each was named as taken off).
    assert _refresh(client, "КБ1")["notes"] == [
        "КБ2 больше нет в расчёте — снята с заказа. Состав, КД и ТК остались в карточке; нужна — «Где сейчас» → «⋯» → «Вернуть в "
        "заказ…». Резерв за ней больше не держится: FRX.26.0000001 («43030-0007»)."]
    assert _refresh(client, "КБ1", "КБ2")["notes"] == [
        f"КБ2 снова есть в расчёте — возвращена в заказ. {words}"]
    assert _stored().assembly("КБ2").components[0].lot == lot

    def state():
        with app.state.fulfillment_uow_factory() as uow:
            quantity = sum((item.quantity for item in active_kit_reserves(uow, PROJECT)), Decimal("0"))
        with sessions() as session:
            return quantity, _stored().version, _journal(), session.scalar(select(func.count()).select_from(AuditEventRow))

    before = state()
    assert before[0] == Decimal(held)
    assert _refresh(client, "КБ1", "КБ2")["notes"] == [] and state() == before  # a repeat writes nothing at all


def test_two_kbs_change_places_in_one_refresh(stand):
    client, _sessions = stand
    _refresh(client, "КБ1")  # КБ2 is out
    notes = _refresh(client, "КБ2")["notes"]
    assert notes[0].startswith("КБ2 снова есть в расчёте") and notes[1].startswith("КБ1 больше нет в расчёте — снята с заказа")
    assert [item.index for item in _stored().live_assemblies] == ["КБ2"]


def test_a_kb_a_person_returned_stays_in_the_order(stand):
    client, _sessions = stand
    _refresh(client, "КБ1")
    assert client.post(f"{URL}/kb/КБ2/restore", json={"version": _stored().version}).status_code == 200
    assert _refresh(client, "КБ1")["notes"] == [
        "КБ2 больше нет в расчёте, в заказе оставлена: её вернул в заказ Технолог."]
    assert [item.index for item in _stored().live_assemblies] == ["КБ1", "КБ2"]


def test_a_kb_a_person_took_out_is_never_returned_by_the_calculation(stand):
    client, _sessions = stand
    taken = client.post(f"{URL}/kb/КБ2/exclude", json={"version": _stored().version, "reason": "заказчик отказался"})
    assert taken.status_code == 200, taken.text
    assert _refresh(client, "КБ1")["notes"] == ["КБ2 (снята с заказа) больше нет в расчёте."]
    assert _refresh(client, "КБ1")["notes"] == []
    assert _refresh(client, "КБ1", "КБ2")["notes"] == ["КБ2 снова есть в расчёте, но снята с заказа."]
    assert _refresh(client, "КБ1", "КБ2")["notes"] == []
    assert [item.index for item in _stored().live_assemblies] == ["КБ1"]
    assert _stored().exclusion("КБ2").reason == "заказчик отказался"


def test_the_last_kb_of_the_order_is_never_taken_out(stand):
    client, _sessions = stand
    client.post(f"{URL}/kb/КБ1/exclude", json={"version": _stored().version, "reason": "заказчик отказался"})
    assert _refresh(client, "КБ1")["notes"] == [
        "КБ2 больше нет в расчёте, в заказе оставлена: это последняя КБ проекта в заказе."]
    assert [item.index for item in _stored().live_assemblies] == ["КБ2"]


def test_a_failed_save_takes_back_what_the_refresh_did_to_the_goods(stand, monkeypatch):
    client, _sessions = stand
    from app.modules.techcards.kitset_infrastructure import SqlAlchemyKitsetRepository

    def refuse(self, kitset, *, expected_version=None):
        raise flow.KitsetVersionConflict("изменена")

    app.state.kitset_sheets_reader = _sheets("КБ1")
    with monkeypatch.context() as patch:
        patch.setattr(SqlAlchemyKitsetRepository, "save", refuse)
        assert client.post("/api/techcards/kitsets/load", json={"url": CALC, "number": PROJECT}).status_code == 409
    assert _goods() == ["КБ1", "КБ2"] and _journal() == [] and _stored().exclusions == ()


def test_kept_and_changed_values_come_back_with_the_refresh(stand):
    client, _sessions = stand
    assert _refresh(client, "КБ1", "КБ2", per="2,5", run="25")["notes"] == [
        "КБ1: тираж 10 → 25 по расчёту.",
        "КБ1: «на 1 шт» оставлено как в карточке: 43025-0400 — в расчёте 2,5, в карточке 2. "
        "Нужно число из расчёта — поправьте в «Спецификации».",
    ]


LEAD = "Новый контакт по звонку с +7 000 000-00-00 из CoMagic"


def test_a_crm_lead_title_never_becomes_the_customer(stand):
    client, _sessions = stand
    assert _refresh(client, "КБ1", "КБ2", customer=LEAD)["notes"] == [
        "Вместо заказчика в расчёте (ЗКЗ!B3) — название обращения из CRM, оставлен «ООО Заказчик»."]
    assert _stored().customer == "ООО Заказчик"

    app.state.kitset_sheets_reader = _sheets("КБ1", customer=LEAD)
    refused = client.post("/api/techcards/kitsets/load", json={"url": CALC, "number": "709К.1"})
    assert refused.status_code == 422 and "название обращения из CRM" in refused.json()["detail"]
    assert client.get("/api/techcards/kitsets/709К.1").status_code == 404


def test_a_card_already_named_by_a_lead_title_is_still_refreshed(stand):
    """921К.1 на бою: проект уже ведут — обновление не отказывает, а просит вписать заказчика."""
    client, _sessions = stand
    with app.state.techcards_uow_factory() as uow:
        card = uow.kitsets.get(PROJECT)
        uow.kitsets.save(replace(card, customer=LEAD, version=card.version + 1))
        uow.commit()
    assert _refresh(client, "КБ1", "КБ2", customer=LEAD)["notes"] == [
        "Вместо заказчика в расчёте (ЗКЗ!B3) — название обращения из CRM. Впишите туда заказчика."]


def test_the_partner_feed_still_creates_a_project_named_by_a_lead_title(stand):
    data = replace(flow.read_calc_by_link(CALC, lambda: _sheets("КБ1", customer=LEAD)), project="709К.1")
    result = flow.load_kitset(flow.LoadKitsetCommand(
        data=data, number="709К.1", deadline=None, ship={}, actor=ACTOR, now=NOW, create_only=True,
    ), app.state.techcards_uow_factory, None, None)
    assert (result.project, result.notes) == ("709К.1", ())


def test_google_not_configured_is_said_in_words_that_fit_every_screen(stand):
    client, _sessions = stand
    app.state.kitset_sheets_reader = FakeSheets(error=CalcSheetError(NOT_CONFIGURED, kind="config"))
    answer = client.post("/api/techcards/kitsets/load", json={"url": CALC, "number": PROJECT})
    assert answer.status_code == 503 and answer.json()["detail"] == flow.CALC_NOT_READABLE
    assert "вставьте" not in flow.CALC_NOT_READABLE


@pytest.mark.parametrize(("name", "content", "ok"), [
    ("Чертёж.PDF", b"%PDF-1.4", True), ("Чертёж.dwg", b"AC1032", True), ("Модель.step", b"ISO-10303-21", True),
    ("КД.zip", b"PK\x03\x04", True), ("деталь.prt.12", b"x", True), ("фото.heic", b"x", True),
    ("ФРКС.685631.001 СБ", b"%PDF-1.4", True), ("чертёж", b"%PDF-1.4", True), ("скан", b"\x89PNG\r\n\x1a\n", True),
    ("чертёж rev.B.pdf", b"%PDF-1.4", True), ("чертёж rev.B", b"%PDF-1.4", True), ("чертёж rev.B", b"MZ", False),
    ("чертёж ред.А", b"%PDF-1.4", True), ("чертёж rev.B.dwg", b"AC1032", True), ("данные.xyz", b"x", False),
    ("чертёж.pdf", b"MZ\x90\x00 %PDF-1.4", False), ("чертёж rev.B", b"MZ\x90\x00 %PDF-1.4", False), ("КД.zip", b"MZ\x90", False),
    ("bad.exe", b"MZ", False), ("bad.exe", b"%PDF-1.4", False), ("чертёж.pdf.exe", b"MZ", False),
    ("run.bat", b"x", False), ("ФРКС.685631.001", b"MZ", False), ("чертёж", b"MZ", False), ("", b"MZ", False),
])
def test_only_drawings_documents_pictures_and_archives_are_attached(stand, name, content, ok):
    client, _sessions = stand
    answer = client.post(f"{URL}/documents", json={
        "index": "КБ1", "file_name": name or " ", "content_b64": base64.b64encode(content).decode()})
    assert answer.status_code == (201 if ok else 422), answer.text
    if not ok:
        assert "не приложен" in answer.json()["detail"]
        assert client.get(URL).json()["assemblies"][0]["kd"] == []


def test_a_kb_is_returned_right_after_it_was_taken_out_at_the_shop_time(stand):
    """PRJ-29: SQLite возвращает время без пояса — это часы цеха (`shop_now`), а не UTC."""
    client, _sessions = stand
    app.dependency_overrides[shop_now] = shop_now
    taken = client.post(f"{URL}/kb/КБ2/exclude", json={"version": _stored().version, "reason": "ошибка"})
    assert taken.status_code == 200, taken.text
    returned = client.post(f"{URL}/kb/КБ2/restore", json={"version": _stored().version})
    assert returned.status_code == 200, returned.text


def _audited(sessions):
    with sessions() as session:
        return session.scalar(select(func.count()).select_from(AuditEventRow))


def test_the_whole_chain_held_taken_out_returned_unchanged_and_gone_again(stand):
    """Held by a request → the request cancelled, taken out → back in the calculation → a repeat writes nothing → sent and
    gone again: that departure gets its own journal row."""
    client, sessions = stand
    _send("КБ2")
    _refresh(client, "КБ1")
    with app.state.fulfillment_uow_factory() as uow:
        [request] = uow.fulfillment.list(limit=5)
    cancel_fulfillment(VersionedFulfillmentCommand(request.id, request.version, ACTOR, NOW), app.state.fulfillment_uow_factory())
    _refresh(client, "КБ1")
    _refresh(client, "КБ1", "КБ2")
    chain = ["kb_missing_in_calc", "kb_excluded", "kb_restored"]
    assert [field for _kb, field, _text in _journal()] == chain

    before = (_stored().version, _journal(), _audited(sessions))
    assert _refresh(client, "КБ1", "КБ2")["notes"] == []
    assert (_stored().version, _journal(), _audited(sessions)) == before

    _send("КБ2")
    assert "в заказе оставлена: заявка на комплектацию REQ.26.0000002" in _refresh(client, "КБ1")["notes"][0]
    assert [field for _kb, field, _text in _journal()] == [*chain, "kb_missing_in_calc"]


def _renamed(old, new, name=None):
    reader = _sheets("КБ1", "КБ2")
    for sheet in reader.sheets.values():
        for row in sheet:
            for place, cell in enumerate(row):
                if cell.upper() == old:
                    row[place] = new
                    if name is not None and sheet is reader.sheets["ЗКЗ"]:
                        row[place + 1] = name
    return reader


@pytest.mark.parametrize(("new", "name", "twins"), [
    ("КБ2А", "Другое имя", True),       # the same number, another name
    ("КБ7", None, True),                # another number, the same name
    ("КБ7", "Другое имя", False),
])
def test_a_kb_renamed_in_the_calculation_while_a_request_holds_the_old_one_is_called_out(stand, new, name, twins):
    """The old КБ stays with its request and the new one comes in: need and «Заказано» count both. Nothing is taken off
    by itself; the answer says it, at every refresh."""
    client, _sessions = stand
    _send("КБ2")
    for _ in range(2):
        app.state.kitset_sheets_reader = _renamed("КБ2", new, name)
        notes = client.post("/api/techcards/kitsets/load", json={"url": CALC, "number": PROJECT}).json()["res"]["notes"]
        words = (f"В расчёте есть {new}, а КБ2 осталась в заказе: если это одна и та же КБ, потребность и «Заказано» "
                 "считаются дважды — снимите одну.")
        assert notes[0].startswith("КБ2 больше нет в расчёте, в заказе оставлена: заявка на комплектацию REQ.26.0000001")
        assert (words in notes[0]) is twins
    assert [item.index for item in _stored().live_assemblies] == ["КБ1", new, "КБ2"]
    assert _goods() == sorted(["КБ1", new, "КБ2"])


def test_a_changed_row_type_a_changed_kb_sheet_and_another_order_are_said(stand):
    client, _sessions = stand

    def load(reader):
        app.state.kitset_sheets_reader = reader
        return client.post("/api/techcards/kitsets/load", json={"url": CALC, "number": PROJECT}).json()["res"]["notes"]

    retyped = _sheets("КБ1", "КБ2")
    for row in retyped.sheets["СПЯ"]:
        if row[1] == "43025-0400":
            row[2] = "Корпус"
    version = _stored().version
    assert load(retyped) == ["КБ1: тип строк изменён по расчёту: 43025-0400: «Разъём» → «Корпус»."]
    assert _stored().version == version + 1

    reordered = _sheets("КБ1", "КБ2")
    rows = reordered.sheets["СПЯ"]
    rows[1], rows[2] = [*rows[2][:2], "Корпус", *rows[2][3:]], rows[1]
    assert load(reordered) == ["КБ1: порядок строк взят из расчёта."]
    assert load(reordered) == []


def _by_hand(client, action, **body):
    answer = client.post(f"{URL}/kb/КБ2/{action}", json={"version": _stored().version, **body})
    assert answer.status_code == 200, answer.text


KEPT_BY_PERSON = "КБ2 больше нет в расчёте, в заказе оставлена: её вернул в заказ Технолог."


@pytest.mark.parametrize("held_first", [True, False], ids=["удержана заявкой, снял человек", "снял человек, потом ушла из расчёта"])
def test_a_kb_a_person_took_out_and_returned_while_it_was_gone_stays(stand, held_first):
    """The refresh itself advises to take the КБ out by hand; whoever took it out, the return is the person's decision."""
    client, sessions = stand
    if held_first:
        _send("КБ2")
        _refresh(client, "КБ1")
        with app.state.fulfillment_uow_factory() as uow:
            [request] = uow.fulfillment.list(limit=5)
        cancel_fulfillment(VersionedFulfillmentCommand(request.id, request.version, ACTOR, NOW), app.state.fulfillment_uow_factory())
        _by_hand(client, "exclude", reason="не нужна")
    else:
        _by_hand(client, "exclude", reason="не нужна")
        _refresh(client, "КБ1")
    _by_hand(client, "restore")

    before = (_stored().version, _journal(), _audited(sessions))
    for _ in range(2):
        assert _refresh(client, "КБ1")["notes"] == [KEPT_BY_PERSON]
    assert (_stored().version, _journal(), _audited(sessions)) == before
    assert [item.index for item in _stored().live_assemblies] == ["КБ1", "КБ2"]

    # Back in the calculation and gone again: a new departure, the old decision does not cover it.
    assert _refresh(client, "КБ1", "КБ2")["notes"] == []
    assert "снята с заказа" in _refresh(client, "КБ1")["notes"][0]


def test_a_return_made_while_the_kb_was_in_the_calculation_does_not_keep_it_later(stand):
    client, _sessions = stand
    _by_hand(client, "exclude", reason="ошибка")
    _by_hand(client, "restore")
    assert "снята с заказа" in _refresh(client, "КБ1")["notes"][0]


@pytest.mark.parametrize("same_articles", [False, True])
def test_kbs_of_one_name_are_called_one_only_with_the_same_articles(stand, same_articles):
    """Three КБ named «Жгут» are three КБ: no false warning at every refresh while a request keeps the gone one."""
    client, _sessions = stand

    def three(*kbs):
        reader = _sheets(*kbs)
        for row in reader.sheets["ЗКЗ"][5:]:
            row[2] = "Жгут"
        if same_articles:
            for row in reader.sheets["СПЯ"][1:]:
                if row[0] in ("КБ2", "КБ3"):
                    row[1] = "ART-1"
        app.state.kitset_sheets_reader = reader
        return client.post("/api/techcards/kitsets/load", json={"url": CALC, "number": PROJECT}).json()["res"]["notes"]

    three("КБ1", "КБ2", "КБ3")
    _send("КБ2")
    for _ in range(2):
        [note] = three("КБ1", "КБ3")
        assert note.startswith("КБ2 больше нет в расчёте, в заказе оставлена: заявка на комплектацию REQ.26.0000001")
        assert ("В расчёте есть КБ3, а КБ2 осталась" in note) is same_articles
        assert "КБ1" not in note
