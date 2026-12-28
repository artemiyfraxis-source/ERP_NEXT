from dataclasses import replace
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
from app.modules.production.plan_application import AddPlanEventCommand, add_plan_event
from app.modules.techcards.application import LoadOperationLibraryCommand, load_operation_library
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.project_cards import TechcardStatus
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import create_schema
from app.modules.techcards.etk_builder import ETK_VERSION, document_route
from app.workflows.techcards_all import format_report, refresh, generate
from tests.factories import Actor
from tests.techcards.calc_sheets import FakeSheets, calc_sheets


ROOT = Path(__file__).resolve().parents[2]
LIBRARY = json.loads((ROOT / "data" / "techcard-library.json").read_text(encoding="utf-8"))
FIXTURES = json.loads((ROOT / "tests" / "techcards" / "fixtures" / "current-etk.json").read_text(encoding="utf-8"))
CONFIG = FIXTURES["files"]["kit-708К.2-КБ1.json"]["payload"]["config"]
# What the generator answers instead of a card (frontend/src/tcGenStripStops.test.ts keeps the texts equal to its own).
STRIP_STOPS = json.loads((ROOT.parent / "frontend" / "src" / "__fixtures__" / "stripStops.json").read_text(encoding="utf-8"))
NOW = datetime(2026, 9, 29, 22, 0)
ACTOR = Actor(id=UUID("50000000-0000-0000-0000-000000000001"), name="пакетная генерация ТК", department="")
STATE = ("production_uow_factory", "techcards_uow_factory")


@pytest.fixture()
def state():
    """Проекты 708К.4 (КБ1, КБ2), 709К.1 и 710К.1 (по КБ1, КБ2), заведённые из расчёта, и библиотека операций."""
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    app.state.production_uow_factory = lambda: SqlAlchemyProductionUnitOfWork(sessions)
    app.state.techcards_uow_factory = lambda: SqlAlchemyTechcardsUnitOfWork(sessions)
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=ACTOR, email="engineer@example.test", roles=frozenset({"engineer"}), permissions={"projects": "edit"},
    )
    client = TestClient(app)
    for number in ("708К.4", "709К.1", "710К.1"):
        app.state.kitset_sheets_reader = FakeSheets(calc_sheets(project_cell=number))
        loaded = client.post("/api/techcards/kitsets/load", json={
            "url": f"https://docs.google.com/spreadsheets/d/1calc-{number}/edit",
        })
        assert loaded.status_code == 200, loaded.text
    del app.state.kitset_sheets_reader
    load_operation_library(LoadOperationLibraryCommand(
        templates=tuple(LIBRARY["templates"]), actor=ACTOR, now=NOW,
    ), app.state.techcards_uow_factory())
    yield SimpleNamespace(
        techcards_uow_factory=app.state.techcards_uow_factory,
        production_uow_factory=app.state.production_uow_factory,
    )
    app.dependency_overrides.pop(authenticated_principal, None)
    for name in STATE:
        delattr(app.state, name)
    engine.dispose()


def _cards(state) -> dict[tuple[str, str], object]:
    with state.techcards_uow_factory() as uow:
        return {(card.project, card.item_index): card for card in uow.techcards.list()}


def _plan(state, project: str, **fields) -> None:
    add_plan_event(AddPlanEventCommand(
        project=project, blocker=fields.pop("blocker", ""), text=fields.pop("text", ""), deadline=None,
        known_projects=(project,), actor=ACTOR, now=NOW, **fields,
    ), state.production_uow_factory())


def test_generate_builds_and_issues_only_where_a_techcard_is_missing_and_skips_shipped_but_not_hold(state):
    _plan(state, "709К.1", kind="block", blocker="СТОП", text="ждём заказчика")
    _plan(state, "710К.1", kind="stage", item_index="КБ2", value="Отгружено")
    asked = []

    def generator(payload):
        asked.extend(item["bom"]["index"] for item in payload["items"])
        assert {"templates", "op", "ter", "coax", "wire_dia", "kab_coax", "archived"} <= set(payload["refs"])
        return {"items": [{"key": item["key"], "config": CONFIG, "error": "", "warnings": []} for item in payload["items"]]}

    report = generate(state, generator, None, actor=ACTOR, now=NOW, apply=True)
    assert asked == ["КБ1", "КБ2", "КБ1", "КБ2", "КБ1"]  # 709К.1 на СТОПе — в работе, 710К.1 КБ2 отгружена
    assert [line.split(" — ")[0] for line in report.done] == ["708К.4 КБ1", "708К.4 КБ2", "709К.1 КБ1", "709К.1 КБ2", "710К.1 КБ1"]
    assert report.skipped == {"КБ отгружена": ["710К.1 КБ2"]}
    # Как кнопка «Создать»: собранная ЭТК сразу выдана — её правят по операциям.
    built = _cards(state)[("710К.1", "КБ1")]
    assert (built.status, built.revision) == (TechcardStatus.ISSUED, 1)
    assert built.document["operations"] and built.product_name == "Жгут питания"

    again = generate(state, generator, None, actor=ACTOR, now=NOW, apply=True)
    assert again.done == [] and asked == ["КБ1", "КБ2", "КБ1", "КБ2", "КБ1"]
    assert again.skipped["ЭТК уже выдана"] == ["708К.4 КБ1", "708К.4 КБ2", "709К.1 КБ1", "709К.1 КБ2", "710К.1 КБ1"]


