from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.references.technology import FOR_SEVERAL, UNKNOWN_COPPER, UNSAID, TerminalRecord
from app.workflows.instrument_catalog import SqlAlchemyInstrumentReferencesUnitOfWork
from app.workflows.techcard_build import enrich_terminal_norms
from app.shared.clock import shop_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import create_schema
from tests.factories import Actor


@pytest.fixture()
def references_api():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    app.state.references_uow_factory = lambda: SqlAlchemyInstrumentReferencesUnitOfWork(sessions)
    actor = Actor(
        id=UUID("10000000-0000-0000-0000-000000000001"),
        name="Администратор",
        department="ERP",
    )
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=actor,
        email="admin@example.test",
        roles=frozenset({"admin"}),
        permissions={"erpref": "edit", "procurement": "edit"},
    )
    app.dependency_overrides[shop_now] = lambda: datetime(2026, 9, 22, 10, 0)
    yield TestClient(app)
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(shop_now, None)
    del app.state.references_uow_factory
    engine.dispose()


def test_replaces_both_editable_maps_atomically(references_api):
    response = references_api.put("/api/references/maps", json={
        "suppliers": [{"key": "https://www.Example.ru/catalog", "value": "ООО Поставщик"}],
        "countries": [{"key": "  Fraxis  ", "value": "Россия"}],
        "gost_awg": [{"key": "0,35", "value": "22"}],
    })
    fetched = references_api.get("/api/references/maps")
    duplicate = references_api.put("/api/references/maps", json={
        "suppliers": [
            {"key": "example.ru", "value": "Первый"},
            {"key": "www.example.ru/path", "value": "Второй"},
        ],
        "countries": [],
        "gost_awg": [],
    })

    assert response.status_code == 200
    assert fetched.json() == {
        "suppliers": [{"key": "https://www.Example.ru/catalog", "value": "ООО Поставщик"}],
        "countries": [{"key": "Fraxis", "value": "Россия"}] + _seed_countries(),  # saved rows, then the seed
        "gost_awg": [],  # follows «Сечения AWG ↔ мм²», a maps save does not write it (10.10.2026)
        "can_edit": {"suppliers": True, "gost_awg": False},
    }
    assert duplicate.status_code == 422
    assert references_api.get("/api/references/maps").json() == fetched.json()


def test_blank_rows_are_dropped_and_literal_supplier_keys_are_kept(references_api):
    """RF-2 (a wholly empty row is no row; a half-filled one is refused — test_refs_server_1227.py) and RF-1 (supplierKey_
    keeps «Склад»/«Вода» literals)."""
    response = references_api.put("/api/references/maps", json={
        "suppliers": [
            {"key": "", "value": ""}, {"key": "Склад", "value": "Склад"}, {"key": "Вода", "value": "ООО \"Польза природы\""},
        ],
        "countries": [{"key": "  ", "value": " "}],
        "gost_awg": [{"key": "", "value": ""}],
    })

    assert response.status_code == 200
    assert response.json()["suppliers"] == [
        {"key": "Склад", "value": "Склад"}, {"key": "Вода", "value": "ООО \"Польза природы\""},
    ]
    assert response.json()["countries"] == _seed_countries() and response.json()["gost_awg"] == []


def _seed_countries():
    from app.modules.references.domain import COUNTRY_BY_MANUFACTURER
    return [{"key": key, "value": value} for key, value in COUNTRY_BY_MANUFACTURER]


def test_nothing_saved_shows_the_supplymap_seed(references_api):
    maps = references_api.get("/api/references/maps").json()

    assert {"key": "фраксис", "value": "Склад"} in maps["suppliers"]
    assert {"key": "chipdip.ru", "value": "АО \"ЧИП И ДИП\""} in maps["suppliers"]
    assert maps["countries"] == _seed_countries()
    assert {"key": "Molex", "value": "США"} in maps["countries"]


