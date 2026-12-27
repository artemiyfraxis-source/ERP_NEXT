"""«В архив» термоусадки и ЭТК (REF-W15; решение координатора 27.12.2026): новая карта архивную трубку не берёт, а карта, которая
уже есть, читает то же, что при сборке, — ни архив, ни возврат не выпускают ревизию ни сразу, ни при следующем обновлении."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime
from uuid import UUID, uuid4

import pytest

from app.modules.references.application import RecordArchiveCommand, set_record_archived
from app.modules.references.domain import TechOperationTab
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
from app.modules.references.load_mirror import ACTOR
from app.modules.references.shrink_temperature import DOCUMENT, KIND, LOWER, UPPER
from app.modules.techcards.etk_derive import document_diff
from app.modules.techcards.etk_heat_shrink import left_out_ids, match_shrink_material
from app.workflows import techcard_build
from app.workflows.etk_refresh import reissue_preview, run_refresh
from app.workflows.reference_usage import record_usage
from app.workflows.techcard_build import LEFT_OUT, enrich_shrink_temperatures, load_refs
from tests.references.test_load_mirror import sessions  # noqa: F401  (fixture)
from tests.workflows.test_etk_refresh import (  # noqa: F401  (fixture)
    CONFIG, _derive, _pending, _revisions, _row, _settle, _store, base,
)
from tests.workflows.test_etk_shrink_temperature import PRODUCTION, PRODUCTION_ROWS, row
from tests.workflows.test_record_archive_refresh import _techcards

T2 = datetime(2026, 12, 27, 10, 0)
TUBE = {"Артикул": CONFIG["coax"]["tutArt"], "Наименование": CONFIG["coax"]["tutName"], UPPER: "125", KIND: "оптимальная", DOCUMENT: "Паспорт"}


def _uow(sessions):
    return lambda: SqlAlchemyReferencesUnitOfWork(sessions)


def _tube(sessions, low: str, record_id: UUID | None = None) -> UUID:
    """A heat-shrink with the article and name of the card's tube; two of them — a duplicate of an older base."""
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        sample = uow.tech_operations.list(tab=TechOperationTab.HEAT_SHRINK, query="", limit=1)[0]
        record = replace(sample, id=record_id or uuid4(), fields={**sample.fields, **TUBE, LOWER: low}, mirror_key="")
        uow.tech_operations.save(record)
        uow.commit()
    return record.id


def _set(sessions, record_id: UUID, archive: bool) -> None:
    set_record_archived(RecordArchiveCommand(record_id=record_id, reason="дубль", actor=ACTOR, now=T2, archive=archive), _uow(sessions)())


def _requirement(document) -> dict:
    return next(op for op in document["operations"] if op["type"] == "coaxHeat")["fields"]["shrinkRequirements"][0]


def _low(document):
    return (_requirement(document)["temperature"] or {}).get("lower_c")


def _unchanged(sessions, card_document, revisions: int = 1) -> None:
    """Nothing is queued, and neither the next refresh (another record edited) nor a full one touches the issued card."""
    assert _pending(sessions) == []
    for everything in (False, True):
        with SqlAlchemyReferencesUnitOfWork(sessions) as uow:  # any other edit of the bases queues a refresh
            other = uow.tech_operations.list(tab=TechOperationTab.COVERING, query="", limit=1)[0]
            uow.tech_operations.save(replace(other, fields={**other.fields, "Цвет": f"проверка {uuid4()}"}))
            uow.commit()
        assert _pending(sessions)
        report = run_refresh(sessions, now=T2, everything=everything)
        assert report.count("revised", "refreshed", "conflict") == 0, report.text()
    assert len(_revisions(sessions)) == revisions
    assert _row(sessions).document == card_document and not _row(sessions).review_note


@pytest.mark.parametrize("shelve", [0, 1])
def test_one_of_two_duplicates_goes_to_the_archive_and_back_and_no_issued_etk_is_revised(base, shelve):  # noqa: F811
    both = [_tube(base, "85"), _tube(base, "90")]
    document = _derive(base)
    assert _requirement(document)["status"] == "review"  # the test means something: the two rows disagree in the card
    _store(base, document)
    _settle(base)
    stored = _row(base).document

    window = reissue_preview(both[shelve], _uow(base), _techcards(base), now=T2)
    assert (window["touches"], window["cards"], window["review"], window["total"]) == (False, [], [], 0)
    _set(base, both[shelve], True)
    _unchanged(base, stored)
    assert _low(_derive(base)) == [90, 85][shelve]  # a new card takes the live one

    # back it comes only when the other one of its article is not live: that one goes to the archive, then the return
    _set(base, both[1 - shelve], True)
    _unchanged(base, stored)
    assert reissue_preview(both[shelve], _uow(base), _techcards(base), now=T2)["touches"] is False
    _set(base, both[shelve], False)
    _unchanged(base, stored)


