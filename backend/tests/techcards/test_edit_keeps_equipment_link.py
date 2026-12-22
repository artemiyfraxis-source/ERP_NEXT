"""A hand edit of an ETK operation keeps the equipment model of its tooling lines (`equipment_model_id`, #1568 follow-up 23.12.2026): the
edit form does not know the link and the normalization of a record has no field for it, while the grouped cutting tells the machine
by it — an edited card left its group and a ПФ of two cuts was refused as «на разных станках»."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from typing import Any
from uuid import UUID

import pytest

from app.modules.production.cutting_batch import combined_recipe, pf_lines
from app.modules.production.launchable import launch_operations, launch_route
from app.modules.techcards.application import _with_equipment_links
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork

from .test_etk_end_letters import _issued, _strip_template, letters_api, sessions  # noqa: F401
from .test_new_operation_api import _seed

LINK = "equipment_model_id"
SMALL, LARGE, PRESS = ("3b64e7ec-fd8d-407b-b41a-761ef11e5922", "2d2d11f6-df45-4b0a-a430-405f8ab71f37", "fbd0d77c-c12d-4af3-9281-b9b30c20981c")


def _tool(name: str, number: str = "", link: str = "", section: str = "Оборудование") -> dict[str, Any]:
    return {"section": section, "number": "1", "name": name, "inventory_number": number, "program": "", "parameters": "", "norm": "", "unit": "",
            **({LINK: link} if link else {})}


BZW = _tool("BZW-886+Q2 | Станок резки провода", "ОБ.094", SMALL)
PLAIN = _tool("Линейка", section="Инструмент")


def _edited(tooling: list[dict[str, Any]], *stored: dict[str, Any], document: dict[str, Any] | None = None) -> list[str]:
    """The links of the lines after an edit that sent `tooling` as the form does — without the links."""
    sent = [{key: value for key, value in tool.items() if key != LINK} for tool in tooling]
    operation = _with_equipment_links({"card": {"tooling": sent}}, {"card": {"tooling": list(stored)}}, document)
    return [tool.get(LINK, "") for tool in operation["card"]["tooling"]]


@pytest.mark.parametrize(("line", "link"), [
    ({}, SMALL), ({"program": "П-7", "parameters": "300 мм"}, SMALL),
    ({"name": "BZW-886+Q2 | Станок резки провода, малый"}, SMALL),  # its note reworded
    ({"name": "Станок резки, малый"}, ""),  # called otherwise: the number alone does not say it is the same machine
    ({"inventory_number": "ОБ.094.2"}, ""),  # another number, also of the same base — another machine
    ({"inventory_number": ""}, SMALL),  # the number erased, the name stays
    ({"section": "Инструмент"}, SMALL),  # moved to another section
    ({"name": "BZW-50X | Станок резки провода", "inventory_number": "ОБ.095"}, ""),  # another machine: its number says it
    ({"inventory_number": "ОБ.095"}, ""), ({"name": "BZW-50X | Станок", "inventory_number": ""}, ""),
    ({"name": "BZW-50X | Станок", "inventory_number": "ОБ.094.2"}, ""),
])
def test_the_link_lives_as_long_as_the_line_names_its_machine(line, link):
    assert _edited([PLAIN, {**BZW, **line}], PLAIN, BZW) == ["", link]


def test_lines_are_told_apart_wherever_they_moved():
    press = _tool("SR-16M | Пресс", "", PRESS)
    assert _edited([press, PLAIN, BZW], PLAIN, BZW, press) == [PRESS, "", SMALL]
    assert _edited([PLAIN, press], PLAIN, BZW, press) == ["", PRESS]  # the line removed takes its link along
    assert _edited([BZW, _tool("Новый станок", "ОБ.200")], BZW) == [SMALL, ""]
    # Two lines of one name: each keeps its own, the untouched one first.
    first, second = _tool("Пресс", "ОБ.1", SMALL), _tool("Пресс", "ОБ.2", LARGE)
    assert _edited([second, first], first, second) == [LARGE, SMALL]


def test_a_machine_changed_to_one_this_card_knows_takes_its_link():
    """The template lists both rotary machines; the technologist writes the other one in."""
    tools = [{"position": 0, "tool": "BZW-50X | Станок", "inventory_number": "ОБ.095", "name": "BZW-50X | Станок большой", "inventory": "ОБ.095", LINK: LARGE}]
    document = {"build_config": {"ops": [{"equipmentTools": tools}, {"equipmentTools": None}, "мусор"]}, "operations": [
        {"card": {"tooling": [BZW]}}, {"card": None}]}
    other = _tool("BZW-50X | Станок", "ОБ.095")
    assert _edited([other], BZW, document=document) == [LARGE]
    assert _edited([_tool("BZW-50X | Станок")], BZW, document=document) == [LARGE]
    twice = {**document, "operations": [{"card": {"tooling": [_tool("BZW-50X | Станок", "ОБ.095", PRESS)]}}]}
    assert _edited([other], BZW, document=twice) == [""]  # two models of one name and number — not guessed
    assert _edited([_tool("BZW-60 | Станок", "ОБ.095")], BZW, document=document) == [""]  # the number is known, the machine is not
    # A new line in another section is not a machine, whatever it is called.
    assert _edited([BZW, {**other, "section": "Инструмент"}], BZW, document=document) == [SMALL, ""]
    assert _edited([other], BZW, document=None) == [""]


_PRESS = "Пресс пневматический для опрессовки кабельных контактов и наконечников"
_CRIMPER = "Автомат для снятия изоляции и опрессовки контактов"
_MHF = "Пресс пневматический для опрессовки радиочастотных разъемов"


@pytest.mark.parametrize(("stored", "written"), [
    # Rows of backend/data/reference-mirror/БД.ОБ.tsv: different machines under one base number.
    (("SR-16M | " + _PRESS, "ОБ.006.1"), ("KS-4C | " + _PRESS, "ОБ.006.2")),
    (("EW-50A | " + _CRIMPER, "ОБ.027.3"), ("WL-2.0ВТ | " + _CRIMPER, "ОБ.027.4")),
    (("SR-IPEX | " + _MHF + " MHF-4 (1.37)", "ОБ.024.2"), ("SR-IPEX | " + _MHF + " MHF-1 (1.78)", "ОБ.024.4")),
    (("CT-53D | Ванна паяльная", "ОБ.060.1"), ("PH-21C | Ванна паяльная", "ОБ.060.2")),
])
def test_two_machines_of_one_base_number_never_share_a_link(stored, written):
    """The board and the cutting believe the link before the number: a foreign one sends the work to the wrong machine."""
    old, new = _tool(*stored, SMALL), _tool(*written)
    base = stored[1].rsplit(".", 1)[0]
    assert _edited([new], old) == [""]
    assert _edited([{**old, "inventory_number": written[1]}], old) == [""]  # the unit alone: the name may be stale, the number is not
    # Both named by the base number only: the name is all that tells them apart — also when the ETK knows the first one.
    known = {"operations": [{"card": {"tooling": [{**old, "inventory_number": base}]}}]}
    assert _edited([{**new, "inventory_number": base}], {**old, "inventory_number": base}, document=known) == [""]
    # The ETK knows the second one: its own link, not the first's.
    known["operations"].append({"card": {"tooling": [_tool(*written, LARGE), _tool(written[0], base, LARGE)]}})
    assert _edited([new], old, document=known) == [LARGE]
    assert _edited([{**new, "inventory_number": base}], {**old, "inventory_number": base}, document=known) == [LARGE]


def test_a_reworded_name_known_for_another_machine_takes_that_ones_link():
    """Only words changed («малый» → «большой»), and this ETK knows a machine called exactly so: it is that one."""
    small, large = _tool("BZW | Станок, малый", "ОБ.094", SMALL), _tool("BZW | Станок, большой", "ОБ.094", LARGE)
    document = {"operations": [{"card": {"tooling": [small]}}]}
    assert _edited([{**small, "name": large["name"]}], small, document=document) == [SMALL]
    document["operations"].append({"card": {"tooling": [large]}})
    assert _edited([{**small, "name": large["name"]}], small, document=document) == [LARGE]
    document["operations"].append({"card": {"tooling": [{**large, LINK: PRESS}]}})
    assert _edited([{**small, "name": large["name"]}], small, document=document) == [""]  # two models called so — not guessed


def test_nothing_is_added_to_a_card_without_links_and_the_client_cannot_send_one():
    """An operation that never had a link (or lost it before) is stored as before — no repair on the way."""
    bare = {key: value for key, value in BZW.items() if key != LINK}
    document = {"operations": [{"card": {"tooling": [BZW]}}]}
    operation = {"card": {"tooling": [deepcopy(bare)]}}
    assert _with_equipment_links(operation, {"card": {"tooling": [bare]}}, document) is operation
    assert _edited([bare, PLAIN], bare, _tool("SR-16M", "", PRESS), document=document) == ["", ""]
    sent = _with_equipment_links({"card": {"tooling": [{**BZW, LINK: LARGE}]}}, {"card": {"tooling": [BZW]}}, None)
    assert sent["card"]["tooling"][0][LINK] == SMALL


# ── Through the API, and what the shop reads by the link ──

def _linked_card(client: Any, sessions: Any, project: str, cuts: int = 1) -> dict[str, Any]:  # noqa: F811
    """An issued ETK whose cuts name the machine by its model, as `enrich_equipment` leaves it."""
    from .test_etk_end_letters import _cut_config
    ops = [{**deepcopy(_cut_config(project)["ops"][0]), "opKey": f"cut{index}", "type": "cutWireStrip",
            "strip": {"a": True, "lenA": "5", "b": True, "lenB": "7"}} for index in range(cuts)]
    card = _issued(client, project, ops=ops)
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        stored = uow.techcards.get(UUID(card["id"]))
        document = deepcopy(stored.document)
        for operation in document["operations"]:
            operation["card"]["tooling"] = [deepcopy(PLAIN), deepcopy(BZW)]
        uow.techcards.save(replace(stored, document=document))
        uow.commit()
    return client.get(f"/api/techcards/projects/{card['id']}").json()


def _key(operation: dict[str, Any]) -> str:
    return operation.get("operation_key") or f"{operation['code']}::{operation['connector']}::{operation['side']}"


def _save(client: Any, card: dict[str, Any], text: str, **extra: Any) -> Any:
    """The form's payload: every line without the link (`ProjectEtk.tsx`, `editDraft`)."""
    operation = deepcopy(card["document"]["operations"][0])
    operation["card"]["steps"][0]["text"] = text
    operation["card"]["tooling"] = [{key: value for key, value in tool.items() if key != LINK} for tool in operation["card"]["tooling"]]
    return client.put(f"/api/techcards/projects/{card['id']}/operations/{_key(operation)}",
                      json={"version": card["version"], "operation": operation, **extra})