def test_only_limits_generation_to_the_loaded_project(state):
    """Загрузка по одному (projects_import.py load): ТК только загружаемого проекта, остальные не трогаются."""
    asked = []

    def generator(payload):
        asked.extend(item["bom"]["index"] for item in payload["items"])
        return {"items": [{"key": item["key"], "config": CONFIG, "error": "", "warnings": []} for item in payload["items"]]}

    report = generate(state, generator, None, actor=ACTOR, now=NOW, apply=True, only={"710К.1"})
    assert [line.split(" — ")[0] for line in report.done] == ["710К.1 КБ1", "710К.1 КБ2"]
    assert asked == ["КБ1", "КБ2"]
    assert {project for project, _index in _cards(state)} == {"710К.1"}


def test_a_build_that_cannot_be_issued_stays_a_draft_and_is_rebuilt_next_time(state):
    no_length = {**CONFIG, "wires": [{**wire, "length": 0} for wire in CONFIG["wires"]]}

    def generator(payload):
        return {"items": [{"key": item["key"], "config": no_length, "error": "", "warnings": []} for item in payload["items"]]}

    report = generate(state, generator, None, actor=ACTOR, now=NOW, apply=True)
    assert report.done == []
    assert any(line.startswith("708К.4 КБ1: собран черновик (операций ") and "не выдан — Не указана длина резки" in line
               for line in report.failed)
    draft = _cards(state)[("708К.4", "КБ1")]
    assert draft.status is TechcardStatus.DRAFT and draft.document

    rerun = generate(state, lambda payload: {"items": [
        {"key": item["key"], "config": CONFIG, "error": "", "warnings": []} for item in payload["items"]
    ]}, None, actor=ACTOR, now=NOW, apply=True)
    assert "708К.4 КБ1" in [line.split(" — ")[0] for line in rerun.done]
    assert _cards(state)[("708К.4", "КБ1")].status is TechcardStatus.ISSUED


def test_a_held_build_stays_a_draft_with_its_reason_and_the_rest_of_the_batch_is_issued(state):
    """Обход 08.12: пакет выдавал ЭТК, где контакты состава не вошли ни в одну операцию. Генератор возвращает `hold` —
    черновик собирается, но не выдаётся; остальные сборки пакета выдаются как обычно."""
    reason = "Состав КБ не вошёл в операции: SXH-001T-P0.6 × 8 — контакт"

    def generator(payload):
        return {"items": [{"key": item["key"], "config": CONFIG, "error": "", "warnings": [],
                           **({"hold": reason} if (item["bom"]["project"], item["bom"]["index"]) == ("708К.4", "КБ1") else {})}
                          for item in payload["items"]]}

    dry = generate(state, generator, None, actor=ACTOR, now=NOW, apply=False)
    assert dry.held == [f"708К.4 КБ1: будет собран черновиком, не выдан — {reason}"]
    assert "708К.4 КБ1" not in [line.split(" — ")[0] for line in dry.done]

    report = generate(state, generator, None, actor=ACTOR, now=NOW, apply=True)
    assert len(report.held) == 1
    assert report.held[0].startswith("708К.4 КБ1: собран черновик (операций ") and report.held[0].endswith(f"не выдан — {reason}")
    assert "708К.4 КБ1" not in [line.split(" — ")[0] for line in report.done]
    assert "708К.4 КБ2" in [line.split(" — ")[0] for line in report.done]
    cards = _cards(state)
    assert cards[("708К.4", "КБ1")].status is TechcardStatus.DRAFT and cards[("708К.4", "КБ1")].document
    assert cards[("708К.4", "КБ2")].status is TechcardStatus.ISSUED
    text = format_report("ТК", report, apply=True, done_title="Выдано")
    assert "Собрано черновиком, не выдано: 1" in text and reason in text


