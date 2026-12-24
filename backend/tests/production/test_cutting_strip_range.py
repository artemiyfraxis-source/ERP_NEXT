"""A strip length the ETK holds as a range («3,0 - 3,5», «5–6» — the way a maker gives it) and the cutting machine, which is set to one
number: the queue and the combined list take the larger one (owner 07.12.2026: «5–6 → 6»). Everything else is read as before the rule —
a number, a word, an empty field — and the ETK itself is never changed."""

from __future__ import annotations

from copy import deepcopy
from decimal import Decimal, InvalidOperation
from random import Random

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.production import cutting_batch, cutting_queue
from app.modules.production.autoplan import setup_key
from app.modules.production.cutting import CUT, digest, machine_strip
from app.modules.production.cutting_infrastructure import CuttingMemberRow
from app.modules.techcards.project_cards import ProjectTechcard
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_cutting_batch import groups, issue, launch
from tests.production.test_cutting_batch_lines import harness, lines_of, operations
from tests.production.test_cutting_group_refresh_etk import reissue

WIRE = [{"art": "НВ4 0,75 белый", "name": "Провод НВ4 0,75 белый", "length": 220, "qty": 1}]
RANGES = [("3,0 - 3,5", "3.5"), ("3,00 - 3,50", "3.5"), ("5–6", "6"), ("3–4", "4")]


def cut(a: object, b: object = "6") -> dict:
    """The ETK of one wire whose ends are stripped to these lengths; its operations carry the generator's keys, by which a new version of the
    card finds them."""
    document = harness(WIRE, strip={"a": True, "b": True, "lenA": a, "lenB": b}, marks=False, tubes=False)
    for raw, operation in zip(document["build_config"]["ops"], document["operations"]):
        raw["opKey"] = operation["opKey"] = raw["type"]
        operation["operation_key"] = f"{operation['code']}::op:{raw['opKey']}::"
    return document


def read(document: dict) -> tuple[tuple, tuple]:
    """(strip А, its warning) as the queue has it and as the combined list has it."""
    [pf] = [op for op in operations(document) if not op.inputs]
    queue, line = cutting_queue.cut_values(document, pf), lines_of(document, CUT)[2][0]
    return tuple((value, [text for text in warnings if text.endswith("длина зачистки А")]) for value, warnings in (
        (queue["sides"]["A"]["value"], queue["warnings"]), (line["strip_a"]["length_mm"], line["warnings"])))


@pytest.mark.parametrize(("written", "larger"), RANGES)
def test_both_readers_take_the_larger_number_of_a_range(written, larger):
    document = cut(written)
    before = deepcopy(document)
    assert read(document) == ((larger.replace(".", ","), []), (larger, []))
    assert document == before


def test_a_range_is_read_whatever_the_dash_the_comma_and_the_spaces():
    random = Random(1224)
    for _ in range(400):
        low, high = sorted(random.sample(range(1, 4000), 2))
        texts = [random.choice((f"{value / 100:.2f}", f"{value / 100:g}")).replace(".", random.choice(".,")) for value in (low, high)]
        written = random.choice((" - ", "-", "–", " – ", "—", "\u00a0-\u00a0")).join(texts) + random.choice(("", " мм", "мм"))
        assert machine_strip(written) == f"{high / 100:g}".replace(".", ","), written  # one spelling: «3,00 - 3,50» is «3,5»


def as_before(value: object) -> Decimal | None:
    """How both readers took a strip length before the rule, word for word."""
    raw = " ".join(str(value if value is not None else "").split()).replace(",", ".").removesuffix("мм").strip()
    try:
        result = Decimal(raw)
    except InvalidOperation:
        return None
    return result if result.is_finite() and result > 0 else None


UNREAD = ["", None, "—", "-", "0", "-3", "по месту", "3±0,5", "3,5,", "5–", "–5", "3–4–5", "6–5", "5–5", "0–3-4", "3 или 4", "3-х", "M3-5", "NaN"]


