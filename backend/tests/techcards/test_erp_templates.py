"""Шаблоны карт поставки ERP (backend/data/techcard-library-erp.json) и первая загрузка базовой библиотеки."""

from datetime import datetime, timezone
import json
from pathlib import Path

from app.main import app
from app.shared.clock import shop_now
from app.modules.techcards.application import ERP_TEMPLATE_AUTHOR, SeedErpTemplatesCommand, seed_erp_templates
from app.modules.techcards.operation_cards import parse_operation_library
from app.modules.techcards.seed_library import ACTOR, seed_base, seed_erp

from .library import load_library
from .test_operation_card_api import put_card, _template, operation_library_api  # noqa: F401

ERP_LIBRARY = json.loads((Path(__file__).resolve().parents[2] / "data" / "techcard-library-erp.json").read_text(encoding="utf-8"))
TIN_ID = "cut-wire-1crimp-tin-автомат-резка-опрессовка-лужение"
COAX_CUT_ID = "cut-coax-auto-резка"
MARK_TUBE_ID = "ins-mark-tube-auto-печать-и-резка-маркировочной-трубки"
CUT_2STRIP_TIN_ID = "cut-wire-2strip-tin-резка-с-зачисткой-двух-концов-и-лужением"
VSWR_ID = "ctrl-vswr-coax-контроль-ксвн"
NOW = datetime(2026, 9, 30, 12, 0, tzinfo=timezone.utc)


def _card(code):
    [card] = [card for card in parse_operation_library(ERP_LIBRARY["templates"]) if card.code == code]
    return card


def _seed(templates) -> dict[str, list[str]]:
    return seed_erp_templates(SeedErpTemplatesCommand(templates=tuple(templates), actor=ACTOR, now=NOW),
                              app.state.techcards_uow_factory())


def test_bundled_erp_template_is_the_cut_crimp_and_tin_card():
    card = _card("CUT_WIRE+1crimp+tin")
    assert (card.source_id, card.code) == (TIN_ID, "CUT_WIRE+1crimp+tin")
    assert [tool.inventory_number for tool in card.tooling if tool.section == "Оборудование"] == ["ОБ.098"]
    steps = " ".join(step.text for step in card.steps)
    assert "штангенциркул" in steps and "микрометр" in steps and "лужени" in steps


def test_bundled_coax_cut_card_speaks_of_coax_not_of_wire_twists():
    """Резка коаксиала без разделки (владелец 16.10): своя карта вместо CUT_WIRE_auto с «проводом» и «скруткой»."""
    card = _card("CUT_COAX_auto")
    assert (card.source_id, card.code, card.category) == (COAX_CUT_ID, "CUT_COAX_auto", "Резка")
    assert [(tool.name, tool.inventory_number) for tool in card.tooling if tool.section == "Оборудование"] == [
        ("EW-05F+M | Автомат мерной резки проводов", "ОБ.015")]
    text = " ".join([card.defects, *(step.text for step in card.steps)]).casefold()
    assert "коаксиальн" in text and "оплёт" in text and "диэлектрик" in text and "волновое сопротивление" in text
    assert "скрутк" not in text and "провод" not in text.replace("проводов", "")
    assert [step.kind for step in card.steps] == ["Операция"] * 3 + ["Контроль"] * 2 + ["Операция"] * 2 + ["Контроль"]


def test_bundled_mark_tube_card_is_found_by_its_code_and_names_the_printer():
    """Печать и резка маркировочной трубки (владелец 16.10): ОБ.102 ZCUT-RT660, строка БД.ОП PRINT_MARK_TUBE (до 25.10 — INS_MARK_TUBE_AUTO; id шаблона прежний)."""
    card = _card("PRINT_MARK_TUBE")
    assert (card.source_id, card.category) == (MARK_TUBE_ID, "Монтаж маркировки")
    assert [(tool.name, tool.inventory_number) for tool in card.tooling if tool.section == "Оборудование"] == [
        ("ZCUT-RT660 | Маркиратор проводов трубчатый", "ОБ.102")]
    assert {"Инструмент", "Расходники"} <= {tool.section for tool in card.tooling}
    text = " ".join(step.text for step in card.steps).casefold()
    assert "кассет" in text and "тестов" in text and "рассортировать по тексту" in text and "длин" in text
    assert [step.kind for step in card.steps] == ["Операция"] * 4 + ["Контроль"] * 2 + ["Операция"] * 2 + ["Контроль"]
    assert "читаем" in card.defects.casefold() and "нечитаем" in card.defects.casefold()


