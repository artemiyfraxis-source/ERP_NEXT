"""«В архив» записи «Базы данных» (L15b). Без действующего двойника: выданная ЭТК, которая называет архивный разъём, собирается
так же — ни запроса в очередь обновления, ни ревизии, ни пометки «нужна проверка»; после «Вернуть из архива» — тоже. С
действующим двойником того же ключа: окно заранее называет выданные ЭТК, которые перейдут на него, и именно они получают
обычную автоматическую ревизию."""

from __future__ import annotations

from datetime import datetime

import pytest

from app.modules.references.application import (
    RecordArchiveCommand, archived_record_reasons, bring_up_to_date_plan, set_record_archived,
)
from app.modules.references.domain import TechOperationTab
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
from app.modules.references.load_mirror import ACTOR
from app.workflows.etk_refresh import reissue_preview, run_refresh
from app.workflows.techcard_build import load_refs
from tests.references.legacy_rows import plant
from tests.references.test_load_mirror import sessions  # noqa: F401  (fixture)
from tests.workflows.test_etk_refresh import (  # noqa: F401  (fixture)
    ARTICLE, DEPTH, _depths, _derive, _pending, _revisions, _row, _settle, _store, base,
)

T2 = datetime(2026, 12, 22, 10, 0)


def _connector(sessions):
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        return next(record for record in uow.tech_operations.list(tab=TechOperationTab.COAX, query="", limit=10_000)
                    if str(record.fields.get("coaxArticle") or "").casefold() == ARTICLE.casefold())


def _connectors(sessions):
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        return [record for record in uow.tech_operations.list(tab=TechOperationTab.COAX, query="", limit=10_000)
                if str(record.fields.get("coaxArticle") or "").casefold() == ARTICLE.casefold()]


def _plan(sessions, record_id) -> tuple[tuple[str, str, str], ...]:
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        archived = set(archived_record_reasons(uow)) - {record_id}
        return tuple((edit.field, edit.old, edit.value)
                     for edit in bring_up_to_date_plan(uow.tech_operations.get(record_id), uow, archived))


def _set(sessions, record_id, archive: bool) -> None:
    set_record_archived(RecordArchiveCommand(
        record_id=record_id, reason="проверка архива", actor=ACTOR, now=T2, archive=archive,
        brought=None if archive else _plan(sessions, record_id)), SqlAlchemyReferencesUnitOfWork(sessions))


def test_an_issued_etk_naming_an_archived_connector_is_not_revised(base):
    _store(base, _derive(base))
    _settle(base)
    connector = _connector(base)

    _set(base, connector.id, True)
    assert _pending(base) == []  # the trigger queued nothing: no twin, nothing a card reads changed
    report = run_refresh(base, now=T2, everything=True)

    assert report.count("revised", "refreshed", "conflict") == 0, report.text()
    assert [item.revision for item in _revisions(base)] == [1] and not _row(base).review_note
    refs = load_refs(lambda: SqlAlchemyReferencesUnitOfWork(base))
    assert any(str(row.get("coaxArticle") or "").casefold() == ARTICLE.casefold() for row in refs.coax_rows)
    assert "0,5" in _depths(_derive(base))  # the build still reads the archived connector's depth

    _set(base, connector.id, False)
    assert _pending(base) == []
    assert run_refresh(base, now=T2, everything=True).count("revised", "refreshed", "conflict") == 0


def _techcards(sessions):
    from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
    return lambda: SqlAlchemyTechcardsUnitOfWork(sessions)


