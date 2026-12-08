"""Правки шаблонов техкарт не теряются (обход 08.12.2026, полоса TCT-1; REFB-01).

Каждый путь записи проверяется через API: правка → сохранение → повторное чтение; две правки подряд; правка поверх
чужой (409, ничего не затёрто); черновик листа переживает сохранение, закрытие и повторное ✏️; лист операции, которую
правили в карточке, открывается с этой правкой, и сохранение листа доходит до карточки; шаблон, по которому собраны
ЭТК, не удаляется, а пробный прогон автообновления ЭТК после отказа ничего не меняет.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select

from app.main import app
from app.modules.techcards.infrastructure import RefreshRequestRow
from app.modules.techcards.template_sheets import TemplateDraft, draft_name
from app.shared.clock import moscow_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow
from app.workflows.etk_refresh import run_refresh

from .test_etk_live import _cut_template, _draft, _issued
from .test_new_operation_api import _seed
from .test_operation_card_api import EDIT, _template, operation_library_api, put_card  # noqa: F401

T1, T2, T3 = datetime(2026, 9, 24, 10, 0), datetime(2026, 9, 24, 11, 0), datetime(2026, 9, 24, 12, 0)
CARD = "/api/techcards/templates/ins-cap"
SHEETS = "/api/techcards/template-sheets"


def _at(when: datetime) -> None:
    app.dependency_overrides[moscow_now] = lambda: when


def _as(name: str, number: int) -> None:
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=UUID(f"30000000-0000-0000-0000-0000000001{number:02d}"), name=name, department="ТО"),
        email=f"user{number}@example.test", roles=frozenset({"engineer"}),
        permissions={"techcards": "edit", "erptctpl": "edit", "erpref": "edit"},
    )


def _ins_cap() -> dict[str, Any]:
    return _template("ins-cap", "INS_CAP")


def _record(name: str, *steps: str, tooling: list[dict] | None = None, defects: str = "") -> dict[str, Any]:
    return {
        "name": name, "safety": "", "defects": defects, "revision": "",
        "steps": [{"kind": "Операция", "text": text, "tolerance": ""} for text in steps],
        "tooling": tooling if tooling is not None else [{"section": "Инструмент", "name": "Инструмент",
                                                         "inventory_number": "ОБ.001"}],
    }


def _steps(client) -> list[str]:
    return [step["text"] for step in client.get(CARD).json()["document"]["steps"]]


def _open(client, template_id: str = "ins-cap") -> dict[str, Any]:
    opened = client.post(f"{SHEETS}/drafts", json={"template_id": template_id})
    assert opened.status_code == 201, opened.text
    return opened.json()


def _save(client, draft: dict[str, Any]):
    return client.post(f"{SHEETS}/drafts/{draft['id']}/save", json={
        "title": draft["draftSheet"].removeprefix("Черновик — "), "category": draft["category"], "description": "",
    })


def _sessions():
    return app.state.techcards_uow_factory().session_factory


def _audit(event_type: str) -> list[AuditEventRow]:
    with _sessions()() as session:
        return list(session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == event_type)))


# ── Карточка операции: правка, две подряд, правка поверх чужой ──

def test_two_card_edits_in_a_row_persist_and_each_reload_carries_the_next_version(operation_library_api):
    client = operation_library_api
    _seed(client, [_ins_cap()])
    version = client.get(CARD).json()["version"]

    first = client.put(CARD, json={**_record("Монтаж", "Шаг один"), "base_version": version})
    assert first.status_code == 200, first.text
    assert first.json()["version"] == client.get(CARD).json()["version"] != version
    second = client.put(CARD, json={**_record("Монтаж", "Шаг один", "Шаг два"), "base_version": first.json()["version"]})

    assert second.status_code == 200, second.text
    assert _steps(client) == ["Шаг один", "Шаг два"]


def test_a_card_edit_over_another_users_edit_is_refused_and_nothing_is_overwritten(operation_library_api):
    client = operation_library_api
    _seed(client, [_ins_cap()])
    opened = client.get(CARD).json()["version"]  # both technologists opened the same card
    _as("Петров", 1)
    assert client.put(CARD, json={**_record("Монтаж", "Правка Петрова"), "base_version": opened}).status_code == 200

    _as("Орлова", 2)
    late = client.put(CARD, json={**_record("Монтаж", "Правка Орловой"), "base_version": opened})
    blind = client.put(CARD, json=_record("Монтаж", "Без версии"))

    assert late.status_code == 409
    assert "изменили после того, как вы открыли правку" in late.json()["detail"] and "Петров" in late.json()["detail"]
    assert blind.status_code == 422
    assert _steps(client) == ["Правка Петрова"]
    assert client.get(CARD).json()["changed_by"] == "Петров"


def test_a_rename_in_the_card_moves_the_sheet_title_and_the_catalog_date(operation_library_api):
    client = operation_library_api
    _seed(client, [_ins_cap()])
    _at(T1)
    assert put_card(client, CARD, _record("Монтаж колпачка — тест", "Выполнить операцию")).status_code == 200

    [row] = client.get(SHEETS).json()["list"]
    detail = client.get(CARD).json()
    assert row["title"] == detail["title"] == "INS_CAP | Монтаж колпачка — тест"
    assert detail["name"] == "Монтаж колпачка — тест" and detail["code"] == "INS_CAP"
    assert detail["raw_rows"][0][0] == "INS_CAP | Монтаж колпачка — тест"
    assert row["updatedAt"] == T1.isoformat() and row["savedBy"] == "Администратор"
    assert client.get("/api/techcards/templates").json()["items"][0]["name"] == "Монтаж колпачка — тест"


# ── Шаблоны-листы: лист показывает действующую карточку, сохранение листа доходит до карточки ──

def test_a_sheet_edit_after_a_card_edit_is_what_the_card_and_the_api_return(operation_library_api):
    client = operation_library_api
    _seed(client, [_ins_cap()])
    _at(T1)
    tooling = [{"section": "Инструмент", "name": "Инструмент", "inventory_number": "ОБ.001"},
               {"section": "Расходники", "name": "Флюс", "norm": "0,1", "unit": "Гр."}]
    assert put_card(client, CARD, _record("Монтаж колпачка — тест", "Выполнить операцию", "Тестовый шаг",
                                          tooling=tooling)).status_code == 200
    card_edit = client.get(CARD).json()

    _at(T2)
    draft = _open(client)
    grid = draft["rows"]
    texts = [row[2] for row in grid if row and row[0] in {"Операция", "Контроль"}]
    assert draft["draftSheet"] == "Черновик — INS_CAP | Монтаж колпачка — тест" and grid[0][0] == draft["title"]
    assert texts == ["Выполнить операцию", "Тестовый шаг"]  # the sheet shows the card edit, not the old snapshot
    assert any(row[:3] == ["Расходники", "1", "Флюс"] for row in grid)

    step = next(index for index, row in enumerate(grid) if row and row[0] == "Операция")
    grid[step][2] = "ИЗМЕНЕНО В ЛИСТЕ"
    assert client.put(f"{SHEETS}/drafts/{draft['id']}", json={"rows": grid}).status_code == 200
    _at(T3)
    saved = _save(client, draft)
    assert saved.status_code == 200, saved.text

    after = client.get(CARD).json()
    assert [step["text"] for step in after["document"]["steps"]] == ["ИЗМЕНЕНО В ЛИСТЕ", "Тестовый шаг"]
    assert after["name"] == "Монтаж колпачка — тест"
    assert after["document"]["tooling"] == card_edit["document"]["tooling"]
    assert after["changed_at"].startswith(T3.isoformat()) and after["version"] != card_edit["version"]


def test_saving_the_sheet_of_a_card_edit_unchanged_keeps_the_card_as_it_was(operation_library_api):
    """A no-op save changes nothing a tech card is filled from: same document, same version — no ETK revision."""
    client = operation_library_api
    _seed(client, [_ins_cap()])
    _at(T1)
    assert put_card(client, CARD, _record("Монтаж колпачка", "Шаг А", "Шаг Б", defects="ТИПОВЫЕ ДЕФЕКТЫ: нет")).status_code == 200
    before = client.get(CARD).json()

    _at(T2)
    assert _save(client, _open(client)).status_code == 200

    after = client.get(CARD).json()
    assert after["document"] == before["document"] and after["version"] == before["version"]


def test_a_card_edit_the_sheet_cannot_show_keeps_the_sheet_closed(operation_library_api):
    """Defects typed without their heading cannot live in a sheet cell (the sheet reads them by the heading): the sheet
    is not opened rather than shown without them."""
    client = operation_library_api
    _seed(client, [_ins_cap()])
    assert put_card(client, CARD, _record("Монтаж", "Шаг", defects="Без заголовка")).status_code == 200

    refused = client.post(f"{SHEETS}/drafts", json={"template_id": "ins-cap"})

    assert refused.status_code == 409
    assert "правьте операцию в её карточке" in refused.json()["detail"]
    assert client.get(SHEETS).json()["drafts"] == []


# ── Черновик листа: переживает сохранение, закрытие и повторное ✏️ ──

def test_pencil_on_an_open_draft_reopens_it_with_its_saved_edits(operation_library_api):
    client = operation_library_api
    _seed(client, [_ins_cap()])
    draft = _open(client)
    grid = draft["rows"]
    grid[8][2] = "ЧЕРНОВАЯ ПРАВКА"
    assert client.put(f"{SHEETS}/drafts/{draft['id']}", json={"rows": grid}).status_code == 200
    # «Закрыть» writes nothing; the draft stays under «Открытые черновики».

    again = _open(client)

    assert again["id"] == draft["id"] and again["reopened"] is True and again["stale"] is False
    assert again["rows"][8][2] == "ЧЕРНОВАЯ ПРАВКА"
    assert client.get(f"{SHEETS}/drafts/{draft['id']}").json()["rows"][8][2] == "ЧЕРНОВАЯ ПРАВКА"
    assert _save(client, again).status_code == 200
    assert client.get(CARD).json()["document"]["tooling"][0]["name"] == "ЧЕРНОВАЯ ПРАВКА"
    assert client.get(SHEETS).json()["drafts"] == []


def test_a_draft_opened_before_a_card_edit_is_not_saved_over_it(operation_library_api):
    client = operation_library_api
    _seed(client, [_ins_cap()])
    _at(T1)
    draft = _open(client)
    grid = draft["rows"]
    grid[10][2] = "Правка листа"
    client.put(f"{SHEETS}/drafts/{draft['id']}", json={"rows": grid})
    _at(T2)
    _as("Петров", 1)
    assert put_card(client, CARD, _record("Монтаж", "Правка карточки")).status_code == 200

    _at(T3)
    _as("Орлова", 2)
    refused = _save(client, draft)

    assert refused.status_code == 409
    assert "изменили после того, как открыли черновик" in refused.json()["detail"]
    assert _steps(client) == ["Правка карточки"]
    [kept] = client.get(SHEETS).json()["drafts"]
    assert kept["id"] == draft["id"] and kept["stale"] is True
    assert client.get(f"{SHEETS}/drafts/{draft['id']}").json()["rows"][10][2] == "Правка листа"
    # Dropped and opened again, the sheet carries the card edit.
    assert client.delete(f"{SHEETS}/drafts/{draft['id']}").json() == {"dropped": True}
    assert [row[2] for row in _open(client)["rows"] if row and row[0] == "Операция"] == ["Правка карточки"]


def test_a_draft_left_by_the_old_screen_without_the_card_edit_is_refused(operation_library_api):
    """A draft built from the sheet under a card edit (before this fix) would wipe the card edit on save."""
    client = operation_library_api
    _seed(client, [_ins_cap()])
    _at(T1)
    assert put_card(client, CARD, _record("Монтаж", "Правка карточки")).status_code == 200
    with app.state.techcards_uow_factory() as uow:
        row = uow.operation_cards.sheet("ins-cap")
        uow.operation_cards.put_draft(TemplateDraft(
            id=uuid4(), name=draft_name(row.title), existing_template_id="ins-cap", title=row.title,
            category=row.category, description="", rows=tuple(tuple(item) for item in _ins_cap()["rows"]), images=(),
            created_at=T2, created_by="старый экран", updated_at=T2,
        ))
        uow.commit()
    [draft] = client.get(SHEETS).json()["drafts"]

    _at(T3)
    refused = _save(client, draft)

    assert refused.status_code == 409 and "без правки из карточки" in refused.json()["detail"]
    assert _steps(client) == ["Правка карточки"]


def test_a_draft_grid_saved_from_another_window_is_not_overwritten(operation_library_api):
    client = operation_library_api
    _seed(client, [_ins_cap()])
    _at(T1)
    draft = _open(client)
    first, second = [list(map(list, draft["rows"])) for _ in range(2)]
    first[10][2], second[10][2] = "Окно один", "Окно два"

    _at(T2)
    saved = client.put(f"{SHEETS}/drafts/{draft['id']}", json={"rows": first, "base_updated_at": draft["updatedAt"]})
    late = client.put(f"{SHEETS}/drafts/{draft['id']}", json={"rows": second, "base_updated_at": draft["updatedAt"]})

    assert saved.status_code == 200 and saved.json()["updatedAt"] == T2.isoformat()
    assert late.status_code == 409 and "из другого окна" in late.json()["detail"]
    assert client.get(f"{SHEETS}/drafts/{draft['id']}").json()["rows"][10][2] == "Окно один"


def test_dropping_a_draft_is_journaled(operation_library_api):
    client = operation_library_api
    _seed(client, [_ins_cap()])
    draft = _open(client)

    assert client.delete(f"{SHEETS}/drafts/{draft['id']}").json() == {"dropped": True}

    [event] = _audit("techcards.template_draft_dropped")
    assert event.actor_name == "Администратор"
    assert event.details["draft"] == draft["draftSheet"] and event.details["template"] == "ins-cap"


# ── Удаление шаблона, по которому собраны ЭТК (tct-11, REFB-01) ──

def _pending_requests() -> int:
    with _sessions()() as session:
        return session.scalar(select(func.count()).select_from(RefreshRequestRow).where(
            RefreshRequestRow.processed_at.is_(None))) or 0


def test_a_template_used_by_etks_is_not_deleted_and_the_refresh_dry_run_sees_no_change(operation_library_api):
    client = operation_library_api
    # A second template keeps the library non-empty: a deleted CUT_WIRE would then show as a revision of P-400 and a
    # refreshed P-402 draft (checked by hand), not as «library not loaded».
    _seed(client, [_cut_template(), _template("strip", "STRIP_WIRE")])
    _issued(client, "P-400")
    _draft(client, "P-402")
    before = run_refresh(_sessions(), dry_run=True, everything=True)
    assert [item.status for item in before.cards] == ["unchanged", "unchanged"]
    pending = _pending_requests()

    refused = client.delete(f"{SHEETS}/cut-wire")
    usage = client.get(f"{SHEETS}/cut-wire/usage").json()
    after = run_refresh(_sessions(), dry_run=True, everything=True)

    assert refused.status_code == 409
    detail = refused.json()["detail"]
    assert "используют ЭТК (2): P-400 КБ1 (выдана), P-402 КБ1 (черновик)" in detail
    assert "Отредактируйте шаблон или выпустите ЭТК без этой операции" in detail
    assert usage["cards"] == [{"project": "P-400", "item": "КБ1", "status": "Выдана"},
                              {"project": "P-402", "item": "КБ1", "status": "Черновик"}]
    assert client.get("/api/techcards/templates/cut-wire").status_code == 200
    assert _pending_requests() == pending
    assert after.count("revised", "refreshed", "conflict", "failed") == 0
    assert [(item.status, item.conflicts) for item in after.cards] == [(item.status, item.conflicts) for item in before.cards]
    assert _audit("techcards.template_sheet_deleted") == []


def test_an_unused_template_is_deleted_and_journaled(operation_library_api):
    client = operation_library_api
    _seed(client, [_cut_template(), _template("strip", "STRIP_WIRE")])
    _issued(client, "P-400")  # uses CUT_WIRE only

    assert client.get(f"{SHEETS}/strip/usage").json()["cards"] == []
    deleted = client.delete(f"{SHEETS}/strip")

    assert deleted.status_code == 200 and deleted.json()["deleted"] is True
    assert client.get("/api/techcards/templates/strip").status_code == 404
    [event] = _audit("techcards.template_sheet_deleted")
    assert event.details == {"id": "strip", "title": "STRIP_WIRE | Операция", "code": "STRIP_WIRE"}
