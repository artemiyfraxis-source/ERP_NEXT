"""Замена списанной ОТК штуки: списанное снова идёт в «остаток к запуску» КБ (27.12.2026).

Тираж 5, сдано 5, ОТК принял 4 и списал 1: недостачи у задания нет (`_shortfall` считает сданное цехом), поэтому цех не мог
запустить замену ничем. Команды настоящие: сдача монтажником, приёмка коробки ОТК, решение по браку, «Выполнено», запуск.
`Shop.left` каждый раз сверяет остаток у предела запуска (`check_kb_run`), доски и «осталось запустить» арбитра."""

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event

from app.main import app
from app.modules.operations.domain import ProjectTask
from app.modules.production.api import shipped_task_ids
from app.modules.production.application import KbRunExceeded, check_kb_run, launch_production
from app.modules.production.domain import FinishBasis, ProductionStatus
from app.modules.production.launch_ready import suggested_quantity
from app.modules.production.launchable import LaunchFacts, launched_quantity, net_launched, written_off_quantity
from app.modules.production.infrastructure import ProductionQcReviewRow, ProductionSerialRow, ProductionTaskRow
from app.modules.production.qc_pieces import (
    HandInBoxReworkCommand, ReplaceBoxDecisionCommand, ScrapBoxReworkRestCommand, hand_in_box_rework, pieces_version,
    replace_box_decision, scrap_box_rework_rest,
)
from app.modules.production.traceability import DefectDisposition
from app.modules.shipping.domain import FinishedGood, MoveContext
from app.workflows.arbiter import LAUNCH, _kb_launches
from tests.factories import Actor
from tests.production.test_api import MASTER_ID, issue_card
from tests.production.test_kb_run_limit import _command
from tests.production.test_launch_ready import FulfillmentStatus, _kit_request
from tests.production.test_qc_board_projects import _etk, file_api  # noqa: F401 — фикстура: брак двух коробок подряд
from tests.production.test_qc_items import QUALITY, _board, _decide as _decide_item, _hand, _items
from tests.production.test_stage_after_defects import _done, _listed, _work
from tests.production.test_walk_execution_facts import _as_master
from tests.workflows.test_arbiter import set_run, write_off
from tests.workflows.test_coax_vswr_api import NOW, _as

PROJECT, KB = "591К.3", "КБ1"
OPS = [("OP-1", "Монтаж", 60, 0)]
ACTOR = Actor(id=MASTER_ID, name="Мастер", department="Производство")
LATER = NOW + timedelta(hours=1)


