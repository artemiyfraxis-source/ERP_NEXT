"""Одна позиция несколькими строками КБ (обход 26.12.2026, PRJ-08 / PRJ-09 / MISS-projects-2): резерв ГРН держит нужду
всех строк артикула, заявка на комплектацию получает ГРН на каждую, правка любой строки говорит о старой заявке, а КБ,
чей тираж уже принят на склад ГП, на пересчёт не предлагается."""

from dataclasses import replace
from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import update

from app.main import app
from app.modules.shipping.infrastructure import FinishedGoodRow
from app.modules.techcards.kitsets import KitComponent, KitLot
from app.modules.warehouse.domain import StockLot
from app.workflows import kitset_reserve
from tests.factories import Actor as KitActor
from tests.workflows.test_kitset_reserve import (  # noqa: F401 — fixture
    ART, PROJECT, _marked_card, assert_clean, binding, env, lot, put, reserves, stored,
)

URL = f"/api/techcards/kitsets/{PROJECT}"
NOW = datetime(2026, 10, 6, 10, 0)


def rows_of(*components: KitComponent) -> None:
    """КБ1 of the loaded card (тираж 10) with these rows."""
    with app.state.techcards_uow_factory() as uow:
        card = uow.kitsets.get(PROJECT)
        first, *rest = card.assemblies
        uow.kitsets.save(replace(card, version=card.version + 1, assemblies=(replace(first, components=components), *rest)))
        uow.commit()


def part(per: str, name: str = "Корпус Molex", **extra) -> KitComponent:
    return KitComponent(article=ART, type="Разъём", name=name, per_unit=Decimal(per), scrap_pct=Decimal("0"), **extra)


def edit(client, pos: int, **cells):
    if "lot" in cells:
        cells["lot"] = binding(cells["lot"])
    answer = client.put(f"{URL}/lines", json={"edits": [{"index": "КБ1", "art": ART, "pos": pos, **cells}]})
    assert answer.status_code == 200, answer.text
    return answer.json()["res"]


def card(client) -> dict:
    return client.get(URL).json()


def rows(client) -> list[dict]:
    return card(client)["assemblies"][0]["components"]


def send(client, *indexes):
    answer = client.post(f"{URL}/issue", json={"deadline": "2026-10-20", "indexes": list(indexes or ("КБ1",))})
    assert answer.status_code == 200, answer.text
    return answer.json()


def request_lines():
    with app.state.fulfillment_uow_factory() as uow:
        (request,) = [item for item in uow.fulfillment.list(limit=10) if "КБ1" in item.purpose]
    return request


def held(engine) -> list[Decimal]:
    return [row.quantity for row in reserves(engine)]


@pytest.mark.parametrize("names", [("Корпус Molex", "Корпус Molex"), ("Корпус Molex", "Корпус (жгут Б)"),
                                   ("Корпус А", "Корпус Б", "Корпус А")])
def test_the_reserve_and_the_kit_cover_every_row_of_the_article(env, names):
    client, engine = env
    per = ["2", "3", "1"][:len(names)]
    rows_of(*(part(value, name) for value, name in zip(per, names)))
    need = sum(Decimal(value) * 10 for value in per)
    shelf = lot("FRX.26.0000001", "100")
    put(shelf)

    edit(client, 0, lot=shelf)

    assert held(engine) == [need] and stored(shelf).reserved == need
    assert [row["lot"]["grn"] for row in rows(client)] == [shelf.grn] * len(names)
    assert [row.get("lot_from") for row in rows(client)] == [None, *[0] * (len(names) - 1)]

    sent = send(client)

    assert sent["created"][0]["shortfall"] == [] and sent["reserve_error"] == ""
    request = request_lines()
    assert sum(line.requirement for line in request.lines) == need == sum(line.reserved for line in request.lines)
    assert request.fully_reserved and held(engine) == [] and stored(shelf).reserved == need  # taken over, not doubled
    assert_clean(engine)


