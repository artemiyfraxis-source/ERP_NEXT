"""«Поставка»: a hookup wire is filled and accepted under the colour of its own УПД line (owner's photo, 28.12.2026)."""

from uuid import uuid4

import pytest
from sqlalchemy import event, select

from app.main import app
from app.modules.references.domain import TechOperationRecord, TechOperationTab
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
from app.modules.warehouse.infrastructure import StockLotRow
from app.shared.persistence import AuditEventRow
from tests.warehouse.test_receipts import _accept as _sent, _receipt, stand  # noqa: F401  (fixture)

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


def _accept(client, receipt, **fields):
    """A window of this version: it always says whether a person looked at the name."""
    return _sent(client, receipt, **{"confirm_color": False, **fields})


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
    assert green["info"]["name"] == "Провод НВ-4 600, 0,20, зеленый" and green["wire"] is None  # the last lot is of this very colour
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
    (f"Провод {MARK}", "в УПД цвет не указан — проверьте"), ("", "цвет провода не указан — впишите его в наименование"),
    (f"Провод {MARK} черный, красный", "в УПД несколько цветов: чёрный, красный — проверьте"),
    (f"Провод {MARK} малиновый", "цвета «малиновый» у этой марки в базе нет — проверьте"),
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
    assert (refused.status_code, refused.json()["detail"]) == (422, f"{why[0].upper()}{why[1:]}. Подтвердите цвет в строке или впишите другой")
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
    assert _accept(client, receipt, name="Корпус чёрный", upd_name="Корпус чёрный").status_code == 200
    for document in ("", "Корпус", "Корпус чёрн.", "Разъём 4pin роз."):
        found = _info(client, document, "CON-001")
        assert found["info"]["name"] == "Корпус чёрный" and found["wire"] is None


def test_any_item_is_not_called_by_the_last_lot_of_another_colour(wires):
    """A tube, a tie, a cable of no series: the red delivery got the black lot's name (coordinator, 28.12.2026)."""
    client, _sessions, receipt, _add = wires
    for article, title, kind in (("ТУТ 3/1,5", "Трубка ТУТ 3/1,5", "Термоусадка"), ("ПВ-3 0,5", "ПВ-3 0,5", "Кабель"), ("КК-7", "Стяжка КК-7", "Соединитель")):
        line = {"article": article, "item_type": kind, "confirm_color": True}
        for colour in ("красная", "черная"):  # the black one is the last
            assert _accept(client, receipt, **line, name=f"{title} {colour}", upd_name=f"{title} {colour}").status_code == 200
        red, white = _info(client, f"{title} красн.", article), _info(client, f"{title} белый", article)
        assert red["info"]["name"] == f"{title} красная" and red["wire"]["source"] == "stock"
        assert white["info"]["name"] == "" and white["info"]["item_type"]  # the rest of the last lot stays
        assert white["wire"] == {"name": f"{title} белый", "source": "document", "doubt": "", "said": "Цвет по УПД: белый"}
        line["confirm_color"] = False
        refused = _accept(client, receipt, **line, name=f"{title} черная", upd_name=f"{title} белый")
        assert refused.status_code == 422 and refused.json()["detail"].startswith("Цвет по УПД: белый, в наименовании — чёрный. ")
        assert _accept(client, receipt, **line, name=f"{title} белый", upd_name=f"{title} белый").status_code == 200
        assert _accept(client, receipt, **line, name=title, upd_name=f"{title} белый").status_code == 200  # no colour — no other colour


def test_a_mark_of_one_base_colour_does_not_pass_the_last_lots_other_colour(wires):
    client, _sessions, receipt, add = wires
    add("чёрный")
    assert _accept(client, receipt, **WIRE, name=PHOTO["зеленый"], upd_name=PHOTO["зеленый"], confirm_color=True).status_code == 200
    for document in (f"Провод {MARK}", f"Провод {MARK} черный, красный"):
        found = _info(client, document)
        assert found["info"]["name"] == "" and found["wire"]["doubt"]
        assert _accept(client, receipt, **WIRE, name=PHOTO["зеленый"], upd_name=document).status_code == 422
    assert _info(client, PHOTO["черный"])["info"]["name"] == f"Провод {MARK} мм² чёрный"


