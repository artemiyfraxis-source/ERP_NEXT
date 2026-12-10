"""A revision of an issued ETK exists only for a real change (walk 08.12.2026, TC-ETK): «Сохранить» with nothing
changed writes nothing, a change is exactly one revision whose journal names the operation in Russian and lists every
field old → new, two people editing one ETK — the second is refused with who changed it."""

from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

import pytest

from app.modules.techcards.application import (
    SketchChange, _edited_operation, _stored_operation, operation_changes, operation_label, recheck_sketch_sizes,
    route_changes,
)
from app.modules.techcards.etk_read import card_view
from app.modules.techcards.project_cards import ProjectTechcard, TechcardRevision, TechcardStatus, operation_key
from app.shared.identity import Actor

from .test_etk_golden import _cases
from .test_etk_live import TEMPLATES
from .test_project_cards import NOW, project_techcards_api  # noqa: F401

ACTOR = Actor(id=UUID("30000000-0000-0000-0000-000000000009"), name="Технолог", department="ТО")
SAFETY_HEAD = "ВАЖНО! ТРЕБОВАНИЕ БЕЗОПАСНОСТИ:"


def _form_payload(view_op: dict[str, Any]) -> dict[str, Any]:
    """What «Править операцию» sends when nothing was touched (ProjectEtk editDraft → save): the operation as the
    screen read it, the card's texts as the form holds them."""
    card = view_op["card"]
    return {**view_op, "card": {
        **card,
        "safety": str(card.get("safety") or "").replace(SAFETY_HEAD, "", 1).lstrip(),
        "defects": card.get("defects") or "",
        "steps": [{"kind": step.get("kind") or "Операция", "text": step.get("text") or "",
                   "tolerance": step.get("tolerance") or ""} for step in card.get("steps") or []],
        "tooling": [{"section": tool.get("section") or "Инструмент", "name": tool.get("name") or "",
                     "inventory_number": tool.get("inventory_number") or "", "program": tool.get("program") or "",
                     "parameters": tool.get("parameters") or "", "norm": tool.get("norm") or "",
                     "unit": tool.get("unit") or ""} for tool in card.get("tooling") or []],
    }}


def _issued_card(document: dict[str, Any]) -> ProjectTechcard:
    card = ProjectTechcard.create(project="720К.", item_index="КБ1", product_name="Жгут", source_calculation="",
                                  deadline=None, now=NOW)
    return replace(card.rebuild(document, NOW), status=TechcardStatus.ISSUED, revision=1, issued_at=NOW)


def _with_cards(document: dict[str, Any]) -> dict[str, Any]:
    """Golden documents whose templates the test library lacks (coax, splices): every operation gets a code and a card."""
    for index, op in enumerate(document["operations"]):
        op["code"] = op.get("code") or f"OP{index + 1}"
        op["card"] = op.get("card") or {"name": "Операция", "safety": "", "defects": "", "tooling": [
            {"section": "Инструмент", "number": "1", "name": "Нож", "inventory_number": "", "program": "",
             "parameters": "", "norm": "0,5", "unit": "м"}],
            "steps": [{"number": "1", "kind": "Операция", "text": "Сделать", "tolerance": "-"}]}
    return document


@pytest.mark.parametrize("case", list(_cases().keys()))
def test_an_untouched_form_of_every_generated_operation_changes_nothing(case: str):
    """The form sends back the operation as the screen showed it (parts with ГРН, housings, the generator chain, coax
    connector fields): compared with the stored one it is no change at all, for every operation of every golden ETK."""
    card = _issued_card(_with_cards(_cases()[case]()))
    view = json.loads(json.dumps(card_view(card, templates=TEMPLATES), default=str))
    checked = 0
    for view_op in view["document"]["operations"]:
        if not isinstance(view_op.get("card"), dict) or not view_op.get("code"):
            continue
        key = operation_key(view_op)
        edited = card.edit_operation(key, _edited_operation(_form_payload(view_op), ACTOR, NOW), NOW)
        after = next(item for item in edited.document["operations"] if operation_key(item) == key)
        assert operation_changes(_stored_operation(card, key, ACTOR), after) == [], (case, key)
        checked += 1
    assert checked


def _operation(**card: Any) -> dict[str, Any]:
    return {"position": 3, "code": "CRIMP_auto", "connector": "X4", "side": "", "title": "Обжим контактов",
            "fields": {"strip": {"a": True, "lenA": "5.5"}},
            "card": {"name": "Обжим", "safety": "", "defects": "", "tooling": [], "steps": [
                {"number": "1", "kind": "Операция", "text": "Обжать контакт 0,5 мм²", "tolerance": "-"}], **card}}


