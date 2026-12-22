"""Карты резки многожильного кабеля CUT_CABLE+1strip / +2strip (docs/data/operation-cards-etk-pass-1222): что видит сборщик
в ЭТК, строки БД.ОП — копии CUT_COAX, запись, повтор, отказ, откат, ни одной новой ревизии. Кабели и изделия выдуманные."""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys

import pytest
from sqlalchemy import select

from app.modules.references.application import FieldEdit, _edit_in, operation_code
from app.modules.references.domain import TechOperationTab
from app.modules.references.infrastructure import EquipmentTemplateToolRow, SqlAlchemyReferencesUnitOfWork
from app.modules.techcards.etk_builder import EQUIPMENT_ID, build_etk
from app.modules.techcards.infrastructure import OperationCardTemplateRow, SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.operation_cards import normalize_record_edit
from app.modules.techcards.td_grades import FITTER, default_grade
from app.modules.techcards.td_sto import sto_defect, sto_section
from app.shared.persistence import AuditEventRow, Base
from app.workflows.etk_refresh import run_refresh
from app.workflows.new_operation import NewOperationUnitOfWork
from app.workflows.techcard_build import load_refs, with_technology
from tests.references.test_load_mirror import sessions  # noqa: F401  (fixture)
from tests.workflows.test_etk_refresh import T0, T1, _derive, _row, _settle, _store, base  # noqa: F401  (fixture `base`)

FOLDER = Path(__file__).resolve().parents[3] / "docs" / "data" / "operation-cards-etk-pass-1222"
CODES = ["CUT_CABLE+1strip", "CUT_CABLE+2strip"]
COAX = {"CUT_CABLE+1strip": "CUT_COAX+1strip", "CUT_CABLE+2strip": "CUT_COAX+2strip"}
OP = TechOperationTab.OPERATION