class Shop:
    def __init__(self, client, operator_id, run=5, card=None, ops=OPS):
        self.client, self.operator_id = client, operator_id
        self.card = card or issue_card(PROJECT, KB, ops, run=str(run))
        self.run = run

    def uow(self):
        return app.state.production_uow_factory()

    def set_run(self, run):
        set_run(self.uow().session_factory, run, PROJECT)
        self.run = run

    def try_launch(self, quantity):
        _as_master()
        return self.client.post("/api/production/tasks", headers={"Idempotency-Key": f"off-{uuid4()}"},
                                json={"techcard_id": str(self.card.id), "quantity": quantity})

    def launch(self, quantity):
        launched = self.try_launch(quantity)
        assert launched.status_code == 200, launched.text
        task = launched.json()["task"]
        for operation in task["operations"]:
            assigned = self.client.post(f"/api/production/tasks/{task['id']}/operations/{operation['id']}/assign",
                                        json={"version": task["version"], "operator_ids": [str(self.operator_id)]})
            assert assigned.status_code == 200, assigned.text
            task = assigned.json()["task"]
        return task

    def hand_in(self, task, good, defect=0):
        """Монтажник сдал коробку; её id."""
        return _work(self.client, self.operator_id, _listed(self.client)[task["id"]], 1, good, defect)["box"]["id"]

    def inspect(self, box_id, accepted, rejected):
        """ОТК принял коробку: принято / брак. Id проверки."""
        _as(QUALITY)
        with self.uow() as uow:
            version = uow.boxes.get(UUID(str(box_id))).version
        checked = self.client.post(f"/api/production/boxes/{box_id}/qc", json={
            "version": version, "accepted": accepted, "rejected": rejected, "instrument_ids": [],
            **({"defect_character": "4.6.16 Маркировка", "defect_description": "смазана"} if rejected else {})})
        assert checked.status_code == 200, checked.text
        return checked.json()["inspection_id"]

    def decide(self, inspection_id, disposition="Списание"):
        _as({"production": "edit"}, name="Мастер")
        decided = self.client.post(f"/api/production/qc/rejections/{inspection_id}/decide",
                                   json={"disposition": disposition, "act_reference": "Акт 1"})
        assert decided.status_code == 200, decided.text

    def write_off(self, task, accepted, rejected):
        """Коробка сдана, принята с браком, брак списан."""
        inspection = self.inspect(self.hand_in(task, accepted + rejected), accepted, rejected)
        self.decide(inspection)
        return inspection

    def version(self, inspection_id):
        with self.uow() as uow:
            return pieces_version(uow.qc.decision_for(UUID(inspection_id)), uow.qc.rejected_pieces_of(UUID(inspection_id)))

    def numbers(self, inspection_id):
        with self.uow() as uow:
            serials = {piece.serial_id for piece in uow.qc.rejected_pieces_of(UUID(inspection_id))}
            return tuple(item.serial_number for item in uow.serials.list_for_task(
                uow.qc.rejected_pieces_of(UUID(inspection_id))[0].task_id) if item.id in serials)

    def close(self, task, **extra):
        closed = _done(self.client, _listed(self.client)[task["id"]], **extra)
        assert closed.status_code == 200, closed.text
        return closed.json()["task"]

    def stock(self, accepted, sent=0):
        with app.state.shipping_uow_factory() as uow:
            good = next(iter(uow.goods.for_project(PROJECT)), None) or FinishedGood.create(
                project=PROJECT, item_index=KB, customer="", article="", name="Жгут", ordered=Decimal(self.run), unit="шт")
            uow.goods.add(replace(good, accepted=Decimal(accepted), shipped=Decimal(sent), sent=Decimal(sent), before_erp=Decimal(sent)),
                          MoveContext(actor="Кладовщик", occurred_at=NOW))
            uow.commit()

    def left(self) -> int:
        """Остаток к запуску — один у предела запуска, доски и арбитра."""
        with self.uow() as uow:
            left = next(count for count in range(self.run + 1) if self._refused(uow, count + 1))
            probe = ProjectTask.create(project=PROJECT, item_index=KB, module=LAUNCH.module, kind=LAUNCH.key, title="—",
                                       source_event_id=uuid4(), source_type="test", subject_id=None, created_at=NOW)
            assert _kb_launches(uow.session, [probe])[probe.id].rest == left
        _as_master()
        board = self.client.get("/api/production/board", params={"project": PROJECT})
        assert board.status_code == 200, board.text
        assert [item["quantity"] for item in board.json()["future"]] == ([left] if left else [])
        (item,) = self.client.get("/api/production/launchable").json()["items"]
        assert (item["remainder"], item["run"]) == (left, str(self.run))
        assert item["launched"] == self.run - left or not left
        return left

    def _refused(self, uow, quantity) -> bool:
        try:
            check_kb_run(PROJECT, KB, quantity, self.run, uow)
        except KbRunExceeded:
            return True
        return False


@pytest.fixture()
def shop(file_api):  # noqa: F811
    return Shop(*file_api)


# ── Что списание освобождает ─────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("closed", [None, "до списания", "после списания"])
def test_a_piece_written_off_by_quality_control_can_be_launched_again(shop, closed):
    """4 приняты, 1 списана: заменить можно одну, не две — закрыто задание целиком или ещё идёт."""
    task = shop.launch(5)
    inspection = shop.inspect(shop.hand_in(task, 5), 4, 1)
    if closed == "до списания":
        assert shop.close(task)["finished_short"] == 0
    assert shop.left() == 0
    shop.decide(inspection)
    if closed == "после списания":
        assert shop.close(task)["finished_short"] == 0  # списанное ОТК — не недостача цеха

    assert shop.left() == 1
    over = shop.try_launch(2)
    assert over.status_code == 409
    assert over.json()["detail"] == (
        f"По КБ {PROJECT} {KB} уже запущено 5 из 5 шт, списано ОТК 1 — можно запустить не больше 1 шт")
    shop.launch(1)
    assert shop.left() == 0
    assert shop.try_launch(1).status_code == 409