def test_saved_country_overrides_the_seed_and_the_rest_stays(references_api):
    references_api.put("/api/references/maps", json={
        "suppliers": [], "countries": [{"key": " molex ", "value": "Китай"}, {"key": "Fraxis", "value": "Россия"}],
        "gost_awg": [],
    })

    countries = references_api.get("/api/references/maps").json()["countries"]

    assert countries[:2] == [{"key": "molex", "value": "Китай"}, {"key": "Fraxis", "value": "Россия"}]
    assert {"key": "Molex", "value": "США"} not in countries
    assert {"key": "Amphenol", "value": "США"} in countries
    assert len(countries) == len(_seed_countries()) + 1


def test_supplier_maps_are_the_buyers_and_gost_awg_is_never_saved_with_them(references_api):
    """Portal.gs portalSaveReferences: portalCanWork_ (procurement edit); ГОСТ→AWG follows the size table."""
    references_api.put("/api/references/maps", json={
        "suppliers": [{"key": "kroks.ru", "value": "Крокс"}], "countries": [],
        "gost_awg": [{"key": "0,35", "value": "22"}],
    })
    as_user = lambda permissions, role: Principal(  # noqa: E731
        actor=Actor(id=UUID("10000000-0000-0000-0000-000000000009"), name="Сотрудник", department="ERP"),
        email="user@example.test", roles=frozenset({role}), permissions=permissions,
    )
    app.dependency_overrides[authenticated_principal] = lambda: as_user({"procurement": "edit", "erpref": "view"}, "buyer")
    loaded = references_api.get("/api/references/maps").json()
    buyer = references_api.put("/api/references/maps", json={
        "suppliers": [{"key": "chipdip.ru", "value": "ЧИП И ДИП"}], "countries": [], "gost_awg": [],
        "loaded": {"suppliers": loaded["suppliers"], "countries": loaded["countries"]},
    })
    app.dependency_overrides[authenticated_principal] = lambda: as_user({"erpref": "view"}, "staff")
    viewer = references_api.put("/api/references/maps", json={"suppliers": [], "countries": [], "gost_awg": []})
    read = references_api.get("/api/references/maps")

    assert buyer.status_code == 200
    assert buyer.json()["suppliers"] == [{"key": "chipdip.ru", "value": "ЧИП И ДИП"}]
    assert buyer.json()["gost_awg"] == []  # not the buyer's map, and not saved through the maps at all
    assert viewer.status_code == 403
    assert read.status_code == 200 and read.json()["can_edit"] == {"suppliers": False, "gost_awg": False}


def test_replaces_and_searches_versioned_technology_snapshot(references_api):
    saved = references_api.put("/api/references/tech-operations/snapshot", json={
        "schema_version": 14,
        "source_updated_at": "2026-09-20T12:00:00+03:00",
        "records": [
            {
                "tab": "op",
                "display_text": "Обжим контакта",
                "search_text": "опрессовка",
                "source_sheet": "БД.ОП",
                "sort_key": "001",
                "fields": {"code": "ОП-01", "tool": "Клещи"},
            },
            {
                "tab": "ob",
                "display_text": "Кримпер",
                "source_sheet": "БД.ОБ",
                "fields": {"code": "ОБ-02", "Тип": "Оборудование"},
            },
        ],
    })
    result = references_api.get("/api/references/tech-operations", params={"tab": "op", "q": "клещи"})

    assert saved.json() == {"records": 2}
    assert result.status_code == 200
    assert result.json()["metadata"]["schema_version"] == 14
    assert result.json()["metadata"]["record_count"] == 2
    assert [item["display_text"] for item in result.json()["records"]] == ["Обжим контакта"]