def test_the_journal_keeps_who_confirmed_which_colour_for_which_line(wires):
    client, sessions, receipt, add = wires
    add("чёрный", "зелёный")
    _accept(client, receipt, **WIRE, name=PHOTO["зеленый"], upd_name=PHOTO["черный"], confirm_color=True)
    _accept(client, receipt, **WIRE, name=PHOTO["черный"], upd_name=PHOTO["черный"], confirm_color=True)  # nothing was asked
    with sessions() as session:
        events = [row for row in session.scalars(select(AuditEventRow)) if row.event_type == "grn.receipt_accepted"]
    asked = [row for row in events if "wire_colour" in row.details]
    assert len(events) == 2 and len(asked) == 1 and asked[0].actor_name == "Кладовщик"
    assert asked[0].details["wire_colour"] == {
        "question": "Цвет по УПД: чёрный, в наименовании — зелёный", "name": PHOTO["зеленый"], "document": PHOTO["черный"]}


def test_a_window_opened_before_the_release_is_told_to_reload(wires):
    client, _sessions, receipt, add = wires
    add("чёрный", "зелёный")
    refused = _sent(client, receipt, **WIRE, name=f"Провод {MARK}", upd_name=f"Провод {MARK}")
    assert refused.status_code == 422 and "Обновите страницу (вышла новая версия)" in refused.json()["detail"]
    assert _sent(client, receipt, **WIRE, name=PHOTO["черный"], upd_name=PHOTO["черный"]).status_code == 200


def _statements(sessions, action):
    seen: list[str] = []

    def note(_connection, _cursor, statement, *_rest):
        seen.append(statement)
    engine = sessions.kw["bind"]
    event.listen(engine, "before_cursor_execute", note)
    try:
        action()
    finally:
        event.remove(engine, "before_cursor_execute", note)
    return seen


def test_only_a_wire_reads_the_wire_base_and_once(wires, monkeypatch):
    client, sessions, receipt, add = wires
    from app.modules.warehouse import api, receipts_api
    reads: list[int] = []
    book = api.wire_book
    for module in (api, receipts_api):
        monkeypatch.setattr(module, "wire_book", lambda request: reads.append(1) or book(request))
    add("чёрный", "зелёный")
    _statements(sessions, lambda: _accept(client, receipt, upd_name="Разъём"))  # the first acceptance also fills dictionaries
    _accept(client, receipt, article="M12-5", name="M12 вилка 5pin, панельная, провода 0,5 м", upd_name="Вилка M12 с проводом")
    for action, wire in ((lambda: _info(client, "Разъём", "CON-001"), False), (lambda: _info(client, "Вилка M12 с проводом", "M12-5"), False),
                         (lambda: _info(client, "Разъём XH 4pin роз.", "XHP-4"), False),
                         (lambda: _accept(client, receipt, article="XHP-4", name="Разъём XH 4pin роз.", upd_name="Разъём XH 4pin роз."), False), (lambda: _accept(client, receipt, upd_name="Разъём"), False),
                         (lambda: _info(client, PHOTO["черный"]), True),
                         (lambda: _accept(client, receipt, **WIRE, name=PHOTO["черный"], upd_name=PHOTO["черный"]), True)):
        reads.clear()
        action()
        assert len(reads) == int(wire)
    line = lambda: _accept(client, receipt, **WIRE, name=PHOTO["черный"], upd_name=PHOTO["черный"])  # noqa: E731
    info = lambda: _info(client, PHOTO["черный"])  # noqa: E731
    before = [len(_statements(sessions, action)) for action in (line, info)]
    add(*(f"цвет {number}" for number in range(40)))
    for _number in range(10):
        line()
    assert [len(_statements(sessions, action)) for action in (line, info)] == before  # rows of the base and lots do not count


@pytest.mark.parametrize("kind", ["Кабель", "Провод Монтажный"])
def test_a_mark_outside_the_series_typed_a_cable_is_still_a_wire_of_the_base(wires, kind):
    """«ПВ-3» is in no series of `cables.HOOKUP_SERIES`, its lots are typed «Кабель» and no name says «Провод»: only the rows of
    the base say it is a wire (review of #1784)."""
    client, _sessions, receipt, add = wires
    mark = "ПВ-3 0,5"
    add("чёрный", "зелёный", mark=mark)
    line = {**WIRE, "article": mark, "item_type": kind}
    assert _accept(client, receipt, **line, name=f"{mark} зеленый", upd_name=f"{mark} зеленый").status_code == 200
    found = _info(client, f"{mark} черный", mark)
    assert found["info"]["name"] == f"Провод {mark} мм² чёрный"
    refused = _accept(client, receipt, **line, name=f"{mark} зеленый", upd_name=f"{mark} черный")
    assert refused.status_code == 422 and refused.json()["detail"].startswith("Цвет по УПД: чёрный, в наименовании — зелёный.")
    assert _accept(client, receipt, **line, name=found["info"]["name"], upd_name=f"{mark} черный").status_code == 200


