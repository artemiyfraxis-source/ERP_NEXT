"""A hand edit or a sketch saved for one assembly length is kept after the length changes, but flagged for a check
(#1020 review: the operation key and fingerprint ignore `config.coax.cableLength`)."""

import base64
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from types import SimpleNamespace

from app.main import app
from app.modules.techcards import etk_derive
from app.modules.techcards.application import EditTechcardOperationCommand, _with_size_check, edit_project_operation
from app.modules.techcards.project_cards import (
    DIMENSION_CHANGED, OperationSketch, ProjectTechcard, assembly_dimensions, dimension_change, operation_key,
    stale_manual_content,
)
from app.shared.clock import MOSCOW, moscow_now
from tests.factories import Actor
from app.workflows.etk_refresh import Context, NOTE_PREFIX, REASON_BUILDER, evaluate
from app.workflows.techcard_build import Refs, with_technology
from .test_etk_coax_fakra import FRESH, _fresh_cards
from .test_operation_sketches import PNG
from .test_project_cards import project_techcards_api  # noqa: F401 — the shared API fixture

NOW = datetime(2026, 12, 3, 12)
INSTRUCTION = "Ручная инструкция технолога: отрезать по шаблону"


def _config(length: float) -> dict:
    config = deepcopy(FRESH[0]["config"])
    config["coax"].pop("lengthBasis", None)
    config["coax"]["cableLength"] = length
    return config


def _ctx(cards) -> Context:
    return Context(Refs(None), tuple(cards), "", None, "sizes-test", REASON_BUILDER, NOW)


def _derive(config, cards, overrides=None):
    document, conflicts = etk_derive.derive(
        config, overrides, lambda value: with_technology(value, refs=Refs(None))[0], cards)
    assert document is not None and conflicts == []
    return document


def _issued_card(length: float = 100):
    """An issued coax ETK whose cut operation carries the technologist's own instruction."""
    config = _config(length)
    cards = _fresh_cards(config)
    plain = _derive(config, cards)
    cut = next(op for op in plain["operations"] if op.get("type") == "coaxCut")
    key = operation_key(cut)
    edited = deepcopy(cut)
    edited["card"]["steps"][0]["text"] = INSTRUCTION
    overrides = {"operations": {key: {"operation": edited, "base_template_version": ""}}}
    document = _derive(config, cards, overrides)
    card = ProjectTechcard.create(project="708К.1", item_index="КБ1", product_name="Кабель", source_calculation="",
                                  deadline=None, now=NOW).rebuild(document, NOW).issue(NOW)
    card = replace(card, inputs=config, overrides=overrides, manual_operation_keys=(key,))
    return card, cards, key


def _instruction(document, key: str) -> str:
    return next(op for op in document["operations"] if operation_key(op) == key)["card"]["steps"][0]["text"]


def test_cable_length_100_to_200_keeps_the_instruction_and_flags_it():
    card, cards, key = _issued_card(100)
    card = replace(card, inputs=_config(200))

    updated, revision, outcome = evaluate(card, _ctx(cards))

    assert outcome.status == "revised" and revision is not None
    stale = [item for item in outcome.conflicts if item["kind"] == DIMENSION_CHANGED]
    assert [item["operation_key"] for item in stale] == [key]
    assert stale[0]["message"].startswith("Длина изменилась — проверьте инструкцию: операция ")
    assert "длина кабеля 100 → 200 мм" in stale[0]["message"]
    assert updated.review_note.startswith(NOTE_PREFIX) and "Длина изменилась — проверьте инструкцию" in updated.review_note
    assert _instruction(updated.document, key) == INSTRUCTION
    assert updated.overrides["operations"][key]["base_dimensions"]["cableLength"] == "100"

    # The flag stays on the next run until the technologist checks the instruction again.
    again, _, repeated = evaluate(updated, _ctx(cards))
    assert again is None and repeated.status == "conflict"
    assert [item["kind"] for item in repeated.conflicts] == [DIMENSION_CHANGED]


def test_unchanged_cable_length_flags_nothing():
    card, cards, key = _issued_card(100)

    updated, revision, outcome = evaluate(card, _ctx(cards))

    assert revision is None and outcome.status == "unchanged" and outcome.conflicts == ()
    assert updated is None or not updated.review_note
    assert "base_dimensions" not in card.overrides["operations"][key]


