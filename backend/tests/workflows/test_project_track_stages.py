"""«Трек проекта»: путь этапов из журнала плана — пропущено вручную, выставлено, возврат, «авто», блокеры, статусы."""

import re
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
from app.modules.production.plan import PLAN_KINDS, PLAN_MARK_FIELDS, KbProgress, KitStageNow, PlanEvent, plan_stage_change
from app.modules.production.plan_application import ChangeStageCommand, change_stage
from app.shared.persistence import create_schema
from app.workflows.project_track import _MARK_LABELS, _plan_history, project_track
from tests.factories import Actor

PROJECT = "708К.4"
MASTER = Actor(name="Мастер", department="Производство")
T0 = datetime(2026, 10, 10, 12, 0)


@pytest.fixture()
def production():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    yield lambda: SqlAlchemyProductionUnitOfWork(sessions)
    engine.dispose()


def _kit(index, status, *, manual=False, auto=None):
    return KitStageNow(index, status, manual, auto or status, False)


def _move(factory, kits, value, kb="", *, minutes=0, reason="", reopen_from=""):
    plan = plan_stage_change(kits, value, kb)
    change_stage(ChangeStageCommand(
        PROJECT, plan, MASTER, T0 + timedelta(minutes=minutes), reason=reason, reopen_from=reopen_from,
    ), factory())


def _event(factory, kind, minutes, **fields):
    with factory() as uow:
        uow.plan_events.add(PlanEvent(
            project=PROJECT, occurred_at=T0 + timedelta(minutes=minutes), who="Мастер", kind=PLAN_KINDS[kind], **fields,
        ))
        uow.commit()


def _track(factory):
    return [
        (item.kind, item.ref, item.status, item.item_index)
        for item in project_track(PROJECT, production=factory)
    ]


def _rows(factory):
    return [item.history for item in project_track(PROJECT, production=factory)]


def _history(factory):
    return [(row.what, row.was, row.now, row.note, row.who) for row in _rows(factory)]


def test_a_jump_is_one_row_that_names_the_skipped_stages(production):
    _move(production, (_kit("КБ1", "Новый"),), "Принято складом")

    assert _track(production) == [
        ("Этап КБ", "Принято складом",
         "выставлен вручную · Мастер · пропущены: В работе, Готово, ОТК, ОТК пройден", "КБ1"),
    ]
    assert _history(production) == [
        ("Этап", "Новый", "Принято складом", "пропущены: В работе, Готово, ОТК, ОТК пройден", "Мастер"),
    ]


def test_a_step_to_the_next_stage_has_no_skipped_rows(production):
    _move(production, (_kit("КБ1", "Новый"),), "В работе")

    assert _track(production) == [("Этап КБ", "В работе", "выставлен вручную · Мастер", "КБ1")]


def test_a_backward_move_shows_from_to_and_the_reason(production):
    _move(production, (_kit("КБ1", "Принято складом"),), "В работе", "КБ1", reason="брак на ОТК")

    assert _track(production) == [
        ("Этап КБ", "В работе", "возврат вручную Принято складом → В работе · причина: брак на ОТК · Мастер", "КБ1"),
    ]


def test_a_forward_pick_with_a_reason_keeps_it_on_the_target(production):
    _move(production, (_kit("КБ1", "Новый"),), "В работе", reason="работа начата в обход системы")

    assert _track(production) == [
        ("Этап КБ", "В работе", "выставлен вручную · Мастер · причина: работа начата в обход системы", "КБ1"),
    ]


def test_auto_shows_the_stage_is_back_on_facts(production):
    _move(production, (_kit("КБ1", "В работе", manual=True, auto="Новый"),), "авто")

    assert _track(production) == [("Этап КБ", "авто", "этап снова по фактам · Мастер", "КБ1")]


def test_blocker_set_and_removed(production):
    _event(production, "block", 0, blocker="СТОП", text="ждём заказчика")
    _event(production, "unblock", 5, blocker="СТОП")

    assert _track(production) == [
        ("Блокер", "СТОП", "поставлен · Мастер · ждём заказчика", ""),
        ("Блокер", "СТОП", "снят · Мастер", ""),
    ]


def test_terminal_status_and_reopen(production):
    _event(production, "status", 0, value="Отменён", text="Отменён")
    _move(production, (_kit("КБ1", "Новый"),), "В работе", minutes=10, reopen_from="Отменён", reason="заказчик вернулся")

    assert _track(production) == [
        ("Статус проекта", "Отменён", "выставлен · Мастер", ""),
        ("Статус проекта", "Отменён", "возвращён в работу · Мастер · причина: заказчик вернулся", ""),
        ("Этап КБ", "В работе", "выставлен вручную · Мастер · причина: заказчик вернулся", "КБ1"),
    ]