def _links(card: dict[str, Any]) -> list[list[str]]:
    return [[tool.get(LINK, "") for tool in op["card"]["tooling"]] for op in card["document"]["operations"]]


def _document(sessions: Any, card: dict[str, Any]) -> Any:  # noqa: F811
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        return uow.techcards.get(UUID(card["id"]))


def test_a_hand_edit_of_a_text_keeps_the_link(letters_api, sessions):  # noqa: F811
    _seed(letters_api, [_strip_template()])
    card = _linked_card(letters_api, sessions, "P-401")
    before = _document(sessions, card).document["operations"][0]["card"]["tooling"]
    saved = _save(letters_api, card, "Зачистить по месту")
    assert saved.status_code == 200, saved.text
    stored = _document(sessions, card)
    assert stored.document["operations"][0]["card"]["tooling"] == before  # byte for byte: only the step changed
    [kept] = stored.overrides["operations"].values()
    assert [tool.get(LINK, "") for tool in kept["operation"]["card"]["tooling"]] == ["", SMALL]  # a rebuild lays this one over
    revision = letters_api.get(f"/api/techcards/projects/{card['id']}/revisions").json()["items"][-1]
    assert [item["field"] for item in revision["diff"]["changes"]] == ["Шаг 1"]


def test_the_correction_of_a_strip_length_keeps_the_link(letters_api, sessions):  # noqa: F811
    """The setup technician's «правка размеров» goes the same way (`edit_project_operation`); his «поправка после пробы» from the machine
    card — `tests/workflows/test_machine_writes_api.py`."""
    _seed(letters_api, [_strip_template()])
    card = _linked_card(letters_api, sessions, "P-401")
    fixed = letters_api.patch(f"/api/techcards/projects/{card['id']}/operations/{_key(card['document']['operations'][0])}/sizes",
                              json={"version": card["version"], "strip_back_mm": "8"})
    assert fixed.status_code == 200, fixed.text
    assert _links(fixed.json()) == [["", SMALL]]


