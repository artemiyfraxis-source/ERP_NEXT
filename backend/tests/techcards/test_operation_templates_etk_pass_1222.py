"""Тексты карт по проходу ЭТК 22.12 (docs/data/operation-templates-etk-pass-1222): запись, повтор, отказ, откат, репетиция — и что сборщик
по-прежнему узнаёт новые тексты (температура усадки, метки, «по КД», прижимной экран). Карты «до» собраны из `texts.json`:
правимые шаги — прежний текст, остальные — заполнители; изделия выдуманные."""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
import threading
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool, StaticPool
from sqlalchemy.schema import CreateSchema, DropSchema

from app.modules.references.application import create_operation_row_in, operation_code
from app.modules.references.domain import TechOperationTab
from app.modules.techcards.application import create_operation_templates_in, new_operation
from app.modules.techcards.etk_builder import _clamp_put_on_text, _resolve_card, build_etk
from app.modules.techcards.etk_heat_shrink import PLACEHOLDER
from app.modules.techcards.infrastructure import ProjectTechcardRow, SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.operation_cards import normalize_record_edit
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow, create_schema
from app.workflows.new_operation import NewOperationUnitOfWork
from app.workflows.qc_plan_api import check_kind

FOLDER = Path(__file__).resolve().parents[3] / "docs" / "data" / "operation-templates-etk-pass-1222"
ACTOR = Actor(id=UUID("40000000-0000-0000-0000-000000000001"), name="Технолог", department="Производство")
NOW = datetime(2026, 12, 22, 12, 0)
CHECKS = ("Контролировать", "Проверить", "Измерить")  # правимые шаги «Контроль» — по первому слову
OLD_FIELDS = {"name": "Прежнее название", "safety": "ВАЖНО! ТРЕБОВАНИЕ БЕЗОПАСНОСТИ:\nпрежние слова", "defects": "прежние дефекты"}


