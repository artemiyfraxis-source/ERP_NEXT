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

import pytest
from sqlalchemy import func, select

from app.main import app
from app.modules.techcards.infrastructure import (
    OperationCardDraftRow, OperationCardTemplateRow, RefreshRequestRow, SqlAlchemyOperationCardRepository,
)
from app.modules.techcards.template_sheets import DRAFT_BASE_KEY, TemplateDraft, draft_name
from app.shared.clock import SHOP_TZ, shop_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow
from app.workflows.etk_refresh import run_refresh

from .test_etk_live import _cut_template, _draft, _issued
from .test_new_operation_api import _op_rows, _seed
from .test_operation_card_api import EDIT, _template, operation_library_api, put_card  # noqa: F401

T1, T2, T3 = datetime(2026, 9, 24, 10, 0), datetime(2026, 9, 24, 11, 0), datetime(2026, 9, 24, 12, 0)
SHOP = SHOP_TZ  # часы сервера — время цеха (Берлин)
INS_ROW = {
    "Номер": "INS_CAP", "Название": "Монтаж", "Машина": "", "Время подготовки, сек": "120",
    "opNumber": "INS_CAP", "opName": "Монтаж", "tPrep": "120",
}
CARD = "/api/techcards/templates/ins-cap"
SHEETS = "/api/techcards/template-sheets"


def _at(when: datetime) -> None:
    app.dependency_overrides[shop_now] = lambda: when


def _as(name: str, number: int, references: str = "edit") -> None:
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=UUID(f"30000000-0000-0000-0000-0000000001{number:02d}"), name=name, department="ТО"),
        email=f"user{number}@example.test", roles=frozenset({"engineer"}),
        permissions={"techcards": "edit", "erptctpl": "edit", "erpref": references},
    )


def _ins_row(client) -> dict[str, Any]:
    return next(row for row in _op_rows(client) if row["fields"].get("opNumber") == "INS_CAP")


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
    assert client.put(f"{SHEETS}/drafts/{draft['id']}", json={"rows": grid, "base_updated_at": draft["updatedAt"]}).status_code == 200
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
    assert client.put(f"{SHEETS}/drafts/{draft['id']}", json={"rows": grid, "base_updated_at": draft["updatedAt"]}).status_code == 200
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
    client.put(f"{SHEETS}/drafts/{draft['id']}", json={"rows": grid, "base_updated_at": draft["updatedAt"]})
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
    assert [{key: card[key] for key in ("project", "item", "status")} for card in usage["cards"]] == [
        {"project": "P-400", "item": "КБ1", "status": "Выдана"}, {"project": "P-402", "item": "КБ1", "status": "Черновик"}]
    assert all(card["id"] for card in usage["cards"])  # the delete window links each card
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


# ── Ревью #1287: черновик старого экрана, метка черновика, время черновика, переименование одной записью ──

def test_an_old_screen_draft_is_refused_even_when_its_steps_were_then_changed(operation_library_api):
    """Production case: INS_CAP renamed and its steps changed in the card; a draft opened by the old screen (from the
    sheet without that edit) gets new steps and is saved. Comparing fields would let it through (the steps differ) and
    roll the name back; a draft without the template mark is refused whatever it holds."""
    client = operation_library_api
    _seed(client, [_ins_cap()])
    _at(T1)
    assert put_card(client, CARD, _record("Монтаж колпачка", "Шаг из карточки")).status_code == 200
    with app.state.techcards_uow_factory() as uow:
        row = uow.operation_cards.sheet("ins-cap")
        uow.operation_cards.put_draft(TemplateDraft(
            id=uuid4(), name=draft_name(row.title), existing_template_id="ins-cap", title=row.title,
            category=row.category, description="", rows=tuple(tuple(item) for item in _ins_cap()["rows"]), images=(),
            created_at=T2, created_by="старый экран", updated_at=T2,
        ))
        uow.commit()
    [draft] = client.get(SHEETS).json()["drafts"]
    assert draft["stale"] is True
    grid = client.get(f"{SHEETS}/drafts/{draft['id']}").json()["rows"]
    grid[10][2] = "Шаг, поправленный в листе"
    # Walk 21.12 (TCT-16): «Сохранить черновик» already refuses it, not only the final save.
    kept = client.put(f"{SHEETS}/drafts/{draft['id']}", json={"rows": grid, "base_updated_at": draft["updatedAt"]})
    assert kept.status_code == 409 and "без правки из карточки" in kept.json()["detail"]

    _at(T3)
    refused = _save(client, draft)

    assert refused.status_code == 409 and "без правки из карточки" in refused.json()["detail"]
    after = client.get(CARD).json()
    assert after["name"] == "Монтаж колпачка" and _steps(client) == ["Шаг из карточки"]