def test_every_row_of_a_shared_lot_shows_its_own_share_of_the_reserve(env):
    """Экран прежней сборки знает только `quantity`: «20 из 20» и «15 из 30», а не «35 из 20»."""
    client, _engine = env
    rows_of(part("2"), part("3"))
    shelf = lot("FRX.26.0000001", "35")
    put(shelf)
    edit(client, 0, lot=shelf)
    assert [(row["reserve"]["quantity"], row["reserve"]["total"]) for row in rows(client)] == [("20", "35"), ("15", "35")]


def notes(client) -> list[tuple[str, str] | None]:
    return [tuple(row["lot_note"].values()) if "lot_note" in row else None for row in rows(client)]


def test_a_picked_lot_without_a_reserve_says_why(env):
    """«Резерв при комплектации» писали и там, где резервировать нечего: ячейка называет настоящую причину."""
    client, engine = env
    shelf = lot("FRX.26.0000001", "100")
    put(shelf)
    rows_of(part("2"))
    edit(client, 0, lot=shelf)
    assert notes(client) == [None] and rows(client)[0]["reserve"]["quantity"] == "20"  # held: nothing to explain

    send(client)
    assert notes(client) == [("в заявке 20 шт", "держит заявка REQ.26.0000001: 20 шт")]
    other = lot("FRX.26.0000002", "100")
    put(other)
    edit(client, 0, lot=other)
    assert notes(client) == [(
        "в заявке нет", "КБ отправлена (REQ.26.0000001), под этой партией в заявке ничего не стоит — партию берут в «Наборе»")]


@pytest.mark.parametrize(("quantity", "unit", "taken", "per", "said"), [
    ("100", "шт", "100", "2", ("свободного нет", "в партии FRX.26.0000001 нет свободного остатка")),
    ("100", "м", "0", "2", (
        "партия в м", "партия FRX.26.0000001 учтена в другой единице (м, а позиция — шт): резерв не ставится")),
    ("100", "шт", "0", "0", ("не нужен", "на партию нужно 0 — резервировать нечего")),
])
def test_why_nothing_is_held_on_a_lot_of_an_unsent_kb(env, quantity, unit, taken, per, said):
    client, _engine = env
    shelf = lot("FRX.26.0000001", quantity, unit=unit)
    put(shelf.reserve(Decimal(taken)) if taken != "0" else shelf)
    rows_of(part(per))
    edit(client, 0, lot=shelf)
    assert notes(client) == [said]


def test_a_lot_bound_before_reserves_or_gone_from_the_stock(env):
    client, _engine = env
    shelf = lot("FRX.26.0000001", "100")
    put(shelf)
    rows_of(part("2", lot=KitLot(shelf.id, shelf.warehouse, shelf.grn)))  # bound, never saved since: no reserve
    assert notes(client) == [("не в резерве", "в партии свободно 100 шт, под эту строку резерва нет")]
    rows_of(part("2", lot=KitLot(None, "ЦАР", "FRX.26.0000099")))
    assert notes(client) == [("нет на складе", "партии FRX.26.0000099 на складе нет")]


def test_a_single_row_shows_its_reserve_as_before(env):
    client, _engine = env
    rows_of(part("2"))
    shelf = lot("FRX.26.0000001", "100")
    put(shelf)
    edit(client, 0, lot=shelf)
    assert rows(client)[0]["reserve"] == {
        "quantity": "20", "unit": "шт", "lot_id": str(shelf.id), "warehouse": "ЦАР", "grn": shelf.grn, "package": ""}
    assert not {"lot_from", "tolling", "lot_note"} & set(rows(client)[0])


