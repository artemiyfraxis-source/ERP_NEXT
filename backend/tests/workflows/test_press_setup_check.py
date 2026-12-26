"""PRESS-2 (review 09.12): a press setup by task is checked by the server against its ETK operation — an old client
that sends no «как есть» cannot record a crimp height outside the ETK tolerance; «как есть» journals the server's own
deviations; a difference from a nominal without tolerance is journaled, never refused."""

import pytest
from sqlalchemy import select

from app.modules.references.infrastructure import EquipmentUnitRow
from app.modules.references.technology import summed_height_note
from app.modules.techcards.etk_builder import SUMMED_TERMINAL_MARK
from app.workflows import equipment_setup_model
from app.workflows import press_setup_check as press
from tests.identity.test_api_tokens import _csrf, _login, tokens_api  # noqa: F401
from tests.workflows.test_machines_api import CONFIGURE, SETUP_CARD, machines_api, setup_world  # noqa: F401


def etk(height: str, applicator: str = "A-0039", art: str = "39-00-0039") -> dict:
    return {"operations": [{"position": 3, "fields": {"crimpEnds": [
        {"ends": ["A"], "art": art, "wire": "ПуГВ", "section": "0,5", "applicator": applicator, "crimpHeight": height}]}}]}


def test_the_etk_says_what_is_required_and_its_own_tolerance_decides():
    need = press.required(etk("2,50 ± 0,05"), 3)
    assert need == press.Required(terminals=("39-00-0039",), applicator="A-0039", crimp_height="2,50 ± 0,05")
    assert press.required(etk("2,50"), 4) == press.Required()  # another operation: nothing required
    assert press.bounds("2,50 ± 0,05") == (press.Decimal("2.45"), press.Decimal("2.55"))
    assert press.bounds("1,10–1,20 мм") == (press.Decimal("1.10"), press.Decimal("1.20"))
    assert press.bounds("2,50") is None and press.nominal("2,50 мм") == press.Decimal("2.50")
    inside = press.check(need, {"crimp_height_mm": "2,55", "applicator": "A-0039"}, "39-00-0039")
    assert (inside.needs_as_is, inside.nominal_only) == ([], [])
    outside = press.check(need, {"crimp_height_mm": "2,58", "applicator": "A 0039"}, "39-00-0039")
    assert outside.needs_as_is == [{"parameter": "Высота обжима жилы", "required": "2,50 ± 0,05 мм (из ЭТК · допуск 2,45–2,55)",
                                    "on_machine": "", "recorded": "2,58"}]
    other = press.check(need, {"applicator": "A-0218"}, "0-0350218-2")
    # Another terminal and applicator, and no height recorded at all — each is a deviation.
    assert [(item["parameter"], item["recorded"]) for item in other.needs_as_is] == [
        ("Клемма", "0-0350218-2"), ("Аппликатор", "A-0218"), ("Высота обжима жилы", "")]
    assert press.refusal(other.needs_as_is).startswith("Не как в ЭТК: Клемма 0-0350218-2 — нужно 39-00-0039 (из ЭТК)")
    # Per-section heights are not one value: not compared.
    doc = etk("0,80")
    doc["operations"][0]["fields"]["crimpEnds"].append({"ends": ["B"], "art": "39-00-0039", "crimpHeight": "0,90"})
    assert press.required(doc, 3).crimp_height == ""


def test_the_height_of_one_wire_is_not_asked_when_the_other_has_none():
    """A wire of the step whose cell in the base is for several wires has no norm (`gap`): main asked the height of its neighbour for both."""
    doc = etk("2,50 ± 0,05")
    ends = doc["operations"][0]["fields"]["crimpEnds"]
    ends.append({"ends": ["A"], "art": "39-00-0039", "wire": "МГТФ", "section": "0,35", "applicator": "A-0039", "crimpHeight": "", "gap": "запись о нескольких проводах"})
    need = press.required(doc, 3)
    assert need == press.Required(terminals=("39-00-0039",), applicator="A-0039")
    assert press.check(need, {"crimp_height_mm": "1,00", "applicator": "A-0039"}, "39-00-0039").needs_as_is == []
    del ends[1]["gap"]  # a card written before the reason: as it was
    assert press.required(doc, 3).crimp_height == "2,50 ± 0,05"


CALCULATED = "расчётная: вне диапазона производителя, от 22 AWG +10 % — подтвердить на пробных образцах"