def test_a_build_with_an_open_server_warning_stays_a_draft_listed_with_its_warning(state, monkeypatch):
    """RD9 review 2 (coordinator 10.12.2026): the bulk path issues only cards without open warnings; the rest stay
    drafts and the run's result lists them with their warnings."""
    from app.modules.techcards import application

    warned = "Операция 2 (PRS_TERMINAL_auto): нет нормы терминала 39000038 для провода 16AWG"
    real = application.build_etk

    def build(config, *args, **kwargs):
        built = real(config, *args, **kwargs)
        return {**built, "warnings": [*built.get("warnings", []), warned]} if config.get("_test_warn") else built

    monkeypatch.setattr(application, "build_etk", build)

    def generator(payload):
        return {"items": [{"key": item["key"], "error": "", "warnings": [],
                           "config": {**CONFIG, "_test_warn": (item["bom"]["project"], item["bom"]["index"]) == ("708К.4", "КБ1")}}
                          for item in payload["items"]]}

    report = generate(state, generator, None, actor=ACTOR, now=NOW, apply=True)

    assert len(report.held) == 1
    assert report.held[0].startswith("708К.4 КБ1: собран черновик (операций ")
    assert report.held[0].endswith(f"не выдан — непринятые предупреждения (1): {warned}")
    assert "708К.4 КБ1" not in [line.split(" — ")[0] for line in report.done]
    cards = _cards(state)
    assert cards[("708К.4", "КБ1")].status is TechcardStatus.DRAFT
    assert cards[("708К.4", "КБ2")].status is TechcardStatus.ISSUED
    assert warned in format_report("ТК", report, apply=True, done_title="Выдано")


def test_generator_errors_are_reported_and_leave_no_card(state):
    def generator(payload):
        return {"items": [{"key": item["key"], "config": None, "error": error, "warnings": []}
                          for item, error in zip(payload["items"], ("Укажите длину кабелей.", "Выберите шаблон хотя бы для одной операции."))]
                + [{"key": item["key"], "config": None, "error": "", "warnings": []} for item in payload["items"][2:]]}

    report = generate(state, generator, None, actor=ACTOR, now=NOW, apply=True)
    assert report.failed[:2] == [
        "708К.4 КБ1: Укажите длину кабелей.",
        "708К.4 КБ2: генератору не из чего собрать операции — в составе нет проводов, разъёмов или контактов",
    ]
    assert report.failed[2] == "709К.1 КБ1: генератор не вернул конфигурацию"
    assert _cards(state) == {}


@pytest.mark.parametrize("stop", [name for name in STRIP_STOPS if name != "_comment"])
def test_a_card_without_a_number_for_the_strip_is_held_by_the_bulk_run(state, stop):
    """Nothing to set the stripper to: the generator answers with an error and no card. A run with `apply` makes and issues nothing for
    that KB — a draft of an earlier run stays as it was — says why, and goes on with the others. The run reads no warnings of the
    generator: as a warning this would have been issued."""
    first = ("708К.4", "КБ1")

    def run(answer):
        def generator(payload):
            return {"items": [{"key": item["key"], "warnings": [], **(answer if (item["bom"]["project"], item["bom"]["index"]) == first
                                                                       else {"config": CONFIG, "error": ""})} for item in payload["items"]]}
        return generate(state, generator, None, actor=ACTOR, now=NOW, apply=True, only={"708К.4"})

    refused = {"config": None, "error": STRIP_STOPS[stop]}
    report = run(refused)
    assert (report.failed, report.held, [line.split(" — ")[0] for line in report.done]) == ([f"708К.4 КБ1: {STRIP_STOPS[stop]}"], [], ["708К.4 КБ2"])
    assert set(_cards(state)) == {("708К.4", "КБ2")}

    run({"config": CONFIG, "error": "", "hold": "проверить"})
    draft = _cards(state)[first]
    assert draft.status is TechcardStatus.DRAFT and draft.document
    assert run(refused).failed == [f"708К.4 КБ1: {STRIP_STOPS[stop]}"]
    kept = _cards(state)[first]
    assert (kept.status, kept.version, kept.revision, kept.document) == (draft.status, draft.version, draft.revision, draft.document)


