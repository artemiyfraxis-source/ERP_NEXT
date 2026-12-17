"""«Назначено без станка» (#1248) is opt-in per caller: a caller that shows warnings passes `allow_missing` and returns
the text; one that cannot keeps the hard 409. The resolver's own rule is in tests/workflows/test_production_resource_context."""
from app.main import app
from app.modules.production.resource_claims import ResourceConflict
from tests.production.test_api import launch_from_card, production_api  # noqa: F401 — фикстура production_api
from tests.production.test_autoplan_api import ANNA, BORIS, apply as apply_autoplan, client, preview  # noqa: F401 — фикстура client
from tests.production.test_board_move import current, move, place, restore
from tests.production.test_production_board import assign, board, future_items, issue_route, library  # noqa: F401

WARNING = "Операция ЭТК №1: на площадке ЖУК нет действующего станка ОБ.094, ОБ.095 из ЭТК — назначено без станка"
REFUSED = "Явно выберите физический станок каждой машинной операции ЭТК"


def no_unit_on_the_site(monkeypatch):
    """Resources whose site has no unit of the ETK's machine models: with `allow_missing` the work is assigned and the
    warning is taken, without it the old refusal. Records the flag of every call."""
    calls = []
    original = app.state.production_uow_factory

    class Claims:
        @staticmethod
        def generation():
            return None

    class Resources:
        claims = Claims()

        def __init__(self):
            self.pending = []

        def describe(self, task, operation_id, operators):
            return {"enabled": True, "requirements": [], "blocked_reason": None}

        def ensure_assignment(self, task, operation_id, operators, machines=None, *, crew=False, allow_missing=False):
            calls.append(allow_missing)
            if not allow_missing:
                raise ResourceConflict(REFUSED)
            self.pending.append(WARNING)

        def checkpoint(self):  # снятие с бригады проверяет окно в точке сохранения
            return None

        def restore(self, checkpoint):
            pass

        def sync_reflow(self):
            pass

        def machine_keys(self, operation_ids=None):  # планирование: станков в двойнике нет
            from app.modules.production.dispatch import MachineOccupancy
            return MachineOccupancy.empty()

        def take_warnings(self):
            taken, self.pending = tuple(self.pending), []
            return taken

        def flush(self):
            pass

    class Wrapped:
        def __init__(self):
            self.inner = original()

        def __getattr__(self, name):
            return getattr(self.inner, name)

        def __enter__(self):
            self.inner.__enter__()
            self.inner.resources = Resources()
            return self

        def __exit__(self, *args):
            return self.inner.__exit__(*args)

    monkeypatch.setattr(app.state, "production_uow_factory", Wrapped)
    return calls


def test_board_assign_warns_instead_of_refusing(library, monkeypatch):
    http, _ = library
    issue_route("КБ1")
    [future] = board(http)["future"]
    calls = no_unit_on_the_site(monkeypatch)
    response = assign(http, ANNA, future_items(future, 1))
    assert response.status_code == 200, response.text
    number = response.json()["created"][0]["number"]
    assert f"{number}: {WARNING}" in response.json()["warnings"]
    assert calls and all(calls)


def test_board_move_and_its_undo_warn_instead_of_refusing(library, monkeypatch):
    http, _ = library
    created = place(http, ANNA, "КБ1", 1)["created"][0]
    task = current(http, created["id"])
    calls = no_unit_on_the_site(monkeypatch)
    moved = move(http, task, task["operations"][0]["id"], ANNA, BORIS)
    assert moved.status_code == 200, moved.text
    assert moved.json()["warnings"] == [f"{task['number']}: {WARNING}"]
    undone = restore(http, moved.json()["before"])
    assert undone.status_code == 200, undone.text
    assert undone.json()["warnings"] == [f"{task['number']}: {WARNING}"]
    assert calls and all(calls)


def test_autoplan_apply_returns_the_warning(library, monkeypatch):
    http, _ = library
    place(http, ANNA, "КБ1", 1)  # a launched task; autoplan places its other operations
    calls = no_unit_on_the_site(monkeypatch)  # before the preview: the resources are part of its fingerprint
    planned = preview(http, people=[str(BORIS)])
    if not planned["proposals"]:
        planned = preview(http)
    assert planned["proposals"], planned
    applied = apply_autoplan(http, planned)
    assert applied.status_code == 200, applied.text
    assert any(line.endswith(WARNING) for line in applied.json()["warnings"])
    assert calls and all(calls)


def test_single_assign_and_share_return_the_warning(library, monkeypatch):
    http, _ = library
    created = place(http, ANNA, "КБ1", 1)["created"][0]
    task = current(http, created["id"])
    operation = task["operations"][0]
    calls = no_unit_on_the_site(monkeypatch)
    assigned = http.post(f"/api/production/tasks/{task['id']}/operations/{operation['id']}/assign", json={
        "version": task["version"], "operator_ids": [str(BORIS)]})
    assert assigned.status_code == 200, assigned.text
    assert WARNING in assigned.json()["warnings"]
    task = current(http, created["id"])
    shared = http.post(f"/api/production/tasks/{task['id']}/operations/{operation['id']}/share", json={
        "version": task["version"], "operator_id": str(ANNA), "quantity": 1})
    assert shared.status_code == 200, shared.text
    assert WARNING in shared.json()["warnings"]
    assert calls == [True, True]


def test_auto_schedule_cannot_show_the_warning_and_still_refuses(production_api, monkeypatch):
    client, operator_id = production_api
    client.put(f"/api/production/skills/{operator_id}", json={"skills": [
        {"operation_code": "OP-1", "allowed": True, "stars": 5, "coefficient": "1"}]})
    launched = launch_from_card(client, "no-machine-schedule", "708К.2", "КБ1", 20, [("OP-1", "Резка", 60, 0)],
                                deadline="2026-09-30").json()["task"]
    planned = client.post(f"/api/production/tasks/{launched['id']}/schedule", json={
        "version": launched["version"], "replan": False, "max_crew": 1}).json()["variants"][0]
    calls = no_unit_on_the_site(monkeypatch)
    applied = client.post(f"/api/production/tasks/{launched['id']}/schedule/apply", json={
        "version": launched["version"], "replan": False, "max_crew": 1, "transfer_batch": planned["transfer_batch"]})
    assert applied.status_code == 409, applied.text
    assert calls == [False]
