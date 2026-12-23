"""The ETK refresh job (owner 19.10.2026): a reference or rule change issues a new revision of an issued card by itself,
the technologist's edits kept; one batch — one revision; a rerun is a no-op; a dry run writes nothing."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path

import pytest
from sqlalchemy import select

from app.modules.references.domain import TechOperationTab
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
from app.modules.references.load_mirror import load_mirror
from app.modules.techcards import etk_derive
from app.modules.techcards.etk_read import card_view, pinned_card
from app.modules.techcards.infrastructure import (
    ProjectTechcardRow, RefreshRequestRow, SqlAlchemyTechcardsUnitOfWork, TechcardRevisionRow,
)
from app.modules.techcards.operation_cards import parse_operation_library
from app.modules.techcards.project_cards import ProjectTechcard, TechcardRevision, TechcardStatus, operation_key
from app.shared.persistence import AuditEventRow
from app.workflows import etk_refresh
from app.workflows.etk_refresh import NOTE_PREFIX, run_refresh
from app.workflows.techcard_build import load_refs, with_technology
from tests.references.test_load_mirror import sessions  # noqa: F401  (fixture)

BACKEND = Path(__file__).resolve().parents[2]
LIBRARY = json.loads((BACKEND / "data" / "techcard-library.json").read_text(encoding="utf-8"))
ERP_LIBRARY = json.loads((BACKEND / "data" / "techcard-library-erp.json").read_text(encoding="utf-8"))
CARDS = tuple(parse_operation_library(LIBRARY["templates"] + ERP_LIBRARY["templates"]))
CONFIG = json.loads((BACKEND.parent / "frontend" / "src" / "fixtures" / "coaxSmaRg316Rev1.json").read_text(
    encoding="utf-8"))["document"]["build_config"]
MIRROR = BACKEND / "data" / "reference-mirror"
DEPTH = "Заглубление контакта, мм"
ARTICLE = "SMA-C174P"
T0 = datetime(2026, 10, 19, 9, 0)
T1 = datetime(2026, 10, 19, 12, 0)


def _set_depth(sessions, value: str) -> None:
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        for record in uow.tech_operations.list(tab=TechOperationTab.COAX, query="", limit=10_000):
            if str(record.fields.get("coaxArticle") or record.fields.get("Артикул") or "").casefold() == ARTICLE.casefold():
                uow.tech_operations.save(replace(record, fields={**record.fields, DEPTH: value}))
        uow.commit()


def _derive(sessions, overrides=None, config=None):
    refs = load_refs(lambda: SqlAlchemyReferencesUnitOfWork(sessions))
    document, conflicts = etk_derive.derive(
        CONFIG if config is None else config, overrides, lambda config: with_technology(config, refs=refs)[0], CARDS,
        operation_library_commit="lib", technology_source=dict(refs.snapshot))
    assert document is not None and conflicts == []
    return document


def _store(sessions, document, *, issued=True, overrides=None, manual_keys=(), inputs=None) -> ProjectTechcard:
    card = ProjectTechcard.create(
        project="228К.20", item_index="КБ1", product_name="Коаксиальный кабель", source_calculation="",
        deadline=None, now=T0).rebuild(document, T0)
    if issued:
        card = card.issue(T0)
    card = replace(card, inputs=deepcopy(CONFIG if inputs is None else inputs), overrides=overrides,
                   manual_operation_keys=tuple(manual_keys))
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        uow.techcards.save(card)
        if issued:
            uow.techcards.add_revision(TechcardRevision(
                id=card.id, project_card_id=card.id, revision=1, reason="Первая выдача", actor_name="т", occurred_at=T0,
                document=document))
        uow.commit()
    return card


@pytest.fixture()
def base(sessions):  # noqa: F811
    load_mirror(MIRROR, SqlAlchemyReferencesUnitOfWork(sessions), dry_run=False, now=T0)
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        uow.operation_cards.load(tuple(CARDS), imported_at=T0)
        uow.commit()
    _set_depth(sessions, "0,5")
    return sessions


def _settle(sessions) -> None:
    """The first run after the seeding: the freshly built card is already what the builder gives — nothing to issue."""
    report = run_refresh(sessions, now=T0, everything=True)
    assert report.count("revised", "refreshed") == 0, report.text()


def _row(sessions) -> ProjectTechcardRow:
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        row = uow.session.scalars(select(ProjectTechcardRow)).one()
        uow.commit()  # no rollback on exit: the loaded row stays readable
        return row


def _revisions(sessions) -> list[TechcardRevisionRow]:
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        rows = list(uow.session.scalars(select(TechcardRevisionRow).order_by(TechcardRevisionRow.revision)))
        uow.commit()
        return rows


def _pending(sessions) -> list[RefreshRequestRow]:
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        rows = list(uow.session.scalars(select(RefreshRequestRow).where(RefreshRequestRow.processed_at.is_(None))))
        uow.commit()
        return rows


def _depths(document) -> set[str]:
    return {str(((op.get("fields") or {}).get("coaxEnd") or {}).get("contactDepth") or "") for op in document["operations"]}


def test_a_reference_write_queues_one_request_in_its_own_transaction(base):
    assert sorted(item.reason for item in _pending(base)) == ["reference", "template"]  # the library load queued the second
    _set_depth(base, "0,6")
    _set_depth(base, "0,7")
    assert sorted(item.reason for item in _pending(base)) == ["reference", "template"]  # one pending request per reason


def test_a_coax_depth_edit_issues_the_next_revision_with_the_diff(base):
    _store(base, _derive(base))
    _settle(base)
    _set_depth(base, "0,9")

    report = run_refresh(base, now=T1)

    assert report.count("revised") == 1, report.text()
    row = _row(base)
    assert row.revision == 2 and row.derived_hash
    revisions = _revisions(base)
    assert [item.revision for item in revisions] == [1, 2]
    new = revisions[1]
    assert new.source == "auto" and new.reason.startswith("обновлено по справочнику: ") and "Заглубление контакта" in new.reason and new.reason.endswith("(19.10.2026)")
    assert "Заглубление контакта" in {item["field"] for item in new.diff["changes"]}
    assert "0,9" in _depths(new.document) and "0,5" not in _depths(new.document)
    assert "0,5" in _depths(revisions[0].document)  # the first revision stays frozen
    assert new.diff["reason"] == new.reason
    with SqlAlchemyTechcardsUnitOfWork(base) as uow:  # the screen shows the stored revision as is
        view = card_view(uow.techcards.get(row.id), frozen=True)
    assert "0,9" in _depths(view["document"])
    assert _pending(base) == []


# ── «Принято как есть» across an automatic refresh (RD9 review 2, coordinator 10.12.2026) ──
WARNED = "Операция 2 (PRS_TERMINAL_auto): нет нормы терминала SMA-C174P для провода RG316"
ACCEPTED = {"key": WARNED, "text": "Нет нормы обжима", "reason": "норма будет в БД.ТЕР", "by": "Анна",
            "at": "2026-10-19T09:00", "origin": "server"}


def _warned(monkeypatch) -> None:
    """The builder gives one more server warning — the one the technologist accepted."""
    real = etk_derive.build_etk

    def build(*args, **kwargs):
        built = real(*args, **kwargs)
        return {**built, "warnings": [*built.get("warnings", []), WARNED]}

    monkeypatch.setattr(etk_derive, "build_etk", build)


@pytest.mark.parametrize("issued", [True, False])
def test_an_accepted_warning_survives_an_automatic_refresh_with_its_stamp(base, monkeypatch, issued):
    _warned(monkeypatch)
    _store(base, {**_derive(base), "accepted_warnings": [ACCEPTED]}, issued=issued)
    _settle(base)
    _set_depth(base, "0,9")

    run_refresh(base, now=T1)

    row = _row(base)
    assert "0,9" in _depths(row.document) and row.revision == (2 if issued else 0)
    assert row.document["accepted_warnings"] == [ACCEPTED]
    assert etk_derive.open_warnings(row.document) == []
    if issued:
        assert _revisions(base)[-1].document["accepted_warnings"] == [ACCEPTED]


def test_an_acceptance_goes_with_its_warning_and_the_warning_that_comes_back_is_open(base, monkeypatch):
    _store(base, {**_derive(base), "warnings": [WARNED], "accepted_warnings": [ACCEPTED]})

    run_refresh(base, now=T1, everything=True)  # the norm is there now: the warning is gone

    row = _row(base)
    assert row.revision == 2 and WARNED not in row.document["warnings"]
    assert "accepted_warnings" not in row.document

    _warned(monkeypatch)  # the norm is removed again
    run_refresh(base, now=T1, everything=True)

    row = _row(base)
    assert row.revision == 3 and etk_derive.open_warnings(row.document) == [WARNED]


def test_a_rerun_is_a_no_op(base):
    _store(base, _derive(base))
    _settle(base)
    _set_depth(base, "0,9")
    run_refresh(base, now=T1)

    again = run_refresh(base, now=T1)
    full = run_refresh(base, now=T1, everything=True)

    assert again.requests == 0 and again.cards == []
    assert full.count("revised", "refreshed") == 0
    assert [item.revision for item in _revisions(base)] == [1, 2]


@pytest.mark.parametrize(("old_number", "revised"), [("ОБ.106", True), (None, False), ("M10", False)])
def test_tool_inventory_change_revises_only_documents_with_an_existing_number(base, monkeypatch, old_number, revised):
    document = _derive(base)
    operation = next(op for op in document["operations"] if (op.get("card") or {}).get("tooling"))
    key = operation_key(operation)
    tool = operation["card"]["tooling"][0]
    if old_number is None:
        tool.pop("inventory_number", None)
    else:
        tool["inventory_number"] = old_number
    _store(base, document)
    original = deepcopy(document)
    real_derive = etk_derive.derive

    def renumbered(*args, **kwargs):
        regenerated, conflicts = real_derive(*args, **kwargs)
        target = next(op for op in regenerated["operations"] if operation_key(op) == key)
        target["card"]["tooling"][0]["inventory_number"] = "M10"
        return regenerated, conflicts

    monkeypatch.setattr(etk_derive, "derive", renumbered)
    report = run_refresh(base, now=T1, everything=True)

    assert report.count("revised") == int(revised), report.text()
    assert report.count("unchanged") == int(not revised), report.text()
    revisions = _revisions(base)
    assert [item.revision for item in revisions] == ([1, 2] if revised else [1])
    assert revisions[0].document == original
    if revised:
        changes = revisions[-1].diff["changes"]
        assert [(item["field"], item["old"], item["new"]) for item in changes] == [
            ("Инв. номер", "ОБ.106", "M10")]
        assert "Инв. номер" in revisions[-1].reason and revisions[-1].source == "auto"
    else:
        assert _row(base).document == original
    assert run_refresh(base, now=T1, everything=True).count("revised", "refreshed") == 0


def test_several_edits_in_one_batch_make_one_revision(base):
    _store(base, _derive(base))
    _settle(base)
    _set_depth(base, "0,6")
    _set_depth(base, "0,9")

    run_refresh(base, now=T1)

    assert [item.revision for item in _revisions(base)] == [1, 2]


def test_a_hand_edit_of_an_operation_survives_into_the_next_revision(base):
    document = _derive(base)
    target = next(op for op in document["operations"] if (op.get("card") or {}).get("steps"))
    edited = deepcopy(target)
    edited["card"]["steps"][0]["text"] = "Правка технолога: шаг"
    key = operation_key(target)
    overrides = {"operations": {key: {
        "operation": edited,
        "base_template_version": document["source"]["templates"].get(str(target.get("template_id") or "").strip(), "")}}}
    document = _derive(base, overrides)
    _store(base, document, overrides=overrides, manual_keys=(key,))
    _settle(base)
    _set_depth(base, "0,9")

    run_refresh(base, now=T1)

    new = _revisions(base)[1].document
    kept = next(op for op in new["operations"] if operation_key(op) == key)
    assert kept["card"]["steps"][0]["text"] == "Правка технолога: шаг"
    assert "0,9" in _depths(new)
    assert _row(base).overrides == overrides


def test_a_hand_edit_known_only_by_manual_keys_is_kept_too(base):
    document = _derive(base)
    target = next(op for op in document["operations"] if (op.get("card") or {}).get("steps"))
    key = operation_key(target)
    old = deepcopy(document)
    for op in old["operations"]:
        if operation_key(op) == key:
            op["card"]["steps"][0]["text"] = "Старая правка до появления overrides"
    _store(base, old, manual_keys=(key,))
    _set_depth(base, "0,9")

    run_refresh(base, now=T1)

    new = _revisions(base)[1].document
    kept = next(op for op in new["operations"] if operation_key(op) == key)
    assert kept["card"]["steps"][0]["text"] == "Старая правка до появления overrides"


def test_a_missing_operation_gets_a_note_for_the_technologist_and_the_edit_stays(base):
    document = _derive(base)
    overrides = {"operations": {"НЕТ_ТАКОЙ::x::A": {"base_template_version": "", "operation": {"code": "НЕТ_ТАКОЙ"}}}}
    _store(base, document, overrides=overrides)
    _set_depth(base, "0,9")

    report = run_refresh(base, now=T1)

    row = _row(base)
    assert row.revision == 1 and row.review_note.startswith(NOTE_PREFIX)
    assert row.document == document
    assert len(_revisions(base)) == 1
    assert row.overrides == overrides
    assert report.cards[0].conflicts[0]["kind"] == "missing_operation"


def test_a_launched_task_keeps_the_revision_it_started_with(base):
    _store(base, _derive(base))
    _settle(base)
    _set_depth(base, "0,9")
    run_refresh(base, now=T1)

    with SqlAlchemyTechcardsUnitOfWork(base) as uow:
        card = uow.techcards.get(_row(base).id)
        shown, info = pinned_card(uow, card, 1)
        current, _ = pinned_card(uow, card, 2)

    assert info["newer"] is True and "0,5" in _depths(shown.document) and "0,9" not in _depths(shown.document)
    assert "0,9" in _depths(current.document)


def test_shrink_reference_refresh_dry_run_and_pinned_revision(base):
    from app.modules.references.shrink_temperature import LOWER, UPPER, KIND, DOCUMENT

    def temperature(value):
        with SqlAlchemyReferencesUnitOfWork(base) as uow:
            record = uow.tech_operations.list(tab=TechOperationTab.HEAT_SHRINK, query="", limit=1)[0]
            uow.tech_operations.save(replace(record, fields={**record.fields,
                "Артикул": CONFIG["coax"]["tutArt"], "Наименование": CONFIG["coax"]["tutName"],
                LOWER: value, UPPER: "125", KIND: "оптимальная", DOCUMENT: "Тестовый паспорт"}))
            uow.commit()

    def low(doc):
        return next(op for op in doc["operations"] if op["type"] == "coaxHeat")["fields"]["shrinkRequirements"][0]["temperature"]["lower_c"]

    temperature("85")
    stored = _store(base, _derive(base))
    _settle(base)
    temperature("90")
    assert "heat_shrink_records" in _pending(base)[0].payload["tables"]
    preview = run_refresh(base, now=T1, dry_run=True)
    assert preview.count("revised") == 1
    assert _row(base).revision == 1 and low(_row(base).document) == 85
    assert run_refresh(base, now=T1).count("revised") == 1
    assert run_refresh(base, now=T1, everything=True).count("revised", "refreshed") == 0
    with SqlAlchemyTechcardsUnitOfWork(base) as uow:
        card = uow.techcards.get(stored.id)
        pinned, info = pinned_card(uow, card, 1)
        assert info["newer"] is True and low(pinned.document) == 85
        assert low(card.document) == 90


def test_a_draft_is_refreshed_in_place_without_a_revision(base):
    _store(base, _derive(base), issued=False)
    _settle(base)
    _set_depth(base, "0,9")

    report = run_refresh(base, now=T1)

    row = _row(base)
    assert report.count("refreshed") == 1 and row.status == TechcardStatus.DRAFT.value and row.revision == 0
    assert "0,9" in _depths(row.document)
    assert _revisions(base) == []


def test_a_builder_change_issues_a_revision_named_after_the_rules(base, monkeypatch):
    _store(base, _derive(base))
    _settle(base)
    real = etk_derive.derive

    def new_rule(*args, **kwargs):
        document, conflicts = real(*args, **kwargs)
        document = deepcopy(document)
        document["operations"][0].setdefault("card", {})["safety"] = "Новое правило сборки"
        return document, conflicts

    monkeypatch.setattr(etk_derive, "derive", new_rule)
    monkeypatch.setattr(etk_derive, "builder_hash", lambda: "изменённые-правила")

    run_refresh(base, now=T1, everything=True)

    revisions = _revisions(base)
    assert [item.revision for item in revisions] == [1, 2]
    assert revisions[1].reason == "обновлено по правилам сборки (19.10.2026)" and revisions[1].source == "auto"
    assert {item["field"] for item in revisions[1].diff["changes"]} == {"Безопасность"}


def test_a_dry_run_writes_nothing_and_says_what_would_happen(base):
    _store(base, _derive(base))
    _settle(base)
    _set_depth(base, "0,9")
    version = _row(base).version

    report = run_refresh(base, now=T1, dry_run=True)

    assert report.count("revised") == 1 and "было бы выпущено" in report.text() and "Заглубление контакта" in report.text()
    assert _row(base).version == version and _row(base).revision == 1
    assert [item.revision for item in _revisions(base)] == [1]
    assert len(_pending(base)) == 1


def test_a_card_edited_during_the_run_is_skipped_and_its_request_stays(base, monkeypatch):
    _store(base, _derive(base))
    _settle(base)
    _set_depth(base, "0,9")
    real = etk_refresh.evaluate

    def with_a_concurrent_save(card, ctx, **kwargs):
        outcome = real(card, ctx, **kwargs)
        with SqlAlchemyTechcardsUnitOfWork(base) as other:  # an edit form saved while the job was deriving
            other.techcards.save(replace(other.techcards.get(card.id), version=card.version + 1, updated_at=T1))
            other.commit()
        return outcome

    monkeypatch.setattr(etk_refresh, "evaluate", with_a_concurrent_save)
    report = run_refresh(base, now=T1)
    monkeypatch.setattr(etk_refresh, "evaluate", real)

    assert report.skipped == 1 and [item.revision for item in _revisions(base)] == [1]
    assert len(_pending(base)) == 1
    assert run_refresh(base, now=T1).count("revised") == 1  # the next run takes it
    assert [item.revision for item in _revisions(base)] == [1, 2]


def test_the_worker_tick_does_nothing_until_the_owner_switches_it_on(base, monkeypatch):
    _store(base, _derive(base))
    _settle(base)
    _set_depth(base, "0,9")

    monkeypatch.delenv("ETK_AUTO_REVISION", raising=False)
    assert etk_refresh.refresh_tick(base) == 0 and [item.revision for item in _revisions(base)] == [1]

    monkeypatch.setenv("ETK_AUTO_REVISION", "1")
    assert etk_refresh.refresh_tick(base) == 1 and [item.revision for item in _revisions(base)] == [1, 2]


# ── A new «нет распиновки» warning never revises an issued card by itself (coordinator 12.12.2026) ──
PINOUT = "Операция 3 (INS_terminal_2.00): нет распиновки — Монтаж в разъём X5 «FAN» — SMP-02V-BC: провода без номеров гнёзд (2 из 2)"


def _with_warning(monkeypatch, text: str) -> None:
    real = etk_derive.build_etk

    def build(*args, **kwargs):
        built = real(*args, **kwargs)
        return {**built, "warnings": [*built.get("warnings", []), text]}

    monkeypatch.setattr(etk_derive, "build_etk", build)


def test_a_new_pinout_warning_alone_leaves_an_issued_card_unchanged(base, monkeypatch):
    _store(base, _derive(base))
    _settle(base)
    _with_warning(monkeypatch, PINOUT)

    report = run_refresh(base, now=T1, everything=True)

    assert report.count("revised") == 0 and report.count("unchanged") == 1, report.text()
    row = _row(base)
    assert row.revision == 1 and PINOUT not in (row.document.get("warnings") or [])
    assert len(_revisions(base)) == 1


def test_a_pinout_warning_with_another_change_is_revised_and_carries_the_warning(base, monkeypatch):
    _store(base, _derive(base))
    _settle(base)
    _with_warning(monkeypatch, PINOUT)
    _set_depth(base, "0,9")

    report = run_refresh(base, now=T1)

    assert report.count("revised") == 1, report.text()
    row = _row(base)
    assert row.revision == 2 and PINOUT in row.document["warnings"]


SIMILAR_WIRE = ("Провод «ParLan Patch U/UTP Cat5e 4x2x0,60» не найден в БД; похожая строка: «ParLan Patch U/UTP Cat5e "
                "PVC 4х2х0,60» — проверьте название в составе")


def test_a_new_similar_wire_warning_alone_leaves_an_issued_card_unchanged(base, monkeypatch):
    """13.12.2026: the unknown wire name with a similar mark is quiet like the pinout one — no revision by itself."""
    _store(base, _derive(base))
    _settle(base)
    _with_warning(monkeypatch, SIMILAR_WIRE)

    report = run_refresh(base, now=T1, everything=True)

    assert report.count("revised") == 0 and report.count("unchanged") == 1, report.text()
    assert _row(base).revision == 1 and len(_revisions(base)) == 1


def _warning_change(before: list[str], after: list[str]) -> bool:
    changes = [{"operation_key": "", "label": "Карта", "field": "Предупреждения сборки", "old": "x", "new": "y"}]
    return etk_refresh._only_new_quiet_warnings({"warnings": before}, {"warnings": after}, changes)


def test_a_wire_warning_is_the_same_warning_when_only_its_similar_marks_or_numbers_change():
    """Review #1452: a new similar row in the base or another base Ø does not turn an existing wire warning into a «new»
    one; the pinout warning keeps its whole-text contract; a non-quiet warning still counts."""
    more = SIMILAR_WIRE.replace("похожая строка: «", "похожие строки: «ParLan Patch U/UTP Cat5e LSZH 4х2х0,60», «")
    assert _warning_change([SIMILAR_WIRE], [more]) is True
    typed = "Ø провода «НВ4 0,2» в карте 1,4 мм, в БД 1,2 мм — оставлено введённое в карте"
    assert _warning_change([typed], [typed.replace("1,2 мм", "1,3 мм")]) is True
    assert _warning_change([], [typed]) is True
    assert _warning_change([PINOUT], [PINOUT.replace("(2 из 2)", "(1 из 2)")]) is False
    assert _warning_change([SIMILAR_WIRE], []) is False  # removed: not quiet
    assert _warning_change([SIMILAR_WIRE], [more, WARNED]) is False


NO_SECTION = "Операция 2 (PRS_TERMINAL_auto): нет нормы терминала SMA-C174P для «Жгут покупной» — сечение провода не определено"
UNCONFIRMED = "Операция 3 (PRS_TERMINAL_auto): сечение провода «Жгут покупной» не подтверждено базой — норма терминала T-1 по строке без сечения"

FOR_SEVERAL = ("Операция 2 (PRS_TERMINAL_auto): нет нормы терминала SLF-42T-P1.3E для 22 AWG — в ячейке есть нормы для нескольких проводов — "
               "нормы для одного провода нет")


@pytest.mark.parametrize("text", [NO_SECTION, UNCONFIRMED, FOR_SEVERAL])
def test_a_reason_named_for_the_first_time_is_told_without_a_revision(base, monkeypatch, text):
    """Coordinator 23.12.2026: no revision for the reason alone — but it reaches the card, the report and the journal at once."""
    _store(base, _derive(base))
    _settle(base)
    before = deepcopy(_row(base).document)
    _with_warning(monkeypatch, text)

    preview = run_refresh(base, now=T1, everything=True, dry_run=True)
    line = f"228К.20 КБ1: без ревизии; причина названа впервые: {text}"
    assert line in preview.text().splitlines() and _row(base).document == before

    report = run_refresh(base, now=T1, everything=True)

    assert line in report.text().splitlines()
    assert "на проверку технологу 0, без ревизии с причиной, названной впервые, 1, без изменений 0, пропущено 0" in report.text()
    assert report.count("revised", "refreshed") == 0
    row = _row(base)
    assert (row.revision, row.document) == (1, {**before, "warnings": [*before["warnings"], text]})
    assert text in etk_derive.open_warnings(row.document)  # the plate of the card, «Проверить нормы обжима» of the home page
    [revision] = _revisions(base)
    assert revision.document == before  # the issued revision is as it was

    def journal() -> list[tuple[str, str, dict]]:
        with SqlAlchemyTechcardsUnitOfWork(base) as uow:
            return [(event.event_type, event.actor_name, event.details)
                    for event in uow.session.scalars(select(AuditEventRow).where(AuditEventRow.event_type.like("techcards.%")).order_by(AuditEventRow.id))]
    written = journal()
    assert [event for event in written if event[0] == "techcards.project_norm_reasons_told"] == [
        ("techcards.project_norm_reasons_told", etk_refresh.ACTOR_NAME, {"revision": 1, "reason": text})]

    version = row.version
    again = run_refresh(base, now=T1, everything=True)
    assert "на проверку технологу 0, без изменений 1, пропущено 0" in again.text() and "впервые" not in again.text()
    assert _row(base).version == version and _row(base).document == row.document
    assert journal() == written  # told once: the second run adds nothing to the journal


@pytest.mark.parametrize("text", [NO_SECTION, UNCONFIRMED, FOR_SEVERAL, PINOUT, SIMILAR_WIRE])
def test_a_draft_gets_every_warning_at_once(base, monkeypatch, text):
    """No quiet warning is kept back from a draft: it would be issued without it (coordinator 23.12.2026)."""
    _store(base, _derive(base), issued=False)
    _settle(base)
    _with_warning(monkeypatch, text)

    report = run_refresh(base, now=T1, everything=True)

    assert report.count("refreshed") == 1 and "причина названа впервые" not in report.text()
    assert text in etk_derive.open_warnings(_row(base).document)


def test_a_reason_and_another_quiet_warning_only_the_reason_joins_the_card(base, monkeypatch):
    _store(base, _derive(base))
    _settle(base)
    _with_warning(monkeypatch, PINOUT)
    _with_warning(monkeypatch, NO_SECTION)
    assert "названной впервые, 1" in run_refresh(base, now=T1, everything=True).text()
    warnings = _row(base).document["warnings"]
    assert NO_SECTION in warnings and PINOUT not in warnings  # the pinout waits for a revision (12.12.2026)
    again = run_refresh(base, now=T1, everything=True)
    assert again.count("unchanged") == 1 and "впервые" not in again.text()


def test_any_other_new_warning_still_revises_the_card(base, monkeypatch):
    _store(base, _derive(base))
    _settle(base)
    _with_warning(monkeypatch, WARNED)

    assert run_refresh(base, now=T1, everything=True).count("revised") == 1



# ── Read-time links (etk_links, 12.12.2026): the view gains the connection table, the stored card does not ──
HARNESS = json.loads((BACKEND / "tests" / "techcards" / "generator_713k4_config.json").read_text(encoding="utf-8"))


def _card(sessions) -> ProjectTechcard:
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        card = uow.techcards.get(_row(sessions).id)
        uow.commit()
        return card


def test_an_issued_card_whose_view_gains_connections_stays_unchanged(base):
    config = {key: value for key, value in deepcopy(HARNESS).items() if key != "connections"}
    stored = _derive(base, config=config)
    assert "connections" not in stored
    _store(base, stored, inputs=config)
    _settle(base)
    before = deepcopy(_row(base).document)

    assert card_view(_card(base))["document"]["connections"]  # the view has the table (pins of both ends)
    report = run_refresh(base, now=T1, everything=True)

    assert report.count("revised", "refreshed") == 0 and report.count("unchanged") == 1, report.text()
    row = _row(base)
    assert row.revision == 1 and row.document == before and "connections" not in row.document
    assert len(_revisions(base)) == 1


def test_the_multicore_pinout_warning_alone_leaves_an_issued_card_unchanged(base):
    """The builder now counts a cable row as cables × cores (as the form does): a 4-core cable without cavity numbers
    warns. A card issued before that gains only the warning — no revision (the rule of #1407)."""
    config = {key: value for key, value in deepcopy(HARNESS).items() if key != "connections"}
    cable = {"name": "LiYCY 4x0,5", "art": "LiYCY 4x0,5", "qty": 1, "cores": 4, "length": 155}
    op = next(item for item in config["ops"] if item.get("opKey") == "insTermA1")
    op.update(wires=[cable], pins=[""], wireSources=[""])
    derived = _derive(base, config=config)
    added = [text for text in derived["warnings"] if "нет распиновки" in text and "(1 из 1)" in text]
    assert len(added) == 1
    issued_before = {**derived, "warnings": [text for text in derived["warnings"] if text not in added]}
    _store(base, issued_before, inputs=config)

    report = run_refresh(base, now=T1, everything=True)

    assert report.count("revised") == 0, report.text()
    row = _row(base)
    assert row.revision == 1 and not any(text in (row.document.get("warnings") or []) for text in added)


# ── The operation's own caption (`connector`) is compared: a builder change of it revises issued cards (12.12.2026) ──
def _stale_caption(document: dict, warnings: list[str] | None = None) -> dict:
    """The stored document as an older builder wrote it: one operation's `connector` reads «по КД»."""
    stale = deepcopy(document)
    stale["operations"][0]["connector"] = "маркировка по КД"
    if warnings is not None:
        stale["warnings"] = warnings
    return stale


def test_a_changed_operation_caption_alone_revises_an_issued_card(base):
    built = _derive(base)
    assert built["operations"][0]["connector"] != "маркировка по КД"
    _store(base, _stale_caption(built))

    report = run_refresh(base, now=T1, everything=True)

    assert report.count("revised") == 1, report.text()
    row = _row(base)
    assert row.revision == 2 and row.document["operations"][0]["connector"] == built["operations"][0]["connector"]
    fields = [item["field"] for item in _revisions(base)[-1].diff["changes"]]
    assert fields == ["Подпись операции"]


def test_a_changed_caption_beside_an_already_stored_pinout_warning_revises(base, monkeypatch):
    _with_warning(monkeypatch, PINOUT)
    built = _derive(base)
    assert PINOUT in built["warnings"]
    _store(base, _stale_caption(built))

    assert run_refresh(base, now=T1, everything=True).count("revised") == 1
    assert _row(base).revision == 2


def test_a_changed_caption_beside_a_new_pinout_warning_revises(base, monkeypatch):
    built = _derive(base)
    _store(base, _stale_caption(built))
    _with_warning(monkeypatch, PINOUT)

    assert run_refresh(base, now=T1, everything=True).count("revised") == 1
    row = _row(base)
    assert row.revision == 2 and PINOUT in row.document["warnings"]