def test_refresh_rebuilds_issued_etks_of_an_older_builder(state):
    generate(state, lambda payload: {"items": [
        {"key": item["key"], "config": CONFIG, "error": "", "warnings": []} for item in payload["items"]
    ]}, None, actor=ACTOR, now=NOW, apply=True)
    stale = _cards(state)[("710К.1", "КБ1")]
    old_document = {**stale.document, "schema_version": 1}
    for operation in old_document["operations"]:
        operation["result"] = [{**row, "norm": ""} for row in operation["result"]]
    with state.techcards_uow_factory() as uow:
        uow.techcards.save(replace(stale, document=old_document))
        uow.commit()

    dry = refresh(state, actor=ACTOR, now=NOW, apply=False)
    assert dry.done == ["710К.1 КБ1"]
    report = refresh(state, actor=ACTOR, now=NOW, apply=True)
    assert report.done == ["710К.1 КБ1 — ревизия 2"] and report.failed == []
    rebuilt = _cards(state)[("710К.1", "КБ1")]
    assert rebuilt.document["schema_version"] == ETK_VERSION
    assert all(row["norm"] for operation in rebuilt.document["operations"] for row in operation["result"]
               if operation["type"] != "splice")
    assert _cards(state)[("708К.4", "КБ1")].revision == 1  # собранную этим сборщиком не трогаем
    assert refresh(state, actor=ACTOR, now=NOW, apply=True).done == []


def test_refresh_keeps_the_generator_screen_warnings_and_the_wording_edition_of_the_input(state):
    """L07: `formWarnings` / `etkWording` live in the card's input, not in `build_config` — the rebuild of an older ETK keeps them."""
    generate(state, lambda payload: {"items": [
        {"key": item["key"], "config": CONFIG, "error": "", "warnings": []} for item in payload["items"]
    ]}, None, actor=ACTOR, now=NOW, apply=True)
    stale = _cards(state)[("710К.1", "КБ1")]
    screen = "• «Провод X» (0.5 мм²) вне диапазона терминала A «Контакт Y» (0.08–0.35 мм²)"
    with state.techcards_uow_factory() as uow:
        uow.techcards.save(replace(stale, document={**stale.document, "schema_version": 1},
                                   inputs={**(stale.inputs or CONFIG), "formWarnings": [screen], "etkWording": 1}))
        uow.commit()

    report = refresh(state, actor=ACTOR, now=NOW, apply=True)

    assert report.failed == [] and report.done == ["710К.1 КБ1 — ревизия 2"]
    rebuilt = _cards(state)[("710К.1", "КБ1")]
    assert screen in rebuilt.document["warnings"]
    assert rebuilt.inputs["formWarnings"] == [screen] and rebuilt.inputs["etkWording"] == 1
    assert "formWarnings" not in rebuilt.document["build_config"] and "etkWording" not in rebuilt.document["build_config"]


def test_refresh_makes_no_revision_for_a_version_2_etk_its_route_is_derived_on_read(state):
    """ЭТК версии 3 отличается только схемой полуфабрикатов (route): выданные версии 2 не пересобираются."""
    generate(state, lambda payload: {"items": [
        {"key": item["key"], "config": CONFIG, "error": "", "warnings": []} for item in payload["items"]
    ]}, None, actor=ACTOR, now=NOW, apply=True)
    card = _cards(state)[("710К.1", "КБ1")]
    assert card.document["route"]["final"] == f"b{len(CONFIG['ops'])}"
    old_document = {key: value for key, value in card.document.items() if key != "route"} | {"schema_version": 2}
    with state.techcards_uow_factory() as uow:
        uow.techcards.save(replace(card, document=old_document))
        uow.commit()

    assert refresh(state, actor=ACTOR, now=NOW, apply=False).done == []
    assert refresh(state, actor=ACTOR, now=NOW, apply=True).done == []
    stored = _cards(state)[("710К.1", "КБ1")]
    assert stored.revision == card.revision and "route" not in stored.document
    assert document_route(stored.document) == card.document["route"]



def test_a_partner_project_in_a_bulk_run_never_reads_google(state):
    """A project from the partner's ERP (`calc_source` «partner:<№>») has no Google calc: no reader call, no note."""
    with state.techcards_uow_factory() as uow:
        kitset = uow.kitsets.get("710К.1")
        uow.kitsets.save(replace(kitset, calc_source="partner:710К.1", version=kitset.version + 1, assemblies=tuple(
            replace(assembly, calc_ops=()) for assembly in kitset.assemblies)))
        uow.commit()
    reads = []

    class Reader:
        def read_sheets(self, spreadsheet_id, names):
            reads.append(spreadsheet_id)
            return "", {}

    def generator(payload):
        return {"items": [{"key": item["key"], "config": CONFIG, "error": "", "warnings": []} for item in payload["items"]]}

    report = generate(state, generator, Reader(), actor=ACTOR, now=NOW, apply=True, only={"710К.1"})
    assert reads == [] and report.notes == []
    assert [line.split(" — ")[0] for line in report.done] == ["710К.1 КБ1", "710К.1 КБ2"]
    generate(state, generator, Reader(), actor=ACTOR, now=NOW, apply=True, only={"709К.1"})
    assert len(reads) == 1  # a calc project still reads its sheets