def test_a_number_and_an_unreadable_value_are_read_exactly_as_before():
    random = Random(1224)
    numbers = [random.choice((str, float, Decimal, lambda text: text.replace(".", ","), lambda text: f" {text} мм", lambda text: f"0{text}"))(
        random.choice((f"{random.randrange(1, 4000) / 100:.2f}", str(random.randrange(1, 60))))) for _ in range(150)]
    assert all(as_before(value) for value in numbers) and not any(map(as_before, UNREAD))
    for value in [*numbers, *UNREAD]:
        assert machine_strip(value) is value
        was = as_before(value)
        plain = None if was is None else format(was.normalize(), "f")
        warned = [] if plain else ["нет в ЭТК: длина зачистки А"]
        assert read(cut(value)) == (((plain or "").replace(".", ","), warned), (plain, warned)), value


def test_another_length_on_one_wire_is_another_set_up_in_the_list_and_in_the_queue(production_api):  # noqa: F811
    """While a range read as nothing, every range — and every value nobody can read — was one set-up: nobody was told to re-set the strip
    between «3,0 - 3,5» and «5–6»."""
    client, _ = production_api
    strips = {"КБ1": "3,0 - 3,5", "КБ2": "5–6", "КБ3": "3,5", "КБ4": "по месту", "КБ5": "3±0,5", "КБ6": "3,00 - 3,50"}
    launch(client, [issue(item, cut(text, text)) for item, text in strips.items()])
    [group] = groups(client)
    assert [(line["item"], line["strip_a"]["length_mm"], line["setup_change"], line["setup_text"].partition(" · ")[2]) for line in group["lines"]] == [
        ("КБ4", None, True, "зачистка А — мм / Б — мм"), ("КБ5", None, False, "зачистка А — мм / Б — мм"),
        ("КБ1", 3.5, True, "зачистка А 3,5 мм / Б 3,5 мм"), ("КБ3", 3.5, False, "зачистка А 3,5 мм / Б 3,5 мм"),
        ("КБ6", 3.5, False, "зачистка А 3,5 мм / Б 3,5 мм"), ("КБ2", 6, True, "зачистка А 6 мм / Б 6 мм")]

    # the same cuts out of the group: one by one, in the queue of the machine
    assert client.post(f"/api/production/cutting-groups/{group['id']}/cancel", json={"version": group["version"]}).status_code == 200
    rows = client.get("/api/production/cutting-queue", params={"machine_id": "ОБ.019"}).json()["rows"]
    assert [(row["item"], row["strip_a"], row["setup_change"]) for row in rows] == [
        ("КБ4", None, True), ("КБ5", None, False), ("КБ1", "3,5", True), ("КБ3", "3,5", False), ("КБ6", "3,5", False), ("КБ2", "6", True)]


NO_LENGTH = ["нет в ЭТК: длина зачистки А", "нет в ЭТК: длина зачистки Б"]


def launched_before_the_rule(client, monkeypatch) -> ProjectTechcard:
    """КБ1, cut to «3,0 - 3,5» / «5–6», in a group made when nobody read a range."""
    with monkeypatch.context() as then:
        for reader in (cutting_batch, cutting_queue):
            then.setattr(reader, "machine_strip", lambda value: value)
        card = issue("КБ1", cut("3,0 - 3,5", "5–6"))
        launch(client, [card])
    return card


def shown(group: dict) -> list[tuple]:
    return [(line["item"], line["strip_a"]["length_mm"], line["strip_b"]["length_mm"], line["setup_change"], line["warnings"]) for line in group["lines"]]


def test_a_group_made_before_the_rule_keeps_its_lines_until_it_is_refreshed(production_api, monkeypatch):  # noqa: F811
    """The lines are pinned to the group: a range nobody read then stays «нет в ЭТК» beside the lines of today, and does not join a number
    as one set-up. «Обновить из ЭТК» of a new revision reads it."""
    client, _ = production_api
    old = launched_before_the_rule(client, monkeypatch)
    launch(client, [issue("КБ2", cut("3,0 - 3,5", "5–6"))])
    [group] = groups(client)
    assert shown(group) == [("КБ1", None, None, True, NO_LENGTH), ("КБ2", 3.5, 6, True, [])]
    reissue(old, cut("3,0 - 3,5", "5–6"))
    refreshed = client.post(f"/api/production/cutting-groups/{group['id']}/refresh-etk", json={"version": group["version"]})
    assert refreshed.status_code == 200, refreshed.text
    assert shown(refreshed.json()["group"]) == [("КБ1", 3.5, 6, True, []), ("КБ2", 3.5, 6, False, [])]


