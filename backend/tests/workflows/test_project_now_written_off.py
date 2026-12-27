"""«Дальше» проекта со списанным браком: от ОТК списанному ничего не нужно — шаг называет то, что держит тираж на самом деле.
«Доработка» — не списание, изделие без решения ОТК — не принятое. Настоящие команды: сдача коробки, приёмка ОТК, решение по
браку, склад ГП; ответ один в карточке, в списке и в «Сроках проектов»."""

from dataclasses import replace
from decimal import Decimal
from uuid import UUID

import pytest

from app.main import app
from app.modules.production.domain import FinishBasis
from app.modules.shipping.domain import FinishedGood, MoveContext
from app.modules.techcards.kitsets import KitAssembly, Kitset
from tests.production.test_api import production_api  # noqa: F401  (fixture)
from tests.production.test_qc_board_projects import _board, _decide, _decide_box, _hand, _reject_box, _task
from tests.production.test_qc_items import QUALITY, _caliper, _pass_manual_checks
from tests.workflows.test_coax_vswr_api import GOOD, NOW, _as, _body, _instrument, _launch

PROJECT = "801К.1"
EVERYTHING = {name: "edit" for name in ("projects", "production", "quality", "shipping", "techcards")}
RUN = 5


def _card(run=RUN):
    with app.state.techcards_uow_factory() as uow:
        uow.kitsets.save(Kitset(project=PROJECT, customer="ООО «Пример»", calc_source="", updated_at=NOW, updated_by="Технолог",
                                created_at=NOW, assemblies=(KitAssembly("КБ1", "Кабель ВЧ", run=Decimal(run)),)))
        uow.commit()


def _stock(accepted, sent, run=RUN):
    good = FinishedGood.create(project=PROJECT, item_index="КБ1", customer="ООО «Пример»", article="", name="Кабель ВЧ", ordered=Decimal(run), unit="шт")
    with app.state.shipping_uow_factory() as uow:
        uow.goods.add(replace(good, accepted=Decimal(accepted), shipped=Decimal(sent), sent=Decimal(sent), before_erp=Decimal(sent)),
                      MoveContext(actor="Кладовщик", occurred_at=NOW))
        uow.commit()


def _written_off(client, inspection, disposition="Списание"):
    if disposition is not None:
        _as({"production": "edit"}, name="Мастер")
        _decide_box(client, inspection, disposition)
    _as(EVERYTHING)


def _done_by_hand(client):
    marked = client.post(f"/api/techcards/kitsets/{PROJECT}/marks", json={"kb": "КБ1", "kind": "stage", "value": "Готово",
                                                                              "reason": "цех закончил"})
    assert marked.status_code == 200, marked.text


def _next(client):
    """«Дальше» карточки; список говорит то же, кроме слов кнопки отгрузки."""
    now = client.get(f"/api/techcards/kitsets/{PROJECT}/now").json()
    tile = next(item for item in client.get("/api/techcards/kitsets").json()["items"] if item["project"] == PROJECT)
    assert tile["next_step"] == now["next_step"]
    return now["next_step"]


CHOICE = "Остаток 1: доделать или закрыть"


@pytest.mark.parametrize(("rejected", "disposition", "stock", "by_facts", "by_hand"), [
    # (брак из 5, решение, (принято на склад ГП, уехало), «Дальше» по фактам, «Дальше» при «Готово», поставленном руками)
    (5, "Списание", None, "Изготовить 5 шт", "Изготовить 5 шт"),
    (1, "Списание", (4, 4), "Изготовить 1 шт", CHOICE),
    (1, "Списание", (4, 2), "Изготовить 1 шт", "Изготовить 1 шт"),
    # Принятое ОТК ещё не на складе: списанное ему не мешает, шаг прежний.
    (1, "Списание", None, "Принять на склад ГП", "Сдать в ОТК"),
    (1, "Списание", (3, 3), "Принять на склад ГП", "Сдать в ОТК"),
    # Не списание: штука ещё должна КБ (руками «Готово» при живой работе не ставится).
    (1, "Доработка", (4, 4), "Изготовить 1 шт", None),
    (1, None, (4, 4), "Изготовить 1 шт", None),
])
def test_a_written_off_piece_needs_nothing_from_quality_control(production_api, rejected, disposition, stock, by_facts, by_hand):  # noqa: F811
    client, _ = production_api
    _card()
    task = _task(client, PROJECT, "КБ1", quantity=RUN, vswr="none")
    _written_off(client, _reject_box(client, task, RUN - rejected, rejected), disposition)
    if stock:
        _stock(*stock)
    assert _next(client) == by_facts
    if by_hand is not None:
        _done_by_hand(client)
        assert _next(client) == by_hand