def test_with_an_active_twin_the_window_names_the_issued_etk_that_moves_and_only_it_is_revised(base):
    from dataclasses import replace
    from uuid import uuid4
    card = _store(base, _derive(base))
    _settle(base)
    rows = _connectors(base)
    original = next(row for row in rows if "316" in str(row.fields.get("coaxWire")))  # the card's cable is RG-316
    twin = replace(original, id=uuid4(), fields={**original.fields, DEPTH: "0,9"}, sort_key=f"{original.sort_key}~",
                   mirror_key="")
    with SqlAlchemyReferencesUnitOfWork(base) as uow:  # a legacy duplicate of the same article × cable …
        uow.tech_operations.save(twin)
        for row in rows:  # … and the article's other rows say 0,9 too: only the archived one disagrees
            if row.id != original.id:
                uow.tech_operations.save(replace(row, fields={**row.fields, DEPTH: "0,9"}))
        uow.commit()
    run_refresh(base, now=T2)  # two active rows of one key: whatever the build makes of them, the card follows now
    revised = len(_revisions(base))
    shelve = original.id  # archived: the build reads the twin alone (0,9)

    preview = reissue_preview(shelve, lambda: SqlAlchemyReferencesUnitOfWork(base), _techcards(base), now=T2)
    assert [item["card_id"] for item in preview["cards"]] == [str(card.id)]
    assert preview["twin"].casefold() == ARTICLE.casefold()

    _set(base, shelve, True)
    assert [item.reason for item in _pending(base)] == ["reference"]  # the archive queued the refresh itself
    report = run_refresh(base, now=T2)
    assert report.count("revised") == 1 and report.count("conflict") == 0, report.text()
    revisions = _revisions(base)
    assert len(revisions) == revised + 1 and revisions[-1].source == "auto"
    assert revisions[-1].reason.startswith("обновлено по справочнику: ")
    assert "0,9" in _depths(revisions[-1].document)

    # the return: the row takes the article's cells (0,9) — shown before, and with them the card stays as it is now
    back = reissue_preview(shelve, lambda: SqlAlchemyReferencesUnitOfWork(base), _techcards(base), now=T2)
    assert back["touches"] and _plan(base, shelve) == ((DEPTH, "0,5", "0,9"),)
    assert back["cards"] == [] and (back["checked"], back["more"]) == (back["total"], 0)
    _set(base, shelve, False)
    assert [item.reason for item in _pending(base)] == ["reference"]
    assert run_refresh(base, now=T2).count("revised", "conflict") == 0


def test_without_a_twin_the_window_names_no_etk(base):
    _store(base, _derive(base))
    _settle(base)
    connector = _connector(base)
    preview = reissue_preview(connector.id, lambda: SqlAlchemyReferencesUnitOfWork(base), _techcards(base), now=T2)
    assert (preview["cards"], preview["twin"], preview["more"], preview["touches"]) == ([], "", 0, False)


def test_the_check_of_the_issued_etk_stops_at_its_budget_and_says_what_it_did_not_check(base, monkeypatch):
    from dataclasses import replace
    from uuid import uuid4
    from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
    from app.workflows import etk_refresh
    card = _store(base, _derive(base))
    with SqlAlchemyTechcardsUnitOfWork(base) as uow:
        for index in ("КБ2", "КБ3"):
            uow.techcards.save(replace(card, id=uuid4(), item_index=index))
        uow.commit()
    _settle(base)
    original = next(row for row in _connectors(base) if "316" in str(row.fields.get("coaxWire")))
    with SqlAlchemyReferencesUnitOfWork(base) as uow:
        uow.tech_operations.save(replace(original, id=uuid4(), fields={**original.fields, DEPTH: "0,9"}, mirror_key=""))
        uow.commit()
    clock = [0.0]
    seen: list[str] = []

    def slow(card, _ctx, **_kwargs):  # each card costs 5 s of the stubbed clock
        clock[0] += 5
        seen.append(card.item_index)
        return None, None, etk_refresh.CardResult(card.id, card.item_index, "unchanged")
    monkeypatch.setattr(etk_refresh, "monotonic", lambda: clock[0])
    monkeypatch.setattr(etk_refresh, "evaluate", slow)
    monkeypatch.setenv("ETK_AUTO_REVISION", "0")
    ask = lambda: reissue_preview(original.id, lambda: SqlAlchemyReferencesUnitOfWork(base), _techcards(base), now=T2, budget=8)  # noqa: E731
    found = ask()
    assert (found["total"], found["checked"], found["more"], found["cards"]) == (3, 2, 1, []) and len(seen) == 2
    assert found["auto"] is False and found["failed"] is False
    monkeypatch.setenv("ETK_AUTO_REVISION", "1")

    def broken(card, _ctx, **_kwargs):  # a card that cannot be evaluated is never counted as checked
        if card.item_index == "КБ2":
            raise RuntimeError("карта не читается")
        return None, None, etk_refresh.CardResult(card.id, card.item_index, "unchanged")
    monkeypatch.setattr(etk_refresh, "evaluate", broken)
    found = ask()
    assert (found["checked"], found["more"], found["auto"]) == (2, 1, True)