def test_whitespace_decimal_comma_and_empty_rows_are_no_change():
    before = _operation()
    after = deepcopy(before)
    after["card"]["steps"] = [{"kind": "Операция", "text": "  Обжать   контакт 0.5 мм² ", "tolerance": ""},
                              {"kind": "Контроль", "text": "   ", "tolerance": ""}]
    after["card"]["tooling"] = [{"section": "Инструмент", "name": " "}]
    after["fields"] = {"strip": {"lenA": "5,50", "a": True}}

    assert operation_changes(before, after) == []


def test_each_changed_field_is_named_in_russian_old_to_new():
    before = _operation(tooling=[{"section": "Инструмент", "name": "Клещи", "inventory_number": "ОБ.034.1"}])
    after = deepcopy(before)
    after["card"]["steps"][0]["kind"] = "Контроль"
    after["card"]["steps"][0]["tolerance"] = "±0,1"
    after["card"]["tooling"][0]["inventory_number"] = "ОБ.034.2"
    after["card"]["defects"] = "Недообжим"
    after["fields"]["strip"]["lenA"] = "6"

    changes = operation_changes(before, after)

    assert [(item["field"], item["old"], item["new"]) for item in changes] == [
        ("Инструмент", ["Клещи · инв. № ОБ.034.1"], ["Клещи · инв. № ОБ.034.2"]),
        ("Шаг 1: тип", "Шаг", "Контроль"),
        ("Шаг 1: допуск", "", "±0.1"),
        ("Типовые дефекты", "", "Недообжим"),
        ("Зачистка начала (сторона А), мм", "5,5", "6"),
    ]
    assert {item["label"] for item in changes} == {"Операция 3 «Обжим контактов» — X4"}
    assert all("CRIMP" not in item["label"] for item in changes)


def test_a_positional_connector_and_a_code_prefix_stay_out_of_the_label():
    assert operation_label({"position": 1, "code": "CUT_WIRE_auto", "connector": "1", "title": "Резка"}) == "Операция 1 «Резка»"
    assert operation_label({"position": 19, "code": "CTRL", "card": {"name": "CTRL_VSWR_coax | Контроль КСВН"}}) \
        == "Операция 19 «Контроль КСВН»"


# ── API: the journal and the version check ──

def _issued_api(client) -> dict[str, Any]:
    card = client.post("/api/techcards/projects", json={"project": "P-300", "item_index": "КБ1",
                                                       "product_name": "Жгут"}).json()
    document = {"operations": [{
        "position": 1, "code": "10", "connector": "1", "title": "Резка",
        "card": {"name": "Резка", "safety": "", "defects": "", "tooling": [], "steps": [
            {"number": "1", "kind": "Операция", "text": "Отрезать провод", "tolerance": "-"},
        ]},
    }]}
    built = client.put(f"/api/techcards/projects/{card['id']}/etk", json={"version": card["version"], "document": document}).json()
    return client.post(f"/api/techcards/projects/{card['id']}/issue", json={"version": built["version"]}).json()


def _save(client, card: dict[str, Any], text: str | None = None, **extra) -> Any:
    operation = deepcopy(card["document"]["operations"][0])
    if text is not None:
        operation["card"]["steps"][0]["text"] = text
    return client.put(f"/api/techcards/projects/{card['id']}/operations/{operation_key(operation)}",
                      json={"version": card["version"], "operation": operation, **extra})


def _revisions(client, card: dict[str, Any]) -> list[dict[str, Any]]:
    return client.get(f"/api/techcards/projects/{card['id']}/revisions").json()["items"]


def test_a_save_without_a_change_writes_nothing(project_techcards_api):  # noqa: F811
    client = project_techcards_api
    card = _issued_api(client)

    same = _save(client, card)
    spaced = _save(client, card, "  Отрезать   провод ")

    assert same.status_code == 200 and spaced.status_code == 200
    assert same.json()["version"] == card["version"] and same.json()["revision"] == 1
    assert spaced.json()["version"] == card["version"]
    assert same.json()["manual_operation_keys"] == []
    assert "edited" not in same.json()["document"]["operations"][0]
    assert [item["revision"] for item in _revisions(client, card)] == [1]


def test_a_change_is_one_revision_with_what_changed(project_techcards_api):  # noqa: F811
    client = project_techcards_api
    card = _issued_api(client)

    saved = _save(client, card, "Отрезать провод по КД")
    journal = _revisions(client, card)

    assert saved.status_code == 200 and saved.json()["revision"] == 2
    assert [item["revision"] for item in journal] == [1, 2]
    assert journal[-1]["reason"] == "Правка: операция 1 «Резка»"
    assert journal[-1]["diff"]["changes"] == [{
        "operation_key": "10::1::", "label": "Операция 1 «Резка»", "field": "Шаг 1",
        "old": "Отрезать провод", "new": "Отрезать провод по КД",
    }]


