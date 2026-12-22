"""Паспорт качества и файл замера СИ печатают время, с которым выданы (0271; ЭТК и комплект ТД —
tests/techcards/test_etk_issued_stamps.py): новая строка получает штамп — стенные часы цеха — при записи, старая, выданная
по прежнему поясу, показывает и печатает свой штамп, а не время, пересчитанное из момента."""

from datetime import UTC, datetime
from uuid import UUID

import pytest
from sqlalchemy import select, text, update

from app.main import app
from app.modules.production.infrastructure import ProductionInstrumentFileRow, ProductionQcReviewRow
from app.modules.production.instrument_characterization import characterization
from app.modules.production.instrument_passport_sheet import _calibrated_at
from app.modules.production.passport_documents import ProductionBatchPassportDocumentRow, ProductionPassportDocumentRow
from app.modules.techcards.infrastructure import TechcardRevisionRow
from app.shared.clock import SHOP_TZ, shop_now, shop_wall
from app.shared.public_url import item_passport_path, public_settings
from app.workflows import coax_public_passport as public_api
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_etk_pinned_revision import _etk, _journal_current, _new_revision
from tests.production.test_instrument_passport import measured_file
from tests.production.test_job_flow_api import _launch as _launch_task
from tests.production.test_qc_items import QUALITY, _caliper, _decide, _hand
from tests.workflows.test_coax_passport_pdf import TEST_SECRET, _accept, _anonymous, _measured, _text
from tests.workflows.test_coax_vswr_api import _as, _launch
from tests.workflows.test_item_passport import _multimeter, _pass_checks
from tests.workflows.test_otk_sample import _accept_batch, _harness

NIGHT = datetime(2026, 12, 15, 23, 30, tzinfo=UTC)          # 00:30 шестнадцатого по часам цеха
# Документ, выданный до смены пояса: 00:20 двадцать третьего прежних часов — 23:20 (летом) накануне по Берлину.
OLD_STAMP = datetime(2026, 9, 23, 0, 20)


@pytest.fixture
def clock():
    """Часы сервера теста; прежняя подмена возвращается."""
    before = app.dependency_overrides.get(shop_now)
    app.dependency_overrides[shop_now] = lambda: NIGHT
    yield lambda moment: app.dependency_overrides.__setitem__(shop_now, lambda: moment)
    if before is None:
        app.dependency_overrides.pop(shop_now, None)
    else:
        app.dependency_overrides[shop_now] = before


def test_the_stamp_is_the_shop_wall_clock_without_a_zone():
    assert shop_wall(NIGHT) == datetime(2026, 12, 16, 0, 30)
    assert shop_wall(datetime(2026, 6, 15, 23, 30, tzinfo=UTC)) == datetime(2026, 6, 16, 1, 30)
    assert shop_wall(datetime(2026, 12, 16, 0, 30)) == datetime(2026, 12, 16, 0, 30)       # без пояса — уже часы цеха


# --- паспорт качества -------------------------------------------------------------------------------------------------


@pytest.fixture
def public(monkeypatch, tmp_path):
    monkeypatch.setenv("ERP_PUBLIC_BASE_URL", "https://erp.example.test")
    monkeypatch.setenv("ERP_PASSPORT_SECRET", TEST_SECRET)
    monkeypatch.setattr(public_api, "PUBLIC_PASSPORT_LIMITS", public_api.PublicPassportLimits(tmp_path / "limits"))


def _rows(factory):
    with factory() as uow:
        return [(row.version, row.issued_local, row.decided_local) for row in uow.session.scalars(
            select(ProductionPassportDocumentRow).order_by(ProductionPassportDocumentRow.version))]