def test_a_spelling_variant_changes_nothing_when_the_other_row_goes_to_the_archive(base):
    """«SMA C174P» beside «SMA-C174P» is another record (no twin by the identity): the build takes the one it took."""
    from dataclasses import replace
    from uuid import uuid4
    _store(base, _derive(base))
    _settle(base)
    rows = _connectors(base)
    with SqlAlchemyReferencesUnitOfWork(base) as uow:
        for row in rows:
            uow.tech_operations.save(replace(row, id=uuid4(), sort_key=f"{row.sort_key}~", mirror_key="", fields={
                **row.fields, "coaxArticle": "SMA C174P", "Артикул": "SMA C174P"}))
        uow.commit()
    run_refresh(base, now=T2)
    before = _derive(base)
    original = next(row for row in rows if "316" in str(row.fields.get("coaxWire")))

    _set(base, original.id, True)

    assert _pending(base) == [] and _derive(base) == before


def test_an_edit_of_the_active_row_reaches_the_etk_through_the_archived_rows_of_the_article(base):
    """Review r4: the archived rows of the article are still read — with their old depth the card would lose it."""
    from app.modules.references.application import EditRecordCommand, FieldEdit, edit_record
    _store(base, _derive(base))
    _settle(base)
    rows = _connectors(base)
    active = next(row for row in rows if "316" in str(row.fields.get("coaxWire")))
    assert len(rows) > 1
    for row in rows:
        if row.id != active.id:
            _set(base, row.id, True)
    assert _pending(base) == []

    edit_record(EditRecordCommand(record_id=active.id, edits=(FieldEdit(DEPTH, active.fields[DEPTH], "0,9"),), actor=ACTOR, now=T2),
                SqlAlchemyReferencesUnitOfWork(base))
    assert run_refresh(base, now=T2).count("revised") == 1

    depths = _depths(_revisions(base)[-1].document)
    assert "0,9" in depths and "0,5" not in depths


def test_the_last_active_of_two_duplicates_and_the_return_of_one_say_which_etk_change(base):
    """Review r4: with one duplicate in the archive already, archiving the other hands the key to both archived rows, and
    returning one takes it back — the window names the card and the refresh is queued, though no active twin exists."""
    from dataclasses import replace
    from uuid import uuid4
    card = _store(base, _derive(base))
    _settle(base)
    rows = _connectors(base)
    original = next(row for row in rows if "316" in str(row.fields.get("coaxWire")))
    twin = replace(original, id=uuid4(), fields={**original.fields, DEPTH: "0,9"}, sort_key=f"{original.sort_key}~", mirror_key="")
    with SqlAlchemyReferencesUnitOfWork(base) as uow:
        uow.tech_operations.save(twin)
        for row in rows:
            if row.id != original.id:
                uow.tech_operations.save(replace(row, fields={**row.fields, DEPTH: "0,9"}))
        uow.commit()
    _set(base, original.id, True)
    run_refresh(base, now=T2)
    assert "0,9" in _depths(_revisions(base)[-1].document) and _pending(base) == []
    ask = lambda: reissue_preview(twin.id, lambda: SqlAlchemyReferencesUnitOfWork(base), _techcards(base), now=T2)  # noqa: E731

    for archive in (True, False):  # «В архив» of the last active one, then its return
        preview = ask()
        assert preview["touches"] and preview["twin"] == "" and preview["pull"] is False
        assert [item["card_id"] for item in preview["cards"]] == [str(card.id)]
        before = len(_revisions(base))
        _set(base, twin.id, archive)
        assert [item.reason for item in _pending(base)] == ["reference"]
        assert run_refresh(base, now=T2).count("revised") == 1 and len(_revisions(base)) == before + 1
        assert ("0,9" in _depths(_revisions(base)[-1].document)) is not archive