@pytest.mark.parametrize("disposition", [None, "Доработка", "Использовать как есть"])
def test_only_a_write_off_frees_the_run(shop, disposition):
    """Брак без решения и доработка ещё должны КБ штуку, «как есть» её принял — запускать нечего."""
    inspection = shop.inspect(shop.hand_in(shop.launch(5), 5), 4, 1)
    if disposition:
        shop.decide(inspection, disposition)
    assert shop.left() == 0


def test_two_write_offs_and_a_replacement_that_is_written_off_itself(shop):
    task = shop.launch(5)
    shop.write_off(task, 2, 1)
    assert shop.left() == 1
    shop.write_off(task, 1, 1)
    assert shop.left() == 2
    again = shop.launch(2)
    assert shop.left() == 0
    shop.write_off(again, 1, 1)
    assert shop.left() == 1
    shop.write_off(shop.launch(1), 0, 1)
    assert shop.left() == 1


def test_a_shortfall_and_a_write_off_of_the_same_task_add_up(shop):
    """Цех сдал 4 годных и 1 брак, ОТК списал одну из четырёх: недостача 1 — при закрытии, списанная — сразу."""
    task = shop.launch(5)
    shop.decide(shop.inspect(shop.hand_in(task, 4, 1), 3, 1))
    assert shop.left() == 1
    assert shop.close(task, confirm_short=1)["finished_short"] == 1
    assert shop.left() == 2


def test_a_shortfall_that_names_the_written_off_piece_is_not_counted_twice(shop):
    """Закрыто с недостачей 1, хотя сданы и проверены все 5: принятых четыре — свободна одна, а не две."""
    task = shop.launch(5)
    shop.write_off(task, 4, 1)
    with shop.uow() as uow:
        uow.production.add(uow.production.get(UUID(task["id"])).complete(
            Decimal(4), Decimal(5), basis=FinishBasis.STAGES, at=NOW, by="Мастер", short=1))
        uow.commit()
    assert shop.left() == 1


def test_a_write_off_corrected_to_rework_takes_the_piece_back_and_the_scrapped_rest_frees_it_again(shop):
    task = shop.launch(5)
    inspection = shop.write_off(task, 3, 2)
    assert shop.left() == 2
    replace_box_decision(ReplaceBoxDecisionCommand(
        inspection_id=UUID(inspection), disposition=DefectDisposition.REWORK, act_reference="Акт 2",
        version=shop.version(inspection), actor=ACTOR, now=LATER), shop.uow())
    assert shop.left() == 0
    returned = hand_in_box_rework(HandInBoxReworkCommand(
        inspection_id=UUID(inspection), numbers=shop.numbers(inspection)[:1], version=shop.version(inspection), actor=ACTOR,
        now=LATER, privileged=True), shop.uow())
    scrap_box_rework_rest(ScrapBoxReworkRestCommand(
        inspection_id=UUID(inspection), pieces=1, reason="не исправить", actor=ACTOR, now=LATER), shop.uow())
    assert shop.left() == 1  # одна списана, вторая ждёт ОТК
    shop.decide(shop.inspect(returned.box.id, 0, 1))  # снова брак — и списана
    assert shop.left() == 2