@pytest.mark.parametrize("picked", [False, True])
def test_two_assemblies_with_one_index_stay_two(env, picked):
    """ЗКЗ с двумя строками одного индекса: состав достаётся последней, первая пустая. Правка не делает из них копии."""
    client, _engine = env
    shelf = lot("FRX.26.0000001", "100")
    put(shelf)
    with app.state.techcards_uow_factory() as uow:
        stored_card = uow.kitsets.get(PROJECT)
        first, *rest = stored_card.assemblies
        full, empty = replace(first, components=(part("2"), part("3"))), replace(first, name="Жгут, первая строка", components=())
        pair = (full, empty) if picked else (empty, full)  # ГРН по месту сервер пишет в первую сборку индекса
        uow.kitsets.save(replace(stored_card, version=stored_card.version + 1, assemblies=(*pair, *rest)))
        uow.commit()

    cells = {"pos": 0, "lot": binding(shelf)} if picked else {"per": "4"}
    answer = client.put(f"{URL}/lines", json={"edits": [{"index": "КБ1", "art": ART, **cells}]})

    assert answer.status_code == 200, answer.text
    with app.state.techcards_uow_factory() as uow:
        after = uow.kitsets.get(PROJECT).assemblies
    assert after[0 if not picked else 1] == empty and after[2:] == tuple(rest)
    changed = after[1 if not picked else 0]
    assert len(changed.components) == 2 and changed.name == full.name
    assert [row.lot.grn if row.lot else None for row in changed.components] == [shelf.grn if picked else None] * 2


def test_a_short_lot_holds_what_it_has_and_the_kit_waits_for_the_rest_only(env):
    client, engine = env
    rows_of(part("2"), part("3"))
    shelf = lot("FRX.26.0000001", "35")
    put(shelf)

    edit(client, 0, lot=shelf)
    assert held(engine) == [Decimal("35")] and stored(shelf).available == 0

    send(client)
    request = request_lines()
    assert sum(line.reserved for line in request.lines) == Decimal("35")
    assert sum(line.requirement for line in request.lines if line.lot is None) == Decimal("15")
    assert_clean(engine)


def test_the_reserve_follows_any_row_is_released_and_taken_again(env):
    client, engine = env
    rows_of(part("2"), part("3"))
    first, second = lot("FRX.26.0000001", "100"), lot("FRX.26.0000002", "100")
    put(first, second)
    edit(client, 0, lot=first)

    edit(client, 1, per="4")  # the second row: 20 + 40
    assert held(engine) == [Decimal("60")]
    edit(client, 0, lot=second)  # re-pick: both rows move
    assert held(engine) == [Decimal("60")] and [row["lot"]["grn"] for row in rows(client)] == [second.grn] * 2
    assert (stored(first).reserved, stored(second).reserved) == (0, Decimal("60"))
    edit(client, 0, lot=None)
    assert held(engine) == [] and [row["lot"] for row in rows(client)] == [None, None] and stored(second).reserved == 0
    edit(client, 0, lot=first)
    assert held(engine) == [Decimal("60")] and stored(first).reserved == Decimal("60")
    assert_clean(engine)


def test_a_row_with_a_lot_of_its_own_keeps_it_and_is_not_counted_on_the_first(env):
    client, engine = env
    own, shelf = lot("FRX.26.0000009", "100"), lot("FRX.26.0000001", "100")
    put(own, shelf)
    rows_of(part("2"), part("3", lot=KitLot(own.id, own.warehouse, own.grn)))

    edit(client, 0, lot=shelf)

    assert held(engine) == [Decimal("20")]
    assert [row["lot"]["grn"] for row in rows(client)] == [shelf.grn, own.grn]
    assert "lot_from" not in rows(client)[1]
    send(client)  # each line takes its own lot
    assert sorted((line.lot.grn, line.reserved) for line in request_lines().lines) == [
        (shelf.grn, Decimal("20")), (own.grn, Decimal("30"))]
    assert_clean(engine)


def test_rows_that_never_reach_the_kit_or_have_another_unit_are_not_counted():
    lead = KitLot(None, "ЦАР", "ГРН-1")
    wire = KitComponent("ПВАМ", "Провод", name="ПВАМ 1,5", per_unit=Decimal("2"), lot=lead)
    rows_ = (wire, replace(wire, lot=None, per_unit=Decimal("3")), replace(wire, lot=None, tolling=True),
             replace(wire, lot=None, per_unit=Decimal("0")), replace(wire, lot=None, type="Разъём", name="наконечник"))
    assembly = _marked_card(*rows_).assemblies[0]
    assert kitset_reserve.component_unit(rows_[0]) == "м" != kitset_reserve.component_unit(rows_[4])

    (want,) = kitset_reserve.row_wants(_marked_card(*rows_)).values()

    assert (want.batch, want.unit, want.lot) == (Decimal("50.00"), "м", lead)
    assert kitset_reserve.lot_leads(assembly) == {1: 0, 3: 0}