def test_a_terminal_that_states_a_pull_force_says_the_calculated_forces_of_others_were_not_checked(base):
    add = lambda article, **cells: _terminal(base, article, **cells).id  # noqa: E731
    ask = lambda record_id: reissue_preview(record_id, lambda: SqlAlchemyReferencesUnitOfWork(base), _techcards(base), now=T2)["pull"]  # noqa: E731
    stated, silent, alone = add("PULL-1", terPullForceMin="20 AWG: 63,7"), add("PULL-2"), add("PULL-3", terPullForceMin="20 AWG: 63,7")
    # an older base has an archived row of the same article: the active one in the archive too — both are read again
    _terminal(base, "PULL-1", archived="дубль")
    _terminal(base, "PULL-2", archived="дубль")
    assert (ask(stated), ask(silent), ask(alone)) == (True, False, False)  # alone: archived or not, it stays read
    # the last active one states nothing, the archived one of its key does: with it both are read again
    silent_twin = add("PULL-4")
    _terminal(base, "PULL-4", archived="дубль", terPullForceMin="20 AWG: 63,7")
    assert ask(silent_twin) is True


# ── Two spellings of one terminal (review of #1673) ──

REEL, DUPLICATE = "430300001", "43030-0001"  # the row of the mirror and one more under the same key


def _crimp_config(article: str) -> dict:
    wire = {"art": "UL1007 22 AWG", "name": "UL1007 22 AWG", "qty": 1, "length": 100}
    return {"assemblyName": "Жгут", "partQty": 10, "wires": [wire], "ops": [{
        "type": "prsTerm", "opKey": "prsTermA1", "opNum": "PRS_TERMINAL_auto", "templateId": "prs-terminal-auto-опрессовка-терминалов", "side": "A", "tPrep": 60, "tOp": 2,
        "ep": {"termArt": article, "termName": "Контакт Micro-Fit"}, "wires": [wire]}]}


def _terminal(sessions, article: str, *, archived: str | None = None, place: str = "", **cells):
    """A new row as the commands write it; `archived` — one that an older base has beside a live row of its part."""
    from uuid import uuid4
    from app.modules.references.domain import TechOperationRecord
    record = TechOperationRecord.create(tab=TechOperationTab.TERMINAL, display_text=article, search_text="", source_sheet="", sort_key=place or str(uuid4()),
                                        fields={"terArticle": article, **cells}, edited_in_erp=True)
    if archived is not None:
        return plant(sessions, record, archived=archived)
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        uow.tech_operations.save(record)
        uow.commit()
    return record


def _crimp(document) -> tuple[str, list[str]]:
    """(the height of the crimp, what the card says of its terminal)."""
    return document["operations"][0]["fields"]["crimpHeight"], [text for text in document["warnings"] if "терминала" in text]


def test_the_build_takes_the_live_row_of_two_spellings(base):
    """An older base has «43030-0001» in the archive beside the live «430300001» — no command makes such a pair since 0276: «Molex 43030-0001» of a card takes the
    live one, and so it stays."""
    config = _crimp_config(f"Molex {DUPLICATE}")
    before = _crimp(_derive(base, config=config))
    _terminal(base, DUPLICATE, archived="дубль", terCrimpHeight="22 AWG: 0,50 - 0,60", awgFrom="24", awgTo="18")
    assert before == ("0,83 - 0,93", []) == _crimp(_derive(base, config=config))