def test_the_template_mark_of_a_draft_never_leaves_the_draft(operation_library_api):
    client = operation_library_api
    template = _ins_cap()
    template["images"] = [{"row": 3, "col": 2, "driveFileId": "img-1"}]
    _seed(client, [template])
    draft = _open(client)

    with _sessions()() as session:
        stored = session.get(OperationCardDraftRow, UUID(draft["id"])).images
    assert [item for item in stored if DRAFT_BASE_KEY in item]  # the mark is kept with the draft…
    image = {"row": 3, "col": 2, "driveFileId": "img-1", "width": None, "height": None}
    assert draft["images"] == [image]  # …and never shown
    assert client.get(f"{SHEETS}/drafts/{draft['id']}").json()["images"] == draft["images"]
    assert _save(client, draft).status_code == 200

    with _sessions()() as session:
        saved = session.get(OperationCardTemplateRow, "ins-cap")
        assert saved.images == [image]
    assert DRAFT_BASE_KEY not in str(client.get(CARD).json())


def test_a_draft_grid_save_takes_the_time_exactly_as_the_api_returned_it(operation_library_api):
    client = operation_library_api
    _seed(client, [_ins_cap()])
    _at(datetime(2026, 9, 24, 10, 0, 0, 120000, tzinfo=SHOP))  # the server clock is aware; SQLite gives it back naive
    draft = _open(client)
    assert draft["updatedAt"] == "2026-09-24T10:00:00.120000+02:00"   # летнее время цеха
    grid = draft["rows"]

    _at(datetime(2026, 9, 24, 11, 0, tzinfo=SHOP))
    first = client.put(f"{SHEETS}/drafts/{draft['id']}", json={"rows": grid, "base_updated_at": draft["updatedAt"]})
    late = client.put(f"{SHEETS}/drafts/{draft['id']}", json={"rows": grid, "base_updated_at": draft["updatedAt"]})
    reloaded = client.get(f"{SHEETS}/drafts/{draft['id']}").json()
    _at(datetime(2026, 9, 24, 12, 0, tzinfo=SHOP))
    again = client.put(f"{SHEETS}/drafts/{draft['id']}", json={"rows": grid, "base_updated_at": reloaded["updatedAt"]})

    assert first.status_code == 200, first.text
    assert late.status_code == 409
    assert again.status_code == 200, again.text


def test_a_rename_in_the_card_renames_the_bd_op_row_in_the_same_write(operation_library_api):
    client = operation_library_api
    _seed(client, [_ins_cap()], [INS_ROW])
    row = _ins_row(client)
    version = client.get(CARD).json()["version"]

    saved = client.put(CARD, json={**_record("Монтаж колпачка", "Выполнить операцию"), "base_version": version,
                                   "op_record_id": row["id"],
                                   "op_edits": [{"field": "Время подготовки, сек", "old": "120", "value": "150"}]})

    assert saved.status_code == 200, saved.text
    fields = _ins_row(client)["fields"]
    assert fields["opName"] == fields["Название"] == "Монтаж колпачка"
    assert fields["Время подготовки, сек"] == "150"
    assert saved.json()["op_records"][0]["fields"]["opName"] == "Монтаж колпачка"
    assert client.get(CARD).json()["name"] == "Монтаж колпачка"


def test_a_failing_template_write_leaves_the_bd_op_row_untouched(operation_library_api, monkeypatch):
    client = operation_library_api
    _seed(client, [_ins_cap()], [INS_ROW])
    row = _ins_row(client)
    version = client.get(CARD).json()["version"]

    def broken(*_args, **_kwargs):
        raise RuntimeError("шаблон не записан")

    monkeypatch.setattr(SqlAlchemyOperationCardRepository, "edit", broken)
    with pytest.raises(RuntimeError):
        client.put(CARD, json={**_record("Монтаж колпачка", "Выполнить операцию"), "base_version": version,
                               "op_record_id": row["id"],
                               "op_edits": [{"field": "Время подготовки, сек", "old": "120", "value": "150"}]})
    monkeypatch.undo()

    assert _ins_row(client)["fields"] == row["fields"]
    assert client.get(CARD).json()["name"] == "Операция"


