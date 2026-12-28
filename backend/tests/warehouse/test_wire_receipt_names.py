"""«Поставка»: a hookup wire is filled and accepted under the colour of its own УПД line (owner's photo, 28.12.2026)."""

from uuid import uuid4

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.references.domain import TechOperationRecord, TechOperationTab
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
from app.modules.warehouse.infrastructure import StockLotRow
from app.shared.persistence import AuditEventRow
from tests.warehouse.test_receipts import _accept, _receipt, stand  # noqa: F401  (fixture)

MARK = "НВ-4 600 0,20"
PHOTO = {"черный": f"Провод {MARK} черный", "зеленый": f"Провод {MARK} зеленый"}
WIRE = {"article": MARK, "unit": "м", "item_type": "Провод Монтажный", "storage_location": "2A1"}


@pytest.fixture()
def wires(stand):  # noqa: F811
    client, sessions = stand
    had = getattr(app.state, "references_uow_factory", None)
    app.state.references_uow_factory = lambda: SqlAlchemyReferencesUnitOfWork(sessions)

    def add(*colours, mark=MARK):
        with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
            for colour in colours:
                uow.tech_operations.save(TechOperationRecord.create(
                    tab=TechOperationTab.WIRE, display_text=mark, search_text=mark, source_sheet="", sort_key=f"{mark}{colour}",
                    fields={"Марка": mark, "Тип провода": "монтажный", "Цвет": colour}, cable_kind="wire"))
            uow.commit()
    receipt = _receipt(client)["id"]
    yield client, sessions, receipt, add
    if had is None:
        del app.state.references_uow_factory
    else:
        app.state.references_uow_factory = had


def _info(client, document, article=MARK):
    return client.get("/api/stock/article-info", params={"q": article, **({"document": document} if document else {})}).json()


def _green_lot(client, receipt):
    answer = _accept(client, receipt, **WIRE, name="Провод НВ-4 600, 0,20, зеленый", upd_name=PHOTO["зеленый"])
    assert answer.status_code == 200, answer.text


def test_the_photo_two_rows_of_one_article_get_their_own_colours(wires):
    client, _sessions, receipt, add = wires
    add("чёрный", "зелёный")
    _green_lot(client, receipt)
    black, green = _info(client, PHOTO["черный"]), _info(client, PHOTO["зеленый"])
    assert black["info"]["name"] == f"Провод {MARK} мм² чёрный" and black["wire"]["source"] == "ref"
    assert "справочник монтажных проводов" in black["info"]["source"] and black["info"]["unit"] == "м"
    assert green["info"]["name"] == "Провод НВ-4 600, 0,20, зеленый" and green["wire"]["source"] == "stock"
    # what the screen did before — the last lot's name on the black row — the server does not take
    refused = _accept(client, receipt, **WIRE, name="Провод НВ-4 600, 0,20, зеленый", upd_name=PHOTO["черный"])
    assert refused.status_code == 422
    assert refused.json()["detail"] == "Цвет по УПД: чёрный, в наименовании — зелёный. Подтвердите цвет в строке или впишите другой"
    assert _accept(client, receipt, **WIRE, name=black["info"]["name"], upd_name=PHOTO["черный"]).status_code == 200


def test_a_mark_the_base_does_not_have_keeps_the_document_name(wires):
    client, _sessions, receipt, _add = wires
    _green_lot(client, receipt)
    found = _info(client, PHOTO["черный"])
    assert found["info"]["name"] == "" and found["info"]["item_type"] == "Провод Монтажный"
    assert found["wire"] == {"name": PHOTO["черный"], "source": "document", "doubt": "", "said": "Цвет по УПД: чёрный"}
    assert _accept(client, receipt, **WIRE, name=PHOTO["черный"], upd_name=PHOTO["черный"]).status_code == 200


@pytest.mark.parametrize(("document", "why"), [
    (f"Провод {MARK}", "в тексте строки цвета нет"), ("", "в тексте строки цвета нет"),
    (f"Провод {MARK} черный, красный", "в тексте строки несколько цветов: чёрный, красный"),
    (f"Провод {MARK} малиновый", f"в базе нет провода {MARK} цвета «малиновый»"),
])
def test_an_unclear_colour_names_nothing_and_waits_for_a_look(wires, document, why):
    client, sessions, receipt, add = wires
    add("чёрный", "зелёный")
    _green_lot(client, receipt)
    found = _info(client, document)
    assert found["info"]["name"] == "" and found["wire"] == {
        "name": document, "source": "document", "doubt": why, "said": "Цвет по УПД: малиновый" if "малиновый" in document else ""}
    line = {**WIRE, "name": document or "Провод", "upd_name": document}
    refused = _accept(client, receipt, **line)
    assert (refused.status_code, refused.json()["detail"]) == (422, f"Цвет не определён — проверьте: {why}. Подтвердите наименование в строке или впишите цвет")
    with sessions() as session:
        assert len(session.scalars(select(StockLotRow)).all()) == 1  # nothing went on stock
    looked = _accept(client, receipt, **line, confirm_color=True)
    assert looked.status_code == 200 and looked.json()["lot"]["name"] == line["name"]


def test_a_storekeeper_may_name_the_colour_that_really_came(wires):
    client, _sessions, receipt, add = wires
    add("чёрный", "зелёный")
    answer = _accept(client, receipt, **WIRE, name=f"Провод {MARK} зеленый", upd_name=PHOTO["черный"], confirm_color=True)
    assert answer.status_code == 200 and answer.json()["lot"]["name"] == f"Провод {MARK} зеленый"


def test_a_repeat_of_an_accepted_row_is_the_same_row_and_an_old_fingerprint_stays(wires):
    from app.modules.warehouse.application import manual_command_fingerprint
    from app.modules.warehouse.grn import fingerprint_body
    from app.modules.warehouse.receipts_api import AcceptPayload

    client, sessions, receipt, add = wires
    add("чёрный", "зелёный")
    key = str(uuid4())
    line = {**WIRE, "name": PHOTO["черный"], "upd_name": PHOTO["черный"], "acceptance_id": key}
    first, again = (_accept(client, receipt, **line) for _ in range(2))
    assert first.status_code == again.status_code == 200 and first.json()["lot"]["id"] == again.json()["lot"]["id"]
    with sessions() as session:
        event = next(row for row in session.scalars(select(AuditEventRow)) if row.event_type == "grn.receipt_accepted")
    payload = AcceptPayload(**{"quantity": "10", "labels": 3, "grn_category": "PPM", **line})
    # the fingerprint a server without `confirm_color` made of the same row
    assert event.details["request_fingerprint"] == fingerprint_body({
        "receipt_id": receipt, "item": manual_command_fingerprint((payload.manual_item(),)), "labels": 3,
        "confirm_expected": False, "learning": None})


def test_one_colour_in_the_base_and_other_items_read_as_before(wires):
    client, _sessions, receipt, add = wires
    add("чёрный")
    assert _accept(client, receipt, **WIRE, name="Провод НВ-4 600, 0,20, черный", upd_name=PHOTO["черный"]).status_code == 200
    for document in ("", f"Провод {MARK}", PHOTO["черный"]):
        found = _info(client, document)
        assert found["info"]["name"] == "Провод НВ-4 600, 0,20, черный" and found["wire"] is None
    assert _accept(client, receipt, name="Корпус чёрный", upd_name="Корпус белый").status_code == 200
    assert _info(client, "Корпус белый", "CON-001")["info"]["name"] == "Корпус чёрный"
    assert _info(client, "Корпус белый", "CON-001")["wire"] is None