def test_resolves_terminal_norm_from_current_technology_snapshot(references_api):
    saved = references_api.put("/api/references/tech-operations/snapshot", json={
        "schema_version": 14,
        "records": [{
            "tab": "ter",
            "display_text": "Molex | Micro-Fit 3.0",
            "source_sheet": "БД.ТЕР",
            "fields": {
                "terArticle": "5034290000",
                "terApplicator": "M49/A8",
                "terCrimpHeight": "24 AWG: 0,76 - 0,81; 22 AWG: 0,84 - 0,89",
                "terPullForceMin": "24 AWG: 29,3; 22 AWG: 44,1",
                "awgFrom": "28",
                "awgTo": "22",
            },
        }],
    })
    resolved = references_api.post("/api/references/technology/resolve-terminal", json={
        "article": "MOLEX 5034290000",
        "wires": ["UL1007 24 AWG", "ПВАМ 0,35"],
        "gost_awg": {"0.35": 22},
    })

    assert saved.status_code == 200
    assert resolved.status_code == 200
    assert resolved.json()["applicator"] == "M49/A8"
    assert resolved.json()["crimp_height"] == "24 AWG: 0,76 - 0,81; 0,35 мм² (22 AWG): 0,84 - 0,89"
    assert [item["found"] for item in resolved.json()["by_section"]] == [True, True]


def test_the_form_asks_for_an_article_as_the_base_writes_it(references_api):
    """The generator's form knows neither the other decimal sign nor a shared contact: a norm shown there for «НВИ 2,5-4» would stand
    beside «нет в БД.ТЕР» and its offer to write a new, empty row (#1622, coordinator 23.12.2026)."""
    references_api.put("/api/references/tech-operations/snapshot", json={"schema_version": 14, "records": [{
        "tab": "ter", "display_text": "КВТ | НВИ", "source_sheet": "БД.ТЕР",
        "fields": {"terArticle": "НВИ 2.5-4", "terApplicator": "M32", "terPullForceMin": "16 AWG: 135; 14 AWG: 200", "awgFrom": "16", "awgTo": "14"}}]})
    ask = lambda article: references_api.post("/api/references/technology/resolve-terminal", json={  # noqa: E731
        "article": article, "wires": ["UL1007 16 AWG"], "gost_awg": {}}).json()
    assert (ask("НВИ 2.5-4")["pull_force"], ask("НВИ 2.5-4")["applicator"]) == ("135", "M32")
    assert ask("НВИ 2,5-4") == ask("НЕТ-В-БАЗЕ") and ask("НВИ 2,5-4")["by_section"][0]["found"] is False


def test_the_form_is_told_why_a_cell_of_the_base_gives_one_wire_nothing(references_api):
    """The reason stands beside «нет нормы» and no number does (coordinator 25.12.2026); an answer without one has the keys it always had."""
    pairs = "22+22 AWG: 1,00–1,10; 22+20 AWG: 1,05–1,15"
    row = lambda article, height: {"tab": "ter", "display_text": article, "source_sheet": "БД.ТЕР", "fields": {  # noqa: E731
        "terArticle": article, "terApplicator": "M49", "terCrimpHeight": height, "terPullForceMin": "22 AWG: 44,1", "awgFrom": "22", "awgTo": "20"}}
    references_api.put("/api/references/tech-operations/snapshot", json={"schema_version": 14, "records": [row("PAIR-1", pairs), row("PLAIN-1", "22 AWG: 1,10; 20 AWG: 1,20")]})
    ask = lambda article, *wires, **more: references_api.post("/api/references/technology/resolve-terminal", json={  # noqa: E731
        "article": article, "wires": list(wires), "gost_awg": {}, **more}).json()
    nothing = {"crimp_height": "", "pull_force": "", "applicator": "M49"}
    assert ask("PAIR-1", "UL1007 22 AWG") == {**nothing, "by_section": [{"section": "22 AWG", **nothing, "range_only": False, "found": False, "gap": FOR_SEVERAL}]}
    assert ask("PAIR-1", "провод") == {**nothing, "by_section": [], "gap": FOR_SEVERAL}  # no section is read in the name of the wire
    plain = {"section": "22 AWG", "crimp_height": "1,10", "pull_force": "44,1", "applicator": "M49", "range_only": False, "found": True}
    assert ask("PLAIN-1", "UL1007 22 AWG") == {"crimp_height": "1,10", "pull_force": "44,1", "applicator": "M49", "by_section": [plain]}
    # too thick for the contact (owner 28.12.2026): no number and the reason; one step — the calculated height and its mark, no reason
    thick = "провод толще последнего в таблице контакта (20 AWG) на 2 шага по AWG, допустимо не больше 1"
    assert ask("PLAIN-1", "UL1007 16 AWG") == {**nothing, "by_section": [{"section": "16 AWG", **nothing, "applicator": "", "range_only": False, "found": False, "gap": thick}]}
    [near] = ask("PLAIN-1", "UL1007 18 AWG")["by_section"]
    assert (near["crimp_height"], "gap" in near, near["note"].startswith("расчётная")) == ("1,32", False, True)
    # outside the terminal's range, nothing calculated: «нет нормы» alone did not tell a gap of the base from a wrong contact
    [thin] = ask("PLAIN-1", "UL1007 30 AWG")["by_section"]
    assert (thin["crimp_height"], thin["found"], thin["gap"]) == ("", False, "провод вне диапазона терминала 22–20 AWG")
    assert all("gap" not in item for item in ask("НЕТ-В-БАЗЕ", "UL1007 22 AWG")["by_section"])


