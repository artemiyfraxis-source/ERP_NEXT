"""QC-ETK-UNREAD (ревью #1530, второе, п. 2): запись замера сеанса ВАЦ при непрочитанной ЭТК — отказ (409) с текстом,
замер не записывается (`vna_measurement_api`, `read_task_etk`)."""

from app.workflows import coax_vswr_api
from app.workflows import vna_measurement_api as api
from app.workflows.otk_sample import ETK_UNREAD_REFUSAL
from tests.identity.test_api_tokens import tokens_api  # noqa: F401
from tests.warehouse.test_vna_jobs import capture  # noqa: F401
from tests.workflows.test_vna_measurement_api import env  # noqa: F401
from tests.workflows.test_vna_session_recording_api import counts, documents, record, review  # noqa: F401


def test_recording_a_session_under_an_unread_etk_is_refused_and_writes_nothing(env, documents, monkeypatch):  # noqa: F811
    view = review(env)
    before = counts(env)

    def broken(*_args):
        raise coax_vswr_api.EtkUnreadable("документ ЭТК — не словарь")

    monkeypatch.setattr(api, "_task_etk", broken)
    response = record(env, view)
    assert response.status_code == 409 and ETK_UNREAD_REFUSAL in response.text, response.text
    assert counts(env) == before