def _script():
    spec = importlib.util.spec_from_file_location("apply_cards_etk_pass_1222", FOLDER / "apply_cards.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SCRIPT = _script()
PAYLOAD = SCRIPT.load_payload()


def _uow(sessions):  # noqa: F811
    return NewOperationUnitOfWork(SqlAlchemyTechcardsUnitOfWork(sessions))


def _rows(sessions) -> dict[str, object]:  # noqa: F811
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        return {operation_code(row.fields): row for row in uow.tech_operations.list(tab=OP, query="", limit=100_000)}


def _cards(sessions) -> dict[str, tuple]:  # noqa: F811
    with sessions() as session:
        return {row.code: (row.id, row.title, row.raw_rows, row.edited) for row in session.scalars(select(OperationCardTemplateRow))}


def _links(sessions) -> list[tuple]:  # noqa: F811
    with sessions() as session:
        return [(row.template_id, row.position, row.inventory_number, row.model_id)
                for row in session.scalars(select(EquipmentTemplateToolRow))]


def _snapshot(sessions) -> dict[str, list[str]]:  # noqa: F811
    with sessions() as session:
        return {table.name: sorted(json.dumps(dict(row), ensure_ascii=False, sort_keys=True, default=str)
                                   for row in session.execute(select(table)).mappings()) for table in Base.metadata.sorted_tables}


@pytest.fixture()
def shop(base):  # noqa: F811
    """База как на проде до записи: зеркало справочников и библиотека карт без двух новых строк."""
    rows = _rows(base)
    with SqlAlchemyReferencesUnitOfWork(base) as uow:
        for code in CODES:
            uow.tech_operations.delete(rows[code].id)
        uow.commit()
    return base


def _run(sessions, *, apply=True, payload=PAYLOAD) -> dict:  # noqa: F811
    with _uow(sessions) as uow:
        uow.serialise()
        result = SCRIPT.apply_cards(payload, uow, who=SCRIPT.actor(), now=T0)
        if apply:
            uow.commit()
        return result


def _rollback(sessions, data) -> dict:  # noqa: F811
    with _uow(sessions) as uow:
        result = SCRIPT.rollback(json.loads(json.dumps(data)), uow, who=SCRIPT.actor(SCRIPT.ROLLBACK_AUTHOR), now=T1)
        uow.commit()
        return result


def _config(code: str, strip: dict, *, card_id: str = "", cores: int = 4, cable: str = "Кабель 4х0,5") -> dict:
    """Изделие из одного кабеля: резка с разделкой на роторе, карта — `code` (рецепт просит карту кабеля, как генератор)."""
    wire = {"name": cable, "art": cable, "qty": 1, "length": 900, "cores": cores}
    want = "CUT_CABLE+" + code.split("+")[1]
    return {"assemblyName": "Кабель", "partQty": 20, "wires": [wire], "ops": [
        {"type": "cutWireStrip", "opKey": "cutWire", "opNum": code, "templateId": card_id, "cardWant": want, "wires": [wire], "strip": strip}]}


def _built(sessions, code: str, strip: dict, **wire) -> dict:  # noqa: F811
    """ЭТК, собранная картой из базы — со справочниками, как на сервере."""
    refs = load_refs(lambda: SqlAlchemyReferencesUnitOfWork(sessions))
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        cards = tuple(uow.operation_cards.list())
    card_id = next(card.source_id for card in cards if card.code == code)
    config, _source = with_technology(_config(code, strip, card_id=card_id, **wire), refs=refs)
    return build_etk(config, cards, operation_library_commit="x")


BOTH = {"a": True, "lenA": "20", "b": True, "lenB": "5"}


# ── что читает монтажник ──

def test_a_four_core_cable_gets_its_own_card_with_both_jacket_lengths(shop):
    assert any("многожильного" in item for item in _built(shop, "CUT_COAX+2strip", BOTH)["warnings"])
    _run(shop)
    document = _built(shop, "CUT_CABLE+2strip", BOTH)
    operation, steps = document["operations"][0], document["operations"][0]["card"]["steps"]
    texts = [step["text"] for step in steps]
    assert operation["title"] == "CUT_CABLE+2strip | Резка с разделкой многожильного кабеля"
    assert texts[1] == ("Задать длину отрезка L 900 мм, длину зачистки стороны А (снятие оболочки) — 20 мм, "
                        "стороны В (снятие оболочки) — 5 мм.")
    measured = next(step for step in steps if "штангенциркулем" in step["text"])
    assert (measured["text"], measured["tolerance"]) == (
        "Проверить штангенциркулем длину снятия оболочки сторон А и В.", "L оболочки — А 20 мм, В 5 мм")
    assert [step["tolerance"] for step in steps if "тестовый рез" in step["text"]] == [operation["fields"]["cutTolerance"]] * 2
    assert not any("карт" in item and "кабел" in item for item in document["warnings"])  # ни «вместо карты кабеля», ни «нет карточки»


@pytest.mark.parametrize("strip", [{"a": True, "lenA": "20", "b": False, "lenB": ""}, {"a": False, "lenA": "", "b": True, "lenB": "20"}])
def test_one_stripped_end_gets_its_length_whichever_end_it_is(shop, strip):
    _run(shop)
    steps = _built(shop, "CUT_CABLE+1strip", strip)["operations"][0]["card"]["steps"]
    assert steps[1]["text"] == "Задать длину отрезка L 900 мм. Оболочка снимается с одного конца кабеля: задать длину зачистки 20 мм."
    assert "L оболочки — 20 мм" in [step["tolerance"] for step in steps]


@pytest.mark.parametrize("code", CODES)
def test_the_sheet_says_nothing_of_coax_and_leaves_nothing_unfilled(shop, code):
    _run(shop)
    strip = BOTH if code.endswith("2strip") else {**BOTH, "b": False, "lenB": ""}
    card = _built(shop, code, strip)["operations"][0]["card"]
    work = json.dumps([card["steps"], card["tooling"], card["safety"]], ensure_ascii=False)
    assert not re.search(r"коакс|центральн|диэлектрик|\bL[123]\b|нет в карте|\bКД\b|‹", work, re.IGNORECASE)
    assert not re.search(r"5\.\d+\.\d+|Разделка коаксиала", card["defects"])  # строк СТО ФРАК-003 (коаксиал) нет
    # Экран есть не у каждого кабеля: шаг о нём — всегда с условием.
    screen = [step["text"] for step in card["steps"] if re.search("экран|дренажн", step["text"], re.IGNORECASE)]
    assert screen and all("если он есть" in text or text.startswith("Если у кабеля есть экран") for text in screen)


def test_both_machines_are_on_the_sheet_as_models_of_the_equipment_base(shop):
    _run(shop)
    tools = [tool for tool in _built(shop, "CUT_CABLE+2strip", BOTH)["operations"][0]["card"]["tooling"] if tool["section"] == "Оборудование"]
    assert [(tool["name"].split(" | ")[0], tool["name"].split(" — ")[1], tool["inventory_number"]) for tool in tools] == [
        ("BZW-886+Q2", "кабель Ø до 5,5 мм", "ОБ.094"), ("BZW-50X", "кабель Ø свыше 5,5 мм", "ОБ.095")]
    assert len({tool[EQUIPMENT_ID] for tool in tools}) == 2


def test_the_defects_are_the_rows_of_the_shop_standard_word_for_word():
    for item in PAYLOAD:
        assert sto_section(item["code"])["section"] == "4.1, 4.2" and default_grade(item["code"]) == (FITTER, "2")
        found = re.findall(r"(?:^|; )(\d+\.\d+\.\d+) ([^;\n]+?)(?=;|\.$)", item["record"]["defects"], re.M)
        assert len(found) == item["record"]["defects"].count("4.") - 2 == 13  # минус номера двух разделов в заголовке
        assert [sto_defect(code)["defect"] for code, _name in found] == [name for _code, name in found]


# ── запись ──

def test_dry_run_writes_nothing_apply_adds_two_cards_and_two_rows_and_touches_nothing_else(shop):
    before, rows, cards = _snapshot(shop), _rows(shop), _cards(shop)
    dry = _run(shop, apply=False)
    assert dry["cards"] == dry["rows"] == dry["machines"] == CODES and _snapshot(shop) == before

    result = _run(shop)
    assert result["cards"] == result["rows"] == result["machines"] == CODES and result["kept"] == []
    now_rows, now_cards = _rows(shop), _cards(shop)
    assert set(now_rows) - set(rows) == set(CODES) == set(now_cards) - set(cards)
    assert {code: row.fields for code, row in now_rows.items() if code in rows} == {code: row.fields for code, row in rows.items()}
    assert {code: card for code, card in now_cards.items() if code in cards} == cards
    # Нормы (и все прочие ячейки) — строки CUT_COAX: патч пересборки требует их равенства.
    seconds = {"CUT_CABLE+1strip": ("8,00", "1200", "8,00"), "CUT_CABLE+2strip": ("10,50", "1200", "10,50")}
    for code in CODES:
        fields, coax = now_rows[code].fields, rows[COAX[code]].fields
        assert tuple(fields[key] for key in ("Время Операции", "Время подготовки, сек", "Время машины, сек/оп; сек/м")) == seconds[code]
        assert {key for key in fields if fields[key] != coax[key]} == {"Номер", "Название", "opNumber", "opName"}
        assert fields["opName"] == "Резка с разделкой многожильного кабеля"
        assert [fields[key] for key in ("tOp", "tPrep", "tMachine")] == [coax[key] for key in ("tOp", "tPrep", "tMachine")]
    with shop() as session:
        events = Counter(session.scalars(select(AuditEventRow.event_type).where(AuditEventRow.actor_name == SCRIPT.AUTHOR)))
    assert events == {"techcards.operation_template_created": 2}

    written = _snapshot(shop)
    again = _run(shop)
    assert again["kept"] == CODES and again["cards"] == again["rows"] == again["machines"] == [] and _snapshot(shop) == written


def test_the_mirror_rows_are_the_rows_the_script_writes(base):  # noqa: F811
    """Демо и тесты грузят строки из зеркала: скрипт их не дублирует и создаёт только карты."""
    result = _run(base)
    assert result["cards"] == CODES and result["rows"] == [] and result["rollback"]["rows"] == {}


def test_no_issued_card_gets_a_revision(shop):
    """Выданная ЭТК многожильного кабеля стоит на карте коаксиала и ждёт отдельного патча: запись карт её не трогает."""
    coax_id = _cards(shop)["CUT_COAX+2strip"][0]
    config = _config("CUT_COAX+2strip", BOTH, card_id=coax_id)
    _store(shop, _derive(shop, config=config), inputs=config)
    _settle(shop)
    before = deepcopy(_row(shop).document)
    _run(shop)
    report = run_refresh(shop, now=T1, everything=True)
    assert report.count("revised", "refreshed", "conflict", "failed") == 0, report.text()
    assert _row(shop).document == before and _row(shop).revision == 1


@pytest.mark.parametrize("case", ["norm", "card", "row", "machine"])
def test_an_unexpected_base_refuses_the_whole_write(shop, case):
    if case == "card":  # карту второго кода завели на экране раньше
        from app.modules.techcards.application import create_operation_templates_in, new_operation
        with _uow(shop) as uow:
            create_operation_templates_in(new_operation(CODES[1], "Резка кабеля"), SCRIPT.actor("Технолог"), T0, uow)
            uow.commit()
    elif case == "machine":
        broken = deepcopy(PAYLOAD)
        broken[1]["record"]["tooling"][-1]["inventory_number"] = "ОБ.999"
    else:
        code = "CUT_COAX+2strip"
        if case == "row":  # строка второго кода уже есть, с другой нормой
            from app.modules.references.application import create_operation_row_in
            with _uow(shop) as uow:
                create_operation_row_in(CODES[1], "Резка с разделкой многожильного кабеля", code, uow)
                uow.commit()
            code = CODES[1]
        with SqlAlchemyReferencesUnitOfWork(shop) as uow:
            row = next(row for row in uow.tech_operations.list(tab=OP, query="", limit=100_000) if operation_code(row.fields) == code)
            _edit_in(row.id, (FieldEdit(field="Время Операции", old="10,50", value="12,00"),), T0, uow)
            uow.commit()
    before = _snapshot(shop)
    with pytest.raises(SCRIPT.Refused, match=re.escape(CODES[1])):
        _run(shop, payload=broken if case == "machine" else PAYLOAD)
    assert _snapshot(shop) == before


def test_rollback_removes_what_was_written_and_nothing_else(shop):
    rows, cards, links = _rows(shop), _cards(shop), _links(shop)
    data = _run(shop)["rollback"]
    assert _rollback(shop, data) == {"cards_deleted": CODES, "rows_deleted": CODES}
    assert (_rows(shop), _cards(shop), _links(shop)) == (rows, cards, links)
    assert _rollback(shop, data) == {"cards_deleted": [], "rows_deleted": []}


@pytest.mark.parametrize("case", ["edited card", "edited row", "used in a card"])
def test_rollback_refuses_after_the_card_went_into_work(shop, case):
    data = _run(shop)["rollback"]
    if case == "edited card":
        with _uow(shop) as uow:
            uow.operation_cards.edit(CODES[0], normalize_record_edit({**PAYLOAD[0]["record"], "safety": "Другое."}), changed_at=T1, changed_by="Технолог")
            uow.commit()
    elif case == "edited row":
        with SqlAlchemyReferencesUnitOfWork(shop) as uow:
            _edit_in(_rows(shop)[CODES[0]].id, (FieldEdit(field="Время Операции", old="8,00", value="9,00"),), T1, uow)
            uow.commit()
    else:
        config = _config(CODES[1], BOTH, card_id=_cards(shop)[CODES[1]][0])
        _store(shop, _built(shop, CODES[1], BOTH), inputs=config)
    before = _snapshot(shop)
    with pytest.raises(SCRIPT.Refused):
        _rollback(shop, data)
    assert _snapshot(shop) == before


# ── команда ──

def test_the_command_dry_apply_repeat_and_rollback(shop, tmp_path, monkeypatch, capsys):
    url = f"sqlite+pysqlite:///{(tmp_path / 'copy.db').as_posix()}"
    with shop.kw["bind"].connect() as source:
        source.connection.driver_connection.execute(f"VACUUM INTO '{(tmp_path / 'copy.db').as_posix()}'")
    monkeypatch.setenv("ERP_DATABASE_URL", url)
    saved = tmp_path / "rb.json"

    def run(*args: str) -> tuple[int, str]:
        return SCRIPT.main(list(args)), capsys.readouterr().out

    def counted() -> str:
        return subprocess.run([sys.executable, str(FOLDER / "check.py")], capture_output=True, encoding="utf-8", check=True).stdout

    before = counted()
    assert "CUT_CABLE+2strip: карт 0, = payload: нет, станков 0" in before
    code, said = run()
    assert code == 0 and "карт создано: 2" in said and "строк БД.ОП создано: 2" in said and "ЭТК с этими картами: 0" in said
    assert "пробный прогон — ничего не записано" in said and counted() == before
    with pytest.raises(SystemExit):
        SCRIPT.main(["--apply"])  # без файла отката не пишет
    capsys.readouterr()
    code, said = run("--apply", "--rollback-out", str(saved))
    assert code == 0 and said.rstrip().endswith("ЗАПИСАНО")
    after = counted()
    assert "CUT_CABLE+1strip: карт 1, = payload: да, станков 2" in after and "CUT_CABLE+2strip: карт 1, = payload: да, станков 2" in after
    assert after.splitlines()[1] == before.splitlines()[1]  # хеши прежних карт и строк
    assert "уже есть: 2" in run()[1]
    assert run("--rollback", str(saved))[0] == 0 and counted() == after  # откат тоже сначала пробный
    code, said = run("--rollback", str(saved), "--apply")
    assert code == 0 and "карт удалено: 2" in said and counted() == before


def test_files_have_lf_line_endings():
    for name in ("payload.json", "apply_cards.py", "check.py", "README.md"):
        assert b"\r\n" not in (FOLDER / name).read_bytes(), name
