"""Замена списанной ОТК штуки: списанное снова идёт в «остаток к запуску» КБ (27.12.2026).

Тираж 5, сдано 5, ОТК принял 4 и списал 1: недостачи у задания нет (`_shortfall` считает сданное цехом), поэтому цех не мог
запустить замену ничем. Команды настоящие: сдача монтажником, приёмка коробки ОТК, решение по браку, «Выполнено», запуск."""

from uuid import UUID, uuid4

import pytest

from app.main import app
from tests.production.test_api import issue_card, production_api  # noqa: F401 — фикстура
from tests.production.test_qc_items import QUALITY
from tests.production.test_stage_after_defects import _done, _listed, _work
from tests.production.test_walk_execution_facts import _as_master
from tests.workflows.test_coax_vswr_api import _as

PROJECT, KB = "591K.3", "КБ1"
OPS = [("OP-1", "Монтаж", 60, 0)]


class Shop:
    def __init__(self, client, operator_id, run=5):
        self.client, self.operator_id = client, operator_id
        self.card = issue_card(PROJECT, KB, OPS, run=str(run))

    def try_launch(self, quantity):
        _as_master()
        return self.client.post("/api/production/tasks", headers={"Idempotency-Key": f"off-{uuid4()}"},
                                json={"techcard_id": str(self.card.id), "quantity": quantity})

    def launch(self, quantity):
        launched = self.try_launch(quantity)
        assert launched.status_code == 200, launched.text
        task = launched.json()["task"]
        assigned = self.client.post(f"/api/production/tasks/{task['id']}/operations/{task['operations'][0]['id']}/assign",
                                    json={"version": task["version"], "operator_ids": [str(self.operator_id)]})
        assert assigned.status_code == 200, assigned.text
        return assigned.json()["task"]

    def hand_in(self, task, good, defect=0):
        """Монтажник сдал коробку; её id."""
        return _work(self.client, self.operator_id, _listed(self.client)[task["id"]], 1, good, defect)["box"]["id"]

    def inspect(self, box_id, accepted, rejected):
        """ОТК принял коробку: принято / брак. Id проверки."""
        _as(QUALITY)
        with app.state.production_uow_factory() as uow:
            version = uow.boxes.get(UUID(box_id)).version
        checked = self.client.post(f"/api/production/boxes/{box_id}/qc", json={
            "version": version, "accepted": accepted, "rejected": rejected, "instrument_ids": [],
            **({"defect_character": "4.1.1 Длина провода", "defect_description": "короче на 5 мм"} if rejected else {})})
        assert checked.status_code == 200, checked.text
        return checked.json()["inspection_id"]

    def decide(self, inspection_id, disposition="Списание"):
        _as({"production": "edit"}, name="Мастер")
        decided = self.client.post(f"/api/production/qc/rejections/{inspection_id}/decide",
                                   json={"disposition": disposition, "act_reference": "Акт 1"})
        assert decided.status_code == 200, decided.text

    def close(self, task, **extra):
        return _done(self.client, _listed(self.client)[task["id"]], **extra)


@pytest.fixture()
def shop(production_api):  # noqa: F811
    return Shop(*production_api)


@pytest.mark.parametrize("closed", [None, "до списания", "после списания"])
def test_a_piece_written_off_by_quality_control_can_be_launched_again(shop, closed):
    """4 приняты, 1 списана: заменить можно одну, не две — закрыто задание целиком или ещё идёт."""
    task = shop.launch(5)
    inspection = shop.inspect(shop.hand_in(task, 5), 4, 1)
    if closed == "до списания":
        assert shop.close(task).json()["task"]["finished_short"] == 0
    shop.decide(inspection)
    if closed == "после списания":
        assert shop.close(task).json()["task"]["finished_short"] == 0  # списанное ОТК — не недостача цеха

    over = shop.try_launch(2)
    assert over.status_code == 409, over.text
    replacement = shop.try_launch(1)
    assert replacement.status_code == 200, replacement.text
    assert shop.try_launch(1).status_code == 409