def _group(document: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """(the key of the grouped cutting of the ПФ of the cuts, its machine) — as the queue computes them."""
    cuts = [index for index, _ in enumerate(document["operations"], start=1)]
    document = {**document, "route": {"source": "manual", "edges": [], "blocks": [
        {"key": "cut", "name": "Нарезанные провода", "ops": cuts, "final": True}]}}
    operations = launch_operations(launch_route(document).steps, 10)
    recipe, refusal = combined_recipe("P-401", "ЦАР", document, operations, operations[0])
    assert refusal == "" and recipe is not None, refusal
    return recipe.key, pf_lines(document, operations, operations[0])[1]


def test_the_key_of_the_grouped_cutting_is_the_same_before_and_after_a_text_edit(letters_api, sessions):  # noqa: F811
    _seed(letters_api, [_strip_template()])
    card = _linked_card(letters_api, sessions, "P-401")
    before = _group(_document(sessions, card).document)
    assert before[1]["key"] == SMALL
    assert _save(letters_api, card, "Зачистить по месту").status_code == 200
    assert _group(_document(sessions, card).document) == before


def test_one_cut_of_two_edited_does_not_split_the_pf_into_two_machines(letters_api, sessions):  # noqa: F811
    """«Операции ПФ на разных станках» — said of one machine named by its model in one cut and by its number in the edited other."""
    _seed(letters_api, [_strip_template()])
    card = _linked_card(letters_api, sessions, "P-401", cuts=2)
    before = _group(_document(sessions, card).document)
    assert _save(letters_api, card, "Зачистить по месту").status_code == 200
    assert _group(_document(sessions, card).document) == before


def test_an_edit_cannot_change_the_type_of_an_operation(letters_api, sessions):  # noqa: F811
    """What the machine can do is not asked by an edit, and need not be: the type is the generator's, a sent one is not read."""
    _seed(letters_api, [_strip_template()])
    card = _linked_card(letters_api, sessions, "P-401")
    changed = deepcopy(card)
    changed["document"]["operations"][0]["type"] = "prsTerm"
    saved = _save(letters_api, changed, "Зачистить по месту")
    assert saved.status_code == 200, saved.text
    assert saved.json()["document"]["operations"][0]["type"] == "cutWireStrip" and _links(saved.json()) == [["", SMALL]]


@pytest.mark.parametrize("hand", [False, True])
def test_a_reworded_linked_line_goes_into_the_template_and_the_operation_follows_it(letters_api, sessions, hand):  # noqa: F811
    """«Сохранить также в шаблон» of a machine line called a little otherwise: the builder does not link the new text yet, that is no
    difference of the edit — the operation follows its template again, and the machine keeps its link."""
    template = _strip_template()
    template["rows"].append(["Оборудование", "1", BZW["name"], "", "", "", BZW["inventory_number"]])
    _seed(letters_api, [template])
    card = _issued(letters_api, "P-401")
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        stored = uow.techcards.get(UUID(card["id"]))
        document = deepcopy(stored.document)
        [machine] = [tool for tool in document["operations"][0]["card"]["tooling"] if tool["section"] == "Оборудование"]
        machine[LINK] = SMALL
        document["build_config"]["ops"][0]["equipmentTools"] = [{
            "position": next(place for place, tool in enumerate(uow.operation_cards.get("cut-wire").tooling) if tool.section == "Оборудование"),
            "tool": BZW["name"], "inventory_number": BZW["inventory_number"], "name": BZW["name"], "inventory": BZW["inventory_number"], LINK: SMALL}]
        uow.techcards.save(replace(stored, document=document))
        uow.commit()

    def save(card: dict[str, Any], **extra: Any) -> dict[str, Any]:
        operation = deepcopy(card["document"]["operations"][0])
        for tool in operation["card"]["tooling"]:
            tool.pop(LINK, None)
            if tool["section"] == "Оборудование":
                tool["name"] = BZW["name"] + ", малый"
        answer = letters_api.put(f"/api/techcards/projects/{card['id']}/operations/{_key(operation)}", json={
            "version": card["version"], "operation": operation, **extra})
        assert answer.status_code == 200, answer.text
        return answer.json()
    card = letters_api.get(f"/api/techcards/projects/{card['id']}").json()
    if hand:
        card = save(card)
        assert card["manual_operation_keys"]
    saved = save(card, to_template=True)
    assert saved["manual_operation_keys"] == [] and saved["document"]["operations"][0]["card_source"] == "template"
    [machine] = [tool for tool in saved["document"]["operations"][0]["card"]["tooling"] if tool["section"] == "Оборудование"]
    assert (machine["name"], machine[LINK]) == (BZW["name"] + ", малый", SMALL)