def test_a_sketch_uploaded_for_the_old_length_is_flagged_too():
    card, cards, key = _issued_card(100)
    label = next(op for op in card.document["operations"] if op.get("type") == "coaxInsTut")
    sketch = OperationSketch(operation_key(label), "label.png", "image/png", 5, "Технолог", NOW)

    _, _, outcome = evaluate(replace(card, inputs=_config(200)), _ctx(cards), saved_sketches=(sketch,))

    messages = {item["operation_key"]: item["message"] for item in outcome.conflicts if item["kind"] == DIMENSION_CHANGED}
    assert messages[operation_key(label)].startswith("Длина изменилась — проверьте эскиз: операция ")
    assert key in messages

    _, _, same = evaluate(card, _ctx(cards), saved_sketches=(sketch,))
    assert same.conflicts == ()


def test_rebuild_with_a_new_length_flags_and_a_new_save_clears_the_flag():
    card, cards, key = _issued_card(100)
    rebuilt = card.rebuild(_derive(_config(200), cards, card.overrides), NOW)
    uow = SimpleNamespace(techcards=SimpleNamespace(sketches=lambda _card_id: []))

    flagged = _with_size_check(uow, card.document, rebuilt)

    assert flagged.review_note.startswith(NOTE_PREFIX)
    assert "Длина изменилась — проверьте инструкцию" in flagged.review_note
    assert _instruction(flagged.document, key) == INSTRUCTION
    # The technologist saves the instruction again: a new edit entry has no record of the old length.
    resaved = replace(flagged, overrides={"operations": {key: {
        "operation": flagged.overrides["operations"][key]["operation"], "base_template_version": ""}}})
    assert _with_size_check(uow, flagged.document, resaved).review_note is None


def test_other_review_lines_survive_and_the_size_record_goes_when_the_length_is_back():
    card, cards, key = _issued_card(100)
    longer = _derive(_config(200), cards, card.overrides)
    overrides, stale = stale_manual_content(card.document, longer, card.overrides, (key,))
    assert stale and overrides["operations"][key]["base_dimensions"]["cableLength"] == "100"

    back, none = stale_manual_content(longer, card.document, overrides, (key,))
    assert none == [] and "base_dimensions" not in back["operations"][key]

    note = NOTE_PREFIX + "другая причина"
    uow = SimpleNamespace(techcards=SimpleNamespace(sketches=lambda _card_id: []))
    rebuilt = replace(card.rebuild(longer, NOW), review_note=note)
    assert _with_size_check(uow, card.document, rebuilt).review_note.startswith(note + "; Длина изменилась")


NO_SKETCHES = SimpleNamespace(techcards=SimpleNamespace(sketches=lambda _card_id: []))


def _flagged_in_db(sketch_at: datetime):
    """An issued 100 мм card with an instruction and a sketch, rebuilt for 200 мм: both flagged, stored in the API's
    database. Returns (card, key of the edited operation, key of the sketched operation)."""
    card, cards, key = _issued_card(100)
    label = operation_key(next(op for op in card.document["operations"] if op.get("type") == "coaxInsTut"))
    sketch = OperationSketch(label, "label.png", "image/png", len(PNG), "Технолог", sketch_at)
    factory = app.state.techcards_uow_factory
    with factory() as uow:
        uow.techcards.save(card)
        uow.techcards.put_sketch(card.id, sketch, PNG)
        uow.commit()
    with factory() as uow:
        rebuilt = card.rebuild(_derive(_config(200), cards, card.overrides), NOW)
        flagged = _with_size_check(uow, card.document, rebuilt)
        uow.techcards.save(flagged)
        uow.commit()
    assert "проверьте эскиз" in flagged.review_note and "проверьте инструкцию" in flagged.review_note
    assert flagged.overrides["sketch_dimensions"][label]["dimensions"]["cableLength"] == "100"
    return flagged, key, label


def _stored(card_id):
    with app.state.techcards_uow_factory() as uow:
        return uow.techcards.get(card_id)


def test_sizes_survive_a_json_round_trip_whatever_the_number_type():
    document = {"build_config": {"coax": {"cableLength": Decimal("4855.0"), "tutLength": "35,0",
                                          "tutLengths": {"A": Decimal("35"), "B": 35.0, "middle": "55"}}}}
    stored = json.loads(json.dumps(document, default=float))
    assert assembly_dimensions(document) == assembly_dimensions(stored) == {
        "cableLength": "4855", "tutLength": "35", "tutLengths": {"A": "35", "B": "35", "middle": "55"}}
    assert dimension_change(assembly_dimensions(document), assembly_dimensions(stored)) is None
    # A record read back from the JSON column still matches the sizes it was made for.
    record = json.loads(json.dumps(assembly_dimensions(document)))
    assert dimension_change(record, assembly_dimensions({"build_config": {"coax": {
        "cableLength": 4855, "tutLength": 35, "tutLengths": {"middle": 55.0, "B": "35", "A": 35}}}})) is None


