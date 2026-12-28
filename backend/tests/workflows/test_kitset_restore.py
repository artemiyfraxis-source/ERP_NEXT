"""«Вернуть КБ к прежней карточке»: the КБ the partner's feed renamed and emptied (28.12.2026) get back the name and the rows
of a database dump. Invented numbers and names, shaped like the case."""

from __future__ import annotations

from dataclasses import fields, replace
from datetime import datetime
from decimal import Decimal
import json
import threading
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, update
from sqlalchemy.orm import Session, sessionmaker

import app.main  # noqa: F401 — the whole schema
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.shipping.infrastructure import FinishedGoodRow
from app.modules.warehouse.domain import StockLot, WarehouseValidationError
from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.kitset_infrastructure import _component_json
from app.modules.techcards.kitsets import KitComponent, KitsetValidationError, KitsetVersionConflict
from app.modules.techcards.partner_feed import PartnerMerge
from app.shared.persistence import create_schema
from app.workflows import kitset_restore as restore
from app.workflows import partner_projects as pp
from app.workflows.goods_item_correction_cli import Usage
from app.workflows.kb_history import KbHistory
from app.workflows.project_kitset import issue_from_kitset
from tests.workflows.fixtures import partner_merge_as_main as as_main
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


def _by_index(project, current, *, who, now, first_contact=False, protected=None):
    """The merge of that day: the partner's list over ours by the КБ index."""
    merge = as_main.write_from_partner(project, current, who=who, now=now, first_contact=first_contact)
    return PartnerMerge(merge.kitset, merge.changes)


def _damage(sessions, monkeypatch, prepare=lambda sessions: None):
    """The first contact and the next version as they went before the guard: no КБ is known to have a history."""
    _case(sessions)
    prepare(sessions)
    before = _state(sessions)[0][PROJECT]
    with monkeypatch.context() as patched:
        patched.setattr(pp, "kb_history", lambda session, project, kitset=None: KbHistory({}))
        patched.setattr(pp, "write_from_partner", _by_index)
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
    assert ("    B1: на 1 шт 0 → 1; на 1 шт у партнёра 0 → —\n    B2: на 1 шт 0 → 1; на 1 шт у партнёра 0 → —\n"
            "    ПРОВЕРЬТЕ ГЛАЗАМИ — строка есть только с одной стороны:\n      Z1: на 1 шт 1 · Соед · Имя Z1 → нет\n") in text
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
    assert result.applied and result.reserve_errors == () and ours.version == 4 and ours.updated_by == BY.name
    for index in DAMAGED:
        assert (ours.assembly(index).name, _rows(ours, index)) == (before.assembly(index).name, _rows(before, index))
    assert ours.assembly("КБ1") == damaged.assembly("КБ1")
    assert ours.calc_source == before.calc_source  # the cut lengths of КБ that never read them are behind the calculation
    [event] = _events(sessions, restore.EVENT)
    assert event["rows"]["КБ2"] == ["B1: на 1 шт 0 → 1; на 1 шт у партнёра 0 → —", "B2: на 1 шт 0 → 1; на 1 шт у партнёра 0 → —",
                                     "Z1: на 1 шт 1 · Соед · Имя Z1 → нет"]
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
    assert not again.changed and "уже как в снимке" in restore.format_result(again)
    assert len(_events(sessions, restore.EVENT)) == 1


def test_a_dump_taken_before_the_write_undoes_it(sessions, monkeypatch):
    before, damaged = _damage(sessions, monkeypatch)
    undo = restore.read_snapshot(_dump(damaged), PROJECT)
    _restore(sessions, before, apply=True, expected_version=3, reason="раз")
    _restore(sessions, undo, apply=True, expected_version=4, reason="назад")
    ours = _state(sessions)[0][PROJECT]
    assert [(kb.name, _rows(ours, kb.index)) for kb in ours.assemblies] == [
        (kb.name, _rows(damaged, kb.index)) for kb in damaged.assemblies]