def check(client, group: dict):
    return client.post(f"/api/production/cutting-groups/{group['id']}/revalidate", json={"version": group["version"]})


def test_the_check_of_a_group_made_before_the_rule_refuses_a_changed_cut_and_not_a_new_reading(production_api, monkeypatch):  # noqa: F811
    """The card has a new version and the same cut. The saved row says «no length», today's reading 3,5: the ETK did not change, the way it is
    read did — «выдайте новую работу отдельно» would be a false advice. The row takes the new reading, and from there on the check sees a
    range that really changed, which it could not while every range read as nothing."""
    client, _ = production_api
    card = launched_before_the_rule(client, monkeypatch)
    [group] = groups(client)
    assert shown(group) == [("КБ1", None, None, True, NO_LENGTH)]
    reissue(card, cut("4–5", "5–6"))
    assert check(client, group).status_code == 422 and shown(groups(client)[0]) == shown(group)  # changed before anybody read the old range

    reissue(card, cut("3,0 - 3,5", "5–6"))
    checked = check(client, group)
    assert checked.status_code == 200, checked.text
    assert shown(checked.json()["group"]) == [("КБ1", 3.5, 6, True, [])]
    with app.state.production_uow_factory() as uow:
        [row] = uow.session.scalars(select(CuttingMemberRow))
        assert row.row_snapshot["line_recipe_key"] == digest(row.row_snapshot["lines"])
        assert row.row_snapshot["document"]["operations"][0]["fields"]["strip"]["lenA"] == "3,0 - 3,5"  # the pinned ETK is what it was
    assert check(client, groups(client)[0]).status_code == 200  # nothing left to accept: the saved row is today's
    reissue(card, cut("5–6", "5–6"))
    refused = check(client, groups(client)[0])
    assert refused.status_code == 422 and "параметры изменились" in refused.json()["detail"], refused.text


def test_the_check_of_a_row_that_keeps_no_etk_compares_with_the_saved_row(production_api):  # noqa: F811
    """Without a pinned ETK the saved row is all there is to compare with, as before the rule."""
    client, _ = production_api
    card = issue("КБ1", cut("3,0 - 3,5", "5–6"))
    launch(client, [card])
    with app.state.production_uow_factory() as uow:
        [row] = uow.session.scalars(select(CuttingMemberRow))
        row.row_snapshot = {name: value for name, value in row.row_snapshot.items() if name != "document"}
        uow.commit()
    reissue(card, cut("3,0 - 3,5", "5–6"))
    assert check(client, groups(client)[0]).status_code == 200
    reissue(card, cut("5–6", "5–6"))
    assert check(client, groups(client)[0]).status_code == 422


def test_the_autoplan_sees_one_set_up_in_a_range_and_its_larger_number():
    def key(length: str):
        built = {"fields": {"wires": [{"art": "НВ4 0,75"}], "strip": {"a": True, "b": False, "lenA": length, "lenB": ""}}}
        return setup_key(code="CUT", stage="cutWireStrip", built=built, config_op={"type": "cutWireStrip"}, config={})
    assert key("3,0 - 3,5") == key("3,00 - 3,50") == key("3,5") and key("3,5").label.endswith("зачистка 3,5/— мм")
    assert key("3,0 - 3,5").exact != key("5–6").exact and key("3,0 - 3,5").family == key("5–6").family
    # A plain number and a word go into the key as they are written, as before the rule: «3,50» and «3,5» were two set-ups and stay so.
    for written in ("3,50", "3.5", "по месту"):
        assert key(written).label.endswith(f"зачистка {written}/— мм") and key(written).exact != key("3,5").exact


def test_the_autoplan_reads_a_range_of_a_cut_with_crimping_the_same_way():
    def key(length: str):
        built = {"fields": {"wires": [{"art": "НВ4 0,75"}], "applicator": "A7", "crimpHeight": "1,2", "strip": {"a": True, "b": False, "lenA": length, "lenB": ""}}}
        return setup_key(code="CRIMP", stage="cutWireCrimp", built=built, config_op={"type": "cutWireCrimp", "ep": {"termArt": "SYM-001T"}}, config={})
    assert key("3,00 - 3,50") == key("3,5") and key("3,5").label.endswith("высота обжима 1,2 мм, зачистка 3,5/— мм")
    assert key("5–6").exact != key("3,5").exact and key("5–6").family == key("3,5").family