def test_bundled_print_mark_card_is_the_tp80e_printer():
    """Маркировку проводов на трубке Ø 2,4–8 и ленте 6/9/12 мм печатает Supvan TP80E ОБ.057 (владелец 20.11)."""
    card = _card("PRINT_MARK")
    assert (card.source_id, card.category) == ("print-mark-печать-маркировки-на-трубке-и-ленте", "Монтаж маркировки")
    assert [(tool.name, tool.inventory_number) for tool in card.tooling if tool.section == "Оборудование"] == [
        ("TP80E | Принтер кабельных маркеров и термоусаживаемых трубок", "ОБ.057")]
    text = " ".join([card.defects, *(step.text for step in card.steps)])
    assert "трубк" in text and "лент" in text and "ZCUT" not in text and "SPP-L410" not in text
    assert "Контроль" in {step.kind for step in card.steps}


def test_bundled_cut_2strip_tin_card_cuts_strips_both_ends_and_tins_without_crimp():
    """Резка с зачисткой двух концов и лужением (владелец 16.10): ОБ.098 BZW-5.0+Z, обжима нет."""
    card = _card("CUT_WIRE+2strip+tin")
    assert (card.source_id, card.category) == (CUT_2STRIP_TIN_ID, "Автомат резка + опрессовка")
    assert [(tool.name, tool.inventory_number) for tool in card.tooling if tool.section == "Оборудование"] == [
        ("BZW-5.0+Z | Станок резки/ обжим+лужение", "ОБ.098")]
    assert {"Инструмент", "Расходники"} <= {tool.section for tool in card.tooling}
    text = " ".join([card.defects, *(step.text for step in card.steps)]).casefold()
    assert "лужени" in text and "2–3 мм" in text and "с обеих сторон" in text
    assert "микрометр" not in text and "pull-test" not in text and "терминал" not in text
    assert "Контроль" in {step.kind for step in card.steps}


def test_bundled_vswr_card_measures_both_ends_and_leaves_the_norm_to_the_builder():
    """Контроль КСВН коаксиальной сборки (владелец 22.10; СТО ФРАК-002-2026, 12.3 и СТО ФРАК-003-2026, 5.8.1): замер
    с двух концов после полной двухпортовой калибровки, прогрев 40 мин, моменты затяжки числами; нагрузка 50 Ом —
    только запасной однопортовый замер. Норму в шаг контроля пишет сборка ЭТК по комплектующим, в шаблоне её нет."""
    card = _card("CTRL_VSWR_coax")
    assert (card.source_id, card.name, card.category) == (VSWR_ID, "Контроль КСВН", "Контроль")
    assert [tool.name for tool in card.tooling if tool.section == "Оборудование"] == ["Векторный анализатор цепей (VNA)"]
    [control] = [step for step in card.steps if step.kind == "Контроль"]
    assert "с двух концов (S11 со стороны А, S22 со стороны Б)" in control.text
    assert not any(char.isdigit() for char in control.text.replace("S11", "").replace("S22", ""))
    text = " ".join(step.text for step in card.steps)
    assert "не менее 40 мин" in text and "30 мин" not in text and "OSL" not in text
    assert "полную двухпортовую калибровку" in text and "по СТО ФРАК-002-2026" in text
    assert "только если сборку нельзя подключить двумя концами, с согласования ОТК" in text
    [connect] = [step for step in card.steps if "к порту 2" in step.text]
    assert connect.tolerance == "N — 1,1–1,5 Н·м; 3,5 мм и SMA — 0,8–1,0 Н·м"
    assert "документации производителя" not in " ".join(step.tolerance for step in card.steps)