def test_a_passport_keeps_its_issue_and_decision_stamps_through_the_page_the_lists_and_a_reissue(
        production_api, public, clock):  # noqa: F811
    client, _ = production_api
    clock(datetime(2026, 9, 22, 9, 0))
    task, _passport, first, _instrument = _measured(client)
    factory = app.state.production_uow_factory
    base = f"/api/production/vswr/tasks/{task['id']}/serials/1/passport"
    passport = client.get(base).json()
    # Новый паспорт: штампы — часы цеха; лист, страница и JSON — как и были бы без них.
    assert _rows(factory) == [(1, datetime(2026, 9, 22, 9, 0), datetime(2026, 9, 22, 9, 0))]
    assert passport["inspected_at"] == "2026-09-22T09:00:00"

    # Тот же паспорт, выданный до смены пояса: на листе — 23.09.2026.
    issued = datetime(2026, 9, 23, 1, 40)
    with factory() as uow:
        uow.session.execute(update(ProductionPassportDocumentRow).values(issued_local=issued, decided_local=OLD_STAMP))
        uow.commit()
    shown = client.get(base).json()
    assert shown["inspected_at"] == shown["checks"][0]["inspected_at"] == "2026-09-23T00:20:00"
    assert shown["certificate"]["issued_on"] == shown["certificate"]["made_on"] == "2026-09-23"
    assert {**shown, "inspected_at": 0, "checks": 0, "certificate": 0} == {**passport, "inspected_at": 0, "checks": 0, "certificate": 0}
    assert client.get(base + ".pdf").content == first.content       # выданный лист — те же байты
    [kb] = client.get("/api/production/passports/project", params={"project": "591K.3"}).json()["kbs"]
    assert kb["items"][0]["issued_local"] == "2026-09-23T01:40:00"
    [project] = client.get("/api/production/passports").json()["projects"]
    assert project["last_issued"] == "2026-09-23"

    # Перевыпуск: лист строится заново — с прежним временем решения; выдан он сейчас.
    clock(NIGHT)
    done = client.post(base + "/reissue", json={"reason": "Графики вне полосы"})
    assert done.status_code == 200, done.text
    assert _rows(factory) == [(1, issued, OLD_STAMP), (2, datetime(2026, 12, 16, 0, 30), OLD_STAMP)]
    sheet = _text(client.get(base + ".pdf").content)
    assert "23.09.2026" in sheet and "22.09.2026" not in sheet

    _anonymous()
    page = client.get(item_passport_path(passport["product"]["factory_number"], public_settings()))
    assert page.status_code == 200 and "23.09.2026" in page.text and "22.09.2026" not in page.text


def test_the_electronic_passport_of_an_unread_etk_shows_the_day_on_the_sheet():
    from types import SimpleNamespace

    view = public_api.public_archived(SimpleNamespace(factory_number="FRX.1"), SimpleNamespace(name="", project=""),
                                      (b"%PDF", "x.pdf", OLD_STAMP))
    assert view["date"] == "23.09.2026"


def test_the_decision_stamp_replaces_only_the_dates_of_the_same_decision():
    from types import SimpleNamespace

    from app.workflows.coax_passport_archive import decision_stamp, printed_as_issued

    moment = "2026-09-22T23:20:00+02:00"
    item = {"kind": "item", "inspected_at": moment, "approval": {"head": "Н", "date": "2026-09-22"},
            "acceptance": {"mode": "items", "decided_at": moment, "concession": {"disposed_at": "2026-09-25T10:00:00+02:00"}},
            "certificate": {"issued_on": "2026-09-22", "made_on": "2026-09-20", "made_on_source": "task"}, "checks": []}
    document = SimpleNamespace(decided_local=OLD_STAMP)
    shown = printed_as_issued(item, document)
    assert (shown["inspected_at"], shown["acceptance"]["decided_at"], shown["approval"]) == (
        "2026-09-23T00:20:00", "2026-09-23T00:20:00", {"head": "Н", "date": "2026-09-23"})
    assert shown["certificate"] == {"issued_on": "2026-09-23", "made_on": "2026-09-20", "made_on_source": "task"}
    assert shown["acceptance"]["concession"] == item["acceptance"]["concession"] and item["inspected_at"] == moment
    # Не выдан или выдан с тем же временем — тот же объект.
    assert printed_as_issued(item, None) is item
    assert printed_as_issued(item, SimpleNamespace(decided_local=decision_stamp(item))) is item
    # Замер сборки и приёмка — разные решения: штамп хранит решение листа (замер), приёмка не трогается.
    coax = {**item, "inspected_at": "2026-09-21T10:00:00+02:00", "checks": [{"inspected_at": "2026-09-21T10:00:00+02:00"}, {"kind": "x"}]}
    shown = printed_as_issued(coax, document)
    assert shown["checks"] == [{"inspected_at": "2026-09-23T00:20:00"}, {"kind": "x"}] and shown["acceptance"] == item["acceptance"]
    # Выборка партии: времени решения нет — на листе день выдачи.
    sample = {"inspected_at": None, "certificate": {"issued_on": "2026-12-30"}}
    assert decision_stamp(sample) is None
    assert printed_as_issued(sample, document) == {"inspected_at": None, "certificate": {"issued_on": "2026-09-23"}}