def test_a_replacement_in_work_is_to_be_made_then_checked_then_accepted(production_api):  # noqa: F811
    """Списали 1 из 5, четыре уехали, вместо списанной запустили новую: «Изготовить» — и при «Готово» руками; сдали её — ОТК."""
    client, _ = production_api
    _card()
    task = _task(client, PROJECT, "КБ1", quantity=RUN, vswr="none")
    _written_off(client, _reject_box(client, task, 4, 1))
    _stock(4, 4)
    _done_by_hand(client)
    assert _next(client) == CHOICE
    # Экраном сегодня сюда не прийти: запуск считает списанную штуку запущенной («запускать больше нечего»), а закрыть задание с
    # недостачей нельзя — недостача считается по сданному цехом, списание ОТК её не меняет (`application._shortfall`). Пока правило
    # запуска не исправлено (полоса launch-replacement-written-off-1227), место под замену ставим прямо в базе.
    with app.state.production_uow_factory() as uow:
        uow.production.add(uow.production.get(UUID(task["id"])).complete(
            Decimal(4), Decimal(RUN), basis=FinishBasis.STAGES, at=NOW, by="Мастер", short=1))
        uow.commit()
    assert _next(client) == CHOICE
    _as(QUALITY)
    with app.state.techcards_uow_factory() as uow:
        (card,) = [item for item in uow.techcards.list() if item.project == PROJECT]
    again = _launch(client, card, key="replacement", quantity=1)
    _as(EVERYTHING)
    assert _next(client) == "Изготовить 1 шт"
    box = _hand(again, 1, minutes=3)
    assert _next(client) == "Сдать в ОТК"  # «Готово» поставлено руками, штука у ОТК
    _as(QUALITY)
    checked = client.post(f"/api/production/boxes/{box.id}/qc", json={"version": 1, "accepted": 1, "rejected": 0, "instrument_ids": []})
    assert checked.status_code == 200, checked.text
    _as(EVERYTHING)
    assert _next(client) == "Сдать в ОТК"  # ОТК принял, склад ГП ещё нет: списанным это не считается


def test_four_items_accepted_and_one_written_off_by_items(production_api):  # noqa: F811
    """Коробка из пяти, ОТК решает по изделиям: четыре «Годно», одно «Брак» → «Списание». Пока коробка не решена целиком — дело ОТК."""
    client, _ = production_api
    _card()
    task = _task(client, PROJECT, "КБ1", quantity=RUN)
    _hand(task, RUN)
    caliper, analyser = _caliper(client), _instrument(client)
    items = {item["position"]: item["serial_id"] for group in _board(client)["groups"] for item in group["items"]}
    rejected = _decide(client, items[5], 0, "reject", defect_character="4.1 Обжим", defect_description="надрыв")
    assert rejected.status_code == 200, rejected.text
    _as({"production": "edit"}, name="Мастер")
    version = next(item for group in _board(client)["groups"] for item in group["items"] if item["serial_id"] == items[5])["review_version"]
    disposed = client.post(f"/api/production/qc/items/{items[5]}/disposition", json={
        "version": version, "disposition": "Списание", "act_reference": "Акт 1"})
    assert disposed.status_code == 200, disposed.text
    _as(EVERYTHING)
    assert _next(client) == "Проверить в ОТК"
    for position in range(1, 5):
        _as(QUALITY)
        assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=position, name=f"sn{position}.csv")).status_code == 200
        version = _pass_manual_checks(client, items[position], caliper)
        accepted = _decide(client, items[position], version, "accept")
        assert accepted.status_code == 200, accepted.text
    _as(EVERYTHING)
    assert _next(client) == "Принять на склад ГП"  # четыре годных ещё не на складе
    _stock(4, 4)
    assert _next(client) == "Изготовить 1 шт"
    _done_by_hand(client)
    assert _next(client) == CHOICE


def test_an_item_written_off_by_its_own_check_is_the_same(production_api):  # noqa: F811
    client, _ = production_api
    _card(run=1)
    task = _task(client, PROJECT, "КБ1", quantity=1)
    _hand(task, 1)
    item = next(item for group in _board(client)["groups"] for item in group["items"])
    assert _decide(client, item["serial_id"], 0, "reject", defect_character="4.1 Обжим", defect_description="надрыв").status_code == 200
    _as(EVERYTHING)
    assert _next(client) == "Проверить в ОТК"  # брак без решения — ещё дело ОТК
    _as({"production": "edit"}, name="Мастер")
    rejected = next(item for group in _board(client)["groups"] for item in group["items"])
    disposed = client.post(f"/api/production/qc/items/{item['serial_id']}/disposition", json={
        "version": rejected["review_version"], "disposition": "Списание", "act_reference": "Акт 1"})
    assert disposed.status_code == 200, disposed.text
    _as(EVERYTHING)
    assert _next(client) == "Изготовить 1 шт"


def test_the_deadlines_screen_asks_nothing_of_quality_control_either(production_api):  # noqa: F811
    client, _ = production_api
    _card()
    task = _task(client, PROJECT, "КБ1", quantity=RUN, vswr="none")
    _written_off(client, _reject_box(client, task, 0, RUN))
    row = next(item for item in client.get("/api/production/deadlines").json()["rows"] if item["project"] == PROJECT)
    assert row["steps"] and not {"ОТК", "склад"} & {step["owner"] for step in row["steps"]}