def test_kit_requests_are_shown_and_never_written_and_a_reserve_goes_only_with_consent(sessions, monkeypatch):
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

    state = _state(sessions)
    check = restore.format_result(_restore(sessions, before))
    grn = next(item.grn for item in held if item.active)
    assert f"    резерв B1 · {grn} · 60 → 0 — ВЕРНЁТСЯ НА СКЛАД" in check and "--release-reserves (на склад вернётся" in check
    with pytest.raises(KitsetValidationError, match="--release-reserves") as refused:
        _restore(sessions, before, apply=True, expected_version=6, reason="сверка")
    assert f"КБ3: резерв B1 {grn}: 60 → 0; КБ3: ГРН {grn} уйдёт со строкой B1" in str(refused.value)
    assert _state(sessions) == state
    with stock() as uow:
        assert uow.kit_reserves.for_project(PROJECT) == held  # neither the check nor the refusal touched it

    result = _restore(sessions, before, apply=True, expected_version=6, reason="сверка", release_reserves=True)
    text = restore.format_result(result)
    number = requests[0].number
    assert f"заявка {number} · основная · Новая · строк 2, ждут 2 · расходится с составом, карточка предлагает пересчёт → " \
           "пересчёт не предлагается" in text
    assert f"B1: на 1 шт 1 · Соед · Имя B1 · ГРН {grn} СНИМЕТСЯ → нет" in text and result.reserve_errors == ()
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


def _with_reserve(sessions):
    _reserve(sessions, kb="КБ2")


def _lot(sessions):
    with SqlAlchemyFulfillmentUnitOfWork(sessions) as uow:
        return next(item for item in uow.warehouse.list(limit=10) if item.article == "B1")


def _accepted(sessions, kb, quantity):
    with sessions() as session:
        session.execute(update(FinishedGoodRow).where(FinishedGoodRow.item_index == kb).values(accepted=D(quantity)))
        session.commit()


def _take(sessions, quantity):
    """Somebody else has taken this much of the lot meanwhile."""
    with SqlAlchemyFulfillmentUnitOfWork(sessions) as uow:
        lot = uow.warehouse.get(_lot(sessions).id)
        uow.warehouse.add(lot.reserve(quantity))
        uow.commit()


@pytest.mark.parametrize("taken, words, reserved", [
    (0, "Резерв ГРН взят снова: {grn} (60 шт).", 60),
    (99960, "Резерв ГРН взят снова: {grn} (40 шт). Резерв взят не весь: «B1» — не хватает 20 шт.", 40),
    (100000, "Резерв не взят: «B1» — в {grn} свободного нет.", 0),
])
def test_a_reserve_the_feed_gave_back_is_taken_again(sessions, monkeypatch, taken, words, reserved):
    before, _ = _damage(sessions, monkeypatch, _with_reserve)
    lot = _lot(sessions)
    assert lot.reserved == 0  # released by the poll that emptied the row; the ГРН stayed in it
    if taken:
        _take(sessions, D(taken))
    said = words.format(grn=lot.grn)
    check = restore.format_result(_restore(sessions, before, ["КБ2"]))
    assert f"    ГРН без резерва: {said}" in check and _lot(sessions).reserved == taken
    result = _restore(sessions, before, ["КБ2"], apply=True, expected_version=4, reason="сверка")
    assert result.retaken == {"КБ2": said} and "Резервы названных КБ сверены" in restore.format_result(result)
    assert _lot(sessions).reserved == taken + reserved


@pytest.mark.parametrize("accepted, reserved, words", [
    (60, 0, "КБ изготовлена — резерв не берётся"),
    (75, 0, "КБ изготовлена — резерв не берётся"),
    (50, 60, "на склад ГП принято 50 из 60: резерв берётся на весь тираж"),
])
def test_a_kb_that_is_made_takes_no_reserve_again(sessions, monkeypatch, accepted, reserved, words):
    before, _ = _damage(sessions, monkeypatch, _with_reserve)
    _accepted(sessions, "КБ2", accepted)
    result = _restore(sessions, before, ["КБ2"], apply=True, expected_version=4, reason="сверка")
    text = restore.format_result(result)
    assert f"    {words}" in text and ("ГРН без резерва" in text) == bool(reserved)
    assert _lot(sessions).reserved == reserved and _state(sessions)[0][PROJECT].assembly("КБ2").name == _sb("206")