def test_the_form_says_who_shares_a_contact_and_gets_the_norm_of_the_card(references_api):
    """The same facts, wire by wire, and the same rule as the card's (`technology.wires_by_contact`): a contact named twice without the «двойной» mark is two wires for the form too."""
    references_api.put("/api/references/tech-operations/snapshot", json={"schema_version": 14, "records": [{"tab": "ter", "display_text": "T-1", "source_sheet": "БД.ТЕР", "fields": {
        "terArticle": "T-1", "terApplicator": "M49", "terCrimpHeight": "22 AWG: 0,90; 20 AWG: 1,00; 17 AWG: 1,30", "terPullForceMin": "22 AWG: 44; 20 AWG: 60", "awgFrom": "24", "awgTo": "16",
        "mm2From": "0,2", "mm2To": "1,5"}}]})
    a20, note = "UL1007 20 AWG", "по сумме сечений 1,04 мм² — подтвердить на пробных образцах"
    pair = {"section": "2×20 AWG", "crimp_height": "1,30", "pull_force": "60", "applicator": "M49", "range_only": False, "found": True, "note": note}
    one = {"section": "20 AWG", "crimp_height": "1,00", "pull_force": "60", "applicator": "M49", "range_only": False, "found": True}
    ask = lambda *wires, **more: references_api.post("/api/references/technology/resolve-terminal", json={"article": "T-1", "wires": list(wires), "gost_awg": {}, **more}).json()  # noqa: E731
    twice = [{"count": 1, "contacts": ["1"]}, {"count": 1, "contacts": ["1"]}, {"count": 1, "contacts": ["2"]}]
    assert ask(a20, a20)["by_section"] == ask(a20, a20, contacts=[{}, {"contacts": ["2"]}])["by_section"] == [one]  # nothing is shared
    assert ask(a20, a20, a20, contacts=twice)["by_section"] == [pair, one]
    assert ask(a20, contacts=[{"count": 2}], per=2)["by_section"] == ask(a20, a20, per=2)["by_section"] == [pair]
    assert ask(a20, contacts=[{"count": 3}], doubled=["7"])["by_section"] == [pair, one]
    assert ask(a20, "UL1007 22 AWG", contacts=[{"count": 2}, {"count": 2}], per=2)["by_section"][0]["gap"] == UNSAID
    assert ask(a20, "Экран UL2464 22 AWG", contacts=[{"contacts": ["1"]}] * 2)["by_section"][0]["gap"] == UNKNOWN_COPPER
    [thick] = ask("UL1007 14 AWG")["by_section"]  # a calculated height of one wire has its mark as well: a number that is not the maker's own is never answered alone
    assert (thick["found"], thick["crimp_height"], thick["note"]) == (False, "1,43", "расчётная: вне диапазона производителя, от 17 AWG +10 % — подтвердить на пробных образцах")
    assert ask(a20, "Экран UL2464 22 AWG", contacts=[{"count": 0}, {"contacts": ["1"]}])["by_section"][0]["section"] == "22 AWG"  # of a cable only the screen comes here: no 422, no phantom core
    held = ask("UL2464 22 AWG", "Экран UL2464 22 AWG", a20, contacts=[{"count": 0}, {"contacts": ["1"]}, {"contacts": ["1"]}])["by_section"]
    assert [(row["section"], row["gap"]) for row in held] == [("провод без сечения + 20 AWG", UNKNOWN_COPPER)]
    assert references_api.post("/api/references/technology/resolve-terminal", json={"article": "T-1", "wires": [a20], "contacts": [{"count": 501}]}).status_code == 422