def test_a_card_with_the_lot_in_the_first_row_only_sends_both(env):
    """Как на проде до этого выпуска: ГРН записан только в первую строку, в резерве 20 из 50."""
    client, engine = env
    shelf = lot("FRX.26.0000001", "100")
    put(shelf)
    rows_of(part("2", lot=KitLot(shelf.id, shelf.warehouse, shelf.grn)), part("3"))
    before = card(client)["version"]

    refused = client.post(f"{URL}/issue", json={"deadline": None, "indexes": ["КБ1"]})
    assert refused.status_code == 422 and card(client)["version"] == before  # a refused send writes nothing
    sent = send(client)

    assert sent["created"][0]["shortfall"] == []
    assert sum(line.reserved for line in request_lines().lines) == Decimal("50") == stored(shelf).reserved
    assert card(client)["version"] == before + 1
    assert_clean(engine)


def test_a_card_without_twin_rows_is_not_written_by_the_send(env):
    client, _engine = env
    shelf = lot("FRX.26.0000001", "100")
    put(shelf)
    rows_of(part("2"))
    edit(client, 0, lot=shelf)
    with app.state.techcards_uow_factory() as uow:
        before = uow.kitsets.get(PROJECT)
    send(client)
    with app.state.techcards_uow_factory() as uow:
        assert uow.kitsets.get(PROJECT) == before


@pytest.mark.parametrize("pos", [0, 1])
def test_an_edit_of_either_row_names_the_old_request_and_what_differs(env, pos):
    client, _engine = env
    rows_of(part("2"), part("3"))
    send(client)

    said = edit(client, pos, per="7")["kits"]

    need = {0: "100", 1: "90"}[pos]
    changes = [{"article": ART, "name": "Корпус Molex", "unit": "шт", "was": "50", "need": need}]
    assert said == [{"index": "КБ1", "no": "REQ.26.0000001", "status": "Новая", "resizable": True, "changes": changes}]
    assert card(client)["kit_stale"] == [{"index": "КБ1", "no": "REQ.26.0000001", "status": "Новая", "changes": changes}]
    assert edit(client, pos, link="https://example.test")["kits"] == []


def accept(count: str) -> None:
    """Finished goods have accepted `count` of КБ1 (the acceptance itself — act, ГРН — is not what is tested here)."""
    with app.state.shipping_uow_factory() as uow:
        uow.session.execute(update(FinishedGoodRow).where(
            FinishedGoodRow.project == PROJECT, FinishedGoodRow.item_index == "КБ1").values(accepted=Decimal(count)))
        uow.commit()


def test_a_kb_already_made_is_not_offered_for_a_recount(env):
    client, _engine = env
    rows_of(part("2"))
    send(client)
    assert edit(client, 0, per="6")["kits"] != []

    accept("9")  # 9 of 10: the last piece still needs its parts
    now = card(client)
    assert [kit["index"] for kit in now["kit_stale"]] == ["КБ1"] and now["kit_made"] == []

    accept("10")
    now = card(client)
    assert now["kit_stale"] == []
    assert now["kit_made"] == [{"index": "КБ1", "no": "REQ.26.0000001", "status": "Новая"}]
    assert edit(client, 0, per="7")["kits"] == []


def test_a_made_kb_with_only_marks_in_its_request_says_so(env):
    client, _engine = env
    mark = KitComponent("Маркировка 2/1мм", "ТУТ", name="Маркировка 2/1мм", per_unit=Decimal("4"))
    rows_of(replace(mark, article="Провод"))
    send(client)
    with app.state.fulfillment_uow_factory() as uow:  # a request made before marks left the kit
        (request,) = [item for item in uow.fulfillment.list(limit=10) if "КБ1" in item.purpose]
        uow.fulfillment.add(replace(request, version=request.version + 1, lines=tuple(
            replace(line, article=mark.article, name=mark.name) for line in request.lines)))
        uow.commit()
    rows_of(mark)
    accept("10")
    assert card(client)["kit_made"] == [{"index": "КБ1", "no": "REQ.26.0000001", "status": "Новая", "only_marks": True}]