def test_the_item_cards_name_the_stamp_of_the_issued_passport(production_api, public, clock):  # noqa: F811
    client, _ = production_api
    clock(datetime(2026, 9, 22, 9, 0))
    task, passport, _first, _instrument = _measured(client)
    with app.state.production_uow_factory() as uow:
        uow.session.execute(update(ProductionPassportDocumentRow).values(issued_local=OLD_STAMP))
        uow.commit()
        serial = uow.serials.by_position(UUID(task["id"]), 1)
    item = client.get(f"/api/production/qc/items/{serial.id}").json()["item"]
    assert (item["passport_issued_local"], item["passport_issued_at"][:10]) == ("2026-09-23T00:20:00", "2026-09-22")
    [group] = client.get("/api/production/registry").json()["groups"]
    card = client.get("/api/production/registry/kb", params={"project": group["project"], "item": "КБ1"}).json()
    row = next(row for row in card["rows"] if row["factory_number"] == passport["product"]["factory_number"])
    assert row["passport"]["issued_local"] == "2026-09-23T00:20:00"
    _accept(task, status="В работе")          # паспорт сегодня не выдаётся — выданный раньше виден как история
    base = f"/api/production/vswr/tasks/{task['id']}/serials/1/passport"
    assert client.get(base).json()["archived"]["issued_local"] == "2026-09-23T00:20:00"


def _batch_rows(factory):
    with factory() as uow:
        return [(row.version, row.issued_local, row.decided_local) for row in uow.session.scalars(
            select(ProductionBatchPassportDocumentRow).order_by(ProductionBatchPassportDocumentRow.version))]


def test_a_batch_passport_keeps_its_stamps_through_the_page_the_list_and_a_reissue(production_api, public, clock):  # noqa: F811
    client, _ = production_api
    clock(datetime(2026, 9, 22, 9, 0))
    _as(QUALITY)
    task = _launch(client, _harness({"mode": "none"}, index="КБ4"), key="batch-stamps", quantity=2)
    _hand(task, 2)
    assert _accept_batch(client, task).status_code == 200
    base, factory = f"/api/production/qc/tasks/{task['id']}/batch-passport", app.state.production_uow_factory
    first = client.get(base + ".pdf")
    assert first.status_code == 200
    assert _batch_rows(factory) == [(1, datetime(2026, 9, 22, 9, 0), datetime(2026, 9, 22, 9, 0))]
    passport = client.get(base).json()
    assert passport["inspected_at"] == "2026-09-22T09:00:00" and passport["archive"][0]["issued_local"] == "2026-09-22T09:00:00"

    # Тот же паспорт, выданный до смены пояса.
    issued = datetime(2026, 9, 23, 1, 40)
    with factory() as uow:
        uow.session.execute(update(ProductionBatchPassportDocumentRow).values(issued_local=issued, decided_local=OLD_STAMP))
        uow.commit()
    shown = client.get(base).json()
    assert shown["inspected_at"] == shown["acceptance"]["decided_at"] == "2026-09-23T00:20:00"
    assert shown["certificate"]["issued_on"] == "2026-09-23" and shown["archive"][0]["issued_local"] == "2026-09-23T01:40:00"
    assert client.get(base + ".pdf").content == first.content
    [kb] = client.get("/api/production/passports/project", params={"project": "591K.3"}).json()["kbs"]
    assert kb["batch"]["issued_local"] == "2026-09-23T01:40:00"

    clock(NIGHT)
    done = client.post(base + "/reissue", json={"reason": "Графики вне полосы"})
    assert done.status_code == 200, done.text
    assert _batch_rows(factory) == [(1, issued, OLD_STAMP), (2, datetime(2026, 12, 16, 0, 30), OLD_STAMP)]
    assert client.get(base).json()["inspected_at"] == "2026-09-23T00:20:00"
    sheet = _text(client.get(base + ".pdf").content)
    assert "23.09.2026" in sheet and "22.09.2026" not in sheet
    number = shown["numbers"]["first"]
    _anonymous()
    page = client.get(item_passport_path(number, public_settings()))
    assert page.status_code == 200 and "23.09.2026" in page.text and "22.09.2026" not in page.text