def test_the_etk_that_names_the_archived_spelling_letter_for_letter_keeps_it(base):
    config = _crimp_config(DUPLICATE)
    _terminal(base, DUPLICATE, archived="дубль", terCrimpHeight="22 AWG: 0,50 - 0,60", awgFrom="24", awgTo="18")
    assert _crimp(_derive(base, config=config)) == ("0,50 - 0,60", [])


@pytest.mark.parametrize("field", ["terArticleBag", "terArticle"])
def test_the_norm_of_a_card_never_goes_from_one_row_to_another_in_silence(base, field):
    """The duplicate went to the archive and its article into the row that stays, as the BAG or the REEL one: the card that writes this article letter for letter takes the
    live row — whichever the base lists first — and the edit asks for a check of the issued cards. «В архив» asks for none, so it is refused while the other row is in the
    archive: else the card would silently take the norm of that one. The refusal says to clear the cell and that the check is asked for then: it is, with either cell."""
    from app.modules.references.application import EditRecordCommand, FieldEdit, edit_record
    from app.modules.references.domain import ReferenceValidationError
    config = _crimp_config("ДУБЛЬ-7")
    crimp = lambda: _crimp(_derive(base, config=config))  # noqa: E731

    def edited(old: str, new: str) -> list[str]:
        """The article cell of the row that stays → the reasons of the checks asked for."""
        _settle(base)
        edit_record(EditRecordCommand(record_id=stays.id, edits=(FieldEdit(field, old, new),), actor=ACTOR, now=T2), SqlAlchemyReferencesUnitOfWork(base))
        return [item.reason for item in _pending(base)]
    stays, own = _terminal(base, "ОСТАЁТСЯ-1", terCrimpHeight="22 AWG: 1,00 - 1,10", awgFrom="24", awgTo="18"), "" if field == "terArticleBag" else "ОСТАЁТСЯ-1"
    for place in ("а", "я"):  # the sheet has the archived one before the live one, or after it
        duplicate = _terminal(base, f"ДУБЛЬ-{'7' if place == 'а' else '8'}", place=place, terCrimpHeight="22 AWG: 0,50 - 0,60", awgFrom="24", awgTo="18")
        config = _crimp_config(duplicate.fields["terArticle"])
        assert crimp() == ("0,50 - 0,60", [])
        _settle(base)
        _set(base, duplicate.id, True)
        assert _pending(base) == [] and crimp() == ("0,50 - 0,60", [])  # its own article still finds it
        assert edited(own, duplicate.fields["terArticle"]) == ["reference"] and crimp() == ("1,00 - 1,10", [])
        _settle(base)
        with pytest.raises(ReferenceValidationError, match="(?s)В архив нельзя: у строки в архиве «ДУБЛЬ-.» тот же артикул.* проверка выданных ЭТК запросится"):
            _set(base, stays.id, True)
        assert _pending(base) == [] and crimp() == ("1,00 - 1,10", [])
        own = ""
        assert edited(duplicate.fields["terArticle"], own) == ["reference"] and crimp() == ("0,50 - 0,60", [])


def test_archiving_a_terminal_changes_nothing_the_build_reads(base):
    """The stamp of the bases is what it was, so no card is due for a check; only an archived row beside a live one of its part is in it."""
    record = _terminal(base, "ALONE-1", terCrimpHeight="22 AWG: 0,50", awgFrom="24", awgTo="18")
    _terminal(base, "X-1")
    short = _terminal(base, "X1")  # two characters: the lookup asks for no such key, so «X-1» is no other spelling of it
    refs = lambda: load_refs(lambda: SqlAlchemyReferencesUnitOfWork(base))  # noqa: E731
    before = refs()
    for row in (record, short):
        _set(base, row.id, True)
        assert refs().stamp == before.stamp and refs().archived_terminals == ()
    _terminal(base, DUPLICATE, archived="дубль")
    after = refs()
    assert [after.terminal_rows[place]["terArticle"] for place in after.archived_terminals] == [DUPLICATE]