def test_a_calculated_height_is_still_checked_and_named_as_calculated():
    """Review #1382: a height calculated outside the maker's table (713К.4: SYM-001T-P0.6 at 20 AWG) is compared as
    before — a deviation still needs «как есть» — but the requirement says it is calculated, to be confirmed on trial
    samples, and the refusal does not call it the maker's tolerance."""
    doc = etk("0,99–1,10")
    doc["operations"][0]["fields"]["crimpEnds"][0]["crimpHeightNote"] = CALCULATED
    need = press.required(doc, 3)
    assert need.crimp_height_note == CALCULATED
    assert press.check(need, {"crimp_height_mm": "1,05", "applicator": "A-0039"}, "39-00-0039").needs_as_is == []
    outside = press.check(need, {"crimp_height_mm": "1,12", "applicator": "A-0039"}, "39-00-0039")
    assert outside.needs_as_is == [{"parameter": "Высота обжима жилы", "on_machine": "", "recorded": "1,12",
                                    "required": f"0,99–1,10 мм (из ЭТК · {CALCULATED})"}]
    assert press.refusal(outside.needs_as_is).startswith(
        f"Вне расчётной нормы ЭТК: Высота обжима жилы 1,12 — нужно 0,99–1,10 мм (из ЭТК · {CALCULATED})")
    # a maker's norm keeps its words
    plain = press.check(press.required(etk("0,99–1,10"), 3), {"crimp_height_mm": "1,12", "applicator": "A-0039"}, "39-00-0039")
    assert press.refusal(plain.needs_as_is).startswith("Вне допуска ЭТК: Высота обжима жилы 1,12 — нужно 0,99–1,10 мм (из ЭТК)")


def test_the_height_of_several_wires_goes_with_its_mark_into_the_journal_too():
    """Two wires in one contact, the height by their copper together (coordinator 26.12.2026): an assumption, so its mark stands wherever the number does — a difference from a nominal
    without a tolerance as well, where the one of a single wire is written as before."""
    note = summed_height_note("1,04")
    assert note.startswith(SUMMED_TERMINAL_MARK)
    doc = etk("1,30")
    doc["operations"][0]["fields"]["crimpEnds"][0] |= {"section": "2×20 AWG", "crimpHeightNote": note}
    off = press.check(press.required(doc, 3), {"crimp_height_mm": "1,34", "applicator": "A-0039"}, "39-00-0039")
    assert off.needs_as_is == [] and [item["required"] for item in off.nominal_only] == [f"1,30 мм (из ЭТК · допуск не задан, отличие +0,04 мм · {note})"]
    doc["operations"][0]["fields"]["crimpEnds"][0]["crimpHeight"] = "1,30 ± 0,05"
    outside = press.check(press.required(doc, 3), {"crimp_height_mm": "1,40", "applicator": "A-0039"}, "39-00-0039")
    assert press.refusal(outside.needs_as_is).startswith(f"Вне допуска ЭТК: Высота обжима жилы 1,40 — нужно 1,30 ± 0,05 мм (из ЭТК · допуск 1,25–1,35 · {note})")
    for own, mark in (({}, ""), ({"crimpHeightNote": CALCULATED}, f" · {CALCULATED}")):  # one wire: the maker's own as it was, a calculated one with its mark as well
        plain = etk("1,30")
        plain["operations"][0]["fields"]["crimpEnds"][0] |= own
        assert press.check(press.required(plain, 3), {"crimp_height_mm": "1,34", "applicator": "A-0039"}, "39-00-0039").nominal_only[0]["required"] == f"1,30 мм (из ЭТК · допуск не задан, отличие +0,04 мм{mark})"


@pytest.fixture
def press_task(setup_world, monkeypatch):
    """The setup world's ОБ.019 task, its model given the press parameters and its ETK operation (position 3)."""
    from app.modules.equipment_setup.setup_model_infrastructure import SetupModelParameterRow
    sessions, admin, unit, task = setup_world
    with sessions.begin() as session:
        model_id = session.get(EquipmentUnitRow, unit).model_id
        for position, (key, label, measure) in enumerate((("applicator", "Аппликатор", ""),
                                                          ("crimp_height_mm", "Высота обжима жилы", "мм")), start=1):
            session.add(SetupModelParameterRow(model_id=model_id, param_key=key, position=position, label=label,
                                               unit=measure, source="etk", source_field=""))
    document = {"value": etk("2,50 ± 0,05")}
    monkeypatch.setattr(equipment_setup_model, "_task_document", lambda session, source, factory: (
        (document["value"], "") if document["value"] else (None, "нет выданной ЭТК (карта в черновике или без закреплённой ревизии)")))
    from app.modules.production import machine_queue
    monkeypatch.setattr(machine_queue, "PRESSES", ("ОБ.019",))  # the setup world's unit plays a press
    return sessions, task, document


