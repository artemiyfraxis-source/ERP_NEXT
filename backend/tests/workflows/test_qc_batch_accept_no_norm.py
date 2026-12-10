"""ОТК, КБ без нормы КСВН (повторный обход 10.12.2026, 716К.1 FAKRA: «у разъёмов нет КСВ в БД.КОАКС»): ЭТК велит мерить
каждое, норма не установлена, замеров нет — «Принять партию» отказывает по правилу (409), ничего не принято, паспорта нет.
Правило ОТК владельца 03.12.2026: без годного замера паспорта нет — ни на изделие, ни на партию."""

from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_qc_items import COAX, QUALITY, _hand
from tests.workflows.test_coax_vswr_api import UNDEFINED, _as, _launch
from tests.workflows.test_otk_passport_print import _choose, otk  # noqa: F401
from tests.workflows.test_qc_batch_accept import _audit, _code, _message, _post, _reviews, _window
from tests.workflows.test_qc_plan_api import _coax_card


def test_a_coax_batch_without_a_vswr_norm_is_refused_and_gets_no_passport(otk):  # noqa: F811
    client, _sessions, warehouse = otk
    _choose(warehouse)
    _as(QUALITY)
    card = _coax_card(norm=UNDEFINED, config={"coax": {**COAX["coax"], "vswrControl": {"mode": "all"}}}, index="КБ41")
    task = _launch(client, card, key="batch-no-norm", quantity=2)
    _hand(task, 2)

    overview = client.get(f"/api/production/vswr/tasks/{task['id']}")
    assert overview.status_code == 200, overview.text
    assert overview.json()["norm"]["status"] == "undefined" and overview.json()["control"]["mode"] == "all"

    window = _window(client, task)
    assert window["accept_refusal"], window
    assert [item["vswr_gap"] for item in window["items"]] == ["нет годного замера КСВН"] * 2
    refused = _post(client, task, window["task"]["version"], items=[item["serial_id"] for item in window["items"]])
    assert refused.status_code == 409, refused.text
    assert _code(refused) == "rule" and _message(refused) == window["accept_refusal"]

    # Ничего не записано: ни приёмки партией, ни решений, ни паспорта на партию или на изделие.
    assert [_reviews(item["serial_id"]) for item in window["items"]] == [[], []]
    assert _audit("production.qc_item_accepted_by_batch") == [] and _audit("production.qc_item_decided") == []
    assert client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport").status_code == 404
    for position in (1, 2):
        assert client.get(f"/api/production/vswr/tasks/{task['id']}/serials/{position}/passport.pdf").status_code == 409