def test_the_return_of_an_archived_tube_changes_no_issued_etk_built_without_it(base):  # noqa: F811
    wrong, right = _tube(base, "85"), _tube(base, "90")
    _set(base, wrong, True)
    document = _derive(base)
    assert _low(document) == 90 and left_out_ids(_requirement(document)) == {str(wrong)}
    _store(base, document)
    _settle(base)
    stored = _row(base).document
    with SqlAlchemyReferencesUnitOfWork(base) as uow:  # the live one is renamed, so the archived one may come back
        record = uow.tech_operations.get(right)
        uow.tech_operations.save(replace(record, fields={**record.fields, "Производитель": "Другой"}))
        uow.commit()
    run_refresh(base, now=T2)
    _set(base, wrong, False)
    _unchanged(base, stored)
    assert _requirement(_derive(base))["status"] == "review"  # a new card sees both again


def test_the_only_tube_of_its_name_is_read_from_the_archive_and_nothing_moves(base):  # noqa: F811
    only = _tube(base, "85")
    document = _derive(base)
    _store(base, document)
    _settle(base)
    stored = _row(base).document
    _set(base, only, True)
    _unchanged(base, stored)
    assert _low(_derive(base)) == 85  # a card that names it exactly still finds it
    _set(base, only, False)
    _unchanged(base, stored)


def test_an_edit_of_the_live_tube_reaches_the_card_and_the_archived_one_stays_out(base):  # noqa: F811
    wrong, right = _tube(base, "85"), _tube(base, "90")
    _set(base, wrong, True)
    _store(base, _derive(base))
    _settle(base)
    _tube(base, "95", right)
    assert run_refresh(base, now=T2).count("revised") == 1
    assert _low(_row(base).document) == 95 and left_out_ids(_requirement(_row(base).document)) == {str(wrong)}


def test_the_usage_names_the_etk_that_holds_the_tube_only_by_its_id(base):  # noqa: F811
    record = _tube(base, "85")
    _store(base, _derive(base))
    with SqlAlchemyReferencesUnitOfWork(base) as uow:
        fields = {"Наименование": "Имя, которого нет в карте", "Артикул": "НЕТ-В-КАРТЕ"}
        uow.tech_operations.save(replace(uow.tech_operations.get(record), fields=fields))
        uow.commit()
    assert "ЭТК 228К.20 поз. КБ1, выдана" in record_usage(record, _uow(base))["places"]


# --- a new card, by the way it finds its tube ---

def _requirement_of(name: str, rows, archived, *, article: str = "", stored=None) -> dict:
    operation = {"type": "heatTut", "shrinkMaterials": [{"art": article, "name": name}]}
    return enrich_shrink_temperatures({"ops": [operation]}, rows, archived, stored)["ops"][0]["shrinkRequirements"][0]


def test_a_generic_name_never_takes_an_archived_tube():
    """«ТУТ 4/2 черная» without a maker: the shop's default series is a choice of the ERP, not a name of the record."""
    case = next(item for item in PRODUCTION["cases"] if _requirement_of(
        item["name"], PRODUCTION_ROWS, frozenset(), article=item["article"]).get("resolution") == "default")
    name, article = case["name"], case["article"]
    before = _requirement_of(name, PRODUCTION_ROWS, frozenset(), article=article)
    ids = frozenset(item["reference_id"] for item in before["candidates"])

    after = _requirement_of(name, PRODUCTION_ROWS, ids, article=article)
    assert after["status"] == "missing" and left_out_ids(after) == ids and "reference_id" not in after

    def document(requirement: dict) -> dict:
        return {"operations": [{"fields": {"shrinkRequirements": [requirement]}}]}
    # the stored cards, whatever the archive says now: each reads what it was built from
    for archived in (frozenset(), ids):
        assert _requirement_of(name, PRODUCTION_ROWS, archived, article=article, stored=document(before)) == before
        assert _requirement_of(name, PRODUCTION_ROWS, archived, article=article, stored=document(after)) == after