def _post(client, task, **body):
    return client.post(CONFIGURE, json={"expected_version": 0, "task_id": str(task), "task_version": 1, "contact": "39-00-0039",
                                        **body}, headers=_csrf(client))


def test_an_old_client_without_as_is_cannot_record_a_height_outside_the_etk_tolerance(press_task):
    from app.modules.equipment_setup.infrastructure import SetupTaskRow
    from app.modules.equipment_setup.setup_model_infrastructure import SetupConfigurationRow
    sessions, task, _ = press_task
    tech = _login("tech")
    refused = _post(tech, task, values={"crimp_height_mm": "2,58", "applicator": "A-0039"})
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == ("Вне допуска ЭТК: Высота обжима жилы 2,58 — нужно 2,50 ± 0,05 мм (из ЭТК · допуск "
                                        "2,45–2,55) — поправьте на прессе или подтвердите «как есть» с причиной")
    with sessions() as session:  # nothing recorded, the task still waits
        assert session.scalars(select(SetupConfigurationRow)).first() is None
        assert session.get(SetupTaskRow, task).status == "New"
    fine = _post(tech, task, values={"crimp_height_mm": "2,52", "applicator": "A-0039"})
    assert fine.status_code == 200 and fine.json()["task_status"] == "Ready", fine.text
    entry = tech.get(SETUP_CARD).json()["history"][0]
    assert (entry["as_is"], entry["deviations"]) == (False, [])


def test_as_is_journals_the_servers_deviations_and_refuses_a_stale_screen_list(press_task):
    _, task, _ = press_task
    tech = _login("tech")
    values = {"crimp_height_mm": "2,58", "applicator": "A-0039"}
    stale = _post(tech, task, values=values, as_is=True, as_is_reason="проба",
                  deviations=[{"parameter": "Аппликатор", "required": "A-0039", "on_machine": "A-0039", "recorded": "A-0039"}])
    assert stale.status_code == 422 and "устарели" in stale.json()["detail"]
    screen = [{"parameter": "Высота обжима жилы", "required": "что-то с экрана", "on_machine": "2,58 мм", "recorded": "2,58"},
              {"parameter": "Высота обжима изоляции", "required": "3,60 мм (из эталона 18.11)", "on_machine": "пресс не сообщает",
               "recorded": "3,70"}]
    done = _post(tech, task, values=values, as_is=True, as_is_reason="мастер разрешил", deviations=screen)
    assert done.status_code == 200, done.text
    entry = tech.get(SETUP_CARD).json()["history"][0]
    assert entry["as_is"] is True and entry["as_is_reason"] == "мастер разрешил"
    # The server's own wording of the ETK requirement; the press value from the screen; what the server cannot check
    # (an эталон value) is kept as the screen said it.
    assert entry["deviations"] == [
        {"parameter": "Высота обжима жилы", "required": "2,50 ± 0,05 мм (из ЭТК · допуск 2,45–2,55)", "on_machine": "2,58 мм",
         "recorded": "2,58"}, screen[1]]


def test_a_difference_from_a_nominal_without_tolerance_is_journaled_never_refused(press_task):
    _, task, document = press_task
    document["value"] = etk("2,50")
    tech = _login("tech")
    done = _post(tech, task, values={"crimp_height_mm": "2,58", "applicator": "A-0039"})
    assert done.status_code == 200, done.text
    entry = tech.get(SETUP_CARD).json()["history"][0]
    assert entry["as_is"] is False
    assert entry["deviations"] == [{"parameter": "Высота обжима жилы", "on_machine": "", "recorded": "2,58",
                                    "required": "2,50 мм (из ЭТК · допуск не задан, отличие +0,08 мм)"}]


def test_an_unreadable_etk_is_journaled_as_not_checked_and_a_manual_setup_is_not_checked(press_task):
    _, task, document = press_task
    document["value"] = None  # the ETK is not readable: nothing compared, nothing refused — but said in the journal
    tech = _login("tech")
    assert _post(tech, task, values={"crimp_height_mm": "2,58"}).status_code == 200
    entry = tech.get(SETUP_CARD).json()["history"][0]
    assert entry["not_checked"] == "ЭТК не прочитана: нет выданной ЭТК (карта в черновике или без закреплённой ревизии)"
    assert entry["deviations"] == []
    by_hand = tech.post(CONFIGURE, json={"expected_version": 1, "values": {"crimp_height_mm": "3,00"}, "reason": "проба"},
                        headers=_csrf(tech))
    assert by_hand.status_code == 200, by_hand.text


