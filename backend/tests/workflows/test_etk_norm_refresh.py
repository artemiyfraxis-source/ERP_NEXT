"""Time norms of the operations reference (БД.ОП) reach issued ETKs (walkthrough 21.12.2026, TC-03; coordinator: yes):
a changed norm gives ONE new revision per card whose norm came from the reference, the change list says in Russian what
changed, who and when; a time the technologist typed, an archived operation and a card without the form snapshot keep
their stored times; the pass is off until `ETK_NORM_REFRESH=1` and can be run alone (`--only-reason norms`)."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from uuid import uuid4

import pytest

from app.modules.references.application import EditRecordCommand, FieldEdit, edit_record
from app.modules.references.domain import ReferenceEntry, ReferenceKind, TechOperationTab, archive_key
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
from app.modules.techcards import etk_derive
from app.shared.identity import Actor
from app.workflows import etk_refresh
from app.workflows.etk_refresh import run_refresh
from app.workflows.techcard_build import NORM_FIELDS, generator_number
from tests.references.test_load_mirror import sessions  # noqa: F401  (fixture)
from tests.workflows.test_etk_refresh import T0, CONFIG, _derive, _revisions, _row, _set_depth, _store, base  # noqa: F401

T2 = datetime(2026, 12, 21, 10, 0)
T3 = datetime(2026, 12, 21, 11, 0)
CODE = "SDR_COAX_pin"  # «Пайка»: the generator's coaxPinA and coaxPinB, 120 s setup and 25 s per piece in the mirror
PREP_COLUMN = "Время подготовки, сек"
OP_COLUMN = "Время Операции"
TECHNOLOGIST = "Иванов И."


def _norm_row(sessions, code=CODE):
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        rows = [row for row in uow.tech_operations.list(tab=TechOperationTab.OPERATION, query="", limit=100_000)
                if str(row.fields.get("opNumber") or "").strip() == code]
    return rows[0]


def _edit_norm(sessions, code=CODE, **values: str) -> None:
    """A БД.ОП edit as the screen makes it: the sheet columns, the actor, the journal event."""
    row = _norm_row(sessions, code)
    columns = {"tPrep": PREP_COLUMN, "tOp": OP_COLUMN}
    edits = tuple(FieldEdit(columns[name], str(row.fields.get(columns[name]) or ""), value) for name, value in values.items())
    edit_record(EditRecordCommand(
        record_id=row.id, edits=edits, actor=Actor(id=uuid4(), name=TECHNOLOGIST, department="Технологи"), now=T2,
    ), SqlAlchemyReferencesUnitOfWork(sessions))


def _config(times=None, *, snapshot=True):
    config = deepcopy(CONFIG)
    if not snapshot:
        config.pop("gen_state", None)
    elif times is not None:
        config["gen_state"]["S"]["times"] = times
    return config


def _issued(sessions, config) -> None:
    _store(sessions, _derive(sessions, config=config), inputs=config)
    settled = run_refresh(sessions, now=T2, everything=True, norms=True)
    # Reference norms equal to the stored ones: nothing to issue, with the norm pass on as without it.
    assert settled.count("revised", "refreshed") == 0, settled.text()


def _setup_seconds(document) -> list[str]:
    return [op["times"]["setup_seconds"] for op in document["operations"] if op["code"] == CODE]


def test_a_changed_norm_issues_one_revision_that_says_what_who_and_when(base):
    _issued(base, _config())
    _edit_norm(base, tPrep="150", tOp="30,00")

    report = run_refresh(base, now=T3, everything=True, norms=True)

    assert report.count("revised") == 1, report.text()
    revisions = _revisions(base)
    assert [item.revision for item in revisions] == [1, 2]
    new = revisions[1]
    assert new.reason.startswith("обновлено по справочнику операций: нормы времени (21.12.2026)"), new.reason
    assert _setup_seconds(new.document) == ["150", "150"]
    norms = [item for item in new.diff["changes"] if etk_derive.is_norm_change(item)]
    why = f"изменена в справочнике операций 21.12.2026, {TECHNOLOGIST}"
    assert {(item["old"], item["new"]) for item in norms} == {
        ("подготовка 2 мин", f"подготовка 2 мин 30 с — {why}"),
        ("на шт. 25 с", f"на шт. 30 с — {why}"),
    }
    assert len(norms) == 4  # both soldered ends, setup and per piece each
    for item in new.diff["changes"]:
        shown = " ".join((item["label"], item["field"], item["old"], item["new"]))
        assert item["label"].startswith("Операция ") and CODE not in shown and "{" not in shown, item
        assert "tPrep" not in shown and "tOp" not in shown and "setup_seconds" not in shown, item
    labels = {item["label"] for item in norms}
    assert all("«Пайка" in label for label in labels), labels
    # One batch — one revision; a rerun has nothing left.
    again = run_refresh(base, now=T3, everything=True, norms=True)
    assert again.count("revised", "refreshed") == 0, again.text()
    assert _row(base).revision == 2


def test_the_norm_pass_is_off_until_the_flag_and_by_skip(base, monkeypatch):
    _issued(base, _config())
    _edit_norm(base, tPrep="150")
    monkeypatch.delenv(etk_refresh.NORMS_FLAG, raising=False)

    off = run_refresh(base, now=T3, dry_run=True, everything=True)
    skipped = run_refresh(base, now=T3, dry_run=True, everything=True, norms=False)
    monkeypatch.setenv(etk_refresh.NORMS_FLAG, "1")
    on = run_refresh(base, now=T3, dry_run=True, everything=True)

    assert off.count("revised") == 0 and skipped.count("revised") == 0, off.text()
    assert "Нормы времени из справочника операций не сверялись" in off.text()
    assert on.count("revised") == 1, on.text()
    assert _row(base).revision == 1  # dry runs wrote nothing


def test_a_time_typed_by_the_technologist_stays(base):
    pin_a = next(op for op in CONFIG["ops"] if op["opKey"] == "coaxPinA")
    own = {"coaxPinA": {"tmpl": pin_a["templateId"], "tPrep": "120", "tOp": "25.00", "tMachine": "3.00", "fp": "[\"Пайка\"]"}}
    _issued(base, _config(own))
    _edit_norm(base, tPrep="150")

    report = run_refresh(base, now=T3, everything=True, norms=True)

    assert report.count("revised") == 1, report.text()
    document = _revisions(base)[1].document
    by_key = {op.get("opKey"): op["times"]["setup_seconds"] for op in document["operations"] if op["code"] == CODE}
    assert by_key == {"coaxPinA": "120", "coaxPinB": "150"}, by_key
    norms = [item for item in _revisions(base)[1].diff["changes"] if etk_derive.is_norm_change(item)]
    assert len(norms) == 1


def test_an_entry_under_another_card_is_not_the_technologists(base):
    """The form takes an entry only under the same card (`opRow`): another card's entry gives the reference norm."""
    _issued(base, _config({"coaxPinA": {"tmpl": "другая-карточка", "tPrep": "999", "tOp": "1", "tMachine": "1"}}))
    _edit_norm(base, tPrep="150")

    assert run_refresh(base, now=T3, everything=True, norms=True).count("revised") == 1
    assert _setup_seconds(_revisions(base)[1].document) == ["150", "150"]