def test_an_exact_name_takes_the_live_row_and_the_archived_one_only_when_it_is_alone():
    old, live = {**row(low="85"), "_reference_id": "old"}, {**row(low="90"), "_reference_id": "live"}
    both = _requirement_of("ТУТ A", (old, live), {"old"}, article="A")
    assert both["reference_id"] == "live" and both["temperature"]["lower_c"] == 90 and left_out_ids(both) == {"old"}
    alone = _requirement_of("ТУТ A", (old,), {"old"}, article="A")
    assert alone["reference_id"] == "old" and LEFT_OUT not in alone


# --- nothing archived: byte for byte as on main ---

def _bytes(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True).encode()


def test_with_nothing_archived_every_tube_of_the_base_reads_byte_for_byte_as_before(base, monkeypatch):  # noqa: F811
    refs = load_refs(_uow(base))
    assert refs.archived_shrinks == frozenset() and len(refs.heat_shrink_rows) >= 40
    names = [(str(item.get("Артикул") or ""), str(item.get("Наименование") or "")) for item in refs.heat_shrink_rows]
    names += [(case["article"], case["name"]) for case in PRODUCTION["cases"]]
    cfg = {"ops": [{"type": "heatTut", "shrinkMaterials": [{"art": a, "name": n}]} for article, name in names
                   for a, n in ((article, name), ("", name), (article, ""))]}
    stored = {"operations": []}
    ours = [_bytes(enrich_shrink_temperatures(cfg, refs.heat_shrink_rows, refs.archived_shrinks, item)) for item in (None, stored)]
    # the matching of main: `match_shrink_material` over the whole base, nothing else
    monkeypatch.setattr(techcard_build, "_shrink_match", lambda material, rows, _archived, _stored=(): (*match_shrink_material(material, rows), frozenset()))
    main = _bytes(enrich_shrink_temperatures(cfg, refs.heat_shrink_rows))
    assert ours == [main, main] and LEFT_OUT.encode() not in main


def test_the_archive_does_not_move_the_stamp_of_the_references(base):  # noqa: F811
    tube = _tube(base, "85")
    before = load_refs(_uow(base))
    _set(base, tube, True)
    after = load_refs(_uow(base))
    assert after.archived_shrinks == {str(tube)} and after.stamp == before.stamp


@pytest.mark.parametrize("archived_first", [True, False])
def test_a_card_whose_live_tube_was_renamed_does_not_take_an_archived_one_instead(base, archived_first):  # noqa: F811
    """The card names the article of Y and the name of X: it was built from Y. Y gets another article — X in the archive is not its
    replacement, whether it went there before the card was built or after."""
    y = _tube(base, "90")
    x = _tube(base, "85")
    with SqlAlchemyReferencesUnitOfWork(base) as uow:
        record = uow.tech_operations.get(x)
        uow.tech_operations.save(replace(record, fields={**record.fields, "Артикул": ""}))
        uow.commit()
    if archived_first:
        _set(base, x, True)
    document = _derive(base)
    assert _low(document) == 90 and _requirement(document)["reference_id"] == str(y)
    _store(base, document)
    _settle(base)
    if not archived_first:
        _set(base, x, True)
        _unchanged(base, _row(base).document)
    with SqlAlchemyReferencesUnitOfWork(base) as uow:
        record = uow.tech_operations.get(y)
        uow.tech_operations.save(replace(record, fields={**record.fields, "Артикул": "ДРУГОЙ", "Наименование": "Другая трубка 90/30"}))
        uow.commit()
    run_refresh(base, now=T2)
    requirement = _requirement(_row(base).document)
    assert requirement.get("reference_id") != str(x) and (requirement["temperature"] or {}).get("lower_c") != 85
    revisions = len(_revisions(base))
    _set(base, x, False)  # nor when it comes back
    _unchanged(base, _row(base).document, revisions)


def test_two_rows_of_one_name_without_ids_in_the_card_are_known_by_their_temperature():
    old, live, other = ({**row(low=low), "_reference_id": name} for low, name in (("85", "old"), ("90", "live"), ("99", "other")))
    before = _requirement_of("ТУТ A", (old, live), frozenset(), article="A")
    assert before["status"] == "review" and "reference_id" not in before
    document = {"operations": [{"fields": {"shrinkRequirements": [before]}}]}
    assert _requirement_of("ТУТ A", (old, live), {"old"}, article="A", stored=document) == before
    # an archived row the card did not have does not come in
    assert _requirement_of("ТУТ A", (old, live, other), {"old", "other"}, article="A", stored=document) == before