def test_another_machines_setup_by_task_is_not_a_press_setup(press_task, monkeypatch):
    from app.modules.production import machine_queue
    _, task, _ = press_task
    monkeypatch.setattr(machine_queue, "PRESSES", ("ОБ.099.1", "ОБ.099.2"))  # ОБ.019 is not a press again
    tech = _login("tech")
    done = _post(tech, task, values={"crimp_height_mm": "2,58", "applicator": "A-0218"})
    assert done.status_code == 200, done.text
    entry = tech.get(SETUP_CARD).json()["history"][0]
    assert (entry["deviations"], entry["not_checked"]) == ([], "")


@pytest.mark.parametrize(("typed", "status"), [("2, 58", 422), ("2,580", 422), ("2.58", 422), ("NaN", 422),
                                               ("2,5504", 200), ("2,5506", 422), ("", 422)])
def test_one_parser_with_the_save_path_and_the_screens_margin(press_task, typed, status):
    """«2, 58» is 2,58 for the save path — so for the check too; NaN is a 422, never a 500 or a skipped check; the
    screen's 0,0005 margin holds here as well: 2,5504 is in 2,45–2,55, 2,5506 is not."""
    _, task, _ = press_task
    tech = _login("tech")
    values = {"applicator": "A-0039", **({"crimp_height_mm": typed} if typed else {})}
    answer = _post(tech, task, values=values)
    assert answer.status_code == status, answer.text
    if typed == "NaN":
        assert "не число" in answer.json()["detail"]
    elif not typed:
        assert answer.json()["detail"].startswith("Не записано по ЭТК: Высота обжима жилы не записано")
    elif status == 422:
        assert answer.json()["detail"].startswith("Вне допуска ЭТК: Высота обжима жилы")


@pytest.mark.parametrize(("etk_list", "recorded", "fine"), [
    ("S5/M5/A2", "A2", True), ("S5/M5/A2", "А2", True), ("S5/M5/A2", "a2", True), ("S5/M5/A2", "M5", True),
    ("С5/М5/А2", "S5", True), ("S5/M5/A2", "с5", True), ("S5/M5/A2", "A3", False)])
def test_an_etk_applicator_list_takes_any_of_its_codes(etk_list, recorded, fine):
    """Any code of the list; Cyrillic look-alikes (А В Е К М Н О Р С Т Х) are their Latin letters on both sides, and in an
    applicator code «С» is «S» (БД.ТЕР kinds are M / A / S — there is no C kind)."""
    need = press.required(etk("2,50 ± 0,05", applicator=etk_list), 3)
    found = press.check(need, {"applicator": recorded, "crimp_height_mm": "2,50"}, "39-00-0039")
    assert (found.needs_as_is == []) is fine
    if not fine:
        assert press.refusal(found.needs_as_is) == ("Не как в ЭТК: Аппликатор A3 — нужно S5/M5/A2 (из ЭТК) — поправьте на "
                                                    "прессе или подтвердите «как есть» с причиной")


@pytest.mark.parametrize(("missing", "values", "contact"), [
    ("Высота обжима жилы", {"applicator": "A-0039"}, "39-00-0039"),
    ("Аппликатор", {"crimp_height_mm": "2,50"}, "39-00-0039"),
    ("Клемма", {"crimp_height_mm": "2,50", "applicator": "A-0039"}, "")])
def test_a_value_the_etk_requires_and_the_record_leaves_empty_is_a_deviation(press_task, missing, values, contact):
    """Press offline, only some fields typed: not a verified setup. Without «как есть» — refused, the task stays open;
    with it — journaled among the deviations as not recorded."""
    from app.modules.equipment_setup.infrastructure import SetupTaskRow
    sessions, task, _ = press_task
    tech = _login("tech")
    refused = _post(tech, task, values=values, contact=contact)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == (f"Не записано по ЭТК: {missing} не записано — нужно "
                                        + {"Высота обжима жилы": "2,50 ± 0,05 мм (из ЭТК · допуск 2,45–2,55)",
                                           "Аппликатор": "A-0039 (из ЭТК)", "Клемма": "39-00-0039 (из ЭТК)"}[missing]
                                        + " — запишите значение с пресса или подтвердите «как есть» с причиной")
    with sessions() as session:
        assert session.get(SetupTaskRow, task).status == "New"
    screen = [{"parameter": missing, "required": "с экрана", "on_machine": "нет связи", "recorded": ""}]
    done = _post(tech, task, values=values, contact=contact, as_is=True, as_is_reason="пресс без связи, сверено по пульту",
                 deviations=screen)
    assert done.status_code == 200, done.text
    [entry] = [item for item in tech.get(SETUP_CARD).json()["history"] if item["as_is"]]
    assert [(item["parameter"], item["recorded"], item["on_machine"]) for item in entry["deviations"]] == [(missing, "", "нет связи")]
