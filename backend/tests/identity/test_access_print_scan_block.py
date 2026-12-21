"""«Доступы»: блок «Документы: печать и сканирование» правит те же хранимые права `print` / `scan`, которые сервер уже
проверяет (workflows/project_drawings_print.py, workflows/marking_labels.py, warehouse/scan_jobs_api.py). Экран ничего не
добавляет: ни нового права, ни смены умолчаний; правит только администратор, правка пишется в журнал как у матрицы."""

import json

import pytest
from sqlalchemy import select

from app.modules.identity.domain import LEVEL_SEED
from app.modules.identity.infrastructure import IdentityLevelAccessRow

from .test_access import ADMIN_ID, _client, _events, access_api  # noqa: F401  (the fixture of the access tests)

DRAWINGS = "/api/techcards/kitsets/663К.2/print-drawings"  # «Проекты» просмотр + «Печать документов» правка
SCANNERS = "/api/stock/scan/agents"  # «Сканирование документов» правка


def _stored(sessions) -> dict[str, dict[str, str]]:
    with sessions() as session:
        rows: dict[str, dict[str, str]] = {}
        for row in session.scalars(select(IdentityLevelAccessRow)):
            rows.setdefault(row.level, {})[row.section] = row.mode
        return rows


def test_stored_print_and_scan_of_every_seeded_level_are_the_defaults_and_a_screen_save_keeps_them(access_api):
    """Никто не получает и не теряет право: сохранённые строки == умолчания плана, а сохранение матрицы так, как
    её шлёт экран (ответ сервера обратно, с блоком печати/сканирования), ничего не меняет и не пишет в журнал."""
    admin = _client("admin", "admin-password")
    before = _stored(access_api)
    assert before == {level: {s: m.value for s, m in row.items()} for level, row in LEVEL_SEED.items()}
    assert {level: (row.get("print"), row.get("scan")) for level, row in before.items()} == {
        "commercial": ("edit", None), "tech_lead": ("edit", None), "pm": ("edit", "edit"),
        "storekeeper": ("edit", "edit"), "foreman": ("edit", None), "operator": ("edit", None),
    }
    overview = admin.get("/api/auth/access").json()
    assert {"print", "scan"} <= {section["key"] for section in overview["sections"]}
    assert admin.put("/api/auth/access/levels", json={"matrix": overview["matrix"]}).status_code == 200
    assert _stored(access_api) == before
    assert _events(access_api, "identity.level_access_saved") == []


def test_a_level_without_the_right_is_refused_and_with_it_allowed_on_the_real_endpoints(access_api):
    admin = _client("admin", "admin-password")
    buyer = _client("buyer", "buyer-password")  # Технический руководитель: печать — да, сканирование — нет
    assert buyer.get(DRAWINGS).status_code != 403
    scan = buyer.get(SCANNERS)
    assert scan.status_code == 403 and scan.json()["detail"] == "Сканирование документов вам не открыто."

    # Блок экрана шлёт те же ячейки матрицы: сканирование открыто, печать закрыта (пустая ячейка).
    tech = {**admin.get("/api/auth/access").json()["matrix"]["tech_lead"], "scan": "edit", "print": ""}
    assert admin.put("/api/auth/access/levels", json={"matrix": {"tech_lead": tech}}).status_code == 200
    assert buyer.get(SCANNERS).status_code != 403
    refused = buyer.get(DRAWINGS)
    assert refused.status_code == 403 and refused.json()["detail"] == "Печать документов вам не открыта."

    [event] = [e for e in _events(access_api, "identity.level_access_saved") if e.details["level"] == "tech_lead"]
    assert event.actor_id == ADMIN_ID
    assert json.loads(event.details["changes"]) == {"print": ["edit", ""], "scan": ["", "edit"]}


@pytest.mark.parametrize("login,password", [("buyer", "buyer-password"), ("receiver", "recv-password")])
def test_only_the_administrator_edits_these_rights(access_api, login, password):
    before = _stored(access_api)
    client = _client(login, password)
    assert client.put("/api/auth/access/levels", json={"matrix": {"operator": {"scan": "edit"}}}).status_code == 403
    assert _stored(access_api) == before