def test_an_item_written_off_by_its_own_check_counts_before_and_after_its_box_is_accepted(file_api):  # noqa: F811
    """ОТК по изделиям: списанное изделие считается сразу и один раз — и когда коробка принята и оно попало в её брак."""
    client, operator_id = file_api
    shop = Shop(client, operator_id, 2, _etk(PROJECT, KB, run=2))
    _as_master()
    task = shop.try_launch(2).json()["task"]
    _hand(task, 2)
    _as(QUALITY)
    first, second = _items(_board(client), "waiting")
    assert _decide_item(client, first["serial_id"], 0, "reject", defect_character="4.1 Обжим",
                        defect_description="надрыв").status_code == 200
    assert shop.left() == 0  # брак без решения
    _as({"production": "edit"}, name="Мастер")
    disposed = client.post(f"/api/production/qc/items/{first['serial_id']}/disposition", json={
        "version": _items(_board(client), "rejected")[0]["review_version"], "disposition": "Списание", "act_reference": "Акт 1"})
    assert disposed.status_code == 200, disposed.text
    assert shop.left() == 1
    with shop.uow() as uow:
        assert uow.qc.rejected_pieces([UUID(task["id"])]) == []

    _as(QUALITY)
    assert _decide_item(client, second["serial_id"], 0, "reject", defect_character="4.1 Обжим",
                        defect_description="надрыв").status_code == 200
    _as({"production": "edit"}, name="Мастер")
    disposed = client.post(f"/api/production/qc/items/{second['serial_id']}/disposition", json={
        "version": _items(_board(client), "rejected")[0]["review_version"], "disposition": "Списание", "act_reference": "Акт 2"})
    assert disposed.status_code == 200, disposed.text
    with shop.uow() as uow:
        assert len(uow.qc.rejected_pieces([UUID(task["id"])])) == 2  # коробка принята: оба в журнале её брака
    assert shop.left() == 2


# ── Пределы ──────────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("run, left", [(7, 3), (5, 1), (4, 0), (3, 0)])
def test_a_run_changed_after_the_write_off(shop, run, left):
    shop.write_off(shop.launch(5), 4, 1)
    shop.set_run(run)
    assert shop.left() == left


@pytest.mark.parametrize("accepted, left", [(0, 1), (4, 1), (5, 0)])
def test_the_remainder_never_exceeds_the_run_without_what_the_stock_accepted(shop, accepted, left):
    """Склад ГП принял все 5 (замену сделали мимо заданий) — списанное запускать уже незачем."""
    shop.write_off(shop.launch(5), 4, 1)
    shop.stock(accepted)
    shop_left = net_left(shop)
    assert shop_left == left


def net_left(shop) -> int:
    """Без доски: КБ, принятую целиком, доска к запуску не показывает вовсе."""
    with shop.uow() as uow:
        return next(count for count in range(shop.run + 1) if shop._refused(uow, count + 1))


def test_a_cancelled_task_leaves_with_its_write_offs_and_comes_back_without_the_written_off_piece(shop):
    task = shop.launch(5)
    shop.write_off(task, 4, 1)
    _as_master()
    listed = _listed(shop.client)[task["id"]]

    def cancel(version, cancelled):
        return shop.client.post(f"/api/production/tasks/{task['id']}/cancel", json={"version": version, "cancelled": cancelled})

    cancelled = cancel(listed["version"], True)
    assert cancelled.status_code == 200, cancelled.text
    assert shop.left() == 5
    version = cancelled.json()["task"]["version"]
    second = shop.launch(2)
    refused = cancel(version, False)
    assert refused.status_code == 422 and "уже запущено 2 из тиража 5 шт" in refused.json()["detail"]
    off = shop.client.post(f"/api/production/tasks/{second['id']}/cancel", json={"version": second["version"], "cancelled": True})
    assert off.status_code == 200, off.text
    shop.launch(1)
    assert cancel(version, False).status_code == 200  # 4 годных и замена — ровно тираж
    assert shop.left() == 0


def test_the_board_lists_the_kb_of_a_running_job_and_launches_the_replacement(shop):
    """Задание на 5 идёт, одна списана: доска получает «остаток 1» и списанную отдельно, назначение с доски запускает 1 шт."""
    task = shop.launch(5)
    shop.write_off(task, 4, 1)
    _as_master()
    (item,) = shop.client.get("/api/production/launchable").json()["items"]
    assert (item["run"], item["launched"], item["written_off"], item["remainder"]) == ("5", 4, 1, 1)
    assert _listed(shop.client)[task["id"]]["status"] == "Запущено"
    (future,) = shop.client.get("/api/production/board", params={"project": PROJECT}).json()["future"]
    assert (future["quantity"], future["launched"]) == (1, 4)

    assigned = shop.client.post("/api/production/board/assign", json={"operator_id": str(shop.operator_id), "start": None, "items": [{
        "techcard_id": future["techcard_id"], "techcard_version": future["techcard_version"], "position": 1, "launched": 4}]})
    assert assigned.status_code == 200, assigned.text
    assert sorted(item["quantity"] for item in _listed(shop.client).values()) == [1, 5]
    assert shop.left() == 0


