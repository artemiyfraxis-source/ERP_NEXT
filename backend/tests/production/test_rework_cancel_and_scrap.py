"""«Отменить сдачу после доработки…» и «Списать остаток доработки…» (PB-2a-B2 пп. 1 и 3, ревью #1344).

Сдача после доработки по ошибке (1 шт, а на деле 0) исправлением до 0 не убирается (CHECK 0263) — её отменяют целиком
вместе с коробкой, пока на коробку никто не опирается; штуки снова «осталось доработать». Остаток «Доработки», который
оказался браком, списывают — строка «Брак на доработке» больше не висит, этап дальше не ждёт. Обе команды — мастер
(правка производства), причина обязательна, в журнал действий."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import select

from app.main import app
from app.modules.production.infrastructure import (
    ProductionBoxRow, ProductionDefectDecisionRow, ProductionOutputRow, ProductionQcInspectionRow,
)
from app.shared.persistence import AuditEventRow
from tests.production.test_api import production_api  # noqa: F401 — фикстура
from tests.production.test_stage_after_defects import _boxes, _correct, _decide, _done, _listed, _op, _returned, _rework, _work
from tests.production.test_walk_execution_facts import _as_master, _as_operator, _chain


def _defect(client, task: dict, position: int = 1) -> dict:
    return _op(_listed(client)[task["id"]], position)["defects"][0]


def _cancel(client, hand_in: dict, version: int, reason="ошибся: сдал 1, а доработано 0"):
    _as_master()
    return client.post(f"/api/production/rework-outputs/{hand_in['output_id']}/cancel",
                       json={"version": version, "reason": reason})


def _scrap(client, defect: dict, reason="при доработке порвали жилу — брак"):
    _as_master()
    return client.post(f"/api/production/defects/{defect['id']}/scrap-rest",
                       json={"version": defect["version"], "reason": reason})


def _mistaken(client, operator_id, key: str, quantity=10, defect=1):
    """Цепочка из двух этапов: этап 1 — (тираж − брак) годных + брак «Доработка», по ошибке сдано после доработки 1 шт."""
    task = _chain(client, operator_id, key, quantity=quantity, stages=("Резка", "Монтаж"))
    first = _work(client, operator_id, task, 1, quantity - defect, defect)
    record = _decide(client, first["defect"])
    _as_operator(operator_id)
    back = _rework(client, record, 1)
    assert back.status_code == 200, back.text
    return task, back.json()


# --- п. 1: отмена сдачи после доработки -------------------------------------------------------------------------------


def test_a_mistaken_rework_hand_in_is_cancelled_with_its_box_and_the_pieces_wait_for_rework_again(production_api):  # noqa: F811
    client, operator_id = production_api
    task, back = _mistaken(client, operator_id, "rw-cancel")
    defect = _defect(client, task)
    [hand_in] = defect["hand_ins"]
    assert (hand_in["good"], hand_in["box"], hand_in["cancellable"]) == ("1", back["box"]["code"] or back["box"]["number"], True)
    # Фантомная штука: этап 2 видит 10 достижимыми.
    assert _op(_listed(client)[task["id"]], 2)["reachable_quantity"] == "10"

    cancelled = _cancel(client, hand_in, defect["version"])

    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["warnings"][0].startswith("Сдача после доработки 1 шт по браку")
    after = _defect(client, task)
    assert (after["reworked"], after["rework_left"], after["hand_ins"]) == ("0", "1", [])
    assert after["version"] == defect["version"] + 1
    stage1, stage2 = (_op(_listed(client)[task["id"]], position) for position in (1, 2))
    assert stage1["fact"] == {"good": "9", "defect": "1", "processed": "10", "reworked": "0"}
    assert stage2["reachable_quantity"] == "9"
    with app.state.production_uow_factory() as uow:
        assert uow.session.get(ProductionBoxRow, UUID(back["box"]["id"])) is None
        assert uow.session.get(ProductionOutputRow, UUID(back["output"]["id"])) is None
        [event] = uow.session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "production.rework_cancelled")).all()
        assert event.aggregate_id == UUID(back["output"]["id"])
        assert (event.details["reason"], event.details["good"], event.details["defect_number"]) == (
            "ошибся: сдал 1, а доработано 0", "1", defect["number"])


def test_cancelling_needs_a_reason(production_api):  # noqa: F811
    client, operator_id = production_api
    task, _ = _mistaken(client, operator_id, "rw-reason")
    defect = _defect(client, task)
    blank = _cancel(client, defect["hand_ins"][0], defect["version"], reason="   ")
    assert blank.status_code == 422 and "Укажите причину" in blank.json()["detail"], blank.text
    assert len(_defect(client, task)["hand_ins"]) == 1


def test_cancelling_from_a_stale_form_is_409(production_api):  # noqa: F811
    client, operator_id = production_api
    task, _ = _mistaken(client, operator_id, "rw-stale", defect=2)
    defect = _defect(client, task)
    _as_operator(operator_id)
    assert _rework(client, defect, 1).status_code == 200  # ещё одна сдача — версия записи брака выросла
    stale = _cancel(client, defect["hand_ins"][0], defect["version"])
    assert stale.status_code == 409, stale.text
    assert len(_defect(client, task)["hand_ins"]) == 2


def test_a_hand_in_taken_by_the_next_stage_cannot_be_cancelled(production_api):  # noqa: F811
    client, operator_id = production_api
    task, back = _mistaken(client, operator_id, "rw-taken")
    _work(client, operator_id, task, 2, 10, boxes=[item["number"] for item in _boxes(client, task, 1)])
    defect = _defect(client, task)
    assert defect["hand_ins"][0]["cancellable"] is False

    refused = _cancel(client, defect["hand_ins"][0], defect["version"])

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"].startswith(f"Сдачу после доработки по браку {defect['number']} не отменить: коробку ")
    assert "она «Израсходована»" in refused.json()["detail"]
    assert "из неё уже взяли штуки на следующий этап" in refused.json()["detail"]
    with app.state.production_uow_factory() as uow:
        assert uow.session.get(ProductionBoxRow, UUID(back["box"]["id"])) is not None


def test_a_hand_in_accepted_by_qc_cannot_be_cancelled(production_api):  # noqa: F811
    client, operator_id = production_api
    task, back = _mistaken(client, operator_id, "rw-qc")
    with app.state.production_uow_factory() as uow:
        uow.session.get(ProductionBoxRow, UUID(back["box"]["id"])).status = "Подтверждена"
        uow.commit()
    defect = _defect(client, task)
    assert defect["hand_ins"][0]["cancellable"] is False
    refused = _cancel(client, defect["hand_ins"][0], defect["version"])
    assert refused.status_code == 422 and "она «Подтверждена»" in refused.json()["detail"], refused.text


def test_a_hand_in_whose_box_has_a_qc_inspection_cannot_be_cancelled(production_api):  # noqa: F811
    """Приёмка коробки не удаляется (0273): отмена, которая удалила бы коробку, отказывает раньше базы."""
    client, operator_id = production_api
    task, back = _mistaken(client, operator_id, "rw-inspected")
    box_id = UUID(back["box"]["id"])
    with app.state.production_uow_factory() as uow:
        uow.session.add(ProductionQcInspectionRow(
            id=uuid4(), box_id=box_id, inspector_id=operator_id, inspected_at=datetime(2026, 9, 22, 12), accepted=1, rejected=0,
            defect_character="", defect_description=""))
        uow.commit()
    defect = _defect(client, task)
    refused = _cancel(client, defect["hand_ins"][0], defect["version"])
    assert refused.status_code == 422 and "её принял ОТК" in refused.json()["detail"], refused.text
    with app.state.production_uow_factory() as uow:
        assert uow.session.get(ProductionBoxRow, box_id) is not None


def test_a_hand_in_of_a_done_task_is_not_cancelled(production_api):  # noqa: F811
    client, operator_id = production_api
    task, _ = _mistaken(client, operator_id, "rw-done", quantity=5)
    _work(client, operator_id, task, 2, 5, boxes=[item["number"] for item in _boxes(client, task, 1)])
    listed = _listed(client)[task["id"]]
    assert _done(client, listed).status_code == 200
    defect = _defect(client, task)
    refused = _cancel(client, defect["hand_ins"][0], defect["version"])
    assert refused.status_code == 422 and "не в работе" in refused.json()["detail"], refused.text


def test_a_fitter_cannot_cancel_or_scrap(production_api):  # noqa: F811
    client, operator_id = production_api
    task, _ = _mistaken(client, operator_id, "rw-fitter", defect=2)
    defect = _defect(client, task)
    _as_operator(operator_id)
    cancel = client.post(f"/api/production/rework-outputs/{defect['hand_ins'][0]['output_id']}/cancel",
                         json={"version": defect["version"], "reason": "ошибка"})
    scrap = client.post(f"/api/production/defects/{defect['id']}/scrap-rest", json={"version": defect["version"], "reason": "брак"})
    assert (cancel.status_code, scrap.status_code) == (403, 403)


# --- п. 3: списать остаток доработки ----------------------------------------------------------------------------------


def test_the_rework_rest_is_scrapped_and_the_next_stage_stops_waiting(production_api):  # noqa: F811
    client, operator_id = production_api
    task = _chain(client, operator_id, "rw-scrap", quantity=3, stages=("Резка", "Монтаж"))
    first = _work(client, operator_id, task, 1, 0, 3)
    record = _decide(client, first["defect"])
    _as_operator(operator_id)
    assert _rework(client, record, 2).status_code == 200
    _work(client, operator_id, task, 2, 2, boxes=[item["number"] for item in _boxes(client, task, 1)])
    defect = _defect(client, task)
    assert defect["rework_left"] == "1"

    scrapped = _scrap(client, defect)

    assert scrapped.status_code == 200, scrapped.text
    assert scrapped.json()["scrapped"] == "1"
    after = _defect(client, task)
    assert (after["disposition"], after["reworked"], after["rework_left"]) == ("Списание", "2", "0")
    listed = _listed(client)[task["id"]]
    stage2 = _op(listed, 2)
    assert (stage2["state"], stage2["reachable_quantity"], stage2["lost"]) == ("выполнена", "2", "1")
    with app.state.production_uow_factory() as uow:
        decision = uow.session.scalar(select(ProductionDefectDecisionRow).where(
            ProductionDefectDecisionRow.defect_id == UUID(defect["id"])))
        [event] = uow.session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "production.defect_rest_scrapped")).all()
        assert (decision.disposition, decision.act_reference) == (
            "Списание", "Акт 1; остаток 1 шт списан: при доработке порвали жилу — брак")
        assert event.details["before"]["disposition"] == "Доработка" and event.details["scrapped"] == "1"
    # Недостача #1344: 2 из 3, подтверждённая.
    closed = _done(client, listed, confirm_short=1)
    assert closed.status_code == 200 and closed.json()["task"]["finished_short"] == 1, closed.text


def test_scrapping_refuses_without_rest_or_rework_decision_or_on_a_stale_form(production_api):  # noqa: F811
    client, operator_id = production_api
    task = _chain(client, operator_id, "rw-scrap-no", quantity=5, stages=("Монтаж",))
    first = _work(client, operator_id, task, 1, 4, 1)
    undecided = _scrap(client, _defect(client, task))
    assert undecided.status_code == 422 and "нет решения «Доработка»" in undecided.json()["detail"], undecided.text
    record = _decide(client, first["defect"])
    _as_operator(operator_id)
    assert _rework(client, record, 1).status_code == 200
    stale = _scrap(client, record)
    assert stale.status_code == 409, stale.text
    nothing = _scrap(client, _defect(client, task))
    assert nothing.status_code == 422 and "доработано всё" in nothing.json()["detail"], nothing.text
    assert _scrap(client, _defect(client, task), reason=" ").status_code == 422


def test_after_scrapping_the_rest_a_hand_in_is_neither_added_nor_cancelled(production_api):  # noqa: F811
    client, operator_id = production_api
    task, _ = _mistaken(client, operator_id, "rw-scrap-then", defect=2)
    defect = _defect(client, task)
    assert _scrap(client, defect).status_code == 200
    after = _defect(client, task)
    assert after["hand_ins"][0]["cancellable"] is False
    refused = _cancel(client, after["hand_ins"][0], after["version"])
    assert refused.status_code == 422 and "решение уже «Списание»" in refused.json()["detail"], refused.text
    _as_operator(operator_id)
    again = _rework(client, after, 1)
    assert again.status_code == 422, again.text


def test_after_scrapping_the_rest_the_rework_hand_in_cannot_be_raised(production_api):  # noqa: F811
    """Ревью #1362 п. 1: брак 3 шт «Доработка», после доработки сдано 1, остаток 2 списан. ОТК вернул коробку сдачи после
    доработки — исправить её можно только вниз: 1 → 3 вернуло бы в годные списанные по акту штуки."""
    client, operator_id = production_api
    task = _chain(client, operator_id, "rw-scrap-raise", quantity=3, stages=("Резка", "Монтаж"))
    first = _work(client, operator_id, task, 1, 0, 3)
    record = _decide(client, first["defect"])
    _as_operator(operator_id)
    back = _rework(client, record, 1)
    assert back.status_code == 200, back.text
    assert _scrap(client, _defect(client, task)).status_code == 200
    box = _returned(client, back.json()["box"])

    raised = _correct(client, operator_id, box, back.json()["output"]["id"], 3)

    assert raised.status_code == 422, raised.text
    assert raised.json()["detail"] == (
        f"Остаток по браку {record['number']} списан — вернуть в годные нельзя: годных можно оставить не больше 1 шт")
    assert _defect(client, task)["reworked"] == "1"
    same = _correct(client, operator_id, box, back.json()["output"]["id"], 1)
    assert same.status_code == 200, same.text
    assert _defect(client, task)["reworked"] == "1"


def test_the_cancel_event_holds_everything_about_the_deleted_hand_in(production_api):  # noqa: F811
    """Ревью #1362 п. 2: строки сдачи и коробки удаляются — журнал хранит годные, коробку, монтажника, время сдачи, брак
    и причину, а у исправленной сдачи — всю цепочку записей."""
    client, operator_id = production_api
    task, back = _mistaken(client, operator_id, "rw-event", defect=2)
    box = _returned(client, back["box"])
    corrected = _correct(client, operator_id, box, back["output"]["id"], 2)
    assert corrected.status_code == 200, corrected.text
    defect = _defect(client, task)
    [hand_in] = defect["hand_ins"]

    assert _cancel(client, hand_in, defect["version"]).status_code == 200

    with app.state.production_uow_factory() as uow:
        [event] = uow.session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "production.rework_cancelled")).all()
        aggregate_id, details = event.aggregate_id, dict(event.details)
        operator = uow.operators.get(operator_id)
    assert aggregate_id == UUID(back["output"]["id"])  # первая запись сдачи: её id — из ключа повтора
    assert (details["good"], details["box_id"], details["box"]) == ("2", back["box"]["id"], back["box"]["code"] or back["box"]["number"])
    assert (details["operator_id"], details["operator_name"]) == (str(operator_id), operator.name)
    assert details["handed_in_at"] and details["reason"] == "ошибся: сдал 1, а доработано 0"
    assert (details["defect_id"], details["defect_number"]) == (defect["id"], defect["number"])
    assert details["output_id"] == corrected.json()["output"]["id"]
    assert details["outputs"] == [corrected.json()["output"]["id"], back["output"]["id"]]


def test_a_retry_after_the_cancel_is_refused_and_writes_nothing(production_api):  # noqa: F811
    """Ревью #1362 п. 3: ответ монтажнику потерялся, мастер отменил сдачу, клиент повторяет с тем же ключом — 409, сдача и
    коробка заново не появляются."""
    client, operator_id = production_api
    task = _chain(client, operator_id, "rw-retry", quantity=10, stages=("Резка", "Монтаж"))
    first = _work(client, operator_id, task, 1, 8, 2)
    record = _decide(client, first["defect"])
    _as_operator(operator_id)
    sent = _rework(client, record, 1, key="rw-retry-key")
    assert sent.status_code == 200, sent.text
    defect = _defect(client, task)
    assert _cancel(client, defect["hand_ins"][0], defect["version"]).status_code == 200

    _as_operator(operator_id)
    retry = _rework(client, record, 1, key="rw-retry-key")

    assert retry.status_code == 409, retry.text
    assert retry.json()["detail"].startswith(f"Сдачу после доработки по браку {record['number']} отменил мастер — обновите страницу")
    after = _defect(client, task)
    assert (after["reworked"], after["hand_ins"]) == ("0", [])
    with app.state.production_uow_factory() as uow:
        assert uow.session.get(ProductionBoxRow, UUID(sent.json()["box"]["id"])) is None


def test_unknown_hand_in_is_404(production_api):  # noqa: F811
    client, _ = production_api
    _as_master()
    missing = client.post(f"/api/production/rework-outputs/{uuid4()}/cancel", json={"version": 1, "reason": "ошибка"})
    assert missing.status_code == 404, missing.text