def test_a_colour_the_document_names_is_never_lost(wires):
    """The last lot is called without a colour: black and green got one name and one label (review of #1784)."""
    client, _sessions, receipt, add = wires
    plain = "Провод НВ-4 600, 0,20"
    for name in (f"{plain}, черный", plain):  # the newest one names no colour
        assert _accept(client, receipt, **WIRE, name=name, upd_name=name, confirm_color=True).status_code == 200
    black, green = _info(client, PHOTO["черный"]), _info(client, PHOTO["зеленый"])
    assert black["info"]["name"] == f"{plain}, черный"  # the older lot of this colour
    assert green["info"]["name"] == "" and green["wire"]["name"] == PHOTO["зеленый"] and not green["wire"]["doubt"]
    lost = _accept(client, receipt, **WIRE, name=plain, upd_name=PHOTO["зеленый"])
    assert lost.status_code == 422 and "в наименовании — без цвета" in lost.json()["detail"]
    add("чёрный")  # the base has only black: red is asked about, not dropped
    red = _info(client, f"Провод {MARK} красный")
    assert red["info"]["name"] == "" and red["wire"]["doubt"] == "цвета «красный» у этой марки в базе нет — проверьте"


def test_a_second_colour_word_does_not_switch_the_rule_off(wires):
    """Review of #1787: a colour in a trade name, one more colour in the lot's name, a colour of the article against the УПД's."""
    client, sessions, receipt, _add = wires
    line = {"article": "ПВ-3 0,5", "item_type": "Кабель"}
    assert _accept(client, receipt, **line, name="ПВ-3 0,5 зеленый", upd_name="ПВ-3 0,5 зеленый").status_code == 200
    document = "Кабель «Красная линия» ПВ-3 0,5 черный"
    found = _info(client, document, "ПВ-3 0,5")
    assert found["info"]["name"] == "" and found["wire"]["name"] == document
    refused = _accept(client, receipt, **line, name="ПВ-3 0,5 зеленый", upd_name=document)
    assert refused.status_code == 422 and refused.json()["detail"].startswith("Цвет по УПД: красный, чёрный, в наименовании — зелёный. ")
    assert _accept(client, receipt, **line, name="ПВ-3 0,5 зеленый", upd_name=document, confirm_color=True).status_code == 200
    with sessions() as session:
        asked = [row.details["wire_colour"] for row in session.scalars(select(AuditEventRow)) if "wire_colour" in (row.details or {})]
    assert asked == [{"question": "Цвет по УПД: красный, чёрный, в наименовании — зелёный", "name": "ПВ-3 0,5 зеленый", "document": document, "wire": False}]
    # the article says black, the УПД white: the УПД decides
    tube = {"article": "ТУТ 3/1,5 ЧЕРНАЯ", "item_type": "Термоусадка"}  # SQLite folds no Cyrillic case
    assert _accept(client, receipt, **tube, name="Трубка 3/1,5 черная", upd_name="Трубка 3/1,5 черная").status_code == 200
    white = _info(client, "Трубка 3/1,5 белая", tube["article"])
    assert white["info"]["name"] == "" and white["wire"]["name"] == "Трубка 3/1,5 белая"


def test_a_delivery_of_a_hundred_coloured_rows_reads_the_base_once_a_request(wires, monkeypatch):
    """«Принять» takes one row a request, the window sends them one by one: a request reads the base once, and neither the
    accepted rows nor the size of the base add a query to it."""
    client, sessions, receipt, add = wires
    from app.modules.warehouse import receipts_api
    reads: list[int] = []
    book = receipts_api.wire_book
    monkeypatch.setattr(receipts_api, "wire_book", lambda request: reads.append(1) or book(request))
    add(*(f"цвет {number}" for number in range(100)), "чёрный", "зелёный")
    line = lambda: _accept(client, receipt, **WIRE, name=PHOTO["черный"], upd_name=PHOTO["черный"])  # noqa: E731
    assert line().status_code == 200  # the first one also fills the dictionaries
    reads.clear()
    counts = []
    for _number in range(100):
        counts.append(len(_statements(sessions, line)))
    assert len(reads) == 100 and len(set(counts)) == 1, set(counts)
