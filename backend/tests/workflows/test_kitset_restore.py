"""«Вернуть КБ к прежней карточке»: the КБ the partner's feed renamed and emptied (28.12.2026) get back the name and the rows
of a database dump. Invented numbers and names, shaped like the case."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from decimal import Decimal
import json
import threading
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

import app.main  # noqa: F401 — the whole schema
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.kitset_infrastructure import _component_json
from app.modules.techcards.kitsets import KitComponent, KitsetValidationError, KitsetVersionConflict
from app.shared.persistence import create_schema
from app.workflows import kitset_restore as restore
from app.workflows import partner_projects as pp
from app.workflows.goods_item_correction_cli import Usage
from app.workflows.kb_history import KbHistory
from app.workflows.project_kitset import issue_from_kitset
from tests.workflows.test_partner_kb_history import BY, PROJECT, _case, _case_feed, _reserve, _sb, postgres  # noqa: F401
from tests.workflows.test_partner_projects import LATER, NOW, _events, _issue, _reconcile, _state, sessions  # noqa: F401

D = Decimal
WHEN = datetime(2026, 12, 28, 15, 0)
COLUMNS = ("project", "project_key", "version", "customer", "calc_source", "assemblies", "created_at", "updated_at",
           "updated_by", "folder_url")
DAMAGED = ["КБ2", "КБ3", "КБ4", "КБ5"]


def _dump(*kitsets) -> str:
    """The text `pg_dump --data-only -t techcard_kitsets` writes."""
    def cell(value):
        return r"\N" if value is None else str(value).replace("\\", "\\\\").replace("\t", r"\t").replace("\n", r"\n")

    rows = ["\t".join(map(cell, (
        item.project, item.project, item.version, item.customer, item.calc_source, json.dumps([{
            "index": kb.index, "name": kb.name, "run": str(kb.run), "components": [_component_json(row) for row in kb.components],
            **({} if kb.calc_ops is None else {"calc_ops": list(kb.calc_ops)}),
        } for kb in item.assemblies]), "2026-11-24 12:25:38.078233+03", "2026-12-11 23:49:20.427478+03", item.updated_by, None,
    ))) for item in kitsets]
    return "\n".join(["-- PostgreSQL database dump", "", "SET client_encoding = 'UTF8';",
                      f"COPY public.techcard_kitsets ({', '.join(COLUMNS)}) FROM stdin;", *rows, r"\.", "", "-- done"])


@pytest.fixture()
def on_disk(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{(tmp_path / 'erp.db').as_posix()}")
    create_schema(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    engine.dispose()


def _damage(sessions, monkeypatch):
    """The first contact and the next version as they went before the guard: no КБ is known to have a history."""
    _case(sessions)
    before = _state(sessions)[0][PROJECT]
    with monkeypatch.context() as patched:
        patched.setattr(pp, "kb_history", lambda session, project, kitset=None: KbHistory({}))
        _reconcile(sessions, _case_feed("v1"), pp.Mode.FULL)
        _reconcile(sessions, _case_feed("v2"), pp.Mode.FULL, now=LATER)
    after = _state(sessions)[0][PROJECT]
    assert after.assembly("КБ2").name == _sb("205") and not any(row.per_unit for row in after.assembly("КБ5").components)
    return before, after


def _restore(sessions, snapshot, indexes=DAMAGED, **options):
    return restore.restore_kbs(
        snapshot, indexes, BY, WHEN, lambda: SqlAlchemyTechcardsUnitOfWork(sessions),
        lambda: SqlAlchemyFulfillmentUnitOfWork(sessions), **options)


def _rows(kitset, index):
    return [(row.article, row.per_unit, row.tolling) for row in kitset.assembly(index).components]


def test_a_check_shows_every_kb_and_writes_nothing(sessions, monkeypatch):
    before, damaged = _damage(sessions, monkeypatch)
    _issue(sessions, PROJECT, "КБ2")
    state = _state(sessions)
    snapshot = restore.read_snapshot(_dump(replace(before, project="1К.1"), before), PROJECT)
    result = _restore(sessions, snapshot)
    text = restore.format_result(result)
    assert _state(sessions) == state and not result.applied and _events(sessions, restore.EVENT) == []
    assert f"КБ2: «{_sb('205')}» → «{_sb('206')}», строк с количеством 1 → 2" in text
    assert "    B1: 0 → 1\n    B2: 0 → 1\n    Z1: 1 → нет\n" in text
    assert "КБ5: строк с количеством 0 → 2" in text
    assert "КБ2" in text and "ERP партнёра эту КБ больше не изменит: ЭТК выдана" in text
    assert text.count("ИСТОРИИ НЕТ") == 3
    assert "Проверка: ничего не записано" in text and "--expected-version 3" in text


def test_apply_returns_the_kbs_and_nothing_else_and_is_journaled(sessions, monkeypatch):
    before, damaged = _damage(sessions, monkeypatch)
    _issue(sessions, PROJECT, "КБ2")
    result = _restore(sessions, before, apply=True, expected_version=3, reason="сверка по индексу")
    kitsets, links, _ = _state(sessions)
    ours = kitsets[PROJECT]
    assert result.applied and result.reserve_error == "" and ours.version == 4 and ours.updated_by == BY.name
    for index in DAMAGED:
        assert (ours.assembly(index).name, _rows(ours, index)) == (before.assembly(index).name, _rows(before, index))
    assert ours.assembly("КБ1") == damaged.assembly("КБ1")
    assert ours.calc_source == before.calc_source  # the cut lengths of КБ that never read them are behind the calculation
    [event] = _events(sessions, restore.EVENT)
    assert event["kbs"] == "КБ2, КБ3, КБ4, КБ5" and event["reason"] == "сверка по индексу" and event["version"] == "3 → 4"
    with SqlAlchemyProductionUnitOfWork(sessions) as uow:
        notes = [item.text for item in uow.plan_events.of_project(PROJECT) if item.field == restore.JOURNAL_FIELD]
    assert len(notes) == 4 and "КБ2: название и состав возвращены к карточке" in " ".join(notes)

    # The version that did the damage is not applied again, and the partner's next one leaves КБ2 alone.
    assert links[PROJECT].last_applied_version == "v2"
    _reconcile(sessions, _case_feed("v2"), pp.Mode.FULL, now=WHEN)
    assert _state(sessions)[0][PROJECT] == ours
    _reconcile(sessions, _case_feed("v3"), pp.Mode.FULL, now=WHEN)
    assert _state(sessions)[0][PROJECT].assembly("КБ2") == ours.assembly("КБ2")

    # A repeat has nothing to write.
    again = _restore(sessions, before, ["КБ2"], apply=True, expected_version=_state(sessions)[0][PROJECT].version, reason="ещё раз")
    assert not again.applied and "уже как в снимке" in restore.format_result(again)
    assert len(_events(sessions, restore.EVENT)) == 1


def test_a_dump_taken_before_the_write_undoes_it(sessions, monkeypatch):
    before, damaged = _damage(sessions, monkeypatch)
    undo = restore.read_snapshot(_dump(damaged), PROJECT)
    _restore(sessions, before, apply=True, expected_version=3, reason="раз")
    _restore(sessions, undo, apply=True, expected_version=4, reason="назад")
    ours = _state(sessions)[0][PROJECT]
    assert [(kb.name, _rows(ours, kb.index)) for kb in ours.assemblies] == [
        (kb.name, _rows(damaged, kb.index)) for kb in damaged.assemblies]


def test_kit_requests_are_shown_and_never_written_and_reserves_follow_the_card(sessions, monkeypatch):
    before, _ = _damage(sessions, monkeypatch)
    stock = lambda: SqlAlchemyFulfillmentUnitOfWork(sessions)  # noqa: E731
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:  # КБ2 was sent before the feed damaged it
        sent = replace(uow.kitsets.get(PROJECT), assemblies=before.assemblies, version=4)
        damaged = uow.kitsets.get(PROJECT)
        uow.kitsets.save(sent)
        uow.commit()
    issue_from_kitset(sent, datetime(2026, 12, 30).date(), BY, NOW, stock, indexes=["КБ2"])
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        uow.kitsets.save(replace(damaged, version=5))
        uow.commit()
    _reserve(sessions, kb="КБ3")  # a person picks a ГРН in a row of the damaged КБ3: B1, not in the file
    with stock() as uow:
        requests, held = uow.fulfillment.for_project(PROJECT), uow.kit_reserves.for_project(PROJECT)
    assert [item.article for item in held if item.active] == ["B1"]

    result = _restore(sessions, before, apply=True, expected_version=6, reason="сверка")
    text = restore.format_result(result)
    number = requests[0].number
    assert f"заявка {number} · основная · Новая · строк 2, ждут 2 · расходится с составом, карточка предлагает пересчёт → " \
           "пересчёт не предлагается" in text
    assert "резерв B1" in text and "резерв снимется" in text and "СНИМЕТСЯ" in text
    plans = {plan.index: plan.history for plan in result.plans}
    assert plans["КБ2"] == "есть заявка на комплектацию" and plans["КБ3"] == ""  # the released reserve keeps nothing
    with stock() as uow:
        assert uow.fulfillment.for_project(PROJECT) == requests  # lines, quantities, version: untouched
        assert not [item for item in uow.kit_reserves.for_project(PROJECT) if item.active]


def test_what_people_added_since_stays_and_the_run_is_only_named(sessions, monkeypatch):
    before, _ = _damage(sessions, monkeypatch)
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        card = uow.kitsets.get(PROJECT)
        card = card.with_component("КБ5", KitComponent("РУЧН", "Соед", per_unit=D(3)), who="Технолог", now=NOW)
        card = card.with_run("КБ5", 70, who="Технолог", now=NOW)
        kb = card.assembly("КБ5")
        card = replace(card, assemblies=tuple(
            replace(kb, components=tuple(replace(row, name="Имя с сайта") if row.article == "E1" else row for row in kb.components))
            if item is kb else item for item in card.assemblies))
        uow.kitsets.save(card)
        uow.commit()
    result = _restore(sessions, before, ["КБ5"], apply=True, expected_version=card.version, reason="сверка")
    ours = _state(sessions)[0][PROJECT].assembly("КБ5")
    assert [(row.article, row.per_unit, row.name) for row in ours.components] == [
        ("E1", 1, "Имя с сайта"), ("E2", 1, ""), ("РУЧН", 3, "")]
    assert (ours.run, ours.run_manual) == (D(70), True)
    assert "ТИРАЖ не меняем: сейчас 70, в снимке 60" in restore.format_result(result)


def test_refusals_write_nothing(sessions, monkeypatch):
    before, _ = _damage(sessions, monkeypatch)
    state = _state(sessions)
    with pytest.raises(KitsetVersionConflict, match="версия 3, а проверяли 2"):
        _restore(sessions, before, apply=True, expected_version=2, reason="р")
    with pytest.raises(KitsetValidationError, match="причину"):
        _restore(sessions, before, apply=True, expected_version=3, reason="  ")
    with pytest.raises(KitsetValidationError, match="версию"):
        _restore(sessions, before, apply=True, reason="р")
    with pytest.raises(KitsetValidationError, match="Нет КБ: КБ9 \\(в карточке\\), КБ9 \\(в снимке\\)"):
        _restore(sessions, before, ["КБ2", "КБ9"], apply=True, expected_version=3, reason="р")
    with pytest.raises(KitsetValidationError, match="КБ1 \\(в снимке\\)"):
        _restore(sessions, replace(before, assemblies=before.assemblies[1:]), ["КБ1"])
    assert _state(sessions) == state and _events(sessions, restore.EVENT) == []


def test_a_file_that_is_no_whole_dump_is_refused(sessions):
    _case(sessions)
    card = _state(sessions)[0][PROJECT]
    text = _dump(card)
    read = restore.read_snapshot(text.replace("\n", "\r\n"), "777к.2")
    assert [(kb.index, kb.name, kb.components, kb.calc_ops) for kb in read.assemblies] == [
        (kb.index, kb.name, kb.components, kb.calc_ops) for kb in card.assemblies]
    assert read.updated_at.isoformat() == "2026-12-11T23:49:20.427478+03:00"
    for broken, words in ((text.split("\n\\.")[0], "нет конца"), ("\n".join(text.split("\n")[4:]), "нет блока"),
                          (text.replace(f"\t{card.version}\t", "\t", 1), "не то число столбцов"), (_dump(card, card), "не один раз")):
        with pytest.raises(Usage, match=words):
            restore.read_snapshot(broken, PROJECT)
    with pytest.raises(Usage, match="в снимке нет"):
        restore.read_snapshot(text, "999К.1")


def test_the_command_line_checks_then_writes(tmp_path, on_disk, monkeypatch, capsys):
    sessions = on_disk
    before, _ = _damage(sessions, monkeypatch)
    path = tmp_path / "kitsets.copy"
    path.write_text(_dump(before), encoding="utf-8")
    with sessions() as session:
        session.add(IdentityUserRow(id=uuid4(), email="tech@example.test", login="tech", name="Технолог Т.", department="Цех", role="technologist",
                                    active=True))
        session.commit()
    monkeypatch.setenv("ERP_DATABASE_URL", f"sqlite+pysqlite:///{(tmp_path / 'erp.db').as_posix()}")
    base = ["--project", PROJECT, "--kb", "КБ2", "--kb", "КБ5", "--snapshot", str(path)]
    state = _state(sessions)
    assert restore.main(base) == 0 and "Проверка: ничего не записано" in capsys.readouterr().out
    assert restore.main([*base, "--apply"]) == 2 and restore.main([*base[:-1], str(tmp_path / "нет")]) == 2
    assert restore.main([*base, "--apply", "--expected-version", "2", "--actor", "tech", "--reason", "сверка"]) == 1
    assert "ОТКАЗ" in capsys.readouterr().err and _state(sessions) == state
    assert restore.main([*base, "--apply", "--expected-version", "3", "--actor", "кто-то", "--reason", "сверка"]) == 2
    assert restore.main([*base, "--apply", "--expected-version", "3", "--actor", "tech", "--reason", "сверка"]) == 0
    assert "Записано: КБ — 2, карточка версии 4" in capsys.readouterr().out
    ours = _state(sessions)[0][PROJECT]
    assert ours.assembly("КБ2").name == _sb("206") and ours.assembly("КБ3").name == _sb("206") and ours.updated_by == "Технолог Т."


def test_a_card_being_saved_meanwhile_is_not_written_over(postgres, monkeypatch):  # noqa: F811
    """PostgreSQL: a technologist's save holds the project lock; the command waits for it and then refuses by the version."""
    before, _ = _damage(postgres, monkeypatch)
    failed = []

    def command():
        try:
            _restore(postgres, before, apply=True, expected_version=3, reason="сверка")
        except BaseException as error:  # noqa: BLE001
            failed.append(error)

    thread = threading.Thread(target=command)
    with SqlAlchemyTechcardsUnitOfWork(postgres) as uow:
        uow.kitsets.save(uow.kitsets.get(PROJECT).with_run("КБ1", 70, who="Технолог", now=NOW), expected_version=3)
        uow.session.flush()
        thread.start()
        thread.join(3)
        assert thread.is_alive()
        uow.commit()
    thread.join(30)
    assert [type(error) for error in failed] == [KitsetVersionConflict]
    ours = _state(postgres)[0][PROJECT]
    assert (ours.version, ours.updated_by, ours.assembly("КБ2").name) == (4, "Технолог", _sb("205"))
    result = _restore(postgres, before, apply=True, expected_version=4, reason="сверка")
    assert result.applied and _state(postgres)[0][PROJECT].assembly("КБ1").run == 70