def test_a_made_kb_keeps_the_reserve_it_has(sessions, monkeypatch):
    before, _ = _damage(sessions, monkeypatch)
    _reserve(sessions, kb="КБ3")
    _accepted(sessions, "КБ3", 60)
    more = replace(before.assembly("КБ3"), components=(KitComponent("B1", "Соед", per_unit=D(5)),))
    twice = replace(before, assemblies=tuple(more if item.index == "КБ3" else item for item in before.assemblies))
    result = _restore(sessions, twice, ["КБ3"], apply=True, expected_version=4, reason="сверка")
    assert _lot(sessions).reserved == 60 and result.reserve_errors == () and "60 → 60" in restore.format_result(result)


def test_a_reserve_that_cannot_follow_refuses_the_write_and_names_the_row_and_the_lot(sessions, monkeypatch):
    before, _ = _damage(sessions, monkeypatch)
    _reserve(sessions, kb="КБ3")
    grn = _lot(sessions).grn

    def expired(self, **_when):  # now and on every repeat
        raise WarehouseValidationError("Срок годности партии истёк")

    monkeypatch.setattr(StockLot, "assert_issuable", expired)
    more = replace(before.assembly("КБ3"), components=(KitComponent("B1", "Соед", per_unit=D(5)),))
    twice = replace(before, assemblies=tuple(more if item.index == "КБ3" else item for item in before.assemblies))
    check = restore.format_result(_restore(sessions, twice, ["КБ3"]))
    assert "РЕЗЕРВЫ НЕ СОЙДУТСЯ: КБ3 · B1: Срок годности партии истёк (ГРН " + grn + ")" in check
    assert "--accept-unresolved-reserves (эти резервы" in check
    state = _state(sessions)
    with pytest.raises(KitsetValidationError, match=f"КБ3 · B1: .*ГРН {grn}.*--accept-unresolved-reserves"):
        _restore(sessions, twice, ["КБ3"], apply=True, expected_version=4, reason="сверка")
    assert _state(sessions) == state
    result = _restore(sessions, twice, ["КБ3"], apply=True, expected_version=4, reason="сверка", accept_unresolved=True)
    assert result.applied and result.reserve_errors and _state(sessions)[0][PROJECT].version == 5
    assert _lot(sessions).reserved == 60


def test_a_reserve_that_would_shrink_is_refused_too_and_other_kbs_are_not_touched(sessions, monkeypatch):
    before, _ = _damage(sessions, monkeypatch)
    _reserve(sessions, kb="КБ3")  # B1 at 1 per piece; the file has it at a half in КБ3, and nothing to say of КБ4
    _reserve(sessions, kb="КБ4")
    kb3 = replace(before.assembly("КБ3"), components=(KitComponent("B1", "Соед", per_unit=D("0.5")),))
    less = replace(before, assemblies=tuple(kb3 if item.index == "КБ3" else item for item in before.assemblies))
    with pytest.raises(KitsetValidationError, match="резерв B1 .*: 60 → 30"):
        _restore(sessions, less, ["КБ3"], apply=True, expected_version=5, reason="сверка")
    _restore(sessions, less, ["КБ3"], apply=True, expected_version=5, reason="сверка", release_reserves=True)
    with SqlAlchemyFulfillmentUnitOfWork(sessions) as uow:
        assert sorted((item.item_index, item.quantity) for item in uow.kit_reserves.for_project(PROJECT) if item.active) == [
            ("КБ3", 30), ("КБ4", 60)]


def test_a_repeat_brings_the_reserves_in_line_after_they_failed(sessions, monkeypatch):
    before, _ = _damage(sessions, monkeypatch, _with_reserve)
    with monkeypatch.context() as broken:
        real, calls = restore._settle, []

        def second_fails(*args):
            calls.append(1)
            if len(calls) == 2:  # the first is the trial under the lock
                raise RuntimeError("связь")
            return real(*args)

        broken.setattr(restore, "_settle", second_fails)
        result = _restore(sessions, before, ["КБ2"], apply=True, expected_version=4, reason="сверка")
    assert result.applied and result.reserve_errors == ("RuntimeError: связь",) and _lot(sessions).reserved == 0
    assert "РЕЗЕРВЫ НЕ СВЕРЕНЫ: RuntimeError: связь. Повторите команду с --expected-version 5" in restore.format_result(result)
    again = _restore(sessions, before, ["КБ2"], apply=True, expected_version=5, reason="сверка")
    assert again.applied and not again.changed and again.reserve_errors == () and _lot(sessions).reserved == 60
    assert _state(sessions)[0][PROJECT].version == 5 and len(_events(sessions, restore.EVENT)) == 1


