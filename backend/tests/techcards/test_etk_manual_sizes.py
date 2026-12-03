"""A hand edit or a sketch saved for one assembly length is kept after the length changes, but flagged for a check
(#1020 review: the operation key and fingerprint ignore `config.coax.cableLength`)."""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

from app.modules.techcards import etk_derive
from app.modules.techcards.application import _with_size_check
from app.modules.techcards.project_cards import (
    DIMENSION_CHANGED, OperationSketch, ProjectTechcard, operation_key, stale_manual_content,
)
from app.workflows.etk_refresh import Context, NOTE_PREFIX, REASON_BUILDER, evaluate
from app.workflows.techcard_build import Refs, with_technology
from .test_etk_coax_fakra import FRESH, _fresh_cards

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