def test_the_second_of_two_editors_is_refused_with_who_changed_it(project_techcards_api):  # noqa: F811
    client = project_techcards_api
    card = _issued_api(client)

    first = _save(client, card, "Отрезать провод по КД")
    second = _save(client, card, "Отрезать провод ножом")

    assert first.status_code == 200
    assert second.status_code == 422
    assert second.json()["detail"].startswith("ЭТК P-300 КБ1 изменилась после того, как вы открыли форму: сейчас ревизия 2 (")
    assert "Ваши правки не сохранены" in second.json()["detail"]
    assert [item["revision"] for item in _revisions(client, card)] == [1, 2]


def test_the_same_pf_scheme_is_no_change_and_a_new_one_is_journaled():
    document = {"route": {"blocks": [{"key": "b1", "label": "1", "name": "Резка", "ops": [1, 2], "minutes": 3},
                                     {"key": "b2", "label": "2", "name": "Сборка", "ops": [3], "final": True}],
                          "edges": [{"from": "b1", "to": "b2", "per_unit": 2}]}}
    recomputed = deepcopy(document)
    recomputed["route"]["blocks"][0]["minutes"] = 4  # the totals are counted anew on every save
    moved = deepcopy(document)
    moved["route"]["blocks"][0]["ops"] = [1]
    moved["route"]["blocks"][1]["ops"] = [2, 3]

    assert route_changes(document, recomputed) == []
    assert route_changes(document, moved) == [{
        "operation_key": "", "label": "Схема ПФ", "field": "Схема ПФ",
        "old": ["ПФ 1 «Резка»: операции 1, 2", "ПФ 2 «Сборка»: операции 3 (итоговый)", "Связь ПФ 1 → ПФ 2: 2 на изделие"],
        "new": ["ПФ 1 «Резка»: операции 1", "ПФ 2 «Сборка»: операции 2, 3 (итоговый)", "Связь ПФ 1 → ПФ 2: 2 на изделие"],
    }]


class _Repo:
    def __init__(self):
        self.saved: list[ProjectTechcard] = []
        self.added: list[TechcardRevision] = []

    def sketches(self, _card_id):
        return ()

    def save(self, card):
        self.saved.append(card)

    def add_revision(self, revision):
        self.added.append(revision)


class _Uow:
    def __init__(self):
        self.techcards = _Repo()


def test_a_sketch_change_on_an_issued_etk_is_a_revision(monkeypatch):
    monkeypatch.setattr("app.workflows.td_auto.on_revision", lambda *args, **kwargs: None)
    document = {"operations": [{"position": 5, "code": "MNT", "connector": "X1", "side": "", "title": "Монтаж",
                                "card": {"name": "Монтаж", "steps": []}}]}
    card = replace(_issued_card(document), id=uuid4())
    uow = _Uow()

    updated = recheck_sketch_sizes(uow, card, NOW, SketchChange("MNT::X1::", "", "эскиз.png", ACTOR))
    draft = recheck_sketch_sizes(_Uow(), replace(card, status=TechcardStatus.DRAFT, revision=0), NOW,
                                 SketchChange("MNT::X1::", "", "эскиз.png", ACTOR))

    assert updated.revision == card.revision + 1 and updated.version == card.version + 1
    assert [(item.revision, item.reason, item.actor_name) for item in uow.techcards.added] == [
        (2, "Эскиз добавлен: операция 5 «Монтаж» — X1", "Технолог")]
    assert uow.techcards.added[0].diff["changes"][0]["field"] == "Эскиз"
    assert draft.revision == 0  # a draft has no revisions: only the size check runs
    assert recheck_sketch_sizes(_Uow(), card, NOW) is card  # no change given — nothing saved


def test_a_revision_row_without_changes_keeps_no_diff():
    """The journal's «Что изменилось» appears only where something is listed (the first issue has nothing)."""
    from app.modules.techcards.application import _revision

    card = _issued_card({"operations": [{"position": 1, "code": "A", "card": {"name": "A", "steps": []}}]})
    assert _revision(card, "Первая выдача", ACTOR, datetime(2026, 12, 10)).diff is None


@pytest.mark.parametrize("case", list(_cases().keys()))
def test_the_card_read_copy_is_a_full_copy_and_leaves_the_loaded_document_as_read(case: str):
    """`with_operation_fingerprints` on every card read (TC-PAGE review 10.12): the faster `json_copy` gives what
    `deepcopy` gave, and changing the result never reaches the loaded document."""
    from app.modules.techcards.project_cards import json_copy, with_operation_fingerprints

    loaded = json.loads(json.dumps(_cases()[case](), default=str))
    kept = deepcopy(loaded)
    result = with_operation_fingerprints(loaded)
    assert json_copy(loaded) == deepcopy(loaded)
    for op in result["operations"]:
        op["card"] = {"name": "изменено"}
        (op.get("components") or [{}])[0]["art"] = "изменено"
    result["operations"].append({"code": "NEW"})
    assert loaded == kept