def test_a_legacy_stage_row_without_from_value_is_the_target_only(production):
    _event(production, "stage", 0, item_index="КБ1", value="В работе")

    assert _track(production) == [("Этап КБ", "В работе", "выставлен вручную · Мастер", "КБ1")]


def test_journal_rows_of_another_project_are_not_shown(production):
    with production() as uow:
        uow.plan_events.add(PlanEvent(
            project="708К.41", occurred_at=T0, who="Мастер", kind=PLAN_KINDS["block"], blocker="СТОП",
        ))
        uow.commit()

    assert _track(production) == []


# ── «История»: журнал плана словами ──────────────────────────────────────


def test_stage_rows_say_before_after_and_why(production):
    _move(production, (_kit("КБ1", "Принято складом"),), "В работе", "КБ1", reason="брак на ОТК")
    _move(production, (_kit("КБ1", "В работе", manual=True, auto="Новый"),), "авто", minutes=1)
    _event(production, "stage", 2, item_index="КБ1", value="ОТК", text="проверили вживую")  # запись до «было → стало»
    _event(production, "stage", 3, item_index="КБ1", value="Готово", from_value="В работе", reason="сделано",
           text="В работе → Готово · причина: сделано · этап «Готово» — закрыто: ПЗ-12; REQ-3")

    assert _history(production) == [
        ("Этап", "Принято складом", "В работе", "причина: брак на ОТК", "Мастер"),
        ("Этап", "В работе", "Новый (по фактам)", "", "Мастер"),
        ("Этап", "", "ОТК", "причина: проверили вживую", "Мастер"),
        ("Этап", "В работе", "Готово", "причина: сделано", "Мастер"),
    ]
    assert _rows(production)[-1].detail == "этап «Готово» — закрыто: ПЗ-12; REQ-3"  # своё у каждой КБ, одинаковые смены складываются


def test_marks_carry_their_name_a_russian_date_and_the_previous_value(production):
    _event(production, "mark", 0, field="kit_picked", value="да")
    _event(production, "mark", 1, field="kit_arrival", value="2026-11-30")
    _event(production, "mark", 2, field="kit_arrival", value="Склад")
    _event(production, "mark", 3, field="kit_picked", value="авто")
    _event(production, "mark", 4, field="ready", value="50")
    _event(production, "mark", 5, field="day:2026-10-12", value="П")
    _event(production, "mark", 6, field="comment", text="ждём провод")
    _event(production, "mark", 7, field="comment", text="")

    assert [row[:3] for row in _history(production)] == [
        ("Отметка «КБ набрана»", "авто", "да"),
        ("Приход комплектующих", "авто", "30.11.2026"),
        ("Приход комплектующих", "30.11.2026", "Склад"),
        ("Отметка «КБ набрана»", "да", "авто"),
        ("Готовность", "авто", "50 %"),
        ("Отметка на 12.10.2026", "пусто", "П"),
        ("Комментарий плана", "пусто", "ждём провод"),
        ("Комментарий плана", "ждём провод", "пусто"),
    ]


def test_every_plan_mark_has_a_russian_name_and_an_unknown_one_is_logged_not_printed(production, caplog):
    assert set(PLAN_MARK_FIELDS) <= set(_MARK_LABELS)
    assert not [label for label in _MARK_LABELS.values() if re.search("[A-Za-z_]", label)]
    _event(production, "mark", 0, field="new_column", value="да")

    assert _history(production) == [("Отметка плана", "авто", "да", "", "Мастер")]
    assert "new_column" in caplog.text


