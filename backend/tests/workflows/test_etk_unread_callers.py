"""QC-ETK-UNREAD (ревью #1530, второе, п. 2): прямые потребители ЭТК задания идут через `otk_sample.read_task_etk` —
непрочитанная ЭТК (`coax_vswr_api.EtkUnreadable`) у них не 500, а понятный ответ."""

from uuid import UUID

from app.main import app
from app.workflows import coax_vswr_api
from app.workflows.otk_sample import ETK_UNREAD_REFUSAL, ETK_UNREAD_TEXT
from tests.production.test_api import production_api  # noqa: F401
from tests.workflows.test_vna_plan_api import _plan_setup


def _broken(*_args):
    raise coax_vswr_api.EtkUnreadable("документ ЭТК — не словарь, а list")


def test_vna_plan_refuses_with_the_text_when_the_etk_is_unread(production_api, monkeypatch):  # noqa: F811
    from app.workflows import vna_plan_api

    client, _ = production_api
    params = _plan_setup(client, monkeypatch)
    monkeypatch.setattr(vna_plan_api, "_task_etk", _broken)
    response = client.get("/api/production/vna-plan", params=params)
    assert response.status_code == 409 and response.json()["detail"] == ETK_UNREAD_REFUSAL


def test_task_measurements_passport_data_and_batch_kind_answer_under_an_unread_etk(production_api, monkeypatch):  # noqa: F811
    from datetime import datetime

    from app.workflows.batch_passport import is_batch_task
    from tests.production.test_qc_items import _coax_task

    client, _ = production_api
    task = _coax_task(client, "etk-callers", quantity=1)
    monkeypatch.setattr(coax_vswr_api, "_task_etk", _broken)
    overview = client.get(f"/api/production/vswr/tasks/{task['id']}")
    assert overview.status_code == 200, overview.text
    assert ETK_UNREAD_TEXT in overview.text
    with app.state.production_uow_factory() as uow:
        loaded = uow.production.get(UUID(task["id"]))
    passport = coax_vswr_api.passport_data(app.state.production_uow_factory, app.state.techcards_uow_factory, None,
                                           loaded, 1, datetime(2026, 12, 21, 9, 0))
    assert ETK_UNREAD_TEXT in str(passport)
    assert is_batch_task(app.state.techcards_uow_factory, loaded) is False