def test_a_stale_parameter_edit_refuses_the_whole_save(operation_library_api):
    client = operation_library_api
    _seed(client, [_ins_cap()], [INS_ROW])
    row = _ins_row(client)
    version = client.get(CARD).json()["version"]

    refused = client.put(CARD, json={**_record("Монтаж колпачка", "Другой шаг"), "base_version": version,
                                     "op_record_id": row["id"],
                                     "op_edits": [{"field": "Время подготовки, сек", "old": "999", "value": "150"}]})

    assert refused.status_code == 409 and "запись уже поменяли" in refused.json()["detail"]
    assert _ins_row(client)["fields"] == row["fields"]
    assert client.get(CARD).json()["name"] == "Операция" and _steps(client) == ["Выполнить операцию"]


def test_a_rename_without_the_reference_right_is_refused_whole(operation_library_api):
    client = operation_library_api
    _seed(client, [_ins_cap()], [INS_ROW])
    row = _ins_row(client)
    _as("Технолог", 3, references="view")

    refused = put_card(client, CARD, _record("Монтаж колпачка", "Выполнить операцию"))
    steps_only = put_card(client, CARD, _record("Операция", "Новый шаг"))

    assert refused.status_code == 403
    assert "открыта вам только на просмотр" in refused.json()["detail"] and "Ничего не записано" in refused.json()["detail"]
    assert steps_only.status_code == 200  # without a rename the template right is enough
    _as("Администратор", 4)
    assert _ins_row(client)["fields"] == row["fields"]
    assert client.get(CARD).json()["name"] == "Операция" and _steps(client) == ["Новый шаг"]


# ── Обход 21.12.2026 (L06): лист без правки сохраняется без записи; устаревший черновик — отказ уже на «Сохранить черновик» ──

def _stored(template_id: str | None = None) -> str:
    """Every column of the stored templates, byte for byte (JSON keys in the stored order, not sorted)."""
    import json

    with _sessions()() as session:
        query = select(OperationCardTemplateRow).order_by(OperationCardTemplateRow.id)
        if template_id:
            query = query.where(OperationCardTemplateRow.id == template_id)
        rows = session.scalars(query).all()
        return json.dumps([{column.key: getattr(row, column.key) for column in row.__table__.columns} for row in rows],
                          ensure_ascii=False, default=str)


def _screen_grid(rows: list[list[str]]) -> list[list[str]]:
    """The grid as the «Шаблоны-листы» window sends it back: every row padded to the widest one, at least 7 cells."""
    width = max([7, *(len(row) for row in rows)])
    return [[*row, *[""] * (width - len(row))] for row in rows]


def _save_unchanged(client, template_id: str) -> dict[str, Any]:
    draft = _open(client, template_id)
    stored = client.put(f"{SHEETS}/drafts/{draft['id']}", json={
        "rows": _screen_grid(draft["rows"]), "base_updated_at": draft["updatedAt"]})
    assert stored.status_code == 200, stored.text
    saved = client.post(f"{SHEETS}/drafts/{draft['id']}/save", json={
        "title": draft["draftSheet"].removeprefix("Черновик — "), "category": draft["category"],
        "description": draft["description"]})
    assert saved.status_code == 200, saved.text
    return saved.json()


def test_saving_every_library_sheet_unchanged_writes_nothing(operation_library_api):
    """The whole bundled library (base + ERP templates, as on a fresh server): open each sheet, send the grid back as the
    window pads it, save — not one byte of any template changes (grid, pictures, card edit, «Изменено», document), so the
    nightly ETK refresh finds nothing to re-issue."""
    from app.modules.techcards.seed_library import seed_base, seed_erp

    client = operation_library_api
    factory = app.state.techcards_uow_factory
    seed_base(factory, T1)
    seed_erp(factory, T1)
    ids = [item["id"] for item in client.get(SHEETS).json()["list"]]
    assert len(ids) > 100
    before = _stored()
    _at(T2)

    results = [_save_unchanged(client, template_id) for template_id in ids]

    assert {result["action"] for result in results} == {"unchanged"}
    assert _stored() == before
    assert client.get(SHEETS).json()["drafts"] == []
    assert _audit("techcards.template_sheet_saved") == []