def test_deadline_run_order_and_automatic_notes(production):
    _event(production, "deadline", 0, deadline=date(2026, 12, 14), text="без дедлайна → 14.12.2026 · при заведении")
    _event(production, "deadline", 1, deadline=date(2026, 12, 20), text="заказчик сдвинул")  # запись до «было → стало»
    _event(production, "note", 2, field="run", item_index="КБ1", value="70", reason="из расчёта",
           text="Тираж КБ1: 1000 → 70 · причина: из расчёта")
    _event(production, "note", 3, field="kb_excluded", item_index="КБ2", reason="перенесли", text="КБ2 снята с заказа: перенесли")
    _event(production, "note", 4, field="kb_restored", item_index="КБ2", text="КБ2 возвращена в заказ")
    _event(production, "note", 5, field="kb_missing_in_calc", item_index="КБ3",
           text="КБ3 больше нет в расчёте, в заказе оставлена: заявка REQ-1 (Набирается)")
    _event(production, "note", 6, text="Папка проекта: не задана → https://disk.example/a (папка найдена по расчёту)")
    _event(production, "note", 7, text="Печать чертежей: 3 файл., 5 л., А4, ч/б — ПК-1 · Kyocera")
    _event(production, "note", 8, text="проект переименован 700К.1 → 708К.4")
    _event(production, "note", 9, text="Позвонили: КБ1 → КБ2 местами не менять · ждём")

    assert _history(production) == [
        ("Дедлайн", "без дедлайна", "14.12.2026", "при заведении", "Мастер"),
        ("Дедлайн", "14.12.2026", "20.12.2026", "заказчик сдвинул", "Мастер"),
        ("Тираж", "1000", "70", "причина: из расчёта", "Мастер"),
        ("Состав заказа", "в заказе", "снята с заказа", "причина: перенесли", "Мастер"),
        ("Состав заказа", "снята с заказа", "в заказе", "", "Мастер"),
        ("КБ в расчёте", "", "больше нет в расчёте, в заказе оставлена: заявка REQ-1 (Набирается)", "", "Мастер"),
        ("Папка проекта", "не задана", "https://disk.example/a (папка найдена по расчёту)", "", "Мастер"),
        ("Печать чертежей", "", "3 файл., 5 л., А4, ч/б — ПК-1 · Kyocera", "", "Мастер"),
        ("Номер проекта", "700К.1", "708К.4", "", "Мастер"),
        ("Комментарий", "", "Позвонили: КБ1 → КБ2 местами не менять · ждём", "", "Мастер"),
    ]


def test_blocker_review_status_and_quantities(production):
    _event(production, "block", 0, blocker="СТОП", text="ждём заказчика")
    _event(production, "block", 1, blocker="ОЖИД ИНФ", text="нет КД")
    _event(production, "unblock", 2, blocker="ОЖИД ИНФ")
    _event(production, "tcReview", 3, item_index="КБ1", value="проверена")
    _event(production, "tcReview", 4, item_index="КБ1", value="с погрешностями", text="длина ТУТ")
    _event(production, "progress", 5, item_index="КБ1", progress=KbProgress(run=10, started=5),
           text="Начато: 5 · Готово: — · На ОТК: — · ОТК прошло: —")
    _event(production, "progress", 6, item_index="КБ1", progress=KbProgress(run=10, started=8, done=8),
           text="Начато: 8 · Готово: 8 · На ОТК: — · ОТК прошло: — · Начато: 5 → 8 (поднято автоматически).")
    _event(production, "status", 7, value="Отменён", reason="отказ заказчика", text="отказ заказчика")
    _event(production, "status", 8, value="авто", from_value="Отменён", reason="вернулся", text="Отменён → в работе · причина: вернулся")

    assert _history(production) == [
        ("Блокер", "нет", "СТОП", "ждём заказчика", "Мастер"),
        ("Блокер", "СТОП", "ОЖИД ИНФ", "нет КД", "Мастер"),
        ("Блокер", "ОЖИД ИНФ", "снят", "", "Мастер"),
        ("Проверка ТК", "не проверена", "проверена", "", "Мастер"),
        ("Проверка ТК", "проверена", "с погрешностями", "длина ТУТ", "Мастер"),
        ("Количества", "", "Начато — → 5", "", "Мастер"),
        ("Количества", "", "Начато 5 → 8, Готово — → 8", "Начато: 5 → 8 (поднято автоматически).", "Мастер"),
        ("Статус проекта", "в работе", "Отменён", "причина: отказ заказчика", "Мастер"),
        ("Статус проекта", "Отменён", "в работе", "причина: вернулся", "Мастер"),
    ]


def test_the_history_holds_the_whole_journal_and_every_kind_of_it(production):
    """Карточка отдаёт последние 30 записей журнала; история — все, и у каждого вида записи своё слово."""
    for minute in range(40):
        _event(production, "note", minute, text=f"запись {minute}")
    assert len(_rows(production)) == 40

    for kind in PLAN_KINDS:
        event = PlanEvent(project=PROJECT, occurred_at=T0, who="", kind=PLAN_KINDS[kind], value="авто" if kind == "stage" else "")
        row = _plan_history(event, {})
        assert row.what and row.what != "Отметка плана" or kind == "mark"
        assert row.who == "" and "who" not in row.payload()  # старая запись без человека