def _with_card(sessions, change):
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        card = uow.kitsets.get(PROJECT)
        kb = card.assembly("КБ2")
        uow.kitsets.save(replace(card, version=card.version + 1, assemblies=tuple(
            change(kb) if item is kb else item for item in card.assemblies)))
        uow.commit()


def test_every_written_field_is_shown_and_a_persons_number_is_marked(sessions, monkeypatch):
    assert set(restore._FIELD_WORDS) == {item.name for item in fields(KitComponent)} - {"article"}
    before, _ = _damage(sessions, monkeypatch)

    def edited(kb):
        first, second, new = kb.components
        return replace(kb, calc_ops=({"op": "резка"},), components=(
            replace(first, scrap_pct=D(7), src_scrap=D(3), type="Провод", per_unit=D(2), src_per=D(0)),
            replace(second, per_unit=D(0), src_per=D(4)), new, KitComponent("РУЧН", "Соед", per_unit=D(1), manual=True)))

    _with_card(sessions, edited)
    result = _restore(sessions, before, ["КБ2"], apply=True, expected_version=4, reason="сверка")
    text = restore.format_result(result)
    assert ("B1: тип Провод → Соед; на 1 шт 2 → 1 (ВПИСАНО ЧЕЛОВЕКОМ); % брака 7 → 0 (ВПИСАНО ЧЕЛОВЕКОМ); на 1 шт у партнёра 0 → —; "
            "% брака у партнёра 3 → —") in text
    assert "B2: на 1 шт 0 → 1 (ВПИСАНО ЧЕЛОВЕКОМ)" in text  # a zero is typed as well as any number
    assert "НОМЕРА СТРОК СДВИНУТСЯ" in text and "РУЧН: kit-3 → kit-2" in text
    assert _state(sessions)[0][PROJECT].assembly("КБ2").calc_ops == ({"op": "резка"},)  # read since: not written over


def test_two_kbs_of_one_index_are_refused(sessions, monkeypatch):
    before, _ = _damage(sessions, monkeypatch)
    double = replace(before, assemblies=(*before.assemblies, before.assembly("КБ2")))
    with pytest.raises(KitsetValidationError, match="Индекс КБ стоит дважды: КБ2"):
        _restore(sessions, double, ["КБ2"])


def test_the_partners_own_number_goes_to_the_exclusion_list(sessions, monkeypatch):
    before, _ = _damage(sessions, monkeypatch)
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        uow.partner_projects.put(replace(uow.partner_projects.by_our_key(PROJECT), partner_number="778К.2"))
        uow.commit()
    assert "внесите в PARTNER_PROJECTS_EXCLUDE его номер проекта: 778К.2" in restore.format_result(_restore(sessions, before))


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
                          (text.replace(f"\t{card.version}\t", "\t", 1), "не то число столбцов"), (_dump(card, card), "не один раз"),
                          (text.replace('[{\"index', '[{\"inde', 1).replace('[{"index', '[{index', 1), "не читается"),
                          ("COPY public.techcard_kitsets (project, version, updated_at, assemblies) FROM stdin;\n\\.", "нет столбцов")):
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
    monkeypatch.setattr(restore, "MAX_DUMP_BYTES", 10)
    assert restore.main(base) == 2 and "одной таблицы" in capsys.readouterr().err
    monkeypatch.setattr(restore, "MAX_DUMP_BYTES", 10**9)
    assert restore.main([*base, "--apply", "--expected-version", "3", "--actor", "кто-то", "--reason", "сверка"]) == 2
    assert restore.main([*base, "--apply", "--expected-version", "3", "--actor", "tech", "--reason", "сверка"]) == 0
    assert "Записано: КБ — 2, карточка версии 4" in capsys.readouterr().out
    monkeypatch.setattr(restore, "_settle", lambda *args: (("КБ2 · B1: партия занята",), {}))
    again = [*base, "--apply", "--expected-version", "4", "--actor", "tech", "--reason", "сверка"]
    assert restore.main(again) == 1 and "партия занята" in capsys.readouterr().err
    assert restore.main([*again, "--accept-unresolved-reserves"]) == 3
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