def _script():
    spec = importlib.util.spec_from_file_location("apply_texts_etk_pass_1222", FOLDER / "apply_texts.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SCRIPT = _script()
REAL = SCRIPT.load_payload()


def _synthetic_payload() -> list[dict]:
    """Прежние название, дефекты и безопасность в репозитории — только хешем: в тесте они выдуманные."""
    payload = copy.deepcopy(REAL)
    for item in payload:
        for field, old in OLD_FIELDS.items():
            if field in item:
                item[field]["old_sha256"] = hashlib.sha256(old.encode("utf-8")).hexdigest()
    return payload


PAYLOAD = _synthetic_payload()
CODES = [item["code"] for item in PAYLOAD]


def _old_record(item: dict) -> dict:
    steps = [{"kind": "Операция", "text": f"шаг {number}", "tolerance": "-"} for number in range(1, item["steps"] + 1)]
    for edit in item["edits"]:
        if edit["op"] == "insert":
            steps[edit["after"] - 1]["text"] = edit["anchor"]
        else:
            steps[edit["number"] - 1].update(text=edit["old"], tolerance=edit["old_tolerance"])
        if edit.get("old", "").startswith(CHECKS):
            steps[edit["number"] - 1]["kind"] = "Контроль"
    tooling = [{"section": "Оборудование", "name": tool["name"], "inventory_number": tool["inventory_number"]} for tool in item["drop_tooling"]]
    return {**OLD_FIELDS, "revision": "", "steps": steps, "tooling": tooling}


@pytest.fixture()
def sessions():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    engine.dispose()


def _uow(sessions):
    return NewOperationUnitOfWork(SqlAlchemyTechcardsUnitOfWork(sessions))


def _fill(sessions, *, skip: str = "", change=None):
    with _uow(sessions) as uow:
        for item in PAYLOAD:
            if item["code"] == skip:
                continue
            record = _old_record(item)
            if change:
                change(item["code"], record)
            create_operation_templates_in(new_operation(item["code"], OLD_FIELDS["name"], "", "Монтаж"), ACTOR, NOW, uow)
            uow.operation_cards.edit(item["code"], normalize_record_edit(record), changed_at=NOW, changed_by="Технолог")
            if "name" in item:
                create_operation_row_in(item["code"], OLD_FIELDS["name"], "", uow)
        uow.commit()


def _row_names(sessions) -> dict[str, set[str]]:
    """Название операции в строках БД.ОП."""
    with _uow(sessions) as uow:
        return {operation_code(row.fields): {row.fields[key] for key in SCRIPT.NAME_FIELDS if key in row.fields}
                for row in uow.tech_operations.list(tab=TechOperationTab.OPERATION, query="", limit=1000)}


def _cards(sessions) -> dict:
    with _uow(sessions) as uow:
        return {row.code: uow.operation_cards.get(row.id) for row in uow.operation_cards.sheets()}


def _records(sessions) -> dict:
    return {code: SCRIPT.card_record(card) for code, card in _cards(sessions).items()}


def _run(sessions, *, apply: bool = True):
    with _uow(sessions) as uow:
        result = SCRIPT.apply_texts(PAYLOAD, uow, who=SCRIPT.actor(), now=NOW)
        if apply:
            uow.commit()
    return result


@pytest.fixture()
def cards(sessions):
    _fill(sessions)
    _run(sessions)
    return _cards(sessions)


# ── Запись ──

def test_dry_run_writes_nothing_apply_writes_all_repeat_is_quiet(sessions):
    _fill(sessions)
    before = _records(sessions)
    assert _run(sessions, apply=False)["edited"] == CODES
    assert _records(sessions) == before
    assert _run(sessions)["edited"] == CODES
    after = _records(sessions)
    for item in PAYLOAD:
        old, new = before[item["code"]], after[item["code"]]
        assert SCRIPT.is_done(item, new) and not SCRIPT.is_done(item, old), item["code"]
        # Нетронутые шаги и поля — как были.
        touched = {edit["number"] for edit in item["edits"] if edit["op"] != "insert"}
        kept = [step for number, step in enumerate(old["steps"], start=1) if number not in touched]
        assert [step for step in new["steps"] if step in kept] == kept
        assert all(new[field] == old[field] for field in OLD_FIELDS if field not in item)
    again = _run(sessions)
    assert again["edited"] == [] and again["kept"] == CODES and again["rollback"]["texts"] == {}
    assert _records(sessions) == after


def _edited_text(code, record):
    if code == "TWIST":
        record["steps"][2]["text"] = "Технолог правил шаг."


def _edited_tolerance(code, record):
    if code == "TWIST":
        record["steps"][2]["tolerance"] = "другой допуск"


def _edited_anchor(code, record):
    if code == "INS_terminal_2":
        record["steps"][2]["text"] = "Технолог правил шаг перед вставкой."


def _edited_count(code, record):
    if code == "TWIST":
        record["steps"].append({"kind": "Операция", "text": "Новый шаг технолога.", "tolerance": "-"})


def _edited_name(code, record):
    if code == "INS_CAP":
        record["name"] = "Название технолога"


@pytest.mark.parametrize("change", [_edited_text, _edited_tolerance, _edited_anchor, _edited_count, _edited_name])
def test_a_card_that_is_not_the_exported_one_refuses_the_whole_write(sessions, change):
    _fill(sessions, change=change)
    before = _records(sessions)
    with pytest.raises(SCRIPT.Refused, match="TWIST|INS_terminal_2|INS_CAP"):
        _run(sessions)
    assert _records(sessions) == before


def test_a_missing_card_refuses(sessions):
    _fill(sessions, skip="INS_TUT")
    with pytest.raises(SCRIPT.Refused, match="INS_TUT"):
        _run(sessions)


def _rollback(sessions, saved):
    with _uow(sessions) as uow:
        SCRIPT.rollback(saved, uow, who=SCRIPT.actor(SCRIPT.ROLLBACK_AUTHOR), now=NOW)
        uow.commit()


def test_the_rename_reaches_the_reference_row_and_the_journal_as_on_the_screen(sessions):
    _fill(sessions)
    assert _row_names(sessions) == {"INS_CAP": {OLD_FIELDS["name"]}}
    _run(sessions)
    new = next(item for item in PAYLOAD if item["code"] == "INS_CAP")["name"]["new"]
    assert _row_names(sessions) == {"INS_CAP": {new}} and _cards(sessions)["INS_CAP"].name == new
    with sessions() as session:
        events = [row.details for row in session.query(AuditEventRow).filter_by(event_type="techcards.operation_record_edited")]
    assert sorted(event["code"] for event in events) == sorted(CODES)
    assert [event["name"] for event in events if "name" in event] == [f"{OLD_FIELDS['name']} → {new}"]


def test_rollback_restores_every_card_and_refuses_after_a_later_edit(sessions):
    _fill(sessions)
    before = _records(sessions)
    saved = json.loads(json.dumps(_run(sessions)["rollback"], ensure_ascii=False))
    _rollback(sessions, saved)
    assert _records(sessions) == before and _row_names(sessions) == {"INS_CAP": {OLD_FIELDS["name"]}}
    _run(sessions)
    with _uow(sessions) as uow:
        record = _records(sessions)["TWIST"]
        uow.operation_cards.edit("TWIST", normalize_record_edit({**record, "defects": "правка технолога"}), changed_at=NOW, changed_by="Технолог")
        uow.commit()
    after = _records(sessions)
    with pytest.raises(SCRIPT.Refused, match="TWIST"):
        _rollback(sessions, saved)
    assert _records(sessions) == after


def test_the_command_dry_apply_dry_rollback(tmp_path, monkeypatch, capsys):
    url = f"sqlite:///{(tmp_path / 'copy.db').as_posix()}"
    engine = create_engine(url)
    create_schema(engine)
    file_sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    _fill(file_sessions)
    before = _records(file_sessions)
    monkeypatch.setenv("ERP_DATABASE_URL", url)
    monkeypatch.setattr(SCRIPT, "load_payload", lambda: PAYLOAD)
    out = tmp_path / "rb.json"

    assert SCRIPT.main([]) == 0
    assert f"правятся: {len(CODES)}" in (said := capsys.readouterr().out) and "ничего не записано" in said
    assert _records(file_sessions) == before
    with pytest.raises(SystemExit):
        SCRIPT.main(["--apply"])  # без файла отката не пишет
    assert SCRIPT.main(["--apply", "--rollback-out", str(out)]) == 0
    assert "ЗАПИСАНО" in capsys.readouterr().out
    assert SCRIPT.main([]) == 0
    assert f"уже так: {len(CODES)}" in capsys.readouterr().out
    assert SCRIPT.main(["--rollback", str(out)]) == 0
    assert "ничего не записано" in capsys.readouterr().out and _records(file_sessions) != before
    assert SCRIPT.main(["--rollback", str(out), "--apply"]) == 0
    assert _records(file_sessions) == before
    engine.dispose()


def _issued(sessions, *ops):
    """Выданная ЭТК, собранная прежними картами."""
    config = _config(_cards(sessions), *ops)
    document = json.loads(json.dumps(build_etk(config, tuple(_cards(sessions).values())), ensure_ascii=False))
    with sessions() as session:
        session.add(ProjectTechcardRow(id=uuid4(), version=1, project="ТЕСТ", item_index="КБ1", product_name="Жгут", source_calculation="", status="Выдана",
                                       revision=1, document=document, inputs=config, manual_operation_keys=[], created_at=NOW, updated_at=NOW))
        session.commit()


@pytest.mark.parametrize("tube, code, said", [
    ({"tutArt": "Т-1"}, 0, "незаполненных «‹…›» в шагах: 0"),
    # Лента ПВХ не усаживается: требования к температуре нет, и заполнитель шага остался бы на листе.
    ({"tutArt": "Лента ПВХ маркировочная", "markTube": True}, 3, "незаполненных «‹…›» в шагах: 1 — НЕ ЗАПИСЫВАТЬ")])
def test_the_rehearsal_rebuilds_the_cards_and_finds_a_placeholder_left_on_a_sheet(tmp_path, monkeypatch, capsys, tube, code, said):
    url = f"sqlite:///{(tmp_path / 'copy.db').as_posix()}"
    engine = create_engine(url)
    create_schema(engine)
    file_sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    _fill(file_sessions)
    _issued(file_sessions, {"type": "heatTut", "opKey": "heatTut", "opNum": "HEAT_TYT_short", "tutCount": 1, **tube})
    before = _records(file_sessions)
    monkeypatch.setenv("ERP_DATABASE_URL", url)
    monkeypatch.setattr(SCRIPT, "load_payload", lambda: PAYLOAD)
    assert SCRIPT.main([]) == code
    printed = capsys.readouterr().out
    assert said in printed and "ЭТК с этими картами 1, новая ревизия у 1" in printed
    assert printed.count("прежние тексты совпали") == len(CODES)
    assert _records(file_sessions) == before
    engine.dispose()


@pytest.fixture()
def pg_sessions():
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (row locks not verified)")
    url = make_url(raw).set(drivername="postgresql+psycopg")
    if url.host not in {"localhost", "127.0.0.1", "::1"} or url.database != "erp_stock_test":
        pytest.fail("The test requires PostgreSQL on loopback, database erp_stock_test")
    schema = f"erp_texts_{uuid4().hex}"
    admin = create_engine(url, poolclass=NullPool)
    engine = create_engine(url, poolclass=NullPool, connect_args={"options": f"-clock_timeout=10000 -csearch_path={schema}"})
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    try:
        create_schema(engine)
        yield sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def test_an_edit_being_saved_is_waited_for_and_never_overwritten(pg_sessions):
    """Технолог сохраняет карту, пока скрипт сверяет её: скрипт ждёт и отказывает, правка технолога остаётся."""
    _fill(pg_sessions)
    record = _records(pg_sessions)["TWIST"]
    outcome: list[object] = []

    def run():
        try:
            outcome.append(_run(pg_sessions)["edited"])
        except Exception as error:  # noqa: BLE001 — итог второй записи сверяется ниже
            outcome.append(error)

    writer = threading.Thread(target=run)
    with _uow(pg_sessions) as uow:
        record["steps"][2]["text"] = "Технолог правит шаг."
        uow.operation_cards.edit("TWIST", normalize_record_edit(record), changed_at=NOW, changed_by="Технолог")
        uow.session.flush()
        writer.start()
        writer.join(timeout=1.5)
        assert writer.is_alive() and not outcome  # ждёт строку карты
        uow.commit()
    writer.join(timeout=15)
    assert isinstance(outcome[0], SCRIPT.Refused) and "TWIST" in str(outcome[0])
    after = _records(pg_sessions)
    assert after["TWIST"]["steps"][2]["text"] == "Технолог правит шаг."
    assert not any(SCRIPT.is_done(item, after[item["code"]]) for item in PAYLOAD)


# ── Тексты ──

def _new(code: str) -> list[dict]:
    item = next(item for item in PAYLOAD if item["code"] == code)
    return [{"text": edit.get("new") or edit.get("text"), "tolerance": edit.get("tolerance", edit.get("old_tolerance", "")), "op": edit["op"]}
            for edit in item["edits"] if edit["op"] != "delete"]


def test_the_words_that_were_wrong_are_gone():
    said = json.dumps([_new(code) for code in CODES], ensure_ascii=False)
    for phrase in ("150 °C", "до пайки и монтажа разъёма", "БД.КОАКС", "высоковольтн", "из ЭТК", "40 мм)", "ДИ трубки", "защитный колпачок",
                   "терминалы смонтированы", "Надеть на один из проводов"):
        assert phrase not in said, phrase
    assert "зону соединения" not in json.dumps(_new("HEAT_TYT_short"), ensure_ascii=False)


def test_every_screen_step_of_an_unscreened_wire_is_conditional():
    for code in ("SDR_W_W", "SDR_USB_A_2.0", "SDR_USB_C_2.0", "SDR_RCA", "STRIP_CABLE_usb_2.0"):
        steps = [step["text"] for step in _new(code) if "экран" in step["text"].lower()]
        assert steps
        for text in steps:
            assert any(word in text for word in ("если кабель", "Если кабель", "Если провода экранированные", "если провода экранированные",
                                                 "если он есть", "если есть экран")), text


def test_ring_out_is_an_operation_step_and_no_check_joins_or_leaves_the_otk_continuity(cards):
    """«Контроль» со словом «прозвонить» велел бы ОТК мерить целостность у каждого жгута (решение владельца — отдельно)."""
    for code in (code for code in CODES if code.startswith("INS_terminal_")):
        steps = cards[code].steps
        assert steps[3].kind == "Операция" and "прозвонить провода по одному" in steps[3].text
        assert steps[7].text.startswith("Повторить переходы 5–7")
        # Проверка ссылается на шаг прозвонки номером, не словом: слово сделало бы её прозвонкой в плане ОТК.
        assert "по переходу 4" in steps[8].text and "прозвон" not in steps[8].text
        assert [tool.name for tool in cards[code].tooling] == ["Тестер цепей (прозвонка)"]
    for item in PAYLOAD:
        for edit in item["edits"]:
            if edit["op"] == "insert":
                assert edit["kind"] == "Операция"
            elif edit["op"] == "replace" and edit["old"].startswith(CHECKS):
                kinds = [check_kind("", text, tolerance) for text, tolerance in (
                    (edit["old"], edit["old_tolerance"]), (edit["new"], edit.get("tolerance", edit["old_tolerance"])))]
                assert (kinds[0] == "continuity") == (kinds[1] == "continuity") and "vswr" not in kinds, edit["new"]


def test_the_splice_leaves_the_tube_to_the_next_operations(cards):
    texts = [step.text for step in cards["SDR_W_W"].steps]
    assert len(texts) == 15 and not any("усадить" in text or "отрезок ТУТ" in text for text in texts)
    assert sum("Если такой операции в карте нет" in text for text in texts) == 1  # сросток без трубки не уходит молча
    card = cards["SDR_W_W"]
    assert not card.tooling and "ТУТ" not in card.defects and "4.4.4.1" in card.defects and "термовоздушн" not in card.safety


# ── Сборщик узнаёт новые тексты ──

def _need(low: int, high: int) -> dict:
    return {"material": {"article": "Т-1", "name": "Трубка Т-1"}, "status": "resolved",
            "temperature": {"lower_c": low, "upper_c": high, "kind": "диапазон", "document": "Паспорт", "page": "3"}}


def _config(cards, *ops) -> dict:
    return {"projectNo": "ТЕСТ", "assemblyIndex": "КБ1", "assemblyName": "Жгут", "partQty": 1,
              "wires": [{"art": "П-1", "name": "Провод", "qty": 1, "length": 100}],
              "ops": [{**op, "templateId": cards[op["opNum"]].source_id} for op in ops]}


def _build(cards, *ops) -> list[dict]:
    return build_etk(_config(cards, *ops), tuple(cards.values()))["operations"]


def _said(operation: dict) -> str:
    return " ".join(f"{step['text']} {step['tolerance']}" for step in operation["card"]["steps"])


@pytest.mark.parametrize("code", ["HEAT_TYT_short", "HEAT_TTK_short", "HEAT_TYT_long", "HEAT_TTK_long"])
def test_the_shrink_step_prints_the_temperature_of_its_own_tube(cards, code):
    op = {"type": "heatTut", "opKey": "heatTut", "opNum": code, "tutArt": "Т-1", "tutCount": 1}
    said = _said(_build(cards, {**op, "shrinkRequirements": [_need(90, 120)]})[0])
    assert "90…120 °C" in said and PLACEHOLDER not in said
    # Строки в БД.МАТ нет — шаг так и говорит, а следующий называет, откуда взять режим.
    said = _said(_build(cards, op)[0])
    assert "не задано — проверить" in said and PLACEHOLDER not in said
    assert "Если температура материала не задана — режим по документации изготовителя трубки." in said


@pytest.mark.parametrize("pitch, said", [("20", "шаг свивки 20 мм."), ("", "шаг свивки нет в карте.")])
def test_the_twist_pitch_of_the_card_is_not_increased_by_the_standard(cards, pitch, said):
    config = {**_config(cards, {"type": "twist", "opKey": "twist", "opNum": "TWIST"}), "twist": {"pitch": pitch}}
    step = build_etk(config, tuple(cards.values()))["operations"][0]["card"]["steps"][2]
    assert step["text"].startswith(f"Установить на станке {said} Только если шаг в карте не задан — по ГОСТ 23586-96") and "30 %" not in step["tolerance"]


def test_the_fakra_bulkhead_shrink_has_one_temperature_and_keeps_its_action(cards):
    operation = _build(cards, {"type": "coaxHeat", "side": "A", "opKey": "coaxHeatTtkA", "opNum": "HEAT_FAKRA_BH_TTK", "units": 1,
                               "shrinkRequirements": [_need(115, 140)]})[0]
    said = _said(operation)
    assert "115…140 °C" in said and "150 °C" not in said and "Усадить ТУТ равномерным прогревом" in said
    assert len(operation["card"]["steps"]) == 4


def test_put_on_tubes_keep_the_wording_rules_and_marking_tubes_get_their_own_steps(cards):
    tubes, marks = _build(cards,
        {"type": "insTut", "opKey": "insSpl", "opNum": "INS_TUT", "tutArt": "ТУТ 6/3", "tutName": "ТУТ 6/3", "tutCount": 2},
        {"type": "insTut", "opKey": "onMarkA1", "opNum": "INS_TUT", "markTube": True, "tutCount": 1,
         "marks": [{"text": "X1", "target": "X1", "place": "20 мм от разъёма", "art": "М-1", "name": "Термотрубка маркировочная", "count": 1}]})
    assert tubes["card"]["steps"][0]["text"] == (
        "Надеть на провода нарезанные термоусаживаемые трубки из комплекта операции (ТУТ 6/3 — 2 шт. на изделие); порядок — по чертежу.")
    said = _said(marks)
    assert "Места установки меток" in said and "отодвинуть трубки" not in said and "Полуфабрикат" not in said


def test_the_builder_still_rewrites_the_cover_of_a_label_and_the_clamp_side(cards):
    cover = _resolve_card(cards["HEAT_TYT_short"], {}, {"coaxProtectiveHeat": True})
    assert any(step["text"].startswith("Убедиться, что прозрачная ТУТ закрывает этикетку") for step in cover["steps"])
    assert not any("Маркировочную трубку не сдвигать" in step["text"] for step in cover["steps"])
    slide = cards["INS_SLEEVE_coax"].steps[1].text
    clamp = _clamp_put_on_text(slide, 2, 2)
    assert clamp.startswith("Сдвинуть гайку") and "гильз" not in clamp and "Если ТУТ на кабель не надета" in clamp