def test_seed_creates_the_template_once_beside_the_base_library(operation_library_api):
    load_library(app.state.techcards_uow_factory, [_template("cut-wire", "CUT_WIRE")])
    assert "добавлены" in seed_erp(app.state.techcards_uow_factory, NOW)
    assert seed_erp(app.state.techcards_uow_factory, NOW) == "Шаблоны ERP: без изменений (41)"

    ids = {item["id"] for item in operation_library_api.get("/api/techcards/templates").json()["items"]}
    fakra = {template["id"] for template in ERP_LIBRARY["templates"]
             if template["id"].split("-")[1] in {"fakra", "hfm"}}
    assert len(fakra) == 27  # 708К.: dedicated FAKRA/HFM/Amphenol cards (14.11.2026)
    marking_codes = {"PRINT_MARK", "PRINT_MARK_LABEL", "INS_MARK_LABEL", "MARK_CONN_PAINT", "MARK_CONN_LASER", "MARK_CONN_TAPE"}
    marking = {card.source_id for card in parse_operation_library(ERP_LIBRARY["templates"])
               if card.code in marking_codes}
    assert len(marking) == 6
    assert ids == {"cut-wire", TIN_ID, COAX_CUT_ID, MARK_TUBE_ID, CUT_2STRIP_TIN_ID,
                   "ins-housing-coax-clamp-монтаж-корпуса-с-прижимом", VSWR_ID,
                   "prs-pin-coax-обжим-центрального-контакта",
                   "ins-гермоввод-монтаж-кабельного-ввода-на-ствол-жгута"} | fakra | marking  # свод 708К. 4/5
    detail = operation_library_api.get(f"/api/techcards/templates/{TIN_ID}").json()
    assert detail["code"] == "CUT_WIRE+1crimp+tin"


def test_seed_updates_its_own_template_but_keeps_one_a_person_saved(operation_library_api):
    first = _template("erp-card", "ERP_CARD")
    assert _seed([first])["created"] == ["ERP_CARD | Операция"]

    changed = _template("erp-card", "ERP_CARD")
    changed["rows"][10] = ["Операция", "1", "Новый шаг поставки", "", "", "", "КД"]
    assert _seed([changed])["updated"] == ["ERP_CARD | Операция"]
    with app.state.techcards_uow_factory() as uow:
        assert uow.operation_cards.sheet("erp-card").saved_by == ERP_TEMPLATE_AUTHOR

    # The technologist opens the sheet after the seed wrote it (a draft opened before it would be refused as stale).
    app.dependency_overrides[shop_now] = lambda: datetime(2026, 10, 1, 12, 0)
    draft = operation_library_api.post("/api/techcards/template-sheets/drafts", json={"template_id": "erp-card"}).json()
    rows = changed["rows"]
    rows[10] = ["Операция", "1", "Правка технолога", "", "", "", "КД"]
    operation_library_api.put(f"/api/techcards/template-sheets/drafts/{draft['id']}", json={"rows": rows, "base_updated_at": draft["updatedAt"]})
    saved = operation_library_api.post(f"/api/techcards/template-sheets/drafts/{draft['id']}/save",
                                       json={"title": "ERP_CARD | Операция"})
    assert saved.status_code == 200, saved.text

    assert _seed([changed])["kept"] == ["ERP_CARD | Операция"]
    detail = operation_library_api.get("/api/techcards/templates/erp-card").json()
    assert detail["document"]["steps"][0]["text"] == "Правка технолога"


def test_base_library_goes_only_into_an_empty_database(operation_library_api):
    """seed_library on a fresh base loads techcard-library.json; once the library has templates (edited in ERP), a
    rerun loads nothing and leaves them as they are."""
    base = json.loads((Path(__file__).resolve().parents[2] / "data" / "techcard-library.json").read_text(encoding="utf-8"))
    factory = app.state.techcards_uow_factory
    with factory() as uow:
        assert uow.operation_cards.metadata() is None

    assert seed_base(factory, NOW) == f"Библиотека операций: загружено шаблонов {len(base['templates'])}"
    assert set(base) == {"templates"}
    with factory() as uow:
        assert uow.operation_cards.metadata() == {"template_count": len(base["templates"])}
        assert not any(row.saved_at for row in uow.operation_cards.sheets())
    first = base["templates"][0]["id"]
    assert put_card(operation_library_api, f"/api/techcards/templates/{first}", {
        "name": "Правка в ERP", "safety": "", "defects": "", "revision": "",
        "steps": [{"kind": "Операция", "text": "Свой шаг", "tolerance": ""}], "tooling": [],
    }).status_code == 200

    assert seed_base(factory, NOW) == "Библиотека операций уже загружена"
    assert operation_library_api.get(f"/api/techcards/templates/{first}").json()["document"]["steps"][0]["text"] == "Свой шаг"


def test_base_library_is_not_loaded_over_templates_made_in_erp(operation_library_api):
    seed_erp(app.state.techcards_uow_factory, NOW)
    assert seed_base(app.state.techcards_uow_factory, NOW) == "Библиотека операций уже загружена"
    with app.state.techcards_uow_factory() as uow:
        assert uow.operation_cards.metadata() == {"template_count": len(ERP_LIBRARY["templates"])}