@pytest.mark.parametrize("lows", [("85", "90"), ("85", "85")])  # they disagree — «проверить»; they agree — one temperature
@pytest.mark.parametrize("shelved", [{"a"}, {"b"}, {"a", "b"}])
def test_a_card_of_two_rows_without_ids_stays_byte_for_byte_beside_an_archived_row_it_did_not_have(lows, shelved):
    """A and B are in the card; X has their name and the temperature of A, it is in the archive and never was in the card."""
    a, b = ({**row(low=low), "_reference_id": name} for low, name in zip(lows, ("a", "b")))
    before = _requirement_of("ТУТ A", (a, b), frozenset(), article="A")
    assert "reference_id" not in before and LEFT_OUT not in before
    document = {"operations": [{"fields": {"shrinkRequirements": [before]}}]}
    for note in ("", "Я"):  # X stands before and after A in the order of the base
        x = {**row(low="85"), "_reference_id": "x", **({"Цвет": note} if note else {})}
        after = _requirement_of("ТУТ A", (a, b, x), {*shelved, "x"}, article="A", stored=document)
        assert json.dumps(after, ensure_ascii=False) == json.dumps(before, ensure_ascii=False)


def test_such_an_issued_card_is_not_touched_by_a_refresh(base):  # noqa: F811
    """The same with the refresh itself: A goes to the archive, then X — a copy of it that was never in the card."""
    a, _b = _tube(base, "85"), _tube(base, "90")
    _store(base, _derive(base))
    _settle(base)
    stored = _row(base).document
    _set(base, a, True)
    _set(base, _tube(base, "85"), True)
    run_refresh(base, now=T2)
    assert json.dumps(_requirement(_row(base).document), sort_keys=True) == json.dumps(_requirement(stored), sort_keys=True)
    _unchanged(base, stored)


# --- the line of the list of changes ---

def _change(old: list[dict], new: list[dict]) -> list[str]:
    def document(items: list[dict]) -> dict:
        return {"operations": [{"code": "HEAT_TYT", "title": "Усадка", "type": "heatTut", "fields": {"shrinkRequirements": items}}]}
    return [f"{item['field']}: {item['old']} → {item['new']}" for item in document_diff(document(old), document(new)) if "Трубка в архиве" in item["field"]
            or "температура усадки" in item["field"] or "параметры" in item["field"].lower()]


def test_the_list_never_says_that_an_archived_tube_came_back():
    """X was left out for Y, then Y went to the archive too: a new build reads both by the exact name and leaves out nothing —
    but X is where it was."""
    x, y = {**row(low="85"), "_reference_id": "x"}, {**row(low="90"), "_reference_id": "y"}
    issued = _requirement_of("ТУТ A", (x, y), {"x"}, article="A")
    rebuilt = _requirement_of("ТУТ A", (x, y), {"x", "y"}, article="A")
    assert left_out_ids(issued) == {"x"} and LEFT_OUT not in rebuilt
    [line] = _change([issued], [rebuilt])
    assert line == ("Трубка в архиве: трубка «ТУТ A» (арт. A) в архиве — взята «ТУТ A» (арт. A) → "
                    "подбор трубки по справочнику теперь другой; температура усадки: не задано — проверить")
    assert "не в архиве" not in line


def test_another_tube_in_the_operation_is_an_ordinary_change():
    x, y, other = {**row(low="85"), "_reference_id": "x"}, {**row(low="90"), "_reference_id": "y"}, {**row("B"), "_reference_id": "b"}
    issued = _requirement_of("ТУТ A", (x, y, other), {"x"}, article="A")
    swapped = _requirement_of("ТУТ B", (x, y, other), {"x"}, article="B")
    lines = _change([issued], [swapped])
    assert lines and not any("Трубка в архиве" in line or "не в архиве" in line for line in lines)
    # beside a tube left out, the change of the other one is not swallowed
    plain = _requirement_of("ТУТ A", (x, y, other), frozenset(), article="A")
    warmer = _requirement_of("ТУТ B", ({**row("B", low="99"), "_reference_id": "b"},), frozenset(), article="B")
    both = _change([plain, swapped], [issued, warmer])
    assert len(both) == 2 and any("Трубка в архиве" in line for line in both)


def test_a_tube_the_stored_card_does_not_know_is_read_as_in_a_new_card():
    old, live = {**row(low="85"), "_reference_id": "old"}, {**row(low="90"), "_reference_id": "live"}
    document = {"operations": [{"fields": {"shrinkRequirements": [_requirement_of("ТУТ B", (row("B"),), frozenset(), article="B")]}}]}
    assert _requirement_of("ТУТ A", (old, live), {"old"}, article="A", stored=document)["reference_id"] == "live"