def test_only_tube_lengths_changed_says_so():
    op = {"code": "INS_TUT", "connector": "1", "side": "", "position": 3, "card": {"name": "Надеть трубку"}}

    def document(middle):
        return {"build_config": {"coax": {"cableLength": 100, "tutLengths": {"A": 35, "B": 35, "middle": middle}}},
                "operations": [op]}

    _, stale = stale_manual_content(document(55), document(65), None, (operation_key(op),))
    assert [item["message"] for item in stale] == [
        "Длина трубки изменилась — проверьте инструкцию: операция 3 «Надеть трубку» "
        "(длины трубок А 35, Б 35, середина 55 → А 35, Б 35, середина 65 мм)"]


def test_a_legacy_edit_without_an_override_entry_keeps_its_flag():
    card, cards, key = _issued_card(100)
    card = replace(card, overrides=None)  # the edit is known only by manual_operation_keys
    rebuilt = card.rebuild(_derive(_config(200), cards), NOW)

    flagged = _with_size_check(NO_SKETCHES, card.document, rebuilt)

    assert flagged.overrides == {"operations": {key: {"base_dimensions": assembly_dimensions(card.document)}}}
    assert "проверьте инструкцию" in flagged.review_note
    assert _instruction(flagged.document, key) == INSTRUCTION
    # A later refresh keeps the flag and the instruction; a later rebuild too.
    again, _, outcome = evaluate(replace(flagged, inputs=_config(200)), _ctx(cards))
    assert [item["kind"] for item in outcome.conflicts] == [DIMENSION_CHANGED]
    kept = again or flagged
    assert _instruction(kept.document, key) == INSTRUCTION and "проверьте инструкцию" in kept.review_note
    assert "проверьте инструкцию" in _with_size_check(NO_SKETCHES, flagged.document, flagged).review_note


def test_saving_the_instruction_again_clears_its_flag(project_techcards_api):
    flagged, key, _ = _flagged_in_db(NOW)
    operation = deepcopy(next(op for op in flagged.document["operations"] if operation_key(op) == key))
    operation["card"]["steps"][0]["text"] = "Проверено для 200 мм"

    saved = edit_project_operation(EditTechcardOperationCommand(
        card_id=flagged.id, expected_version=flagged.version, actor=Actor(name="Технолог", department="Цех"),
        now=NOW + timedelta(hours=1), operation_key=key, operation=operation), app.state.techcards_uow_factory())

    assert "base_dimensions" not in saved.overrides["operations"][key]
    assert "проверьте инструкцию" not in saved.review_note and "проверьте эскиз" in saved.review_note
    assert _instruction(saved.document, key) == "Проверено для 200 мм"


def test_uploading_the_sketch_again_clears_its_flag_at_once(project_techcards_api):
    uploaded = datetime(2026, 12, 3, 9, tzinfo=MOSCOW)
    flagged, _, label = _flagged_in_db(uploaded)
    # The same moment read back in another zone is the same upload: still flagged.
    same = {**flagged.overrides["sketch_dimensions"][label], "uploaded_at": uploaded.astimezone(timezone.utc).isoformat()}
    sketch = OperationSketch(label, "label.png", "image/png", 5, "Технолог", uploaded)
    _, stale = stale_manual_content(flagged.document, flagged.document,
                                    {**flagged.overrides, "sketch_dimensions": {label: same}}, (), [sketch])
    assert any("проверьте эскиз" in item["message"] for item in stale)

    app.dependency_overrides[moscow_now] = lambda: NOW + timedelta(hours=2)
    response = project_techcards_api.put(f"/api/techcards/projects/{flagged.id}/sketches/{label}", json={
        "content_type": "image/png", "content_base64": base64.b64encode(PNG).decode()})

    assert response.status_code == 200 and response.json()["card_version"] == flagged.version + 1
    stored = _stored(flagged.id)
    assert "sketch_dimensions" not in stored.overrides
    assert "проверьте эскиз" not in stored.review_note and "проверьте инструкцию" in stored.review_note


def test_removing_a_flagged_sketch_drops_its_record_and_flag(project_techcards_api):
    flagged, _, label = _flagged_in_db(NOW)

    response = project_techcards_api.delete(f"/api/techcards/projects/{flagged.id}/sketches/{label}")

    assert response.json() == {"deleted": 1, "card_version": flagged.version + 1}
    stored = _stored(flagged.id)
    assert "sketch_dimensions" not in stored.overrides
    assert "проверьте эскиз" not in stored.review_note and "проверьте инструкцию" in stored.review_note
