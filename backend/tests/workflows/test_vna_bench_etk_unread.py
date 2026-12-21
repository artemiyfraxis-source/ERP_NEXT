"""QC-ETK-UNREAD (ревью #1530, второе, п. 2): замер КБ на стенде ВАЦ при непрочитанной ЭТК — отказ `etk_unread` (409)
до свипа (`vna_bench_api`, одна строка через `read_task_etk`)."""

from copy import deepcopy
from uuid import uuid4

from app.workflows import coax_vswr_api
from app.workflows.otk_sample import ETK_UNREAD_REFUSAL
from tests.identity.test_api_tokens import tokens_api  # noqa: F401
from tests.workflows.test_vna_bench_api import (  # noqa: F401
    calibrate_from_waiting, capture, env, measure, post, session_path, state,
)


def test_measuring_an_assembly_under_an_unread_etk_is_refused_before_the_sweep(env, monkeypatch):  # noqa: F811
    from app.modules.production.infrastructure import ProductionOperationRow, ProductionTaskRow
    from app.workflows import vna_bench_api as bench_api
    from tests.production.test_vna_sessions import session_plan

    plan_data, _ = session_plan("acm")
    task_id, operation_id = uuid4(), uuid4()
    with env["sessions"]() as session:
        session.add(ProductionTaskRow(id=task_id, number="VNA-9", source_idempotency_key="vna-9", source_fingerprint="x",
                    version=1, created_at=env["clock"].now, project="Тест", item="КБ1", name="Кабель", quantity=1,
                    status="Запущено", launched_by="Admin"))
        session.flush()
        session.add(ProductionOperationRow(id=operation_id, task_id=task_id, position=1, code="VSWR", stage="Контроль",
                    description="Контроль КСВН", seconds_per_unit=1, setup_seconds=1, norm_seconds=2))
        session.commit()
    monkeypatch.setattr(bench_api, "vna_plan", lambda *args: deepcopy(plan_data))
    monkeypatch.setattr(bench_api, "_task_etk", lambda *args: (None, {"current_revision": 3}, None))
    monkeypatch.setattr(bench_api, "task_norm", lambda *args: plan_data["profile"]["norm"])
    view = post(env, "/sessions", {"assembly": {"task_id": str(task_id)}})
    env["stub"].drive()
    view = calibrate_from_waiting(env, state(env))
    target = dict(kind="assembly", task_id=str(task_id), position=1)

    def broken(*_args):
        raise coax_vswr_api.EtkUnreadable("документ ЭТК — не словарь")

    monkeypatch.setattr(bench_api, "_task_etk", broken)
    refused = measure(env, view, target, expect=409)["detail"]
    assert refused["code"] == "etk_unread" and refused["message"] == ETK_UNREAD_REFUSAL
    assert state(env)["session"]["items"] == []