def test_two_assemblies_under_one_kb_number_are_never_called_made():
    from types import SimpleNamespace

    one = _marked_card(part("2"))
    twin = replace(one, assemblies=(*one.assemblies, replace(one.assemblies[0], index="КБ1А")))
    good = SimpleNamespace(item_index="КБ1", accepted=Decimal("10"))
    assert kitset_reserve.made_kbs(one, [good]) == {"КБ1": Decimal("10")}
    assert kitset_reserve.made_kbs(twin, [good]) == {}


def test_the_send_window_is_told_that_the_project_is_closed(env):
    client, _engine = env
    assert client.get(f"{URL}/issue").json()["closed"] == ""
    from app.workflows.project_kitset import ChangeProjectStatusCommand, change_project_status
    from tests.factories import Actor

    change_project_status(ChangeProjectStatusCommand(
        project=PROJECT, item_indexes=("КБ1",), action="status", value="Отменён", text="заказчик отказался",
        actor=Actor(name="Технолог", department="Производство"), now=NOW,
    ), app.state.production_uow_factory)
    assert client.get(f"{URL}/issue").json()["closed"] == "Отменён"
    assert send(client)["created"]  # soft: the person is warned, not refused


def test_a_retry_after_a_send_holds_nothing_next_to_the_request(env, monkeypatch):
    """Между попытками КБ ушла на комплектацию и забрала резерв: повтор видит заявку и второй раз партию не занимает."""
    from sqlalchemy.orm.exc import StaleDataError

    client, engine = env
    shelf = lot("FRX.26.0000001", "100")
    put(shelf)
    rows_of(part("2"))
    edit(client, 0, lot=shelf)
    hold, calls = kitset_reserve.hold_kit_reserve, []

    def sent_meanwhile(command, uow):
        calls.append(command)
        if len(calls) == 1:
            monkeypatch.setattr(kitset_reserve, "hold_kit_reserve", hold)
            send(client)
            raise StaleDataError("lot moved")
        return hold(command, uow)

    monkeypatch.setattr(kitset_reserve, "hold_kit_reserve", sent_meanwhile)
    with app.state.techcards_uow_factory() as uow:
        stored_card = uow.kitsets.get(PROJECT)
    kitset_reserve.sync_rows(PROJECT, stored_card, None, KitActor(name="Т", department="П"), NOW, app.state.fulfillment_uow_factory)
    assert held(engine) == [] and stored(shelf).reserved == Decimal("20") == sum(line.reserved for line in request_lines().lines)
    assert_clean(engine)


def test_a_save_that_met_a_storekeepers_move_of_the_lot_is_counted_again(env, monkeypatch):
    """Без версии партии от экрана (правка числа): партию сдвинули между чтением и записью — считается заново."""
    from sqlalchemy.orm.exc import StaleDataError

    client, engine = env
    shelf = lot("FRX.26.0000001", "100")
    put(shelf)
    rows_of(part("2"))
    edit(client, 0, lot=shelf)
    hold, calls = kitset_reserve.hold_kit_reserve, []

    def once_lost(command, uow):
        calls.append(command)
        if len(calls) == 1:
            raise StaleDataError("lot moved")
        return hold(command, uow)

    monkeypatch.setattr(kitset_reserve, "hold_kit_reserve", once_lost)
    edit(client, 0, per="3")
    assert len(calls) == 2 and held(engine) == [Decimal("30")]


def metres(grn: str) -> StockLot:
    return replace(lot(grn, "100", unit="м"))


def test_a_lot_in_another_unit_holds_nothing_for_any_row(env):
    client, engine = env
    rows_of(part("2"), part("3"))
    shelf = metres("FRX.26.0000003")
    put(shelf)
    edit(client, 0, lot=shelf)
    assert held(engine) == [] and stored(shelf).reserved == 0