def test_an_archived_operation_keeps_its_stored_time(base):
    _issued(base, _config())
    _edit_norm(base, tPrep="150")
    with SqlAlchemyReferencesUnitOfWork(base) as uow:
        uow.references.add(ReferenceEntry(uuid4(), ReferenceKind.OPERATION_ARCHIVE, CODE, archive_key(CODE), "слита", 0))
        uow.commit()

    report = run_refresh(base, now=T3, everything=True, norms=True)

    assert report.count("revised") == 0, report.text()


def test_a_card_without_the_form_snapshot_is_not_checked_and_counted(base):
    _issued(base, _config(snapshot=False))
    _edit_norm(base, tPrep="150")

    report = run_refresh(base, now=T3, dry_run=True, everything=True, norms=True)

    assert report.count("revised") == 0 and report.unchecked_norms == 1, report.text()
    assert "не сверялись" in report.text() and "— 1" in report.text()


def test_only_norms_leaves_other_changes_and_the_queue_alone(base):
    _issued(base, _config())
    _set_depth(base, "0,9")  # another reference change: not the norm pass's business

    alone = run_refresh(base, now=T3, only_norms=True)
    assert alone.count("revised") == 0, alone.text()
    assert _row(base).revision == 1

    _edit_norm(base, tPrep="150")
    dry = run_refresh(base, now=T3, dry_run=True, only_norms=True)
    text = dry.text()
    assert dry.count("revised") == 1, text
    assert "было подготовка 2 мин → стало подготовка 2 мин 30 с — изменена в справочнике операций 21.12.2026" in text
    assert "По проектам (ревизий): 228К.20 — 1" in text and "Итого: ревизий 1," in text
    assert "Нормы времени из справочника операций: меняются в 1 картах" in text

    report = run_refresh(base, now=T3, only_norms=True)
    assert report.count("revised") == 1, report.text()
    revision = _revisions(base)[1]
    # The card's other pending change goes into the same revision — a document cannot be issued half-refreshed.
    assert "Заглубление контакта" in {item["field"] for item in revision.diff["changes"]}
    assert revision.reason.startswith("обновлено по справочнику операций: нормы времени (21.12.2026); также: ")