def test_the_migration_restores_the_decision_the_batch_sheet_prints(production_api, public, clock):  # noqa: F811
    """0271 восстанавливает решение старого паспорта на партию по журналу ОТК — то же, что печатает лист: принятое по
    одному позже партии, отбраковка и доработка в него не входят."""
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    from tests.migrations.test_migration_0271 import MIGRATION
    from tests.workflows.test_qc_batch_accept import _post, _sift, _window

    client, _ = production_api
    clock(datetime(2026, 9, 22, 9, 0))
    _as(QUALITY)
    task = _launch(client, _harness({"mode": "all"}), key="batch-decision", quantity=6)
    _hand(task, 6)
    tools = (_caliper(client), _multimeter(client))
    first = _window(client, task)["items"][0]
    single = _decide(client, first["serial_id"], _pass_checks(client, first["serial_id"], *tools, first["number"]), "accept")
    assert single.status_code == 200, single.text
    clock(datetime(2026, 9, 22, 10, 15))
    window = _window(client, task)
    second, third, *_rest = window["items"]
    accepted = _post(client, task, window["task"]["version"], [
        _sift(second, "rework", {"code": "4.13.1", "location": "Х1"}), _sift(third, "reject", {"code": "4.1.1", "location": "Х2"}),
    ], items=[item["serial_id"] for item in window["items"]])
    assert accepted.status_code == 200 and accepted.json()["accepted"] == 3, accepted.text
    with app.state.production_uow_factory() as uow:      # остальные решения — позже приёмки партии
        for serial, minute in ((first, 45), (second, 50), (third, 55)):
            uow.session.execute(update(ProductionQcReviewRow).where(ProductionQcReviewRow.serial_id == UUID(serial["serial_id"]))
                                .values(decided_at=datetime(2026, 9, 22, 11, minute)))
        uow.commit()
    clock(datetime(2026, 9, 22, 12, 30))
    base = f"/api/production/qc/tasks/{task['id']}/batch-passport"
    assert client.get(base + ".pdf").status_code == 200
    passport = client.get(base).json()
    assert passport["quantity"] == 3 and passport["inspected_at"] == "2026-09-22T10:15:00"

    with app.state.production_uow_factory() as uow:
        connection = uow.session.connection()
        with Operations.context(MigrationContext.configure(connection)):
            [restored] = MIGRATION._batch_decisions().values()
    assert restored[:19] == "2026-09-22 10:15:00"


# --- «Мои задания» и трек проекта --------------------------------------------------------------------------------------