FORM_AND_CARD = json.loads((Path(__file__).resolve().parents[3] / "frontend" / "src" / "__fixtures__" / "sharedContactEnds.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", FORM_AND_CARD)
def test_the_form_and_the_card_of_one_end_get_one_norm(references_api, case):
    """What the generator's form asks for an end and the crimp operation it writes into the card (`tcGenSharedContacts.test.ts` keeps the pairs): the line under the connector is the norm the ETK
    will have, with its mark or its reason."""
    fields = {"terArticle": "T-1", "terApplicator": "A7", "terCrimpHeight": "22 AWG: 0,90; 20 AWG: 1,00; 17 AWG: 1,30; 15 AWG: 1,60", "terPullForceMin": "22 AWG: 44; 20 AWG: 60",
              "awgFrom": "24", "awgTo": "14", "mm2From": "0,2", "mm2To": "2"}
    references_api.put("/api/references/tech-operations/snapshot", json={"schema_version": 14, "records": [{"tab": "ter", "display_text": "T-1", "source_sheet": "БД.ТЕР", "fields": fields}]})
    form, card = FORM_AND_CARD[case]["form"], FORM_AND_CARD[case]["card"]
    told = references_api.post("/api/references/technology/resolve-terminal", json={"article": card["ep"]["termArt"], "gost_awg": {}, **form}).json()["by_section"]
    [operation] = enrich_terminal_norms({"ops": [deepcopy(card)]}, [TerminalRecord.from_fields(fields)], {})["ops"]
    lines = lambda rows, height, force, note: [(row["section"], row[height], row[force], row.get("gap", ""), row.get(note, "")) for row in rows]  # noqa: E731
    printed = lines(operation["terminalNorm"]["bySection"], "crimpHeight", "pullForce", "crimpHeightNote")
    assert lines(told, "crimp_height", "pull_force", "note") == printed
    assert any("×" in section or " + " in section or section.endswith(" вместе") for section, *_rest in printed)  # the case is about a shared contact


def test_rejects_outdated_technology_snapshot_schema(references_api):
    response = references_api.put("/api/references/tech-operations/snapshot", json={
        "schema_version": 13,
        "records": [],
    })
    assert response.status_code == 422
    assert "v14" in response.json()["detail"]


def test_imports_raw_supplymap_snapshot_and_keeps_terminal_ranges(references_api):
    imported = references_api.put("/api/references/tech-operations/supplymap-snapshot", json={
        "meta": {
            "schemaVersion": 14,
            "updatedAt": "2026-09-23T08:00:00.000Z",
            "columnHeadersByTab": {
                "ter": ["От AWG", "До AWG", "От мм2", "До мм2"],
            },
        },
        "records": [{
            "tabKey": "ter",
            "displayText": "Molex | Micro-Fit 3.0",
            "normalizedSearch": "molex micro-fit 3.0 5034290000",
            "sourceSheet": "БД.ТЕР",
            "sortKey": "",
            "exportValues": ["28", "22", "0,08", "0,35"],
            "terArticle": "5034290000",
            "terApplicator": "M49/A8",
            "terCrimpHeight": "24 AWG: 0,76 - 0,81",
            "terPullForceMin": "24 AWG: 29,3",
        }],
    })
    resolved = references_api.post("/api/references/technology/resolve-terminal", json={
        "article": "5034290000",
        "wires": ["UL1007 24 AWG"],
    })

    assert imported.status_code == 200
    assert imported.json() == {"records": 1, "schema_version": 14}
    assert resolved.status_code == 200
    assert resolved.json()["by_section"][0]["found"] is True


def test_equipment_snapshot_keeps_group_row_and_both_size_machines(references_api):
    # SUPPLYMAP bfef60d: the machine choice by cable size lives in data (two «Оборудование» rows of one
    # operation, «Ø до 5,5 мм» / «свыше» in the name), and a multi-instance machine gets a «(R)» group row
    # beside its instances. The catalog stores БД.ОБ rows as they come — nothing is merged or dropped.
    def ob(base: str) -> dict:
        return {
            "tabKey": "ob", "displayText": base, "normalizedSearch": base.casefold(),
            "sourceSheet": "БД.ОБ", "sortKey": f"Оборудование {base}", "obType": "Оборудование",
        }

    rows = [
        ob("BZW-886+Q2/Станок резки провода с роторной зачисткой мал."),
        ob("BZW-50X/Станок резки провода с роторной зачисткой больш."),
        ob("BZW-D2.0S/Большой стрипер"),
        ob("BZW-D2.0S/Большой стрипер"),
        ob("BZW-D2.0S(R)/Большой стрипер"),
    ]
    imported = references_api.put("/api/references/tech-operations/supplymap-snapshot", json={
        "meta": {"schemaVersion": 14, "updatedAt": "2026-09-28T18:20:00.000Z"},
        "records": rows,
    })
    strippers = references_api.get("/api/references/tech-operations", params={"tab": "ob", "q": "bzw-d2.0s"})
    rotary = references_api.get("/api/references/tech-operations", params={"tab": "ob", "q": "роторной зачисткой"})

    assert imported.json() == {"records": 5, "schema_version": 14}
    assert sorted(item["display_text"] for item in strippers.json()["records"]) == [
        "BZW-D2.0S(R)/Большой стрипер", "BZW-D2.0S/Большой стрипер", "BZW-D2.0S/Большой стрипер",
    ]
    assert {item["fields"]["obType"] for item in strippers.json()["records"]} == {"Оборудование"}
    assert sorted(item["display_text"].split("/")[0] for item in rotary.json()["records"]) == [
        "BZW-50X", "BZW-886+Q2",
    ]


def test_viewer_cannot_replace_maps(references_api):
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(
            id=UUID("10000000-0000-0000-0000-000000000002"),
            name="Сотрудник",
            department="Производство",
        ),
        email="staff@example.test",
        roles=frozenset({"staff"}),
        permissions={"erpref": "view"},
    )
    response = references_api.put(
        "/api/references/maps",
        json={"suppliers": [], "countries": [], "gost_awg": []},
    )
    assert response.status_code == 403


def test_gost_awg_is_not_written_through_the_maps_and_still_must_be_sent(references_api):
    """The map follows «Сечения AWG ↔ мм²» (save_gauge); the maps payload keeps the key for old clients."""
    saved = references_api.put("/api/references/maps", json={
        "suppliers": [], "countries": [],
        "gost_awg": [{"key": "0,35", "value": "22"}, {"key": "1,0", "value": "17"}],
    })
    omitted = references_api.put("/api/references/maps", json={"suppliers": [], "countries": []})

    assert saved.status_code == 200
    assert omitted.status_code == 422
    assert references_api.get("/api/references/maps").json()["gost_awg"] == []


def test_new_terminal_needs_series_and_article(references_api):
    blank = references_api.post("/api/references/tech-operations", json={
        "tab": "ter", "fields": {"Производитель": "JST", "От AWG": "26", "До AWG": "24"}})
    assert blank.status_code == 422
    assert "«Серия»" in str(blank.json()) and "Артикул контакта" in str(blank.json())