def test_the_command_line_switches(monkeypatch):
    calls = []
    monkeypatch.setenv("ERP_DATABASE_URL", "sqlite+pysqlite:///:memory:")
    monkeypatch.setattr(etk_refresh, "run_refresh", lambda sessions, **kwargs: calls.append(kwargs) or etk_refresh.Report(True))
    assert etk_refresh.main(["--all", "--dry-run", "--only-reason", "norms"]) == 0
    assert etk_refresh.main(["--all", "--dry-run", "--skip-reason", "norms"]) == 0
    assert etk_refresh.main(["--all", "--dry-run"]) == 0
    assert [(call["norms"], call["only_norms"]) for call in calls] == [(None, True), (False, False), (None, False)]
    with pytest.raises(SystemExit):
        etk_refresh.main(["--only-reason", "norms", "--skip-reason", "norms"])


def test_merged_codes_are_not_repointed(base):
    """An operation built under a code merged into another (PR #1523: SDR_GX12 → SDR_GX16) does not take the norm of the
    code it was merged into: only the norm of the same code flows."""
    config = _config()
    merged = _norm_row(base, "SDR_GX12").fields
    for op in config["ops"]:
        if op["opNum"] == CODE:  # built under the old code, its norms as stored
            op.update(opNum="SDR_GX12", **{name: generator_number(merged.get(name)) for name in NORM_FIELDS})
    _issued(base, config)
    _edit_norm(base, "SDR_GX16", tPrep="150")

    assert run_refresh(base, now=T3, everything=True, norms=True).count("revised") == 0



# ── Golden: a card refreshed today shows the numbers of a card built today by the real build path ──

import json  # noqa: E402
from pathlib import Path  # noqa: E402

from app.modules.techcards.etk_builder import build_etk  # noqa: E402
from app.modules.techcards.etk_derive import ACCEPTED_NORMS_KEY, NORM_UPDATES_KEY, derive  # noqa: E402
from app.modules.techcards.etk_live import stamp_templates  # noqa: E402
from app.workflows.techcard_build import load_refs, with_technology  # noqa: E402
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork  # noqa: E402
from tests.workflows.test_etk_refresh import CARDS  # noqa: E402

CONFIG_713 = json.loads((Path(__file__).resolve().parents[1] / "techcards" / "generator_713k4_config.json").read_text(
    encoding="utf-8"))
# The form's number format, pinned against `canonNumber_` by the frontend test of the same table.
NUMBERS = dict(json.loads((Path(__file__).resolve().parents[3] / "frontend" / "src" / "fixtures" / "opNormNumbers.json")
                          .read_text(encoding="utf-8"))["cases"])


def _form_number(raw: str) -> str:
    assert raw in NUMBERS, f"добавьте «{raw}» в opNormNumbers.json (общая таблица с тестом формы)"
    return NUMBERS[raw]


def _built_today(sessions, config):
    """The config as the generator form builds it now: every operation with a БД.ОП row takes the row's norms as the
    form writes them (the shared table), the first row of a code as the form's list gives it."""
    refs = load_refs(lambda: SqlAlchemyReferencesUnitOfWork(sessions))
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        first: dict[str, dict] = {}
        for row in uow.tech_operations.list(tab=TechOperationTab.OPERATION, query="", limit=5000):  # the form's request
            first.setdefault(str(row.fields.get("opNumber") or "").strip().lower(), row.fields)
    config = deepcopy(config)
    config.setdefault("gen_state", {"v": 1, "S": {"times": {}}})
    for op in config["ops"]:
        fields = first.get(str(op.get("opNum") or "").strip().lower())
        if fields is not None:
            op.update({name: _form_number(str(fields.get(name) or "")) for name in NORM_FIELDS})
    return config, refs


def _real_build(config, refs):
    """The generator's «Создать» path (api: `with_technology` → `build_etk` → `stamp_templates`), no norm pass."""
    return stamp_templates(build_etk(with_technology(config, refs=refs)[0], CARDS), CARDS)


def _derived(config, refs, norms):
    document, conflicts = derive(config, None, lambda item: with_technology(item, refs=refs, norms=norms)[0], CARDS,
                                 operation_library_commit="lib", technology_source=dict(refs.snapshot))
    assert conflicts == [] and document is not None
    return document