@pytest.mark.parametrize("top_up, allowed", [(1, True), (2, False)])
def test_a_task_closed_short_with_a_write_off_comes_back_only_while_its_shortfall_is_free(shop, top_up, allowed):
    """Тираж 5: сдано 4 и недостача 1, из сданных одна списана — свободно 2. Вернуть задание — снова занять недостачу: рядом
    с добором на 1 она помещается (4 без списанной + 1), рядом с добором на 2 — уже нет."""
    task = shop.launch(5)
    shop.decide(shop.inspect(shop.hand_in(task, 4, 1), 3, 1))
    closed = shop.close(task, confirm_short=1)
    shop.launch(top_up)
    assert shop.left() == 2 - top_up
    shop.set_run(5)  # тираж в карточке проекта: «Вернуть в работу» сверяется с ним
    _as_master()
    back = shop.client.post(f"/api/production/tasks/{task['id']}/status", json={"version": closed["version"], "done": False})
    if allowed:
        assert back.status_code == 200, back.text
        assert back.json()["task"]["finished_short"] == 0 and shop.left() == 0
    else:
        assert back.status_code == 422, back.text
        assert "его недостачу 1 шт уже запустили" in back.json()["detail"] and "запущено 5 из тиража 5 шт" in back.json()["detail"]


# ── Соседние счета: отгружено, «Загрузка» ────────────────────────────────────────────────────────────────────────────


def test_a_kb_shipped_whole_after_a_replacement_leaves_every_queue(shop):
    """Запущено 5 и 1, списана 1, отгружено 5: уехали обе — списанная штука места в отгруженном не занимает."""
    task = shop.launch(5)
    shop.write_off(task, 4, 1)
    again = shop.launch(1)
    box = shop.hand_in(again, 1)
    shop.inspect(box, 1, 0)

    def shipped():
        with shop.uow() as uow:
            return {str(task_id) for task_id in shipped_task_ids(uow, uow.production.for_project(PROJECT))}

    shop.stock(5, sent=4)
    assert shipped() == set()
    shop.stock(5, sent=5)
    assert shipped() == {task["id"], again["id"]}
    _as_master()
    boxes = shop.client.get("/api/production/boxes", params={"task_id": again["id"]}).json()["boxes"]
    assert [item["kb_shipped"] for item in boxes if item["id"] == box] == [True]


def test_the_workload_keeps_the_hours_of_a_replacement_until_it_is_made(file_api):  # noqa: F811
    """Норма 1 ч на штуку. Сдано 5 из 5, одна списана — делать ещё час; замену запустили — всё ещё час; сдали — ноль."""
    shop = Shop(*file_api, ops=[("OP-1", "Монтаж", 3600, 0)])

    def hours():
        _as_master()
        answer = shop.client.get("/api/production/workload")
        assert answer.status_code == 200, answer.text
        total = sum(row["hours"] for row in answer.json()["projects"])
        # «Сроки проектов» считают той же «Загрузкой»; у проекта без часов работы в строке нет.
        rows = shop.client.get("/api/production/deadlines").json()["rows"]
        assert sum(row["hours"] or 0 for row in rows if row["project"] == PROJECT) == total
        return total

    assert hours() == 5
    task = shop.launch(5)
    inspection = shop.inspect(shop.hand_in(task, 5), 4, 1)
    assert hours() == 0
    shop.decide(inspection)
    assert hours() == 1
    again = shop.launch(1)
    assert hours() == 1
    shop.hand_in(again, 1)
    assert hours() == 0