def test_saving_the_sheet_of_a_card_edit_unchanged_writes_nothing(operation_library_api):
    client = operation_library_api
    _seed(client, [_ins_cap()])
    _at(T1)
    tooling = [{"section": "Инструмент", "name": "Пинцет", "inventory_number": "ОБ.001"},
               {"section": "Расходники", "name": "Флюс", "norm": "0,1", "unit": "Гр."}]
    assert put_card(client, CARD, _record("Монтаж колпачка", "Шаг А", "Шаг Б", tooling=tooling,
                                          defects="ТИПОВЫЕ ДЕФЕКТЫ: нет")).status_code == 200
    before = _stored("ins-cap")
    _at(T2)

    assert _save_unchanged(client, "ins-cap")["action"] == "unchanged"

    assert _stored("ins-cap") == before


def test_one_changed_cell_is_saved_and_edge_spaces_alone_are_no_change(operation_library_api):
    client = operation_library_api
    _seed(client, [_ins_cap()])
    before = _stored("ins-cap")
    draft = _open(client)
    spaced = client.post(f"{SHEETS}/drafts/{draft['id']}/save", json={
        "title": f"  {draft['title']} ", "category": f"{draft['category']} ", "description": " "})
    assert spaced.json()["action"] == "unchanged" and _stored("ins-cap") == before

    draft = _open(client)
    grid = draft["rows"]
    grid[10][2] = "Новый текст шага"
    assert client.put(f"{SHEETS}/drafts/{draft['id']}", json={"rows": grid, "base_updated_at": draft["updatedAt"]}).status_code == 200
    _at(T2)
    saved = _save(client, draft)

    assert saved.json()["action"] == "updated"
    assert _steps(client) == ["Новый текст шага"] and _stored("ins-cap") != before
    assert len(_audit("techcards.template_sheet_saved")) == 1


def test_a_draft_grid_is_refused_once_the_template_changed_in_the_card(operation_library_api):
    """Tab A opened the sheet, tab B changed the card: tab A's «Сохранить черновик» is refused at once (409), the draft keeps
    what it held, the card edit stays."""
    client = operation_library_api
    _seed(client, [_ins_cap()])
    _at(T1)
    draft = _open(client)
    _at(T2)
    _as("Петров", 1)
    assert put_card(client, CARD, _record("Монтаж", "Правка карточки")).status_code == 200

    _as("Орлова", 2)
    grid = draft["rows"]
    grid[10][2] = "Правка листа"
    refused = client.put(f"{SHEETS}/drafts/{draft['id']}", json={"rows": grid, "base_updated_at": draft["updatedAt"]})

    assert refused.status_code == 409
    assert "изменили после того, как открыли черновик" in refused.json()["detail"] and "Петров" in refused.json()["detail"]
    assert client.get(f"{SHEETS}/drafts/{draft['id']}").json()["rows"][10][2] == "Выполнить операцию"
    assert _steps(client) == ["Правка карточки"]


def test_a_grid_write_without_the_drafts_mark_is_refused_and_writes_nothing(operation_library_api):
    client = operation_library_api
    _seed(client, [_ins_cap()])
    draft = _open(client)
    grid = draft["rows"]
    grid[10][2] = "Без отметки"

    blind = client.put(f"{SHEETS}/drafts/{draft['id']}", json={"rows": grid})

    assert blind.status_code == 422 and "Сетка не записана" in blind.json()["detail"]
    assert client.get(f"{SHEETS}/drafts/{draft['id']}").json()["rows"][10][2] == "Выполнить операцию"


def test_a_window_whose_draft_was_saved_unchanged_elsewhere_keeps_its_input_in_a_new_draft(operation_library_api):
    """A has the sheet open and types; B opens the same draft and saves it without edits — the draft is closed. A's
    «Сохранить черновик» gets 404 (nothing overwritten), and the window's way out — open the sheet again and write A's
    grid into the new draft — keeps A's input."""
    client = operation_library_api
    _seed(client, [_ins_cap()])
    _at(T1)
    a = _open(client)
    _as("Петров", 1)
    b = _open(client)
    assert b["id"] == a["id"]
    _at(T2)
    assert _save(client, b).json()["action"] == "unchanged"

    _as("Орлова", 2)
    grid = a["rows"]
    grid[10][2] = "Ввод A"
    gone = client.put(f"{SHEETS}/drafts/{a['id']}", json={"rows": grid, "base_updated_at": a["updatedAt"]})
    assert gone.status_code == 404

    _at(T3)
    again = _open(client)
    kept = client.put(f"{SHEETS}/drafts/{again['id']}", json={"rows": grid, "base_updated_at": again["updatedAt"]})
    assert kept.status_code == 200 and kept.json()["rows"][10][2] == "Ввод A"
    assert _save(client, again).json()["action"] == "updated" and _steps(client) == ["Ввод A"]