def _golden(base, source) -> set[str]:
    today, refs = _built_today(base, source)
    fresh = _real_build(today, refs)
    # Norms equal to the reference: the norm pass changes nothing at all.
    assert _derived(today, refs, norms=True)["operations"] == fresh["operations"]

    enriched_today = with_technology(today, refs=refs)[0]
    stale = deepcopy(today)
    changed: set[str] = set()
    for op, built in zip(stale["ops"], enriched_today["ops"]):
        if str(op.get("opNum") or "").strip() not in {row["key"] for row in refs.operation_norms}:
            continue  # no БД.ОП row of the code: the stored norm stays (not the pass's business)
        # «Погонная» operation: only the setup comes from the row (per piece and machine — from the nodes).
        for name in ("tPrep",) if built.get("linearTiming") else NORM_FIELDS:
            if str(op.get(name) or "").strip():
                op[name] = "1"  # an older norm, stored when the card was issued
                changed.add(name)
    refreshed = _derived(stale, refs, norms=True)
    assert refreshed["build_config"].pop(NORM_UPDATES_KEY)
    assert refreshed["operations"] == fresh["operations"]
    assert etk_derive.document_diff(fresh, refreshed) == []
    return changed


@pytest.mark.parametrize("source", [pytest.param(CONFIG_713, id="713К.4"), pytest.param(CONFIG, id="228К.20-коакс")])
def test_built_today_and_refreshed_today_agree(base, source):
    assert _golden(base, source)


def test_the_golden_covers_every_norm_field(base):
    assert _golden(base, CONFIG_713) | _golden(base, CONFIG) == {"tPrep", "tOp", "tMachine"}


# ── A norm pass is final: later runs without the pass never bring the stored norm back (review of #1536, blocker) ──

def _pass(sessions):
    _issued(sessions, _config())
    _edit_norm(sessions, tPrep="150", tOp="30,00")
    report = run_refresh(sessions, now=T3, everything=True, norms=True)
    assert report.count("revised") == 1, report.text()
    accepted = _row(sessions).inputs[ACCEPTED_NORMS_KEY]
    assert {(item["opKey"], item["field"], item["value"]) for item in accepted} == {
        ("coaxPinA", "tPrep", "150"), ("coaxPinB", "tPrep", "150"), ("coaxPinA", "tOp", "30.00"), ("coaxPinB", "tOp", "30.00")}


@pytest.mark.parametrize("later", [
    pytest.param({"norms": False}, id="без прохода норм"),
    pytest.param({"norms": None}, id="флаг снят"),
    pytest.param({"norms": True}, id="второй проход, справочник тот же"),
    pytest.param({"only_norms": True}, id="только нормы"),
])
def test_after_a_norm_pass_later_runs_issue_nothing(base, monkeypatch, later):
    monkeypatch.delenv(etk_refresh.NORMS_FLAG, raising=False)
    _pass(base)
    for _ in range(2):  # and once more: a run after the one after the pass
        report = run_refresh(base, now=T3, everything=True, **later)
        assert report.count("revised", "refreshed") == 0, report.text()
    assert _row(base).revision == 2
    assert _setup_seconds(_row(base).document) == ["150", "150"]


def test_flag_on_then_off_then_on_issues_nothing_more(base, monkeypatch):
    _pass(base)
    for flag in ("", "1", "", "1"):
        monkeypatch.setenv(etk_refresh.NORMS_FLAG, flag)
        assert run_refresh(base, now=T3, everything=True).count("revised", "refreshed") == 0
    assert _row(base).revision == 2


def test_a_second_change_of_the_norm_starts_from_the_issued_one(base):
    _pass(base)
    _edit_norm(base, tPrep="180")
    report = run_refresh(base, now=T3, everything=True, norms=True)
    assert report.count("revised") == 1, report.text()
    norms = [item for item in _revisions(base)[2].diff["changes"] if etk_derive.is_norm_change(item)]
    assert {item["old"] for item in norms} == {"подготовка 2 мин 30 с"}
    assert run_refresh(base, now=T3, everything=True, norms=False).count("revised") == 0


# ── The old decision rule while no norm is brought (review point 2) ──

def test_a_stored_header_from_an_older_builder_is_no_revision(base):
    """A stored document whose header seconds differ from a fresh build only there (an older builder) → nothing, with
    the norm pass off and on (no reference norm changed)."""
    document = _derive(base, config=_config())
    for op in document["operations"]:
        op["times"] = {**op["times"], "setup_seconds": "7", "machine_seconds": "7"}
    _store(base, document, inputs=_config())
    assert run_refresh(base, now=T2, everything=True, norms=False).count("revised", "refreshed") == 0
    assert run_refresh(base, now=T2, everything=True, norms=True).count("revised", "refreshed") == 0