def test_the_board_reads_quality_control_once_however_many_jobs_are_finished(file_api):  # noqa: F811
    """Запросов у «к запуску» и у доски столько же при 2 и при 9 выполненных заданиях со списанным: и у КБ к запуску, и у
    КБ, которой в списке нет."""
    shop = Shop(*file_api, run=50)
    sessions = shop.uow().session_factory
    engine = sessions.kw["bind"]

    def finished(count):
        for index in range(count):
            for item in (KB, "КБ-БЕЗ-ЭТК"):
                job = launch_production(_command(3, None, project=PROJECT, item=item), shop.uow())
                write_off(sessions, job.id, 1, 1, now=NOW)
                with sessions() as session, session.begin():
                    row = session.get(ProductionTaskRow, job.id)
                    row.status, row.finished_at, row.finished_by, row.finish_basis = "Выполнено", NOW, "Мастер", "stages"
                    with_box = {piece.id for piece in session.query(ProductionSerialRow).filter_by(task_id=job.id) if piece.current_box_id}
                    free = next(piece for piece in session.query(ProductionSerialRow).filter_by(task_id=job.id) if piece.id not in with_box)
                    free.status = "Брак"
                    session.add(_scrapped_review(free.id, index))

    def statements(path):
        seen = []
        hook = lambda _c, _cur, statement, *_rest: seen.append(statement)  # noqa: E731
        event.listen(engine, "before_cursor_execute", hook)
        try:
            _as_master()
            answer = shop.client.get(path)
        finally:
            event.remove(engine, "before_cursor_execute", hook)
        assert answer.status_code == 200, answer.text
        return len(seen), answer.json()

    finished(2)
    before = {path: statements(path)[0] for path in ("/api/production/launchable", "/api/production/board")}
    assert shop.left() == 50 - 2 * (3 - 2)  # из каждых трёх одна списана коробкой, одна — по изделию
    finished(7)
    after = {path: statements(path)[0] for path in before}
    assert after == before
    assert shop.left() == 50 - 9


def _scrapped_review(serial_id, index):
    return ProductionQcReviewRow(
        id=uuid4(), serial_id=serial_id, attempt=1, state="rejected", version=1, opened_at=NOW, inspector_id=MASTER_ID,
        inspector_name="Контролёр", decided_at=NOW, defect_number=f"Б-9{index}{uuid4().int % 10**6}", defect_character="4.1 Обжим",
        defect_description="надрыв", disposition="Списание", disposed_by="Мастер", disposed_at=NOW, act_reference="Акт 1")


def test_the_ready_list_offers_the_replacement_too(shop):
    """«Готово к запуску» вычитало всё сданное цехом, и списанное тоже: 5 сдано из 5 — и КБ в списке нет."""
    shop.set_run(5)
    _kit_request(PROJECT, KB, FulfillmentStatus.DONE)
    shop.write_off(shop.launch(5), 4, 1)
    _as_master()

    (row,) = shop.client.get("/api/production/launch-ready").json()["items"]
    assert (row["run"], row["launched"], row["remainder"], row["done"], row["quantity"]) == (5, 4, 1, 5, 1)
    launched = shop.client.post("/api/production/launch-ready/launch", json={"items": [{
        "techcard_id": row["techcard_id"], "techcard_version": row["techcard_version"], "launched": row["launched"],
        "quantity": row["quantity"]}]})
    assert launched.status_code == 200 and [item["quantity"] for item in launched.json()["created"]] == [1], launched.text
    assert shop.client.get("/api/production/launch-ready").json()["items"] == []


# ── Счёт без базы ────────────────────────────────────────────────────────────────────────────────────────────────────


class _Task:
    def __init__(self, quantity, status=ProductionStatus.RUNNING, short=0):
        self.id, self.project, self.item = uuid4(), PROJECT, KB
        self.quantity, self.status, self.finished_short = quantity, status, short


def test_nothing_written_off_counts_exactly_as_before():
    tasks = [_Task(5), _Task(4, ProductionStatus.DONE, 1), _Task(9, ProductionStatus.CANCELLED)]
    (key,) = launched_quantity(tasks)
    assert launched_quantity(tasks) == {key: 8} == launched_quantity(tasks, LaunchFacts({}, {key: 100}))
    assert written_off_quantity(tasks, LaunchFacts({}, {key: 100})) == {}


def test_the_stock_holds_the_written_off_pieces_but_never_tightens_the_tasks():
    tasks = [_Task(5)]
    assert [net_launched(tasks, {tasks[0].id: 2}, stocked) for stocked in (0, 3, 4, 5, 9)] == [3, 3, 4, 5, 5]


def test_the_ready_list_subtracts_the_written_off_from_what_the_shop_made():
    class Card:
        quantity, launched, written_off = 5, 4, 1
    assert [suggested_quantity(Card, Decimal(done)) for done in (0, 4, 5, 6)] == [1, 1, 1, 0]