def test_the_task_etk_gives_the_fitter_the_stamp_of_the_revision(production_api):  # noqa: F811
    client, _ = production_api
    task = _launch_task(client)
    _journal_current(task["techcard_id"])
    with app.state.techcards_uow_factory() as uow:
        uow.session.execute(update(TechcardRevisionRow).values(issued_local=OLD_STAMP))
        uow.commit()
    shown = _etk(client, task)["card"]
    assert (shown["revision"], shown["revision_local"]) == (1, "2026-09-23T00:20:00")
    # Новая ревизия карты: номер и дата на листе — одной и той же ревизии.
    _new_revision(task["techcard_id"], "rev-2")
    shown = _etk(client, task)["card"]
    assert (shown["revision"], shown["revision_local"]) == (2, "2026-09-22T09:00:00")


def test_the_project_track_shows_the_stamp_and_orders_by_the_moment():
    from types import SimpleNamespace

    from app.modules.techcards.project_cards import TechcardStatus
    from app.workflows.project_track import project_track

    created, moment = datetime(2026, 9, 22, 21, 0, tzinfo=UTC), datetime(2026, 9, 22, 21, 20, tzinfo=UTC)
    card = SimpleNamespace(project="591К.3", item_index="КБ1", created_at=created, status=TechcardStatus.ISSUED, revision=1,
                           issued_at=moment, issued_local=OLD_STAMP)
    kitset = SimpleNamespace(project="591К.3", created_at=created, updated_at=datetime(2026, 9, 22, 21, 40, tzinfo=UTC))

    class Techcards:
        kitsets = SimpleNamespace(get=lambda _project: kitset)
        techcards = SimpleNamespace(for_project=lambda _project: [card])

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return None

    entries = [entry.payload() for entry in project_track("591К.3", techcards=Techcards)]
    assert [entry["kind"] for entry in entries] == ["Карточка проекта из расчёта", "Техкарта изделия", "Техкарта выдана", "Карточка проекта"]
    assert [entry.get("at_local") for entry in entries] == [None, None, "2026-09-23T00:20:00", None]
    assert entries[2]["at"] == moment.isoformat() and "at_local" not in entries[0]


# --- файл замера СИ ----------------------------------------------------------------------------------------------------


def test_a_measurement_file_keeps_the_day_and_the_calibration_time_of_its_passport(production_api):  # noqa: F811
    header = "! captured=2026-12-15T23:30:00+00:00; calibration=2026-12-15T22:58:00+00:00\n"
    file = measured_file(header=header)
    before = characterization(file)
    assert (before.measured_on.isoformat(), _calibrated_at(before)) == ("2026-12-16", "15.12.2026, 23:58")
    factory = app.state.production_uow_factory
    with factory() as uow:
        user = uow.session.scalar(text("SELECT id FROM identity_users LIMIT 1"))
        file = type(file)(**{**file.__dict__, "uploaded_by": UUID(user)})
        uow.instrument_files.add(file)
        uow.commit()
    with factory() as uow:
        stored = uow.instrument_files.get(file.instrument_id, file.id)
        assert (stored.measured_local, stored.calibrated_local) == (datetime(2026, 12, 16, 0, 30), datetime(2026, 12, 15, 23, 58))
        assert characterization(stored) == characterization(type(file)(**{**file.__dict__, "uploaded_by_name": stored.uploaded_by_name}))
        # Файл, замеренный до смены пояса: паспорт показывает свои день и время, заголовок файла не пересчитывается.
        uow.session.execute(update(ProductionInstrumentFileRow).values(
            measured_local=datetime(2026, 12, 17, 0, 10), calibrated_local=datetime(2026, 12, 16, 1, 58)))
        uow.commit()
    with factory() as uow:
        old = characterization(uow.instrument_files.get(file.instrument_id, file.id))
    assert (old.measured_on.isoformat(), _calibrated_at(old), old.measurement_date) == (
        "2026-12-17", "16.12.2026, 01:58", "Замер 17.12.26")
    assert old.comments == before.comments


def test_the_shop_zone_of_these_tests_is_berlin():
    assert SHOP_TZ.key == "Europe/Berlin"      # числа выше — по Берлину