# ── Duplicate codes: the first row as the form's list gives it (review point 3) ──

def test_a_duplicated_code_takes_the_first_row_of_the_forms_list(base):
    from uuid import uuid4 as new_id
    original = _norm_row(base)
    with SqlAlchemyReferencesUnitOfWork(base) as uow:
        uow.tech_operations.save(replace(original, id=new_id(), sort_key="я" + original.sort_key,
                                         fields={**original.fields, "tPrep": "999", PREP_COLUMN: "999"}, mirror_key=""))
        uow.commit()
    _issued(base, _config())  # the stored 120 is the first row's: the second row (999) is not the form's
    with SqlAlchemyReferencesUnitOfWork(base) as uow:
        listed = [row.fields["tPrep"] for row in uow.tech_operations.list(tab=TechOperationTab.OPERATION, query="",
                                                                          limit=5000) if row.fields.get("opNumber") == CODE]
    assert listed[0] == "120" and "999" in listed


# ── With the pass off nothing new is written (review 2 of #1536) ──

def test_the_pass_off_writes_nothing_on_a_card_stamped_before_it(base, monkeypatch):
    from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork as References
    monkeypatch.delenv(etk_refresh.NORMS_FLAG, raising=False)
    _store(base, _derive(base, config=_config()), inputs=_config())
    run_refresh(base, now=T2, everything=True)  # the stamp as this run computes it
    stamped = _row(base)
    # The formula before the norm pass: a Refs without the norm parts at all.
    main_refs = replace(load_refs(lambda: References(base)), operation_norms=(), archived_operations=())
    ours = load_refs(lambda: References(base))
    assert ours.stamp == main_refs.stamp
    # The stored stamp is the one main's formula gives: the next run with the pass off writes nothing at all.
    report = run_refresh(base, now=T3, everything=True)
    row = _row(base)
    assert report.count("revised", "refreshed") == 0
    assert (row.derived_hash, row.version) == (stamped.derived_hash, stamped.version)


# ── The norm cap of a run, the carry-over and one notice per run (review 2 of #1536) ──

def _cards(sessions, count):
    from app.modules.techcards.project_cards import ProjectTechcard as Card
    document = _derive(sessions, config=_config())
    for number in range(count):
        card = Card.create(project="228К.20", item_index=f"КБ{number + 1}", product_name="Коаксиальный кабель",
                           source_calculation="", deadline=None, now=T0.replace(minute=number)).rebuild(document, T0)
        card = replace(card.issue(T0), inputs=_config())
        with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
            uow.techcards.save(card)
            uow.commit()
    assert run_refresh(sessions, now=T2, everything=True, norms=True).count("revised", "refreshed") == 0


def _notices(sessions):
    from app.shared.persistence import OutboxMessageRow
    from sqlalchemy import select as query
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        rows = [row.payload for row in uow.session.scalars(query(OutboxMessageRow).where(
            OutboxMessageRow.topic == "notification.requested"))]
        uow.commit()
    return [row for row in rows if row.get("type") == "etk_norms"]


def test_the_norm_cap_carries_the_rest_over_oldest_first_with_one_notice_per_run(base):
    from sqlalchemy import select as query
    from app.modules.techcards.infrastructure import RefreshRequestRow
    _cards(base, 3)
    _edit_norm(base, tPrep="150")

    first = run_refresh(base, now=T3, norms=True, norm_cap=2)
    assert (first.count("revised"), first.count("deferred")) == (2, 1), first.text()
    assert [item.label for item in first.cards if item.status == "deferred"] == ["228К.20 КБ3"]  # the newest waits
    assert "Ждут следующего запуска (не больше 2 ревизий по нормам за запуск): 1" in first.text()
    with SqlAlchemyTechcardsUnitOfWork(base) as uow:
        assert uow.session.scalars(query(RefreshRequestRow).where(RefreshRequestRow.processed_at.is_(None))).first()
        uow.commit()
    (notice,) = _notices(base)
    assert notice["recipient_audiences"] == "technologist"
    assert "Ревизий выпущено: 2; ждут следующего запуска: 1." in notice["body"]
    assert "подготовка 2 мин → подготовка 2 мин 30 с" in notice["body"] and "карт: 3" in notice["body"]

    second = run_refresh(base, now=T3.replace(minute=5), norms=True, norm_cap=2)
    assert (second.count("revised"), second.count("deferred")) == (1, 0), second.text()
    assert len(_notices(base)) == 2  # one per run
    third = run_refresh(base, now=T3.replace(minute=10), norms=True, norm_cap=2)
    assert third.count("revised", "deferred") == 0 and len(_notices(base)) == 2  # nothing done — no notice
