"""«Реестр изделий» → «По изделиям» (`/api/production/registry/items`, REG-LIST): плоский список изделий заданий и архивных
номеров тем же отбором и правилами, что список КБ и карточка КБ — на SQLite, а в CI (job migrations-pg, где
`ERP_TEST_POSTGRES_URL` обязателен) на PostgreSQL 16. Данные — те же, что у `test_production_registry_postgres.py`
(отменённое задание, решение ОТК, КСВН, паспорт, склад ГП с отгрузками, архивные номера КБ без заданий, КБ только штуками
склада), плюс КБ с изделием, принятым ОТК без замера КСВН (удержано), и изделия в коробке ОТК по всем статусам."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, date, datetime
from decimal import Decimal
import os
import time
from uuid import uuid4

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session, sessionmaker

from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.infrastructure import (
    ProductionBoxRow, ProductionOperationRow, ProductionQcReviewRow, ProductionSerialRow, ProductionTaskRow, ProductionVswrMeasurementRow,
    SqlAlchemyProductionReadUnitOfWork,
)
from app.modules.production.traceability import SerialStatus, otk_accepted_status
from app.workflows import production_registry_api as registry
from app.modules.techcards.etk_builder import vswr_in_sample
from app.workflows import coax_vswr_api, qc_items_api
from tests.workflows.test_production_registry_postgres import BARE_PROJECT, NOW, PROJECT, _task, engine, seed  # noqa: F401

DECIDED = datetime(2026, 12, 3, 10, tzinfo=UTC)


def _inspector(session):
    return session.scalar(select(IdentityUserRow.id).where(IdentityUserRow.login == "otk"))


def _accept(session, serial_id, inspector):
    session.add(ProductionQcReviewRow(
        id=uuid4(), serial_id=serial_id, attempt=1, state="accepted", version=1, etk_revision=1, opened_at=NOW,
        inspector_id=inspector, inspector_name="Контролёр", decided_at=DECIDED))


def _measure(session, serial_id, inspector, verdict="pass"):
    instrument = session.scalar(select(ProductionVswrMeasurementRow.instrument_id).limit(1))
    session.add(ProductionVswrMeasurementRow(
        id=uuid4(), serial_id=serial_id, attempt=1, instrument_id=instrument, band_from_mhz=Decimal(100),
        band_to_mhz=Decimal(1000), max_vswr=Decimal("1.2"), max_vswr_mhz=Decimal(500), norm={}, norm_vswr_max=Decimal("1.5"),
        verdict=verdict, verdict_manual=False, verdict_reason="", inspector_id=inspector, inspector_name="Контролёр",
        measured_at=DECIDED, file_name="s11.s2p", content=b"x", points=2, file_meta={}, trace=[], loss_verdict="undefined"))


def _box(session, task_id, inspector):
    """Коробка ОТК задания (операция — минимальная строка: коробка ссылается на неё внешним ключом)."""
    operation = uuid4()
    session.add(ProductionOperationRow(
        id=operation, task_id=task_id, position=1, code="ОТК", stage="ОТК", description="", seconds_per_unit=Decimal(0),
        setup_seconds=Decimal(0), norm_seconds=0))
    session.flush()
    box = uuid4()
    session.add(ProductionBoxRow(
        id=box, number=None, version=1, task_id=task_id, operation_id=operation, item="КБ8", operation_position=1,
        operator_id=inspector, quantity=Decimal(1), consumed=Decimal(0), reserved=Decimal(0), status="Закрыта",
        created_at=NOW, return_reason=""))
    session.flush()
    return box


def extra(engine):  # noqa: F811
    """КБ4: два изделия, оба приняты ОТК попыткой; у первого годный замер КСВН, у второго замера нет — задание с
    замерами требует замера (ЭТК не читается: техкарт нет), второе удержано. КБ8: изделия всех записанных статусов —
    в коробке ОТК и без неё (правило «принято коробкой» SQL против Python)."""
    with Session(engine) as session:
        inspector = _inspector(session)
        measured, withheld = _task(session, "ПЗ-0004", "КБ4", "Запущено", ["В работе", "В работе"])
        _accept(session, measured, inspector)
        _accept(session, withheld, inspector)
        _measure(session, measured, inspector)
        statuses = [status.value for status in SerialStatus]
        boxed = _task(session, "ПЗ-0008", "КБ8", "Запущено", statuses * 2)
        task_id = session.scalar(select(ProductionSerialRow.task_id).where(ProductionSerialRow.id == boxed[0]))
        box = _box(session, task_id, inspector)
        for serial_id in boxed[:len(statuses)]:
            session.get(ProductionSerialRow, serial_id).current_box_id = box
        session.commit()
    return {"measured": measured, "withheld": withheld, "boxed": boxed, "box": box}


@pytest.fixture
def api(engine, monkeypatch):  # noqa: F811
    if os.environ.get("ERP_TEST_POSTGRES_URL"):
        # CI job migrations-pg: эти тесты обязаны идти на PostgreSQL, а не тихо на SQLite.
        assert engine.dialect.name == "postgresql"
    seed(engine)
    made = extra(engine)
    monkeypatch.setattr(registry, "_plan", lambda *_args: None)
    factory = lambda: SqlAlchemyProductionReadUnitOfWork(sessionmaker(engine, expire_on_commit=False))  # noqa: E731

    class Api:
        statements: list[str] = []
        ids = made
        db = engine

        @staticmethod
        def items(**params):
            return registry.production_registry_items(None, factory, None, **params)

        @staticmethod
        def listing(**params):
            return registry.production_registry(None, factory, **params)

        @staticmethod
        def card(item, project=PROJECT, **params):
            return registry.production_registry_kb(None, factory, None, None, datetime(2026, 12, 8, 9, tzinfo=UTC),
                                                   project=project, item=item, **params)

        @staticmethod
        def ranked(**params):
            with factory() as uow:
                rows = registry._ranked({}, cancelled=True, **params)
                return {row.serial_id: row for row in uow.session.execute(
                    registry.select(rows.c.serial_id, rows.c.qc_ok, rows.c.by_review)).all()}

    Api.statements = []
    event.listen(engine, "before_cursor_execute", lambda *args: Api.statements.append(args[2]))
    return Api


def _numbers(body):
    return [row["factory_number"] for row in body["rows"]]


ALL_KB = {"КБ1": 4, "КБ2": 2, "КБ3": 10, "КБ4": 2, "КБ8": 10}


def test_flat_list_has_every_numbered_item_with_the_kb_view_statuses_and_counts(api):
    body = api.items(limit=500)
    # КБ1: 4 изделия (отменённое задание скрыто), КБ2: 2, КБ3: 10 архивных, КБ4: 2, КБ8: 10; КБ7 — только штуки склада.
    assert body["total"] == sum(ALL_KB.values()) and len(body["rows"]) == body["total"]
    assert Counter(row["item"] for row in body["rows"]) == ALL_KB
    # Изделия заданий — раньше архива; номера одной архивной КБ — подряд, по k.
    archive = [row for row in body["rows"] if row["archive"]]
    assert body["rows"][-len(archive):] == archive and [row["position"] for row in archive] == list(range(1, 11))
    # Склад КБ3 отгрузил 8 и принял 12: архиву (10 номеров) — 8 «Отгружено» и 2 «Сдано на ГП».
    assert Counter(row["status"] for row in archive) == {"Отгружено": 8, "Сдано на ГП": 2}
    card = {row["factory_number"]: row["status"] for row in api.card("КБ1")["rows"]}
    flat = {row["factory_number"]: row["status"] for row in body["rows"] if row["item"] == "КБ1"}
    assert flat == card
    first = next(row for row in body["rows"] if row["factory_number"] == "FRX.831К.1.КБ1.1")
    assert first["qc"]["state"] == "accepted" and first["passport"]["version"] == 1 and first["accepted_by"] == "review"
    assert first["passport_state"] == "issued" and first["task_number"] == "ПЗ-0001"
    assert sum(body["counts"].values()) == body["total"]


def test_status_project_period_cancelled_and_paging_edges(api):
    shipped = api.items(status="Отгружено", limit=500)
    assert {row["status"] for row in shipped["rows"]} == {"Отгружено"} and shipped["total"] == len(shipped["rows"])
    # Вкладки — без отбора статуса: остальные статусы видны.
    assert shipped["counts"]["Сдано на ГП"] > 0 and shipped["counts"]["Брак"] > 0
    assert api.items(project=BARE_PROJECT)["total"] == 0
    assert api.items(project=PROJECT.upper())["total"] == sum(ALL_KB.values())
    october = api.items(date_from=date(2026, 10, 1), date_to=date(2026, 10, 31))
    assert {row["item"] for row in october["rows"]} == {"КБ3"} and october["total"] == 10
    assert api.items(date_from=date(2026, 10, 8), date_to=date(2026, 10, 10))["total"] == 8   # отгрузка архива 09.10
    cancelled = api.items(cancelled=True, limit=500)
    assert cancelled["total"] == sum(ALL_KB.values()) + 2 and cancelled["counts"]["Задание отменено"] == 2
    assert {row["status"] for row in api.items(cancelled=True, status="Задание отменено")["rows"]} == {"Задание отменено"}
    # Смещение за концом — пустая страница с тем же итогом; пустой отбор статуса — ноль строк и честные вкладки.
    beyond = api.items(offset=1000)
    assert beyond["rows"] == [] and beyond["total"] == sum(ALL_KB.values())
    empty = api.items(project=BARE_PROJECT, status="Брак")
    assert empty["rows"] == [] and empty["total"] == 0 and sum(empty["counts"].values()) == 0
    none_cancelled = api.items(status="Задание отменено")
    assert none_cancelled["rows"] == [] and none_cancelled["total"] == 0 and none_cancelled["counts"]["В работе"] > 0


def test_search_exact_number_words_and_fragment_with_like_wildcards_escaped(api):
    exact = api.items(q="frx.831k.1.кб1.1")
    assert exact["exact"] is True and _numbers(exact) == ["FRX.831К.1.КБ1.1"] and exact["total"] == 1
    archived = api.items(q="FRX.831К.1.КБ3.9")
    assert archived["exact"] is True and [(row["archive"], row["position"]) for row in archived["rows"]] == [(True, 9)]
    assert archived["rows"][0]["status"] == "Сдано на ГП"
    missing = api.items(q="FRX.831К.1.КБ3.99")
    assert missing["total"] == 0 and missing["exact"] is False
    # Часть номера «кб3.1» — архивные k 1 и 10 КБ3 (номера архива хранят k как есть, без нулей).
    assert sorted(row["position"] for row in api.items(q="кб3.1")["rows"]) == [1, 10]
    assert {row["item"] for row in api.items(q="кб3.1")["rows"]} == {"КБ3"}
    assert _numbers(api.items(q="КБ1.1")) == ["FRX.831К.1.КБ1.1"]
    assert {row["item"] for row in api.items(q="сборка кб2")["rows"]} == {"КБ2"}
    assert {row["item"] for row in api.items(q="шлейф")["rows"]} == {"КБ3"}
    # «%» и «_» — буквы, не шаблоны LIKE: «КБ1_» и «1%» ничего не находят, хотя «КБ1.» и «1» есть в номерах.
    assert api.items(q="КБ1_")["total"] == 0
    assert api.items(q="1%")["total"] == 0
    assert api.items(q="_1")["total"] == 0


def test_box_acceptance_rule_in_sql_matches_the_python_rule(api):
    """«Принято коробкой» записано дважды: SQL реестра (`_ranked`, `box_accepted`) и Python (`otk_accepted_status`: окно
    изделия, паспорта, доска). На одних и тех же изделиях — все записанные статусы, в коробке и без — ответы совпадают."""
    boxed = api.ids["boxed"]
    with Session(api.db) as session:
        stored = {row.id: (row.status, row.current_box_id is not None) for row in session.execute(
            select(ProductionSerialRow.id, ProductionSerialRow.status, ProductionSerialRow.current_box_id)
            .where(ProductionSerialRow.id.in_(boxed))).all()}
    ranked = api.ranked(item="КБ8")
    assert len(stored) == len(boxed) == 10
    for serial_id, (status, in_box) in stored.items():
        assert bool(ranked[serial_id].qc_ok) is otk_accepted_status(status, in_box), (status, in_box)
        assert ranked[serial_id].by_review == 0
    assert {(status, in_box) for status, in_box in stored.values() if otk_accepted_status(status, in_box)} == {
        ("Принято ОТК", True), ("Принято ОТК", False), ("Сдано на ГП", True)}


def _same(item_row, card_row):
    keys = ("status", "derived", "no_qc", "accepted_by", "awaiting_vswr", "passport_state", "vswr_gap")
    assert {key: item_row[key] for key in keys} == {key: card_row[key] for key in keys}
    assert (item_row["qc"] or {}).get("state") == (card_row["qc"] or {}).get("state")
    assert (item_row["passport"] is None) == (card_row["passport"] is None)


@pytest.mark.parametrize("case", ["handed_without_qc", "withheld", "cancelled_task"])
def test_one_item_reads_the_same_in_list_counts_kb_card_and_item_list(api, case):
    """Одно изделие — один статус, решение ОТК и паспорт: в счётчиках списка КБ (поиск точным номером — счётчики по нему
    одному), в карточке КБ и в «По изделиям». Три трудных случая: сдано на склад без решения ОТК; принято ОТК, но замер КСВН
    удержал; изделие отменённого задания."""
    number, item, params = {
        "handed_without_qc": ("FRX.831К.1.КБ2.1", "КБ2", {}),
        "withheld": ("FRX.831К.1.КБ4.2", "КБ4", {}),
        "cancelled_task": ("FRX.831К.1.КБ1.5", "КБ1", {"cancelled": True}),
    }[case]
    flat = api.items(q=number, **params)
    assert _numbers(flat) == [number]
    row = flat["rows"][0]
    card = api.card(item, q=number, **params)
    assert [entry["factory_number"] for entry in card["rows"]] == [number]
    _same(row, card["rows"][0])
    listing = api.listing(q=number, **params)
    assert {name: count for name, count in listing["counts"].items() if count} == {row["status"]: 1}
    assert {name: count for name, count in flat["counts"].items() if count} == {row["status"]: 1}
    expected = {
        "handed_without_qc": ("Сдано на ГП", True, None, None),
        # Удержанная попытка «принятой» не считается (как в карточке и в окне изделия): паспорт ждёт замера.
        "withheld": ("В работе", False, None, "waiting"),
        "cancelled_task": ("Задание отменено", False, None, None),
    }[case]
    assert (row["status"], row["no_qc"], row["accepted_by"], row["passport_state"]) == expected
    if case == "withheld":
        assert row["awaiting_vswr"] is True and row["vswr_gap"]
        # Соседнее изделие с годным замером — «Принято ОТК», паспорт готов к печати.
        measured = api.items(q="FRX.831К.1.КБ4.1")["rows"][0]
        assert (measured["status"], measured["passport_state"]) == ("Принято ОТК", "ready")


def test_paging_and_a_fixed_number_of_statements_per_page(api, monkeypatch):
    first = api.items(limit=5)
    second = api.items(limit=5, offset=5)
    assert first["total"] == second["total"] and len(first["rows"]) == len(second["rows"]) == 5
    assert not set(_numbers(first)) & set(_numbers(second))
    reads: list = []
    original = qc_items_api.withheld_serials
    monkeypatch.setattr(qc_items_api, "withheld_serials", lambda factory, techcards, task_ids, only=None, cache=None: (
        reads.append(len(task_ids)), original(factory, techcards, task_ids, only, cache))[1])
    api.statements.clear()
    api.items(limit=4)
    few, few_tasks = len(api.statements), sum(reads)
    api.statements.clear()
    reads.clear()
    api.items(limit=500)
    # Строк больше — запросов не больше (+1 — чтение архивных строк страницы): строки — один SQL, счётчики — один SQL,
    # подробности — кусками по IN. Растёт только правило замера КСВН — на задание с решением ОТК без паспорта (≤ 9 SQL).
    assert len(api.statements) <= few + 1 + 9 * (sum(reads) - few_tasks), api.statements
    assert len([sql for sql in api.statements if "registry_items" in sql]) == 2   # страница и счётчики вкладок


def test_a_page_of_100_items_of_100_tasks_reads_each_etk_once_and_a_bounded_number_of_statements(api, monkeypatch):
    """100 изделий 100 заданий на странице: половина принята ОТК попыткой без паспорта (паспорту нужен ответ по замеру),
    половина — в работе без решения. ЭТК задания читается не больше раза за запрос; запросов — не больше, чем у той же
    страницы на 10 заданий, плюс постоянная часть на задание с решением ОТК (правило замера читает задание)."""
    with Session(api.db) as session:
        inspector = _inspector(session)
        for n in range(100):
            [serial_id] = _task(session, f"ПЗ-1{n:03d}", f"КБ{100 + n}", "Запущено", ["В работе"])
            if n % 2:
                _accept(session, serial_id, inspector)
        session.commit()
    reads: Counter = Counter()
    original = coax_vswr_api._task_etk
    monkeypatch.setattr(coax_vswr_api, "_task_etk", lambda techcards, task: (reads.update([task.id]), original(techcards, task))[1])
    api.statements.clear()
    started = time.perf_counter()
    body = api.items(q="ПЗ-1", limit=100)
    spent = time.perf_counter() - started
    assert len(body["rows"]) == 100 and len({row["task_id"] for row in body["rows"]}) == 100
    assert max(reads.values()) == 1 and len(reads) == 50 + 1   # 50 заданий с решением ОТК + ПЗ-0004 (общий `_held`)
    statements = len(api.statements)
    print(f"\n/registry/items: 100 items of 100 tasks — {statements} SQL statements, {spent * 1000:.0f} ms ({api.db.dialect.name})")
    # Постоянная часть + не больше 9 запросов на задание, чью ЭТК читает правило удержания (`withheld_serials`, по заданию).
    assert statements <= 40 + 9 * len(reads), statements


def test_kb_card_reads_each_etk_once_and_answers_the_passport_like_the_item_list(api, monkeypatch):
    """Карточка КБ на несколько заданий (REG-CARD): ЭТК задания читается не больше раза за запрос и только у заданий, чьим
    изделиям страницы нужен ответ «ждёт ли паспорт» (решение ОТК без паспорта), — не у каждого задания КБ; состояние паспорта
    и статус строк — те же, что у списка «По изделиям» (одно правило, `_set_passport_states`). Поиск карточки — по всем
    изделиям КБ на сервере."""
    with Session(api.db) as session:
        inspector = _inspector(session)
        tasks = [_task(session, f"ПЗ-09{n}", "КБ9", "Запущено", ["В работе"] * 3, first_k=1 + 3 * n) for n in range(4)]
        _accept(session, tasks[0][0], inspector)   # принят ОТК, своего замера нет, а задание мерят: ждёт замера
        _measure(session, tasks[0][1], inspector)
        _accept(session, tasks[1][1], inspector)
        _measure(session, tasks[1][1], inspector)  # принят и замер годен: паспорт можно выпустить
        session.commit()
    reads: Counter = Counter()
    original = coax_vswr_api._task_etk
    monkeypatch.setattr(coax_vswr_api, "_task_etk", lambda techcards, task: (reads.update([task.id]), original(techcards, task))[1])
    api.statements.clear()
    card = api.card("КБ9", limit=200)
    statements = len(api.statements)
    assert len(card["rows"]) == card["shown"] == 12
    assert max(reads.values()) == 1 and len(reads) <= 2, reads   # задания с решением ОТК; без решения ЭТК не читается
    by_number = {row["factory_number"]: row for row in card["rows"]}
    assert (by_number["FRX.831К.1.КБ9.1"]["passport_state"], bool(by_number["FRX.831К.1.КБ9.1"]["vswr_gap"])) == ("waiting", True)
    assert by_number["FRX.831К.1.КБ9.5"]["passport_state"] == "ready"
    assert {row["passport_state"] for number, row in by_number.items() if number not in ("FRX.831К.1.КБ9.1", "FRX.831К.1.КБ9.5")} == {None}
    flat = {row["factory_number"]: row for row in api.items(q="ПЗ-09", limit=100)["rows"]}
    assert set(flat) == set(by_number)
    for number, row in by_number.items():
        _same(flat[number], row)
    # Строк больше на задание — запросов столько же: подробности строк кусками по IN.
    with Session(api.db) as session:
        _task(session, "ПЗ-0950", "КБ9", "Запущено", ["В работе"] * 30, first_k=100)
        session.commit()
    api.statements.clear()
    assert len(api.card("КБ9", limit=200)["rows"]) == 42
    assert len(api.statements) <= statements + 2, (statements, len(api.statements))
    # Поиск карточки — по всем изделиям КБ (номер со второй страницы), не по загруженным строкам.
    found = api.card("КБ9", q="КБ9.129", limit=5)
    assert [row["factory_number"] for row in found["rows"]] == ["FRX.831К.1.КБ9.129"] and found["shown"] == 1
    assert found["items"] == 42   # шапка — вся КБ


def _fail(session, serial_id, inspector, attempt=1):
    """Негодный замер КСВН: пик 1,8 при норме 1,5 (вердикт сходится с числами — `ck_production_vswr_auto_verdict`)."""
    instrument = session.scalar(select(ProductionVswrMeasurementRow.instrument_id).limit(1))
    session.add(ProductionVswrMeasurementRow(
        id=uuid4(), serial_id=serial_id, attempt=attempt, instrument_id=instrument, band_from_mhz=Decimal(100),
        band_to_mhz=Decimal(1000), max_vswr=Decimal("1.8"), max_vswr_mhz=Decimal(500), norm={}, norm_vswr_max=Decimal("1.5"),
        verdict="fail", verdict_manual=False, verdict_reason="", inspector_id=inspector, inspector_name="Контролёр",
        measured_at=DECIDED, file_name="s11.s2p", content=b"x", points=2, file_meta={}, trace=[], loss_verdict="undefined",
        remeasure_reason="повторный замер" if attempt > 1 else None))


def _progress_by_position(factory, task, control, otk=None):
    """Прежний `_vswr_progress` (до REG-CARD): изделие задания — запросом на каждую позицию. Эталон для сравнения."""
    from app.modules.production.vswr import VswrVerdict, list_vswr_for_task, verdict_name
    from app.workflows.coax_vswr_api import _num

    latest = {item.serial_id: item for item in list_vswr_for_task(task.id, factory())}
    required = [position for position in range(1, task.quantity + 1)
                if (otk.measured(control, position) if otk is not None else vswr_in_sample(control, position))]
    units, measured = [], 0
    with factory() as uow:
        for position in range(1, task.quantity + 1):
            serial = uow.serials.by_position(task.id, position)
            item = latest.get(serial.id) if serial is not None else None
            if item is None:
                continue
            measured += position in required
            units.append({"position": position, "serial_number": serial.serial_number, "factory_number": serial.factory_number,
                          "verdict": item.outcome.value, "verdict_name": verdict_name(item), "max_vswr": _num(item.max_vswr),
                          "instrument_id": str(item.instrument_id)})
    return {"total": len(required), "measured": measured, "units": units,
            "failed": sum(unit["verdict"] == VswrVerdict.FAIL.value for unit in units)}


@pytest.mark.parametrize("control", [{"mode": "all"}, {"mode": "sample", "every": 3}])
def test_vswr_progress_reads_the_task_items_in_one_query_with_the_same_result(api, control):
    """План ОТК (`qc_plan_api._vswr_progress` — экран «План ОТК», окно изделия ОТК, выборка ОТК, приёмка коробкой, печать
    паспортов, карточка КБ реестра) читал изделие задания запросом на каждую позицию: задание на 1 000 шт — 1 000 запросов.
    Теперь — одним запросом: результат тот же (годный, негодный, удержанный без замера, не мерянный, изделие отменённого
    задания), число запросов не растёт с размером задания."""
    from types import SimpleNamespace

    from app.workflows import qc_plan_api

    factory = lambda: SqlAlchemyProductionReadUnitOfWork(sessionmaker(api.db, expire_on_commit=False))  # noqa: E731

    def made(number, statuses, status="Запущено"):
        with Session(api.db) as session:
            inspector = _inspector(session)
            ids = _task(session, number, f"КБ{number[-2:]}", status, statuses)
            _measure(session, ids[0], inspector)                 # годный замер
            _fail(session, ids[1], inspector)                    # негодный
            _accept(session, ids[2], inspector)                  # принят ОТК без замера — удержан
            if len(ids) > 4:
                _measure(session, ids[4], inspector)
                _fail(session, ids[4], inspector, attempt=2)     # повторный замер — берётся последняя попытка
            task_id = session.scalar(select(ProductionSerialRow.task_id).where(ProductionSerialRow.id == ids[0]))
            session.commit()
        return SimpleNamespace(id=task_id, quantity=len(statuses))

    small = made("ПЗ-0811", ["В работе"] * 6)                       # 4-я и 6-я позиции не мерились
    cancelled = made("ПЗ-0812", ["В работе"] * 4, status="Отменено")
    big = made("ПЗ-0813", ["В работе"] * 60)
    # Количество задания уменьшили, изделия за ним остались (и одно из них мерили: позиция 5 — годный, 6 — не мерян).
    reduced = SimpleNamespace(id=small.id, quantity=4)
    # Ветка «Контроля ОТК» (`otk` есть): мерить — нечётные позиции.
    otk = SimpleNamespace(measured=lambda _control, position: position % 2 == 1)
    for task, state in ((small, None), (cancelled, None), (big, None), (reduced, None), (small, otk), (big, otk), (reduced, otk)):
        new = qc_plan_api._vswr_progress(factory, task, control, {}, state)
        old = _progress_by_position(factory, task, control, state)
        assert {key: new[key] for key in ("total", "measured", "failed", "units")} == old, (task, state)
    assert [unit["position"] for unit in qc_plan_api._vswr_progress(factory, reduced, control, {}, None)["units"]] == [1, 2]
    assert qc_plan_api._vswr_progress(factory, small, control, {}, otk)["total"] == 3
    assert [unit["verdict"] for unit in qc_plan_api._vswr_progress(factory, small, control, {}, None)["units"]] == ["pass", "fail", "fail"]
    api.statements.clear()
    qc_plan_api._vswr_progress(factory, small, control, {}, None)
    few = len(api.statements)
    api.statements.clear()
    qc_plan_api._vswr_progress(factory, big, control, {}, None)
    # Замеры задания — один SQL, изделия с замером — один SQL (плюс служебные PRAGMA сессий чтения на SQLite).
    assert len(api.statements) == few <= 6, api.statements


def test_passport_can_be_issued_only_after_a_qc_decision_and_never_without_a_passing_measurement_when_the_task_measures(api):
    """«можно выпустить» («По изделиям» и карточка КБ, общий `passportColumn`) — `passport_state == "ready"` с сервера, то же
    правило, что у окна изделия (`qc_items_api.passport_ready` + `withheld_serials`). Владелец: паспорта без годного
    замера нет. Проверка на всех изделиях стенда: «ready» — только с решением ОТК; у задания, которое мерят КСВН, — только с
    годным последним замером (без него — «waiting» с причиной); сданное складу без решения ОТК — никогда."""
    with Session(api.db) as session:
        inspector = _inspector(session)
        ids = _task(session, "ПЗ-0821", "КБ21", "Запущено", ["В работе"] * 4)
        _accept(session, ids[0], inspector)
        _measure(session, ids[0], inspector)                     # решение ОТК + годный замер — можно выпустить
        _accept(session, ids[1], inspector)
        _fail(session, ids[1], inspector)                        # решение ОТК, замер негодный — ждёт
        _measure(session, ids[2], inspector)                     # годный замер без решения ОТК — паспорта нет
        session.commit()
    rows = {row["factory_number"]: row for row in api.items(limit=500, cancelled=True)["rows"]}
    measured_tasks = {row["task_id"] for row in rows.values() if row["vswr"] is not None}
    ready = [row for row in rows.values() if row["passport_state"] == "ready"]
    assert ready
    for row in ready:
        assert row.get("accepted_by") is not None and not row["no_qc"], row["factory_number"]
        if row["task_id"] in measured_tasks:
            assert row["vswr"] is not None and row["vswr"]["verdict"] == "pass", row["factory_number"]
    for row in rows.values():
        if row["no_qc"] or row.get("accepted_by") is None and (row["qc"] or {}).get("state") != "accepted":
            assert row["passport_state"] in (None, "issued"), row["factory_number"]
    assert rows["FRX.831К.1.КБ21.1"]["passport_state"] == "ready"
    assert rows["FRX.831К.1.КБ21.2"]["passport_state"] == "waiting" and rows["FRX.831К.1.КБ21.2"]["vswr_gap"]
    assert rows["FRX.831К.1.КБ21.3"]["passport_state"] is None
    assert rows["FRX.831К.1.КБ2.1"]["no_qc"] and rows["FRX.831К.1.КБ2.1"]["passport_state"] is None   # сдано без ОТК
    # Карточка КБ отвечает так же.
    card = {row["factory_number"]: row["passport_state"] for row in api.card("КБ21")["rows"]}
    assert card == {number: row["passport_state"] for number, row in rows.items() if row["item"] == "КБ21"}


def _big_kb(session, item, tasks, per_task, base):
    """КБ на `tasks` заданий по `per_task` изделий: в каждом задании — принятые коробкой ОТК без паспорта («Принято ОТК»),
    принятые попыткой с годным замером, принятые попыткой без замера (удержаны), негодный замер, брак, в работе."""
    inspector = _inspector(session)
    statuses = ["Принято ОТК"] * (per_task // 2) + ["Брак"] * 2 + ["В работе"] * (per_task - per_task // 2 - 2)
    for n in range(tasks):
        ids = _task(session, f"ПЗ-{base + n}", item, "Запущено", statuses, first_k=1 + n * per_task)
        at = per_task // 2 + 2
        _accept(session, ids[at], inspector)
        _measure(session, ids[at], inspector)
        _accept(session, ids[at + 1], inspector)           # удержан: задание мерят, своего замера нет
        _fail(session, ids[at + 2], inspector)
        _measure(session, ids[0], inspector)
    session.commit()


def test_kb_card_costs_the_same_statements_for_3_or_10_tasks_and_600_or_2000_items(api):
    """Цена всего запроса карточки КБ (страница 200) не растёт с заданиями и изделиями КБ: удержанные — пакетом по всем
    заданиям (`withheld_serials` → `_withheld_batch`), ответ «ждёт ли паспорт» — только изделиям страницы, ЭТК — раз на
    ЭТК за запрос. Раньше карточка брала все принятые коробкой изделия КБ без паспорта и читала правило задание за
    заданием (4+ запроса и ЭТК на задание)."""
    with Session(api.db) as session:
        _big_kb(session, "КБ31", 3, 200, 3100)
        _big_kb(session, "КБ32", 10, 200, 3200)
    counts = {}
    for item in ("КБ31", "КБ32"):
        for offset in (0, 400):
            api.statements.clear()
            started = time.perf_counter()
            card = api.card(item, limit=200, offset=offset)
            spent = time.perf_counter() - started
            assert len(card["rows"]) == 200
            counts[(item, offset)] = len(api.statements)
            print(f"\n/registry/kb {item} ({card['items']} items, {len(card['tasks'])} tasks), offset {offset}: "
                  f"{len(api.statements)} SQL statements, {spent * 1000:.0f} ms ({api.db.dialect.name})")
    assert counts[("КБ32", 0)] == counts[("КБ31", 0)], counts
    assert counts[("КБ32", 400)] == counts[("КБ31", 400)], counts
    assert max(counts.values()) <= 40, counts
    # Ответ тот же, что у «По изделиям»: удержанный — «waiting», принятый с годным замером — «ready».
    rows = {row["factory_number"]: row for row in api.card("КБ32", q="КБ32.10", limit=50)["rows"]}
    flat = {row["factory_number"]: row for row in api.items(q="КБ32.10", limit=100)["rows"]}
    for number, row in rows.items():
        _same(flat[number], row)
    assert rows["FRX.831К.1.КБ32.104"]["passport_state"] == "waiting" and rows["FRX.831К.1.КБ32.104"]["vswr_gap"]
    assert rows["FRX.831К.1.КБ32.103"]["passport_state"] == "ready"


@pytest.mark.parametrize("only_page", [True, False])
def test_withheld_in_one_batch_answers_like_task_by_task(api, only_page):
    """`withheld_serials` пакетом (`_withheld_batch`) отвечает так же, как прежнее чтение задание за заданием
    (`_withheld_by_task`): удержанные, принятые коробкой, без замера, с негодным замером, ЭТК не прочитана."""
    from app.workflows import qc_items_api

    with Session(api.db) as session:
        _big_kb(session, "КБ33", 3, 20, 3300)
        ids = list(session.scalars(select(ProductionSerialRow.id).join(ProductionTaskRow, ProductionTaskRow.id == ProductionSerialRow.task_id)
                                   .where(ProductionTaskRow.item.in_(("КБ33", "КБ4")))))
        task_ids = set(session.scalars(select(ProductionTaskRow.id).where(ProductionTaskRow.item.in_(("КБ33", "КБ4")))))
    factory = lambda: SqlAlchemyProductionReadUnitOfWork(sessionmaker(api.db, expire_on_commit=False))  # noqa: E731
    only = set(ids[::3]) if only_page else set(ids)
    batch = qc_items_api.withheld_serials(factory, None, task_ids, only)
    each = qc_items_api._withheld_by_task(factory, None, task_ids, only)
    assert batch == each and batch

    def broken(_techcards, _task):
        raise coax_vswr_api.EtkUnreadable("ЭТК недоступна")
    original = coax_vswr_api._task_etk
    coax_vswr_api._task_etk = broken
    try:
        unread = qc_items_api.withheld_serials(factory, None, task_ids, only)
        assert unread == qc_items_api._withheld_by_task(factory, None, task_ids, only)
        # ЭТК не прочитана — держится каждое нужное изделие, причина одна.
        assert set(unread) == only and set(unread.values()) == {qc_items_api.ETK_UNREAD}
    finally:
        coax_vswr_api._task_etk = original


def _etk_reader(case):
    """Подмена `coax_vswr_api._task_etk` для случаев (а)–(г) `otk_sample.read_task_etk` без техкарт в базе."""
    from sqlalchemy.exc import OperationalError

    from tests.production.test_qc_items import COAX
    from tests.workflows.test_coax_vswr_api import NORM

    card = {"techcard_id": str(uuid4()), "item_index": "КБ33", "product_name": "Кабель ВЧ", "revision": 1,
            "current_revision": 1, "fallback": None}
    none = {"techcard_id": None, "item_index": "", "product_name": "", "revision": None, "current_revision": None, "fallback": None}
    coax = {"operations": [{"code": "CUT_COAX"}], "build_config": {"coax": COAX["coax"]}, "coaxVswrNorm": NORM}
    harness = {"operations": [{"code": "CUT"}], "build_config": {"ops": []}}

    def read(_techcards, task):
        if case == "unread":
            raise OperationalError("SELECT techcards", {}, Exception("база техкарт не отвечает"))
        if case == "no_card":
            return {}, none, None
        return (coax if case == "vswr" else harness), card, None
    return read


@pytest.mark.parametrize("case", ["vswr", "no_vswr", "unread", "no_card"])
def test_each_etk_case_answers_the_same_in_one_batch_and_task_by_task(api, monkeypatch, case):
    """QC-ETK-UNREAD на PostgreSQL: случаи (а)–(г) `read_task_etk` — пакет (`_withheld_batch`) равен чтению задание за
    заданием; (в) держит каждое изделие с `ETK_UNREAD`, остальные случаи эту причину не дают никогда."""
    from app.workflows.otk_sample import read_task_etk

    with Session(api.db) as session:
        _big_kb(session, "КБ34", 2, 20, 3400)
        ids = set(session.scalars(select(ProductionSerialRow.id).join(ProductionTaskRow, ProductionTaskRow.id == ProductionSerialRow.task_id)
                                  .where(ProductionTaskRow.item.in_(("КБ34", "КБ4")))))
        task_ids = set(session.scalars(select(ProductionTaskRow.id).where(ProductionTaskRow.item.in_(("КБ34", "КБ4")))))
        some = session.get(ProductionTaskRow, next(iter(task_ids)))
        assert some.techcard_id is None   # задания строками, без карточки: (г) — «нет карточки», а не «не прочитана»
    factory = lambda: SqlAlchemyProductionReadUnitOfWork(sessionmaker(api.db, expire_on_commit=False))  # noqa: E731
    techcards = lambda: None  # noqa: E731 — подменённое чтение ЭТК базу техкарт не открывает
    monkeypatch.setattr(coax_vswr_api, "_task_etk", _etk_reader(case))
    expected = {"vswr": "ETK_VSWR", "no_vswr": "ETK_NO_VSWR", "unread": "ETK_UNREAD", "no_card": "ETK_NO_CARD"}[case]
    assert read_task_etk(techcards, some).code == expected
    batch = qc_items_api.withheld_serials(factory, techcards, task_ids, ids)
    assert batch == qc_items_api._withheld_by_task(factory, techcards, task_ids, ids), case
    if case == "unread":
        assert set(batch) == ids and set(batch.values()) == {qc_items_api.ETK_UNREAD}
    else:
        assert qc_items_api.ETK_UNREAD not in batch.values()
    if case in ("vswr", "no_card"):
        assert batch   # задания мерят: принятые без своего годного замера держатся
